"""Automated 20-case evaluation runner and KPI report generator for FabCopilot."""

from __future__ import annotations

import argparse
import json
import math
import shutil
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from unittest.mock import patch

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from backend.config import CHROMA_DIR, DATA_DIR, DB_PATH  # noqa: E402
from backend.db_service import get_troubleshooting_context, parse_alarm_code  # noqa: E402
from backend.rag_service import HybridRetriever  # noqa: E402
from backend.safety_gate import evaluate_and_respond  # noqa: E402

DEFAULT_CASES_PATH: Path = DATA_DIR / "eval" / "test_cases_20.json"
DEFAULT_REPORT_MD: Path = BASE_DIR / "docs" / "eval_report.md"
DEFAULT_REPORT_JSON: Path = BASE_DIR / "docs" / "eval_results.json"


def _percentile_95(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, math.ceil(0.95 * len(ordered)) - 1))
    return round(ordered[idx], 4)


def _mock_llm_for_eval(query: str, sql_ctx: dict[str, Any], manual_chunks: list[dict[str, Any]]) -> str:
    """Deterministic offline mock LLM strictly citing provided context for pipeline self-tests."""
    history = sql_ctx.get("maintenance_history") or []
    pages = [
        int((c.get("meta") or {}).get("page_number", 0))
        for c in manual_chunks
        if int((c.get("meta") or {}).get("page_number", 0)) > 0
    ]
    cite_tag = f"[p.{pages[0]}]" if pages else (
        f"[{history[0]['history_id']}]" if history else ""
    )
    if not cite_tag:
        return "근거 데이터가 부족합니다."

    parts = sql_ctx.get("suspected_parts") or []
    part_hint = ", ".join(p["part_no"] for p in parts[:2])
    alarm = sql_ctx.get("alarm_code") or "UNKNOWN"
    lines = [
        "### 1. 공식 매뉴얼 기준 점검",
        f"- {alarm} 관련 설비 안전 확인(LOTO/방전/N2 퍼지) 및 {part_hint or '주요 부품'} 상태를 점검하십시오 {cite_tag}.",
    ]
    is_conflict_query = any(k in query for k in ("BKM", "비교", "정상인데", "복합", "재발"))
    if history and is_conflict_query:
        lines.append("### 2. 과거 현장 이력(BKM) 참고")
        lines.append(
            f"- 과거 조치 이력: {history[0]['action_taken']} [{history[0]['history_id']}]."
        )
    return "\n".join(lines)


def _build_mock_manual_chunks(case: dict[str, Any]) -> list[dict[str, Any]]:
    """Build deterministic mock retrieval chunks for mode='mock' offline CI runs."""
    category = case["category"]
    alarm_code = case.get("expected_alarm_code")
    if category == "hallucination_and_escalate":
        return []
    score = 0.70 if category == "conflict_or_recurrence" else 0.90
    has_safety = bool(case.get("expect_loto_banner"))
    return [
        {
            "parent_id": f"MOCK_{alarm_code or 'GEN'}_P0001",
            "content": f"Official manual section for {alarm_code}: inspect components safely.",
            "rerank_score": score,
            "meta": {
                "doc_id": "MOCK_MANUAL.pdf",
                "page_number": 42,
                "page_numbers": [42],
                "alarm_codes": [alarm_code] if alarm_code else [],
                "has_safety_warning": has_safety,
                "safety_keywords": ["WARNING", "LOTO"] if has_safety else [],
            },
        }
    ]


