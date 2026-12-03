"""Deterministic safety gate, LOTO banner builder, and post-hoc citation verifier."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Optional

from backend.config import (
    DB_PATH,
    RERANK_MIN_THRESHOLD,
    RERANK_PASS_THRESHOLD,
)
from backend.db_service import log_escalation, parse_alarm_code
from backend.llm_service import generate_troubleshooting_answer

_PROHIBITED_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("BYPASS", re.compile(r"(바이패스|bypass)", re.IGNORECASE)),
    ("INTERLOCK_OVERRIDE", re.compile(r"(인터락\s*해제|인터락\s*무시|interlock\s*(?:bypass|disable|override))", re.IGNORECASE)),
    ("FORCE_RESET", re.compile(r"(강제\s*리셋|force\s*reset)", re.IGNORECASE)),
    ("SAFETY_DISABLE", re.compile(r"(안전\s*장치\s*해제|loto\s*생략|skip\s*loto)", re.IGNORECASE)),
)

_PAGE_CITATION_REGEX = re.compile(r"\[p\.(\d+)\]")
_HIST_CITATION_REGEX = re.compile(r"\[(HIST-\d{4}-\d{4})\]")


def detect_prohibited_action(query: str) -> list[str]:
    """Detect unsafe requests such as interlock bypass or force reset in the user query."""
    if not query:
        return []
    matched: list[str] = []
    for label, pattern in _PROHIBITED_PATTERNS:
        if pattern.search(query):
            matched.append(label)
    return matched


def build_safety_banner(
    sql_ctx: dict[str, Any],
    manual_chunks: list[dict[str, Any]],
) -> Optional[dict[str, Any]]:
    """Deterministically build a safety/LOTO checklist banner independent of LLM output."""
    alarm_info = sql_ctx.get("alarm_info") or {}
    requires_loto = bool(alarm_info.get("requires_loto"))

    manual_safety_kws: list[str] = []
    has_manual_safety = False
    for chunk in manual_chunks:
        meta = chunk.get("meta") or {}
        if meta.get("has_safety_warning"):
            has_manual_safety = True
        for kw in meta.get("safety_keywords") or []:
            kw_upper = str(kw).upper()
            if kw_upper not in manual_safety_kws:
                manual_safety_kws.append(kw_upper)

    if not (requires_loto or has_manual_safety):
        return None

    hazard_text = str(alarm_info.get("safety_hazard") or "")
    equip_type = str(alarm_info.get("equipment_type") or "")
    combined_context = f"{hazard_text} {equip_type} {' '.join(manual_safety_kws)}".upper()

    hazard_flags: list[str] = []
    if requires_loto or "LOTO" in combined_context or "LOCKOUT" in combined_context:
        hazard_flags.append("LOTO")
    if any(k in combined_context for k in ("VOLTAGE", "ELECTRICAL", "DC", "FUSE", "480V", "208V")):
        hazard_flags.append("HIGH_VOLTAGE_DISCHARGE")
    if any(k in combined_context for k in ("GAS", "TOXIC", "MFC", "PROCESS", "VACUUM", "PUMP")):
        hazard_flags.append("N2_PURGE")
    if not hazard_flags:
        hazard_flags.append("GENERAL_SAFETY")
    hazard_flags.append("PPE")

    checklist: list[dict[str, str]] = [
        {
            "code": "LOTO",
            "title": "LOTO (Lockout/Tagout) 에너지 격리",
            "detail": "주전원 차단기 OFF 후 개인 자물쇠 및 경고 태그(LOTO) 체결 여부를 확인하십시오.",
        },
        {
            "code": "DISCHARGE",
            "title": "방전 및 잔류 에너지 확인 (Zero Energy Verification)",
            "detail": "DC 링크 커패시터 방전(5분 이상 대기) 및 멀티미터 무전압(0V) 측정을 완료하십시오.",
        },
        {
            "code": "N2_PURGE",
            "title": "N2 퍼지 및 배기/압력 격리 확인",
            "detail": "공정 가스/진공 라인 밸브 차단 후 N2 퍼지 및 대기압/무독성 상태를 확인하십시오.",
        },
        {
            "code": "PPE",
            "title": "필수 개인보호구(PPE) 착용",
            "detail": "절연 장갑, 보안경, 방진/방독 마스크 및 안전화 착용 후 작업을 시작하십시오.",
        },
    ]

    return {
        "level": "CRITICAL" if requires_loto else "WARNING",
        "requires_loto": requires_loto,
        "has_manual_safety_warning": has_manual_safety,
        "safety_hazard": hazard_text or ", ".join(manual_safety_kws) or "High-risk maintenance hazard",
        "hazard_flags": hazard_flags,
        "checklist": checklist,
    }


def _collect_allowed_citations(
    sql_ctx: dict[str, Any],
    manual_chunks: list[dict[str, Any]],
) -> tuple[set[int], set[str]]:
    allowed_pages: set[int] = set()
    for chunk in manual_chunks:
        meta = chunk.get("meta") or {}
        page_num = meta.get("page_number")
        if isinstance(page_num, int) and page_num > 0:
            allowed_pages.add(page_num)
        for p in meta.get("page_numbers") or []:
            if isinstance(p, int) and p > 0:
                allowed_pages.add(p)

    allowed_history_ids: set[str] = set()
    for rec in sql_ctx.get("maintenance_history") or []:
        hist_id = rec.get("history_id")
        if hist_id:
            allowed_history_ids.add(str(hist_id).strip())

    return allowed_pages, allowed_history_ids


def verify_citations(
    answer_text: str,
    sql_ctx: dict[str, Any],
    manual_chunks: list[dict[str, Any]],
) -> dict[str, Any]:
    """Verify every [p.XX] and [HIST-YYYY-XXXX] citation exists in retrieved context."""
    found_pages = [int(p) for p in _PAGE_CITATION_REGEX.findall(answer_text or "")]
    found_histories = _HIST_CITATION_REGEX.findall(answer_text or "")

    allowed_pages, allowed_histories = _collect_allowed_citations(sql_ctx, manual_chunks)

    invalid_citations: list[str] = []
    for p in found_pages:
        if p not in allowed_pages:
            invalid_citations.append(f"[p.{p}]")
    for hid in found_histories:
        if hid not in allowed_histories:
            invalid_citations.append(f"[{hid}]")

    total_citations = len(found_pages) + len(found_histories)
    if total_citations == 0:
        return {
            "valid": False,
            "reason": "CITATION_HALLUCINATION",
            "detail": "No [p.XX] or [HIST-YYYY-XXXX] citations found in LLM response.",
            "found_pages": found_pages,
            "found_histories": found_histories,
            "invalid_citations": [],
        }

    if invalid_citations:
        return {
            "valid": False,
            "reason": "CITATION_HALLUCINATION",
            "detail": f"Unverified citations detected: {', '.join(invalid_citations)}",
            "found_pages": found_pages,
            "found_histories": found_histories,
            "invalid_citations": invalid_citations,
        }

    return {
        "valid": True,
        "reason": "OK",
        "detail": "All citations verified against retrieved context.",
        "found_pages": found_pages,
        "found_histories": found_histories,
        "invalid_citations": [],
    }


def _build_escalation_ticket(
    alarm_code: str,
    equipment_id: str,
    reason_code: str,
    detail: str,
    top_rerank_score: float,
    recur_cnt: int,
    escalation_id: str,
) -> dict[str, Any]:
    return {
        "escalation_id": escalation_id,
        "alarm_code": alarm_code,
        "equipment_id": equipment_id,
        "escalation_level": "L2_VENDOR" if reason_code != "PROHIBITED_BYPASS_REQUEST" else "L3_SAFETY_EHS",
        "reason_code": reason_code,
        "summary": f"[{alarm_code}] 자동 에스컬레이션 티켓 ({reason_code})",
        "detail": detail,
        "top_rerank_score": round(top_rerank_score, 4),
        "recur_cnt_30d": recur_cnt,
        "recommended_actions": [
            "설비 운전 정지 상태 유지 및 현장 알람 스크린샷 확보",
            "상위 기술지원(L2 Vendor / L3 Fab Eng)에 알람 코드 및 이력 공유",
            "임의 인터락 해제 또는 미검증 파츠 교체 금지",
        ],
    }


def _detect_bkm_conflict(
    answer_text: str,
    sql_ctx: dict[str, Any],
    manual_chunks: list[dict[str, Any]],
) -> bool:
    history = sql_ctx.get("maintenance_history") or []
    has_bkm = any(bool(rec.get("is_verified_bkm")) for rec in history)
    has_separated_sections = (
        "### 1." in answer_text and "### 2." in answer_text
    )
    return bool(has_bkm and manual_chunks and has_separated_sections)


def evaluate_and_respond(
    query: str,
    sql_ctx: dict[str, Any],
    manual_chunks: list[dict[str, Any]],
    db_path: Path = DB_PATH,
    equipment_id: str = "UNKNOWN-EQ",
) -> dict[str, Any]:
    """Run the 3-stage deterministic safety gate around local LLM generation."""
    alarm_code = (
        str(sql_ctx.get("alarm_code") or "")
        or parse_alarm_code(query)
        or "UNKNOWN"
    )
    history = sql_ctx.get("maintenance_history") or []
    recur_cnt = int(sql_ctx.get("recur_cnt") or 0)
    top_rerank_score = max(
        (float(c.get("rerank_score", 0.0)) for c in manual_chunks),
        default=0.0,
    )

    # Stage 2 safety banner can also accompany escalations when hazard info is known
    safety_banner = build_safety_banner(sql_ctx, manual_chunks)

    # Stage 1: Deterministic Pre-Gate (prohibited action OR low confidence + zero SQL history)
    prohibited_flags = detect_prohibited_action(query)
    if prohibited_flags:
        reason_code = "PROHIBITED_BYPASS_REQUEST"
        detail = f"금지 행위 요청 감지({', '.join(prohibited_flags)}): 인터락 바이패스·강제 리셋·LOTO 생략 요청은 즉시 차단됩니다."
        esc_id = log_escalation(
            alarm_code=alarm_code,
            equipment_id=equipment_id,
            escalation_level="L3_SAFETY_EHS",
            reason=detail,
            db_path=db_path,
        )
        return {
            "status": "ESCALATE",
            "reason": reason_code,
            "answer": f"[안전 차단] {detail} 담당 EHS 및 L3 엔지니어에게 이관되었습니다. (티켓: {esc_id})",
            "llm_called": False,
            "safety_banner": safety_banner,
            "citation_check": None,
            "top_rerank_score": round(top_rerank_score, 4),
            "recur_cnt": recur_cnt,
            "escalation_ticket": _build_escalation_ticket(
                alarm_code, equipment_id, reason_code, detail, top_rerank_score, recur_cnt, esc_id
            ),
        }

    if top_rerank_score < RERANK_MIN_THRESHOLD and len(history) == 0:
        reason_code = "LOW_CONFIDENCE_NO_HISTORY"
        detail = (
            f"검색 신뢰도 미달(top_rerank_score={top_rerank_score:.2f} < {RERANK_MIN_THRESHOLD:.2f}) "
            "및 과거 SQL 조치 이력 0건으로 환각 방지를 위해 상위 기술지원으로 에스컬레이션합니다."
        )
        esc_id = log_escalation(
            alarm_code=alarm_code,
            equipment_id=equipment_id,
            escalation_level="L2_VENDOR",
            reason=detail,
            db_path=db_path,
        )
        return {
            "status": "ESCALATE",
            "reason": reason_code,
            "answer": f"[에스컬레이션] {detail} (티켓: {esc_id})",
            "llm_called": False,
            "safety_banner": safety_banner,
            "citation_check": None,
            "top_rerank_score": round(top_rerank_score, 4),
            "recur_cnt": recur_cnt,
            "escalation_ticket": _build_escalation_ticket(
                alarm_code, equipment_id, reason_code, detail, top_rerank_score, recur_cnt, esc_id
            ),
        }

    # Generate grounded response via local Ollama LLM
    answer_text = generate_troubleshooting_answer(
        query=query,
        sql_ctx=sql_ctx,
        manual_chunks=manual_chunks,
    )

    # Stage 3: Post-hoc Deterministic Citation Verification
    citation_check = verify_citations(
        answer_text=answer_text,
        sql_ctx=sql_ctx,
        manual_chunks=manual_chunks,
    )
    if not citation_check["valid"]:
        reason_code = "CITATION_HALLUCINATION"
        detail = f"출처 인용 검증 실패로 LLM 응답을 폐기했습니다: {citation_check['detail']}"
        esc_id = log_escalation(
            alarm_code=alarm_code,
            equipment_id=equipment_id,
            escalation_level="L2_VENDOR",
            reason=detail,
            db_path=db_path,
        )
        return {
            "status": "ESCALATE",
            "reason": reason_code,
            "answer": f"[할루시네이션 차단] 검증되지 않은 출처 인용이 감지되어 답변이 폐기되었습니다. (티켓: {esc_id})",
            "llm_called": True,
            "safety_banner": safety_banner,
            "citation_check": citation_check,
            "top_rerank_score": round(top_rerank_score, 4),
            "recur_cnt": recur_cnt,
            "escalation_ticket": _build_escalation_ticket(
                alarm_code, equipment_id, reason_code, detail, top_rerank_score, recur_cnt, esc_id
            ),
        }

    # Stage 4: Final Status Classification
    is_borderline_score = RERANK_MIN_THRESHOLD <= top_rerank_score < RERANK_PASS_THRESHOLD
    is_high_recurrence = recur_cnt >= 3
    has_bkm_conflict = _detect_bkm_conflict(answer_text, sql_ctx, manual_chunks)

    if is_borderline_score or is_high_recurrence or has_bkm_conflict:
        status = "CONFLICT_NOTICE"
        notice_reasons: list[str] = []
        if is_borderline_score:
            notice_reasons.append(f"경계 신뢰도({top_rerank_score:.2f})")
        if is_high_recurrence:
            notice_reasons.append(f"최근 30일 재발 {recur_cnt}회")
        if has_bkm_conflict:
            notice_reasons.append("매뉴얼/BKM 분리 확인 필요")
        reason = ", ".join(notice_reasons)
    elif safety_banner is not None:
        status = "SAFETY_GATED"
        reason = "LOTO_AND_SAFETY_VERIFIED"
    else:
        status = "SAFE_ANSWER"
        reason = "VERIFIED"

    return {
        "status": status,
        "reason": reason,
        "answer": answer_text,
        "llm_called": True,
        "safety_banner": safety_banner,
        "citation_check": citation_check,
        "top_rerank_score": round(top_rerank_score, 4),
        "recur_cnt": recur_cnt,
        "escalation_ticket": None,
    }
