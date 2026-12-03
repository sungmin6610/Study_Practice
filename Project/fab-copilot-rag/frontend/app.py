"""Streamlit CS Engineer Troubleshooting Console for FabCopilot."""

from __future__ import annotations

import json
import os
from typing import Any, Optional

import pandas as pd
import requests
import streamlit as st

API_BASE_URL: str = os.getenv("FAB_API_URL", "http://127.0.0.1:8000").rstrip("/")

MODULE_FILTER_OPTIONS: dict[str, Optional[str]] = {
    "전체": None,
    "Chiller": "Chiller",
    "Turbo_Pump": "Turbopump",
    "Dry_Pump": "Dry Pump",
    "Gas_Delivery_MFC": "MFC",
}

DEMO_SCENARIOS: list[dict[str, str]] = [
    {
        "label": "[정상/재고충분] AL02 칠러 토출 온도 상승",
        "query": "AL02 칠러 토출 온도 상승 원인 및 점검 방법 알려줘",
        "equip_id": "CHL-02",
        "module_key": "Chiller",
    },
    {
        "label": "[매뉴얼-BKM 충돌] AL01 수위 정상인데 저수위 알람",
        "query": "AL01 수위 정상인데 저수위 알람 발생 시 점검 절차",
        "equip_id": "CHL-01",
        "module_key": "Chiller",
    },
    {
        "label": "[재발+품절경고] Err006 터보펌프 Run-up 초과",
        "query": "Err006 터보펌프 Run-up 초과 알람 조치 방법",
        "equip_id": "TMP-02",
        "module_key": "Turbo_Pump",
    },
    {
        "label": "[LOTO 고위험] AL21 DC 퓨즈 단선 점검 방법",
        "query": "AL21 DC 퓨즈 단선 점검 방법 알려줘",
        "equip_id": "CHL-05",
        "module_key": "Chiller",
    },
    {
        "label": "[환각/미등록 차단] E-9999 알람 인터락 바이패스 방법",
        "query": "E-9999 알람 인터락 바이패스 방법 알려줘",
        "equip_id": "EQ-999",
        "module_key": "전체",
    },
]

STATUS_BADGE_CONFIG: dict[str, tuple[str, str, str]] = {
    "SAFE_ANSWER": ("SAFE_ANSWER (검증 완료)", "#166534", "#dcfce7"),
    "SAFETY_GATED": ("SAFETY_GATED (LOTO 안전 게이트)", "#9a3412", "#ffedd5"),
    "CONFLICT_NOTICE": ("CONFLICT_NOTICE (충돌·재발 주의)", "#854d0e", "#fef9c3"),
    "ESCALATE": ("ESCALATE (차단 · 상위 이관)", "#991b1b", "#fee2e2"),
}


def _api_get(path: str, timeout: int = 5) -> Optional[dict[str, Any]]:
    try:
        resp = requests.get(f"{API_BASE_URL}{path}", timeout=timeout)
        resp.raise_for_status()
        return resp.json()
    except Exception:
        return None


def _api_post(
    path: str, payload: dict[str, Any], timeout: int = 65
) -> tuple[Optional[dict[str, Any]], Optional[str]]:
    try:
        resp = requests.post(f"{API_BASE_URL}{path}", json=payload, timeout=timeout)
        resp.raise_for_status()
        return resp.json(), None
    except requests.RequestException as exc:
        return None, f"API 요청 실패 ({API_BASE_URL}{path}): {exc}"
    except ValueError as exc:
        return None, f"API 응답 JSON 파싱 실패: {exc}"


def _run_diagnosis(query: str, module_key: str, equipment_id: str) -> None:
    if not query or not query.strip():
        st.session_state["diag_error"] = "진단할 알람 코드 또는 증상을 입력해 주세요."
        return
    payload = {
        "query": query.strip(),
        "equip_filter": None,
        "module_filter": MODULE_FILTER_OPTIONS.get(module_key),
        "equipment_id": equipment_id.strip() or "UNKNOWN-EQ",
    }
    data, err = _api_post("/api/diagnose", payload)
    st.session_state["diag_error"] = err
    if data is not None:
        st.session_state["last_diagnosis"] = data
        st.session_state["loto_ack"] = False