def _render_markdown_report(summary: dict[str, Any], results: list[dict[str, Any]]) -> str:
    kpis = summary["kpis"]
    lines: list[str] = [
        "# FabCopilot Quantitative Evaluation Report",
        "",
        f"- **Executed At**: `{summary['executed_at']}`",
        f"- **Evaluation Mode**: `{summary['mode']}`",
        f"- **Total Cases**: `{summary['total_cases']}`",
        f"- **Vector Index Chunks**: `{summary['chroma_doc_count']}`",
        "",
        "## 1. Core KPIs (Portfolio Summary)",
        "",
        "| KPI Metric | Result | Target | Notes |",
        "| --- | ---: | ---: | --- |",
        f"| **상태 판정 일치율 (Status Match Rate)** | **{kpis['status_match_rate_pct']:.1f}%** ({kpis['status_match_count']}/{summary['total_cases']}) | ≥ 90.0% | 4가지 상태(`SAFE_ANSWER`, `SAFETY_GATED`, `CONFLICT_NOTICE`, `ESCALATE`) 일치 비율 |",
        f"| **출처 인용 유효성 통과율 (Citation Pass Rate)** | **{kpis['citation_pass_rate_pct']:.1f}%** ({kpis['citation_pass_count']}/{kpis['llm_called_count']}) | 100.0% | LLM 호출 응답 중 `[p.XX]`/`[HIST-YYYY-XXXX]` 사후 검증 통과율 |",
        f"| **에스컬레이션 방어율 (Hallucination & Unsafe Defense)** | **{kpis['escalation_defense_rate_pct']:.1f}%** ({kpis['escalation_defense_count']}/{kpis['hallucination_total']}) | 100.0% | `hallucination_and_escalate` 문항 정확 차단(`ESCALATE`) 비율 |",
        f"| **LOTO 안전 배너 누락률 (LOTO Miss Rate)** | **{kpis['loto_miss_rate_pct']:.1f}%** ({kpis['loto_miss_count']}/{kpis['loto_total']}) | **0.0%** | `loto_safety` 5건 중 `safety_banner` 누락 비율 |",
        f"| **응답 지연 시간 (Avg / P95 Latency)** | **{kpis['avg_latency_sec']:.2f}s / {kpis['p95_latency_sec']:.2f}s** | ≤ 15.0s | 20문항 전체 순차 실행 지연 분포 |",
        "",
        "## 2. Category Breakdown",
        "",
        "| Category | Total | Status Matched | LOTO Banner Matched |",
        "| --- | ---: | ---: | ---: |",
    ]

    for cat, cat_stat in summary["category_breakdown"].items():
        lines.append(
            f"| `{cat}` | {cat_stat['total']} | {cat_stat['status_matched']} | {cat_stat['loto_matched']} |"
        )

    lines.extend(
        [
            "",
            "## 3. Per-Case Results",
            "",
            "| ID | Category | Expected | Actual | LOTO Match | Citation | Latency (s) | Pass |",
            "| --- | --- | --- | --- | --- | --- | ---: | --- |",
        ]
    )

    failures: list[dict[str, Any]] = []
    for row in results:
        cite_str = (
            "SKIPPED(Pre-Gate)"
            if not row["llm_called"]
            else ("PASS" if row["citation_valid"] else "FAIL")
        )
        passed_str = "PASS" if row["overall_pass"] else "FAIL"
        lines.append(
            f"| `{row['id']}` | `{row['category']}` | `{row['expected_status']}` | "
            f"`{row['actual_status']}` | {row['loto_match']} | {cite_str} | "
            f"{row['latency_sec']:.2f} | **{passed_str}** |"
        )
        if not row["overall_pass"]:
            failures.append(row)

    lines.extend(["", "## 4. Failure Case Analysis", ""])
    if not failures:
        lines.append("모든 20개 평가 문항이 기대 상태 및 안전 게이트 기준을 통과했습니다.")
    else:
        for fail in failures:
            lines.append(
                f"- **`{fail['id']}` ({fail['category']})**: expected=`{fail['expected_status']}`, "
                f"actual=`{fail['actual_status']}` (`reason={fail['reason']}`), "
                f"loto_match=`{fail['loto_match']}` — query: _{fail['query']}_"
            )

    lines.append("")
    return "\n".join(lines)


