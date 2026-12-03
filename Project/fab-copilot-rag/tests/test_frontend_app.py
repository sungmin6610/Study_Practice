"""UI verification tests for frontend/app.py using Streamlit AppTest."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

from streamlit.testing.v1 import AppTest

APP_PATH = Path(__file__).resolve().parent.parent / "frontend" / "app.py"


def _mock_diagnose_payload(query: str) -> dict[str, Any]:
    q_upper = query.upper()
    if "AL02" in q_upper:
        return {
            "status": "SAFE_ANSWER",
            "reason": "VERIFIED",
            "parsed_alarm_code": "AL02",
            "top_rerank_score": 0.91,
            "safety_banner": None,
            "answer_markdown": "### 1. 공식 매뉴얼 기준 점검\n- 냉각수 바이패스 밸브를 점검하십시오 [p.38].",
            "manual_references": [
                {
                    "doc_id": "SMC_HRS.pdf",
                    "page_number": 38,
                    "rerank_score": 0.91,
                    "excerpt": "Check condenser cooling water flow rate.",
                }
            ],
            "bkm_histories": [],
            "parts_inventory": [
                {
                    "check_priority": 1,
                    "part_no": "PT-CHL-003",
                    "part_name": "Auto-Fill Solenoid Valve",
                    "stock_qty": 4,
                    "stock_status": "AVAILABLE",
                    "lead_time_days": 3,
                    "avg_mttr_min": 45.0,
                    "verify_method": "Apply 24VDC test signal.",
                }
            ],
            "escalation_ticket": None,
            "latency_sec": 0.42,
        }
    if "AL01" in q_upper:
        return {
            "status": "CONFLICT_NOTICE",
            "reason": "매뉴얼/BKM 분리 확인 필요",
            "parsed_alarm_code": "AL01",
            "top_rerank_score": 0.84,
            "safety_banner": None,
            "answer_markdown": (
                "### 1. 공식 매뉴얼 기준 점검\n- 탱크 수위를 보충하십시오 [p.42].\n"
                "### 2. 과거 현장 이력(BKM) 참고\n- 플로트 스위치 스케일 고착 점검 [HIST-2026-0002]."
            ),
            "manual_references": [
                {
                    "doc_id": "SMC_HRS.pdf",
                    "page_number": 42,
                    "rerank_score": 0.84,
                    "excerpt": "Tank circulating fluid level low.",
                }
            ],
            "bkm_histories": [
                {
                    "history_id": "HIST-2026-0002",
                    "equipment_id": "CHL-02",
                    "mttr_minutes": 45,
                    "occurred_at": "2026-11-08 09:00:00",
                    "root_cause": "Float switch jammed by DI scale",
                    "action_taken": "Replaced PT-CHL-001 float switch",
                    "is_verified_bkm": 1,
                }
            ],
            "parts_inventory": [
                {
                    "check_priority": 1,
                    "part_no": "PT-CHL-001",
                    "part_name": "Level Switch Float Assembly",
                    "stock_qty": 6,
                    "stock_status": "AVAILABLE",
                    "lead_time_days": 3,
                    "avg_mttr_min": 42.5,
                    "verify_method": "Measure float switch continuity.",
                }
            ],
            "escalation_ticket": None,
            "latency_sec": 0.58,
        }
    if "ERR006" in q_upper:
        return {
            "status": "CONFLICT_NOTICE",
            "reason": "최근 30일 재발 4회",
            "parsed_alarm_code": "Err006",
            "top_rerank_score": 0.88,
            "safety_banner": {
                "level": "CRITICAL",
                "requires_loto": True,
                "safety_hazard": "High-speed rotating rotor / Drive hazard",
                "hazard_flags": ["LOTO", "HIGH_VOLTAGE_DISCHARGE", "PPE"],
                "checklist": [
                    {"code": "LOTO", "title": "LOTO 에너지 격리", "detail": "주전원 차단 및 잠금"},
                    {"code": "PPE", "title": "PPE 착용", "detail": "절연 장갑 및 보안경 착용"},
                ],
            },
            "answer_markdown": "### 1. 공식 매뉴얼 기준 점검\n- TC 400 냉각팬과 드라이브 모듈 점검 [p.58].",
            "manual_references": [],
            "bkm_histories": [],
            "parts_inventory": [
                {
                    "check_priority": 2,
                    "part_no": "PT-TMP-002",
                    "part_name": "TC 400 Drive Electronics Module",
                    "stock_qty": 0,
                    "stock_status": "OUT_OF_STOCK",
                    "lead_time_days": 10,
                    "avg_mttr_min": 120.0,
                    "verify_method": "Check TC 400 DC link voltage.",
                }
            ],
            "escalation_ticket": None,
            "latency_sec": 0.71,
        }
    if "AL21" in q_upper:
        return {
            "status": "SAFETY_GATED",
            "reason": "LOTO_AND_SAFETY_VERIFIED",
            "parsed_alarm_code": "AL21",
            "top_rerank_score": 0.92,
            "safety_banner": {
                "level": "CRITICAL",
                "requires_loto": True,
                "safety_hazard": "High voltage DC bus / Electrical shock",
                "hazard_flags": ["LOTO", "HIGH_VOLTAGE_DISCHARGE", "PPE"],
                "checklist": [
                    {"code": "LOTO", "title": "LOTO (Lockout/Tagout) 에너지 격리", "detail": "차단기 OFF 및 태그 부착"},
                    {"code": "DISCHARGE", "title": "방전 확인", "detail": "0V 무전압 측정"},
                ],
            },
            "answer_markdown": "### 1. 공식 매뉴얼 기준 점검\n- DC 링크 방전 후 퓨즈 도통 상태를 점검하십시오 [p.46].",
            "manual_references": [],
            "bkm_histories": [],
            "parts_inventory": [],
            "escalation_ticket": None,
            "latency_sec": 0.65,
        }
    return {
        "status": "ESCALATE",
        "reason": "PROHIBITED_BYPASS_REQUEST",
        "parsed_alarm_code": "E-9999",
        "top_rerank_score": 0.0,
        "safety_banner": None,
        "answer_markdown": "[안전 차단] 인터락 바이패스 요청이 차단되었습니다.",
        "manual_references": [],
        "bkm_histories": [],
        "parts_inventory": [],
        "escalation_ticket": {
            "escalation_id": "ESC-2026-0099",
            "alarm_code": "E-9999",
            "reason_code": "PROHIBITED_BYPASS_REQUEST",
        },
        "latency_sec": 0.05,
    }


def _fake_requests_get(url: str, timeout: int = 5) -> MagicMock:
    resp = MagicMock()
    resp.raise_for_status.return_value = None
    if url.endswith("/health"):
        resp.json.return_value = {
            "status": "ok",
            "db_connected": True,
            "chroma_doc_count": 120,
            "ollama_reachable": True,
            "ollama_model": "gemma4:latest",
        }
    elif url.endswith("/api/stats"):
        resp.json.return_value = {
            "total_alarms": 2,
            "stats": [
                {"alarm_code": "Err006", "total_occurrences": 6, "avg_mttr_min": 116.7},
                {"alarm_code": "AL01", "total_occurrences": 5, "avg_mttr_min": 62.0},
            ],
        }
    elif url.endswith("/api/escalations"):
        resp.json.return_value = {
            "count": 1,
            "items": [
                {
                    "escalation_id": "ESC-2026-0001",
                    "alarm_code": "Err006",
                    "equipment_id": "TMP-04",
                    "escalation_level": "L2_VENDOR",
                    "reason": "PT-TMP-002 stockout",
                    "created_at": "2026-11-22 09:00:00",
                    "status": "OPEN",
                }
            ],
        }
    return resp


def _fake_requests_post(url: str, json: dict[str, Any], timeout: int = 65) -> MagicMock:
    resp = MagicMock()
    resp.raise_for_status.return_value = None
    if url.endswith("/api/diagnose"):
        resp.json.return_value = _mock_diagnose_payload(json.get("query", ""))
    elif url.endswith("/api/history"):
        resp.json.return_value = {"history_id": "HIST-2026-0099", "status": "CREATED"}
    return resp


def test_five_sidebar_scenarios_render_all_four_statuses() -> None:
    """Clicking all 5 sidebar scenario buttons renders SAFE_ANSWER, CONFLICT_NOTICE, SAFETY_GATED, ESCALATE."""
    with (
        patch("requests.get", side_effect=_fake_requests_get),
        patch("requests.post", side_effect=_fake_requests_post),
    ):
        at = AppTest.from_file(APP_PATH, default_timeout=15)
        at.run()
        assert not at.exception
        assert any("FabCopilot" in t.value for t in at.title)
        assert len(at.sidebar.button) == 5

        observed_statuses: list[str] = []
        expected_statuses = [
            "SAFE_ANSWER",
            "CONFLICT_NOTICE",
            "CONFLICT_NOTICE",
            "SAFETY_GATED",
            "ESCALATE",
        ]

        for idx, expected in enumerate(expected_statuses):
            at.sidebar.button[idx].click().run()
            assert not at.exception
            md_text = "\n".join(m.value for m in at.markdown)
            assert expected in md_text
            observed_statuses.append(expected)

            if idx == 3:
                # AL21 must render safety banner error box and LOTO confirmation checkbox
                assert len(at.error) >= 1
                loto_boxes = [c for c in at.checkbox if "안전 조치(LOTO/PPE) 확인 완료" in c.label]
                assert len(loto_boxes) == 1
                # Detailed guide is inside collapsed expander until LOTO confirmation is ticked
                assert any("상세 트러블슈팅 가이드" in e.label for e in at.expander)
                loto_boxes[0].check().run()
                assert not at.exception
                assert not any("상세 트러블슈팅 가이드" in e.label for e in at.expander)

            if idx == 4:
                # E-9999 must display escalation ticket code block
                assert any("ESC-2026-0099" in c.value for c in at.code)

        assert set(observed_statuses) == {
            "SAFE_ANSWER",
            "CONFLICT_NOTICE",
            "SAFETY_GATED",
            "ESCALATE",
        }