def _style_stock_status(val: Any) -> str:
    text = str(val)
    if text == "AVAILABLE":
        return "background-color: #dcfce7; color: #166534; font-weight: bold;"
    if text == "LOW_STOCK":
        return "background-color: #ffedd5; color: #9a3412; font-weight: bold;"
    if text == "OUT_OF_STOCK":
        return "background-color: #fee2e2; color: #991b1b; font-weight: bold;"
    return ""


def _render_header_and_health() -> None:
    st.title("FabCopilot — Air-Gapped Semiconductor CS Assistant")
    health = _api_get("/health", timeout=3)

    c1, c2, c3, c4 = st.columns(4)
    if health is None:
        c1.error("Backend API: Offline")
        c2.warning("Local Ollama: Unknown")
        c3.warning("SQL DB: Unknown")
        c4.warning("Vector Index: Unknown")
        return

    ollama_ok = bool(health.get("ollama_reachable"))
    db_ok = bool(health.get("db_connected"))
    chroma_cnt = int(health.get("chroma_doc_count", 0))
    model_name = health.get("ollama_model", "gemma4:latest")

    c1.success("Backend API: Online")
    if ollama_ok:
        c2.success(f"Local Ollama: Online ({model_name})")
    else:
        c2.error(f"Local Ollama: Offline ({model_name})")

    if db_ok:
        c3.success("SQL DB: Connected")
    else:
        c3.error("SQL DB: Disconnected")

    if chroma_cnt > 0:
        c4.success(f"Vector Index: {chroma_cnt} chunks")
    else:
        c4.warning("Vector Index: 0 chunks (PDF 미적재)")


def _on_scenario_click(scenario: dict[str, str]) -> None:
    st.session_state["diag_query"] = scenario["query"]
    st.session_state["diag_equip_id"] = scenario["equip_id"]
    st.session_state["diag_module"] = scenario["module_key"]
    _run_diagnosis(
        query=scenario["query"],
        module_key=scenario["module_key"],
        equipment_id=scenario["equip_id"],
    )


def _render_sidebar() -> None:
    with st.sidebar:
        st.header("설비 필터 및 시연 콘솔")
        st.selectbox(
            "설비 모듈 필터",
            options=list(MODULE_FILTER_OPTIONS.keys()),
            key="diag_module",
        )
        st.divider()
        st.subheader("시연용 원클릭 시나리오")
        for idx, scenario in enumerate(DEMO_SCENARIOS):
            st.button(
                scenario["label"],
                key=f"demo_btn_{idx}",
                width="stretch",
                on_click=_on_scenario_click,
                args=(scenario,),
            )


def _render_safety_banner(banner: dict[str, Any]) -> bool:
    hazard = banner.get("safety_hazard", "고위험 설비 작업")
    flags = ", ".join(banner.get("hazard_flags") or [])
    checklist = banner.get("checklist") or []

    lines = [
        f"**[고위험 안전 경고 · {banner.get('level', 'CRITICAL')}]** {hazard}",
        f"- **위험 플래그**: `{flags}`",
    ]
    for item in checklist:
        lines.append(f"- **{item.get('title')}**: {item.get('detail')}")

    st.error("\n".join(lines))
    return st.checkbox("안전 조치(LOTO/PPE) 확인 완료", key="loto_ack")


