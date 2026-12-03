"""Local Ollama LLM client and strict troubleshooting prompt builder."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

import requests

from backend.config import OLLAMA_BASE_URL, OLLAMA_MODEL, TEMPERATURE

SYSTEM_PROMPT: str = """당신은 반도체 팹 설비(Chiller, Turbopump, Dry Pump, MFC) 트러블슈팅 전담 엔지니어링 어시스턴트(FabCopilot)입니다.
아래 4가지 절대 규칙을 반드시 준수하십시오:
1. 반드시 제공된 [공식 매뉴얼 근거]와 [과거 현장 이력(BKM)] 내용만 사용해 한국어로 답변하십시오. 제공된 근거 외의 추측이나 외부 지식을 추가하지 마십시오.
2. 매뉴얼의 원인과 과거 현장 이력(BKM)의 원인이 서로 다르면 임의로 하나로 합치지 말고, 반드시 `### 1. 공식 매뉴얼 기준 점검`과 `### 2. 과거 현장 이력(BKM) 참고` 섹션으로 분리하여 제시하십시오.
3. 모든 점검 항목과 조치 안내 문장 끝에는 반드시 `[p.페이지번호]` (예: `[p.42]`) 또는 `[HIST-YYYY-XXXX]` (예: `[HIST-2026-0002]`) 형식의 출처 태그를 붙이십시오.
4. 근거가 없는 부품 교체 지시나 인터락 바이패스·안전장치 해제·강제 리셋 절차는 절대 생성하지 마십시오."""


def _validate_local_ollama_url(base_url: str) -> str:
    parsed = urlparse(base_url)
    if parsed.scheme not in {"http", "https"} or parsed.hostname not in {
        "localhost",
        "127.0.0.1",
    }:
        raise ValueError(
            f"Air-gapped rule violation: OLLAMA_BASE_URL must be localhost/127.0.0.1, got {base_url!r}"
        )
    return base_url.rstrip("/")


def build_user_prompt(
    query: str,
    sql_ctx: dict[str, Any],
    manual_chunks: list[dict[str, Any]],
) -> str:
    """Format SQL troubleshooting context and retrieved manual chunks into a grounded prompt."""
    lines: list[str] = [f"[현장 질의]\n{query.strip()}\n"]

    alarm_info = sql_ctx.get("alarm_info")
    if alarm_info:
        lines.append(
            "[알람 마스터 정보]\n"
            f"- 알람 코드: {alarm_info.get('alarm_code')} ({alarm_info.get('alarm_name')})\n"
            f"- 설비: {alarm_info.get('manufacturer')} {alarm_info.get('model_series')} ({alarm_info.get('equipment_type')})\n"
            f"- 심각도: {alarm_info.get('severity')} | LOTO 필수: {bool(alarm_info.get('requires_loto'))}\n"
            f"- 최근 30일 재발 횟수: {sql_ctx.get('recur_cnt', 0)}회\n"
        )

    lines.append("[공식 매뉴얼 근거]")
    if manual_chunks:
        for chunk in manual_chunks:
            meta = chunk.get("meta") or {}
            doc_id = meta.get("doc_id", "unknown.pdf")
            page_num = meta.get("page_number", 0)
            score = chunk.get("rerank_score", 0.0)
            content = str(chunk.get("content", "")).strip()
            lines.append(
                f"- 출처: {doc_id} [p.{page_num}] (rerank_score={score})\n{content}\n"
            )
    else:
        lines.append("- 검색된 공식 매뉴얼 청크가 없습니다.\n")

    history = sql_ctx.get("maintenance_history") or []
    lines.append("[과거 현장 이력(BKM)]")
    if history:
        for rec in history:
            bkm_tag = "BKM검증됨" if rec.get("is_verified_bkm") else "일반이력"
            lines.append(
                f"- [{rec.get('history_id')}] ({bkm_tag}, {rec.get('occurred_at')}, MTTR={rec.get('mttr_minutes')}분) "
                f"원인: {rec.get('root_cause')} | 조치: {rec.get('action_taken')} | 교체파츠: {rec.get('part_no_replaced') or '없음'}"
            )
    else:
        lines.append("- 등록된 과거 조치 이력이 없습니다.")

    parts = sql_ctx.get("suspected_parts") or []
    lines.append("\n[의심 파츠 및 재고 현황]")
    if parts:
        for part in parts:
            lines.append(
                f"- P{part.get('check_priority')}: {part.get('part_no')} ({part.get('part_name')}) | "
                f"재고상태={part.get('stock_status')} (수량={part.get('stock_qty')}, 리드타임={part.get('lead_time_days')}일) | "
                f"사전검증={part.get('verify_method')} | 평균MTTR={part.get('avg_mttr_min')}분"
            )
    else:
        lines.append("- 매핑된 파츠 정보가 없습니다.")

    return "\n".join(lines)


def generate_troubleshooting_answer(
    query: str,
    sql_ctx: dict[str, Any],
    manual_chunks: list[dict[str, Any]],
    model: str = OLLAMA_MODEL,
    base_url: str = OLLAMA_BASE_URL,
    temperature: float = TEMPERATURE,
    timeout: int = 60,
) -> str:
    """Call local Ollama /api/chat synchronously with temperature=0.0 and stream=False."""
    safe_base = _validate_local_ollama_url(base_url)
    url = f"{safe_base}/api/chat"
    user_prompt = build_user_prompt(query=query, sql_ctx=sql_ctx, manual_chunks=manual_chunks)

    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
        "stream": False,
        "think": False,
        "options": {
            "temperature": float(temperature),
            "num_predict": 512,
        },
    }

    try:
        response = requests.post(url, json=payload, timeout=timeout)
        response.raise_for_status()
        data = response.json()
    except requests.RequestException as exc:
        raise RuntimeError(f"Ollama local API call failed ({url}): {exc}") from exc
    except ValueError as exc:
        raise RuntimeError(f"Invalid JSON response from Ollama ({url}): {exc}") from exc

    content = str(((data.get("message") or {}).get("content")) or "").strip()
    if not content:
        raise RuntimeError("Ollama returned an empty message content.")
    return content
