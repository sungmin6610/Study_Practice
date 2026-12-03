"""Unit tests for backend/db_service.py."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from backend.db_service import (
    get_troubleshooting_context,
    insert_maintenance_history,
    log_escalation,
    parse_alarm_code,
)
from scripts.seed_fab_db import seed_database


@pytest.fixture()
def seeded_db(tmp_path: Path) -> Path:
    db_file = tmp_path / "fab_cs_rag.db"
    sql_file = tmp_path / "seed_fab_cs.sql"
    seed_database(db_path=db_file, sql_out_path=sql_file)
    return db_file


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("칠러 al01 알람 원인이 뭔가요?", "AL01"),
        ("터보펌프 err006 발생 시 점검 절차", "Err006"),
        ("드라이펌프 nxds-flt-03 알람 조치 방법", "NXDS-FLT-03"),
        ("MFC-ZERO-01 드리프트 확인", "MFC-ZERO-01"),
        ("미등록 알람 e-9999 조회해줘", "E-9999"),
        ("Err006이 계속 발생합니다", "Err006"),
        ("일반 예방 점검 주기 알려줘", None),
        ("   ", None),
    ],
)
def test_parse_alarm_code_normalization(query: str, expected: str | None) -> None:
    """Verify case-insensitive extraction and canonical normalization."""
    assert parse_alarm_code(query) == expected


def test_al01_returns_verified_bkm_history_first(seeded_db: Path) -> None:
    """Criterion 1: AL01 must prioritize is_verified_bkm=1 over newer non-BKM records."""
    ctx = get_troubleshooting_context("al01", db_path=seeded_db)
    assert ctx["found"] is True
    assert ctx["alarm_code"] == "AL01"
    assert ctx["alarm_info"]["equipment_type"] == "Chiller"

    history = ctx["maintenance_history"]
    assert 1 <= len(history) <= 5
    # Verify BKM records precede non-BKM records even though non-BKM record is more recent
    assert history[0]["is_verified_bkm"] == 1
    assert history[1]["is_verified_bkm"] == 1
    assert history[2]["is_verified_bkm"] == 0
    assert history[2]["occurred_at"] > history[0]["occurred_at"]


def test_err006_parts_out_of_stock_and_30d_recurrence(seeded_db: Path) -> None:
    """Criterion 2: Err006 identifies PT-TMP-002 OUT_OF_STOCK and counts 30-day recurrences."""
    ctx = get_troubleshooting_context("Err006", db_path=seeded_db, days=30)
    assert ctx["found"] is True
    assert ctx["alarm_code"] == "Err006"
    # 4 records within last 30 days (3d, 8d, 15d, 24d), 2 older (46d, 72d)
    assert ctx["recur_cnt"] == 4

    parts_by_no = {p["part_no"]: p for p in ctx["suspected_parts"]}
    assert "PT-TMP-002" in parts_by_no
    pt_tmp_002 = parts_by_no["PT-TMP-002"]
    assert pt_tmp_002["stock_status"] == "OUT_OF_STOCK"
    assert pt_tmp_002["stock_qty"] == 0
    assert pt_tmp_002["lead_time_days"] == 10
    assert pt_tmp_002["avg_mttr_min"] > 0
    assert pt_tmp_002["verify_method"]

    priorities = [p["check_priority"] for p in ctx["suspected_parts"]]
    assert priorities == sorted(priorities)


def test_unregistered_alarm_e9999_returns_empty_context_safely(seeded_db: Path) -> None:
    """Criterion 3: Unknown alarm code E-9999 returns clean empty context without crashing."""
    ctx = get_troubleshooting_context("E-9999", db_path=seeded_db)
    assert ctx["found"] is False
    assert ctx["alarm_code"] == "E-9999"
    assert ctx["alarm_info"] is None
    assert ctx["maintenance_history"] == []
    assert ctx["recur_cnt"] == 0
    assert ctx["suspected_parts"] == []


def test_insert_maintenance_history_and_log_escalation(seeded_db: Path) -> None:
    """Verify history insertion updates recurrence count and escalation logging persists."""
    hist_id = insert_maintenance_history(
        alarm_code="err006",
        equipment_id="TMP-09",
        fab_line="FAB1-ETCH",
        root_cause="Cooling fan wire disconnected",
        action_taken="Reconnected 24V fan harness and verified temp",
        mttr_minutes=30,
        engineer_id="ENG-109",
        part_no_replaced="PT-TMP-001",
        is_verified_bkm=0,
        db_path=seeded_db,
    )
    assert hist_id.startswith("HIST-")

    ctx = get_troubleshooting_context("Err006", db_path=seeded_db, days=30)
    assert ctx["recur_cnt"] == 5

    esc_id = log_escalation(
        alarm_code="Err006",
        equipment_id="TMP-09",
        escalation_level="L2_VENDOR",
        reason="Repeated thermal shutdown within 30 days",
        history_id=hist_id,
        db_path=seeded_db,
    )
    assert esc_id.startswith("ESC-")

    # Also test escalation without a linked history_id
    esc_id_no_hist = log_escalation(
        alarm_code="AL01",
        equipment_id="CHL-01",
        escalation_level="L3_FAB_ENG",
        reason="Immediate coolant leak containment requested",
        history_id=None,
        db_path=seeded_db,
    )
    assert esc_id_no_hist.startswith("ESC-")

    conn = sqlite3.connect(seeded_db)
    try:
        rows = conn.execute(
            "SELECT escalation_id FROM escalation_logs WHERE escalation_id IN (?, ?);",
            (esc_id, esc_id_no_hist),
        ).fetchall()
        assert len(rows) == 2
    finally:
        conn.close()