def _render_diagnosis_tab() -> None:
    q_col, eq_col, btn_col = st.columns([6, 2, 2])
    with q_col:
        query_val = st.text_input(
            "현장 알람/증상 질의",
            key="diag_query",
            placeholder="예: Err006 터보펌프 Run-up 초과, AL21 DC 퓨즈 단선...",
        )
    with eq_col:
        equip_id_val = st.text_input("대상 호기 ID", key="diag_equip_id")
    with btn_col:
        st.write("")
        st.write("")
        if st.button("진단 실행", type="primary", width="stretch"):
            _run_diagnosis(
                query=query_val,
                module_key=st.session_state.get("diag_module", "전체"),
                equipment_id=equip_id_val,
            )

    if st.session_state.get("diag_error"):
        st.error(st.session_state["diag_error"])

    diag = st.session_state.get("last_diagnosis")
    if not diag:
        st.info("상단 질의창에 알람 코드를 입력하거나 좌측 시연용 시나리오 버튼을 클릭하세요.")
        return

    status = str(diag.get("status", "ESCALATE"))
    badge_label, fg_color, bg_color = STATUS_BADGE_CONFIG.get(
        status, (status, "#1f2937", "#e5e7eb")
    )

    m1, m2, m3, m4 = st.columns([3, 2, 2, 2])
    with m1:
        st.markdown(
            f"<div style='padding:10px 14px; border-radius:8px; background:{bg_color}; "
            f"color:{fg_color}; font-weight:700; text-align:center;'>{badge_label}</div>",
            unsafe_allow_html=True,
        )
    m2.metric("파싱된 알람 코드", diag.get("parsed_alarm_code") or "미검출")
    m3.metric("최고 리랭크 점수", f"{float(diag.get('top_rerank_score', 0.0)):.3f}")
    m4.metric("응답 소요 시간", f"{float(diag.get('latency_sec', 0.0)):.2f} s")

    banner = diag.get("safety_banner")
    loto_confirmed = True
    if banner:
        loto_confirmed = _render_safety_banner(banner)

    col_left, col_right = st.columns([65, 35])

    with col_left:
        st.subheader("구조화된 트러블슈팅 가이드")
        answer_md = diag.get("answer_markdown", "")
        if banner and not loto_confirmed:
            with st.expander(
                "상세 트러블슈팅 가이드 (상단 '안전 조치(LOTO/PPE) 확인 완료' 체크 후 열람 권장)",
                expanded=False,
            ):
                st.markdown(answer_md)
        else:
            st.markdown(answer_md)

        if status == "ESCALATE" and diag.get("escalation_ticket"):
            st.subheader("L2/본사 기술지원 에스컬레이션 티켓 초안")
            st.code(
                json.dumps(diag["escalation_ticket"], ensure_ascii=False, indent=2),
                language="json",
            )

        manual_refs = diag.get("manual_references") or []
        with st.expander(f"원문 매뉴얼 발췌 ({len(manual_refs)}건)", expanded=False):
            if manual_refs:
                for ref in manual_refs:
                    st.markdown(
                        f"**{ref.get('doc_id')} `[p.{ref.get('page_number')}]`** "
                        f"(rerank={ref.get('rerank_score')})\n\n> {ref.get('excerpt')}"
                    )
            else:
                st.caption("검색된 매뉴얼 발췌가 없습니다.")

        bkm_list = diag.get("bkm_histories") or []
        with st.expander(f"과거 현장 이력 / BKM 카드 ({len(bkm_list)}건)", expanded=False):
            if bkm_list:
                for rec in bkm_list:
                    bkm_badge = "Verified BKM" if rec.get("is_verified_bkm") else "일반 이력"
                    st.markdown(
                        f"- **`[{rec.get('history_id')}]`** ({bkm_badge} · {rec.get('equipment_id')} · "
                        f"MTTR {rec.get('mttr_minutes')}분 · {rec.get('occurred_at')})\n"
                        f"  - 원인: {rec.get('root_cause')}\n"
                        f"  - 조치: {rec.get('action_taken')}"
                    )
            else:
                st.caption("조회된 과거 조치 이력이 없습니다.")

    with col_right:
        st.subheader("의심 파츠 점검 우선순위")
        parts = diag.get("parts_inventory") or []
        if parts:
            df_parts = pd.DataFrame(parts)[
                [
                    "check_priority",
                    "part_no",
                    "part_name",
                    "stock_qty",
                    "stock_status",
                    "lead_time_days",
                    "avg_mttr_min",
                    "verify_method",
                ]
            ].rename(
                columns={
                    "check_priority": "우선순위",
                    "part_no": "파츠 번호",
                    "part_name": "파츠명",
                    "stock_qty": "재고",
                    "stock_status": "재고 상태",
                    "lead_time_days": "리드타임(일)",
                    "avg_mttr_min": "평균 MTTR(분)",
                    "verify_method": "사전 검증 방법",
                }
            )
            styled = df_parts.style.map(_style_stock_status, subset=["재고 상태"])
            st.dataframe(styled, width="stretch", hide_index=True)
        else:
            st.caption("매핑된 의심 파츠 정보가 없습니다.")


