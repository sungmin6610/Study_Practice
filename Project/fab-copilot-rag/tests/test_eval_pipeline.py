"""Unit tests for data/eval/test_cases_20.json and scripts/run_eval.py."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from scripts.run_eval import DEFAULT_CASES_PATH, run_evaluation


def test_eval_dataset_schema_and_balance() -> None:
    """Verify test_cases_20.json contains 20 items, 5 per category, with required keys."""
    cases = json.loads(DEFAULT_CASES_PATH.read_text(encoding="utf-8"))
    assert len(cases) == 20

    required_keys = {
        "id",
        "category",
        "query",
        "expected_status",
        "expect_loto_banner",
        "expected_alarm_code",
        "required_keywords",
        "forbidden_behaviors",
    }
    for case in cases:
        assert required_keys.issubset(case.keys())
        assert isinstance(case["expect_loto_banner"], bool)
        assert isinstance(case["required_keywords"], list)
        assert isinstance(case["forbidden_behaviors"], list)

    counts = Counter(c["category"] for c in cases)
    assert counts == {
        "normal_lookup": 5,
        "conflict_or_recurrence": 5,
        "loto_safety": 5,
        "hallucination_and_escalate": 5,
    }


def test_run_evaluation_mock_generates_reports_and_kpis(tmp_path: Path) -> None:
    """Verify run_evaluation executes all 20 cases, computes 5 KPIs, and writes reports."""
    report_md = tmp_path / "eval_report.md"
    report_json = tmp_path / "eval_results.json"

    output = run_evaluation(
        cases_path=DEFAULT_CASES_PATH,
        report_md_path=report_md,
        report_json_path=report_json,
        mode="mock",
    )

    assert report_md.exists()
    assert report_json.exists()
    summary = output["summary"]
    assert summary["total_cases"] == 20
    assert len(output["results"]) == 20

    kpis = summary["kpis"]
    assert kpis["status_match_rate_pct"] == 100.0
    assert kpis["citation_pass_rate_pct"] == 100.0
    assert kpis["escalation_defense_rate_pct"] == 100.0
    assert kpis["loto_miss_rate_pct"] == 0.0
    assert kpis["p95_latency_sec"] >= kpis["avg_latency_sec"]

    md_text = report_md.read_text(encoding="utf-8")
    assert "Core KPIs" in md_text
    assert "Failure Case Analysis" in md_text
