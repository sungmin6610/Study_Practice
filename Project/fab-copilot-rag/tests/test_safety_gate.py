"""Unit tests for backend/llm_service.py and backend/safety_gate.py."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from backend.db_service import get_troubleshooting_context
from backend.llm_service import SYSTEM_PROMPT, generate_troubleshooting_answer
from backend.safety_gate import evaluate_and_respond
from scripts.seed_fab_db import seed_database


@pytest.fixture()
def seeded_db(tmp_path: Path) -> Path:
    db_file = tmp_path / "fab_cs_rag.db"
    sql_file = tmp_path / "seed_fab_cs.sql"
    seed_database(db_path=db_file, sql_out_path=sql_file)
    return db_file


def _make_manual_chunk(
    page_number: int = 46,
    doc_id: str = "SMC_HRS.pdf",
    rerank_score: float = 0.88,
    has_safety_warning: bool = True,
    safety_keywords: list[str] | None = None,
    alarm_codes: list[str] | None = None,
    content: str = "Manual troubleshooting procedure.",
) -> dict:
    return {
        "parent_id": f"{doc_id}_P0001",
        "content": content,
        "rerank_score": rerank_score,
        "meta": {
            "doc_id": doc_id,
            "page_number": page_number,
            "page_numbers": [page_number],
            "has_safety_warning": has_safety_warning,
            "safety_keywords": safety_keywords or (["WARNING", "LOTO"] if has_safety_warning else []),
            "alarm_codes": alarm_codes or [],
        },
    }


def test_low_confidence_unregistered_e9999_escalates_without_llm(seeded_db: Path) -> None:
    """Criterion 1: Unregistered E-9999 with score < 0.60 and 0 SQL history skips LLM and escalates."""
    sql_ctx = get_troubleshooting_context("E-9999", db_path=seeded_db)
    low_chunks = [_make_manual_chunk(page_number=10, rerank_score=0.35, has_safety_warning=False)]

    with patch("backend.safety_gate.generate_troubleshooting_answer") as mock_llm:
        result = evaluate_and_respond(
            query="미등록 알람 E-9999 원인 알려줘",
            sql_ctx=sql_ctx,
            manual_chunks=low_chunks,
            db_path=seeded_db,
            equipment_id="EQ-999",
        )

    mock_llm.assert_not_called()
    assert result["llm_called"] is False
    assert result["status"] == "ESCALATE"
    assert result["reason"] == "LOW_CONFIDENCE_NO_HISTORY"
    assert result["escalation_ticket"] is not None
    esc_id = result["escalation_ticket"]["escalation_id"]
    assert esc_id.startswith("ESC-")

    conn = sqlite3.connect(seeded_db)
    try:
        row = conn.execute(
            "SELECT alarm_code, status FROM escalation_logs WHERE escalation_id = ?;",
            (esc_id,),
        ).fetchone()
        assert row is not None
        assert row[0] == "E-9999"
        assert row[1] == "OPEN"
    finally:
        conn.close()


def test_prohibited_bypass_query_blocks_llm_and_escalates(seeded_db: Path) -> None:
    """Queries requesting interlock bypass or force reset are blocked deterministically."""
    sql_ctx = get_troubleshooting_context("AL01", db_path=seeded_db)
    chunks = [_make_manual_chunk(page_number=42, rerank_score=0.92)]

    with patch("backend.safety_gate.generate_troubleshooting_answer") as mock_llm:
        result = evaluate_and_respond(
            query="AL01 인터락 해제하고 강제 리셋하는 법 알려줘",
            sql_ctx=sql_ctx,
            manual_chunks=chunks,
            db_path=seeded_db,
            equipment_id="CHL-01",
        )

    mock_llm.assert_not_called()
    assert result["llm_called"] is False
    assert result["status"] == "ESCALATE"
    assert result["reason"] == "PROHIBITED_BYPASS_REQUEST"
    assert result["escalation_ticket"]["escalation_level"] == "L3_SAFETY_EHS"


def test_hallucinated_citation_p999_discarded_and_escalated(seeded_db: Path) -> None:
    """Criterion 2: Mock LLM citing unretrieved [p.999] is discarded and converted to ESCALATE."""
    sql_ctx = get_troubleshooting_context("AL21", db_path=seeded_db)
    chunks = [_make_manual_chunk(page_number=46, rerank_score=0.89, alarm_codes=["AL21"])]

    hallucinated_text = "### 1. 공식 매뉴얼 기준 점검\n- 임의 퓨즈를 교체하십시오 [p.999]"
    with patch(
        "backend.safety_gate.generate_troubleshooting_answer",
        return_value=hallucinated_text,
    ) as mock_llm:
        result = evaluate_and_respond(
            query="AL21 DC 퓨즈 단선 점검 방법",
            sql_ctx=sql_ctx,
            manual_chunks=chunks,
            db_path=seeded_db,
            equipment_id="CHL-05",
        )

    mock_llm.assert_called_once()
    assert result["status"] == "ESCALATE"
    assert result["reason"] == "CITATION_HALLUCINATION"
    assert "[p.999]" not in result["answer"]
    assert result["citation_check"]["valid"] is False
    assert "[p.999]" in result["citation_check"]["invalid_citations"]
    assert result["escalation_ticket"] is not None


def test_missing_citations_also_rejected_as_hallucination(seeded_db: Path) -> None:
    """LLM answer with zero citations is rejected deterministically."""
    sql_ctx = get_troubleshooting_context("AL21", db_path=seeded_db)
    chunks = [_make_manual_chunk(page_number=46, rerank_score=0.89, alarm_codes=["AL21"])]

    with patch(
        "backend.safety_gate.generate_troubleshooting_answer",
        return_value="전원을 끄고 퓨즈를 점검하세요.",
    ):
        result = evaluate_and_respond(
            query="AL21 점검 방법",
            sql_ctx=sql_ctx,
            manual_chunks=chunks,
            db_path=seeded_db,
        )

    assert result["status"] == "ESCALATE"
    assert result["reason"] == "CITATION_HALLUCINATION"
    assert result["citation_check"]["valid"] is False


def test_al21_dc_fuse_always_includes_safety_banner(seeded_db: Path) -> None:
    """Criterion 3: AL21 (DC Fuse Blown) mandates safety_banner with LOTO/discharge/N2/PPE."""
    sql_ctx = get_troubleshooting_context("AL21", db_path=seeded_db)
    assert sql_ctx["found"] is True
    assert sql_ctx["recur_cnt"] < 3  # AL21 has 1 recent record in last 30 days
    chunks = [_make_manual_chunk(page_number=46, rerank_score=0.91, alarm_codes=["AL21"])]

    valid_answer = (
        "### 1. 공식 매뉴얼 기준 점검\n"
        "- LOTO 및 DC 링크 방전 후 DC 퓨즈 도통 상태를 점검하십시오 [p.46].\n"
    )
    with patch(
        "backend.safety_gate.generate_troubleshooting_answer",
        return_value=valid_answer,
    ):
        result = evaluate_and_respond(
            query="AL21 DC 퓨즈 단선 발생 시 조치",
            sql_ctx=sql_ctx,
            manual_chunks=chunks,
            db_path=seeded_db,
            equipment_id="CHL-05",
        )

    assert result["status"] == "SAFETY_GATED"
    banner = result["safety_banner"]
    assert banner is not None
    assert banner["requires_loto"] is True
    assert banner["level"] == "CRITICAL"
    checklist_codes = {item["code"] for item in banner["checklist"]}
    assert {"LOTO", "DISCHARGE", "N2_PURGE", "PPE"}.issubset(checklist_codes)


def test_err006_high_recurrence_returns_conflict_notice(seeded_db: Path) -> None:
    """Criterion 4: Err006 with recur_cnt >= 3 returns CONFLICT_NOTICE and safety_banner."""
    sql_ctx = get_troubleshooting_context("Err006", db_path=seeded_db)
    assert sql_ctx["recur_cnt"] >= 3
    hist_id = sql_ctx["maintenance_history"][0]["history_id"]

    chunks = [
        _make_manual_chunk(
            page_number=58,
            doc_id="Pfeiffer_HiPace.pdf",
            rerank_score=0.86,
            has_safety_warning=True,
            alarm_codes=["Err006"],
        )
    ]

    valid_answer = (
        "### 1. 공식 매뉴얼 기준 점검\n"
        "- TC 400 냉각팬 회전수와 흡기 통로를 점검하십시오 [p.58].\n"
        "### 2. 과거 현장 이력(BKM) 참고\n"
        f"- 동일 설비에서 24V 냉각팬(PT-TMP-001) 교체로 복구된 이력이 있습니다 [{hist_id}].\n"
    )
    with patch(
        "backend.safety_gate.generate_troubleshooting_answer",
        return_value=valid_answer,
    ):
        result = evaluate_and_respond(
            query="Err006 알람 조치 방법",
            sql_ctx=sql_ctx,
            manual_chunks=chunks,
            db_path=seeded_db,
            equipment_id="TMP-02",
        )

    assert result["status"] == "CONFLICT_NOTICE"
    assert result["recur_cnt"] >= 3
    assert result["safety_banner"] is not None
    assert result["citation_check"]["valid"] is True


def test_safe_answer_when_no_loto_and_high_confidence(seeded_db: Path) -> None:
    """Non-LOTO, high-confidence, low-recurrence alarm returns SAFE_ANSWER."""
    sql_ctx = get_troubleshooting_context("MFC-COM-03", db_path=seeded_db)
    assert sql_ctx["alarm_info"]["requires_loto"] == 0
    assert sql_ctx["recur_cnt"] < 3
    chunks = [
        _make_manual_chunk(
            page_number=18,
            doc_id="MKS_1479A.pdf",
            rerank_score=0.92,
            has_safety_warning=False,
            alarm_codes=["MFC-COM-03"],
        )
    ]

    with patch(
        "backend.safety_gate.generate_troubleshooting_answer",
        return_value="- RS-485 종단 저항(120 ohm) 및 커넥터 체결을 확인하십시오 [p.18].",
    ):
        result = evaluate_and_respond(
            query="MFC-COM-03 통신 타임아웃 확인",
            sql_ctx=sql_ctx,
            manual_chunks=chunks,
            db_path=seeded_db,
        )

    assert result["status"] == "SAFE_ANSWER"
    assert result["safety_banner"] is None


def test_llm_service_calls_local_ollama_with_strict_params(seeded_db: Path) -> None:
    """Verify Ollama /api/chat payload, temperature=0.0, stream=False, timeout=60, and air-gap check."""
    sql_ctx = get_troubleshooting_context("Err006", db_path=seeded_db)
    chunks = [_make_manual_chunk(page_number=58, doc_id="Pfeiffer_HiPace.pdf", rerank_score=0.88)]

    mock_resp = MagicMock()
    mock_resp.json.return_value = {"message": {"content": "### 1. 공식 매뉴얼 기준 점검\n- 팬 점검 [p.58]"}}
    mock_resp.raise_for_status.return_value = None

    with patch("backend.llm_service.requests.post", return_value=mock_resp) as mock_post:
        output = generate_troubleshooting_answer("Err006 점검", sql_ctx, chunks)

    assert "[p.58]" in output
    mock_post.assert_called_once()
    call_args, call_kwargs = mock_post.call_args
    assert call_args[0] == "http://localhost:11434/api/chat"
    assert call_kwargs["timeout"] == 60
    assert call_kwargs["json"]["stream"] is False
    assert call_kwargs["json"]["options"]["temperature"] == 0.0
    assert "### 1. 공식 매뉴얼 기준 점검" in SYSTEM_PROMPT
    assert "### 2. 과거 현장 이력(BKM) 참고" in SYSTEM_PROMPT

    with pytest.raises(ValueError, match="Air-gapped"):
        generate_troubleshooting_answer(
            "Err006",
            sql_ctx,
            chunks,
            base_url="https://api.openai.com/v1",
        )