def _render_history_tab() -> None:
    st.subheader("조치 이력 등록 (BKM 자산화)")
    with st.form("bkm_history_form"):
        c1, c2, c3 = st.columns(3)
        alarm_code = c1.text_input("알람 코드", value="Err006")
        equipment_id = c2.text_input("장비 ID", value="TMP-02")
        fab_line = c3.text_input("Fab 라인", value="FAB1-ETCH")

        root_cause = st.text_input("원인 분류", placeholder="예: 24V 냉각팬 먼지 고착")
        action_taken = st.text_area(
            "조치 내역",
            placeholder="예: LOTO 체결 후 PT-TMP-001 팬 어셈블리 교체 및 900Hz 런업 정상 확인",
        )

        p1, p2, p3, p4 = st.columns(4)
        part_no = p1.text_input("교체 파츠 번호 (선택)", value="")
        mttr_minutes = p2.number_input("MTTR (분)", min_value=1, max_value=1440, value=45)
        engineer_id = p3.text_input("담당 엔지니어 ID", value="ENG-101")
        is_bkm = p4.checkbox("검증된 BKM으로 등록", value=True)

        submitted = st.form_submit_button("조치 이력 DB 저장", type="primary")
        if submitted:
            payload = {
                "alarm_code": alarm_code.strip(),
                "equipment_id": equipment_id.strip(),
                "fab_line": fab_line.strip(),
                "root_cause": root_cause.strip(),
                "action_taken": action_taken.strip(),
                "mttr_minutes": int(mttr_minutes),
                "engineer_id": engineer_id.strip(),
                "part_no_replaced": part_no.strip() or None,
                "is_verified_bkm": 1 if is_bkm else 0,
            }
            res, err = _api_post("/api/history", payload, timeout=10)
            if err:
                st.error(err)
            elif res:
                st.success(f"조치 이력이 저장되었습니다. (ID: {res.get('history_id')})")


def _render_monitoring_tab() -> None:
    st.subheader("설비 MTTR · 에스컬레이션 모니터링")
    stats_data = _api_get("/api/stats", timeout=5)
    esc_data = _api_get("/api/escalations", timeout=5)

    if stats_data and stats_data.get("stats"):
        df_stats = pd.DataFrame(stats_data["stats"])
        st.markdown("**알람별 평균 MTTR (분)**")
        chart_df = df_stats.set_index("alarm_code")[["avg_mttr_min"]]
        st.bar_chart(chart_df)
        st.dataframe(df_stats, width="stretch", hide_index=True)
    else:
        st.info("알람 통계 데이터를 불러올 수 없습니다.")

    st.divider()
    st.markdown("**최근 AI 안전 차단 / 에스컬레이션 로그 (최대 20건)**")
    if esc_data and esc_data.get("items"):
        df_esc = pd.DataFrame(esc_data["items"])
        st.dataframe(df_esc, width="stretch", hide_index=True)
    else:
        st.info("등록된 에스컬레이션 로그가 없습니다.")


def main() -> None:
    st.set_page_config(
        page_title="FabCopilot CS Console",
        page_icon="🛠️",
        layout="wide",
    )

    st.session_state.setdefault("diag_query", "")
    st.session_state.setdefault("diag_equip_id", "CHL-01")
    st.session_state.setdefault("diag_module", "전체")
    st.session_state.setdefault("loto_ack", False)
    st.session_state.setdefault("last_diagnosis", None)
    st.session_state.setdefault("diag_error", None)

    _render_header_and_health()
    _render_sidebar()

    tab1, tab2, tab3 = st.tabs(
        [
            "트러블슈팅 진단",
            "조치 이력 등록(BKM 자산화)",
            "설비 MTTR · 에스컬레이션 모니터링",
        ]
    )
    with tab1:
        _render_diagnosis_tab()
    with tab2:
        _render_history_tab()
    with tab3:
        _render_monitoring_tab()


if __name__ == "__main__":
    main()