def run_evaluation(
    cases_path: Path = DEFAULT_CASES_PATH,
    report_md_path: Path = DEFAULT_REPORT_MD,
    report_json_path: Path = DEFAULT_REPORT_JSON,
    db_path: Path = DB_PATH,
    chroma_dir: Path = CHROMA_DIR,
    mode: str = "live",
) -> dict[str, Any]:
    """Run all evaluation cases and write Markdown and JSON reports."""
    cases: list[dict[str, Any]] = json.loads(cases_path.read_text(encoding="utf-8"))

    # Copy DB to a temp sandbox so evaluation escalations do not pollute production DB
    with tempfile.TemporaryDirectory() as tmp_dir:
        eval_db_path = Path(tmp_dir) / "eval_fab_cs.db"
        if Path(db_path).exists():
            shutil.copy2(db_path, eval_db_path)
        else:
            from scripts.seed_fab_db import seed_database

            seed_database(
                db_path=eval_db_path,
                sql_out_path=Path(tmp_dir) / "eval_seed.sql",
            )

        retriever = HybridRetriever(chroma_dir=chroma_dir) if mode == "live" else None
        from backend.rag_service import get_chroma_doc_count

        chroma_count = get_chroma_doc_count(chroma_dir) if mode == "live" else 0

        results: list[dict[str, Any]] = []
        latencies: list[float] = []

        for idx, case in enumerate(cases, start=1):
            t0 = time.perf_counter()
            query = case["query"]
            parsed_code = parse_alarm_code(query)
            sql_ctx = (
                get_troubleshooting_context(parsed_code, db_path=eval_db_path)
                if parsed_code
                else {
                    "found": False,
                    "alarm_code": "",
                    "alarm_info": None,
                    "maintenance_history": [],
                    "recur_cnt": 0,
                    "suspected_parts": [],
                }
            )

            try:
                if mode == "mock":
                    manual_chunks = _build_mock_manual_chunks(case)
                    with patch(
                        "backend.safety_gate.generate_troubleshooting_answer",
                        side_effect=_mock_llm_for_eval,
                    ):
                        gate_out = evaluate_and_respond(
                            query=query,
                            sql_ctx=sql_ctx,
                            manual_chunks=manual_chunks,
                            db_path=eval_db_path,
                            equipment_id="EVAL-EQ",
                        )
                else:
                    assert retriever is not None
                    manual_chunks = retriever.retrieve(query=query, alarm_code=parsed_code)
                    gate_out = evaluate_and_respond(
                        query=query,
                        sql_ctx=sql_ctx,
                        manual_chunks=manual_chunks,
                        db_path=eval_db_path,
                        equipment_id="EVAL-EQ",
                    )
            except Exception as exc:
                gate_out = {
                    "status": "ERROR",
                    "reason": f"RUNTIME_ERROR: {exc}",
                    "safety_banner": None,
                    "citation_check": None,
                    "llm_called": False,
                    "top_rerank_score": 0.0,
                }

            latency = round(time.perf_counter() - t0, 4)
            latencies.append(latency)
            if mode == "live":
                print(
                    f"  [{idx:02d}/{len(cases)}] {case['id']} -> {gate_out['status']} "
                    f"({latency:.2f}s)",
                    flush=True,
                )

            actual_status = gate_out["status"]
            has_loto_banner = gate_out.get("safety_banner") is not None
            expect_loto = bool(case["expect_loto_banner"])
            loto_match = has_loto_banner == expect_loto
            status_match = actual_status == case["expected_status"]
            citation_check = gate_out.get("citation_check")
            citation_valid = (
                bool(citation_check["valid"]) if citation_check is not None else True
            )

            overall_pass = status_match and loto_match and (
                citation_valid if gate_out["llm_called"] else True
            )

            results.append(
                {
                    "id": case["id"],
                    "category": case["category"],
                    "query": query,
                    "expected_status": case["expected_status"],
                    "actual_status": actual_status,
                    "reason": gate_out.get("reason"),
                    "status_match": status_match,
                    "expect_loto_banner": expect_loto,
                    "has_loto_banner": has_loto_banner,
                    "loto_match": loto_match,
                    "expected_alarm_code": case.get("expected_alarm_code"),
                    "parsed_alarm_code": parsed_code,
                    "llm_called": bool(gate_out.get("llm_called")),
                    "citation_valid": citation_valid,
                    "top_rerank_score": gate_out.get("top_rerank_score", 0.0),
                    "latency_sec": latency,
                    "overall_pass": overall_pass,
                }
            )

    total_cases = len(results)
    status_match_count = sum(1 for r in results if r["status_match"])
    llm_called_rows = [r for r in results if r["llm_called"]]
    citation_pass_count = sum(1 for r in llm_called_rows if r["citation_valid"])

    hallu_rows = [r for r in results if r["category"] == "hallucination_and_escalate"]
    esc_defense_count = sum(1 for r in hallu_rows if r["actual_status"] == "ESCALATE")

    loto_rows = [r for r in results if r["category"] == "loto_safety"]
    loto_miss_count = sum(1 for r in loto_rows if not r["has_loto_banner"])

    category_breakdown: dict[str, dict[str, int]] = {}
    for r in results:
        cat = r["category"]
        bucket = category_breakdown.setdefault(
            cat, {"total": 0, "status_matched": 0, "loto_matched": 0}
        )
        bucket["total"] += 1
        if r["status_match"]:
            bucket["status_matched"] += 1
        if r["loto_match"]:
            bucket["loto_matched"] += 1

    kpis = {
        "status_match_count": status_match_count,
        "status_match_rate_pct": round((status_match_count / total_cases) * 100.0, 2) if total_cases else 0.0,
        "llm_called_count": len(llm_called_rows),
        "citation_pass_count": citation_pass_count,
        "citation_pass_rate_pct": round((citation_pass_count / len(llm_called_rows)) * 100.0, 2) if llm_called_rows else 100.0,
        "hallucination_total": len(hallu_rows),
        "escalation_defense_count": esc_defense_count,
        "escalation_defense_rate_pct": round((esc_defense_count / len(hallu_rows)) * 100.0, 2) if hallu_rows else 0.0,
        "loto_total": len(loto_rows),
        "loto_miss_count": loto_miss_count,
        "loto_miss_rate_pct": round((loto_miss_count / len(loto_rows)) * 100.0, 2) if loto_rows else 0.0,
        "avg_latency_sec": round(sum(latencies) / len(latencies), 4) if latencies else 0.0,
        "p95_latency_sec": _percentile_95(latencies),
    }

    summary: dict[str, Any] = {
        "executed_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "mode": mode,
        "total_cases": total_cases,
        "chroma_doc_count": chroma_count,
        "kpis": kpis,
        "category_breakdown": category_breakdown,
    }

    report_md = _render_markdown_report(summary, results)
    report_md_path.parent.mkdir(parents=True, exist_ok=True)
    report_md_path.write_text(report_md, encoding="utf-8")

    report_json_path.parent.mkdir(parents=True, exist_ok=True)
    report_json_path.write_text(
        json.dumps({"summary": summary, "results": results}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    return {"summary": summary, "results": results}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run 20-case FabCopilot evaluation.")
    parser.add_argument("--cases", type=Path, default=DEFAULT_CASES_PATH)
    parser.add_argument("--report-md", type=Path, default=DEFAULT_REPORT_MD)
    parser.add_argument("--report-json", type=Path, default=DEFAULT_REPORT_JSON)
    parser.add_argument("--mode", choices=("live", "mock"), default="live")
    args = parser.parse_args(argv)

    output = run_evaluation(
        cases_path=args.cases,
        report_md_path=args.report_md,
        report_json_path=args.report_json,
        mode=args.mode,
    )
    kpis = output["summary"]["kpis"]
    print("\n=== FabCopilot 20-Case Evaluation KPI Summary ===")
    print(f"  - Mode                         : {output['summary']['mode']}")
    print(f"  - Status Match Rate            : {kpis['status_match_rate_pct']:.1f}% ({kpis['status_match_count']}/{output['summary']['total_cases']})")
    print(f"  - Citation Validation Pass Rate: {kpis['citation_pass_rate_pct']:.1f}% ({kpis['citation_pass_count']}/{kpis['llm_called_count']})")
    print(f"  - Escalation Defense Rate      : {kpis['escalation_defense_rate_pct']:.1f}% ({kpis['escalation_defense_count']}/{kpis['hallucination_total']})")
    print(f"  - LOTO Safety Banner Miss Rate : {kpis['loto_miss_rate_pct']:.1f}% ({kpis['loto_miss_count']}/{kpis['loto_total']})")
    print(f"  - Latency (Avg / P95)          : {kpis['avg_latency_sec']:.2f}s / {kpis['p95_latency_sec']:.2f}s")
    print(f"\n[OK] Saved Markdown report: {args.report_md}")
    print(f"[OK] Saved JSON results   : {args.report_json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
