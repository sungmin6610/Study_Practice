"""FastAPI application and Pydantic v2 schemas for FabCopilot."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Optional

import requests
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from backend.config import CHROMA_DIR, DB_PATH, OLLAMA_BASE_URL, OLLAMA_MODEL
from backend.db_service import (
    check_db_health,
    get_alarm_stats,
    get_recent_escalations,
    get_troubleshooting_context,
    insert_maintenance_history,
    parse_alarm_code,
)
from backend.rag_service import HybridRetriever, get_chroma_doc_count
from backend.safety_gate import evaluate_and_respond


# ---------------------------------------------------------------------------
# Pydantic v2 Schemas
# ---------------------------------------------------------------------------


class HealthResponse(BaseModel):
    status: str
    db_connected: bool
    chroma_doc_count: int
    ollama_reachable: bool
    ollama_base_url: str
    ollama_model: str


class DiagnoseRequest(BaseModel):
    query: str = Field(..., min_length=1, description="현장 엔지니어 트러블슈팅 질의")
    equip_filter: Optional[str] = Field(default=None, description="장비 모델 필터")
    module_filter: Optional[str] = Field(default=None, description="모듈 필터")
    equipment_id: str = Field(default="UNKNOWN-EQ", description="대상 설비 호기 ID")


class ManualReference(BaseModel):
    doc_id: str
    page_number: int
    rerank_score: float
    excerpt: str
    equip_model: Optional[str] = None
    module: Optional[str] = None


class DiagnoseResponse(BaseModel):
    status: str
    reason: str
    parsed_alarm_code: Optional[str] = None
    top_rerank_score: float
    safety_banner: Optional[dict[str, Any]] = None
    answer_markdown: str
    manual_references: list[ManualReference] = Field(default_factory=list)
    bkm_histories: list[dict[str, Any]] = Field(default_factory=list)
    parts_inventory: list[dict[str, Any]] = Field(default_factory=list)
    escalation_ticket: Optional[dict[str, Any]] = None
    latency_sec: float


class HistoryCreateRequest(BaseModel):
    alarm_code: str = Field(..., min_length=1)
    equipment_id: str = Field(..., min_length=1)
    fab_line: str = Field(default="FAB1-ETCH")
    root_cause: str = Field(..., min_length=1)
    action_taken: str = Field(..., min_length=1)
    mttr_minutes: int = Field(..., ge=1)
    engineer_id: str = Field(..., min_length=1)
    part_no_replaced: Optional[str] = None
    is_verified_bkm: int = Field(default=1, ge=0, le=1)
    resolved_status: str = Field(default="CLOSED")


class HistoryCreateResponse(BaseModel):
    history_id: str
    status: str


class EscalationsResponse(BaseModel):
    count: int
    items: list[dict[str, Any]] = Field(default_factory=list)


class StatsResponse(BaseModel):
    total_alarms: int
    stats: list[dict[str, Any]] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# FastAPI App Initialization
# ---------------------------------------------------------------------------

app = FastAPI(
    title="FabCopilot API",
    description="Air-gapped Semiconductor Equipment Troubleshooting & Safety-Gated RAG API",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.state.db_path = DB_PATH
app.state.chroma_dir = CHROMA_DIR
app.state.retriever = None


def _get_retriever() -> HybridRetriever:
    if app.state.retriever is None:
        app.state.retriever = HybridRetriever(chroma_dir=Path(app.state.chroma_dir))
    return app.state.retriever


def _check_ollama_reachable(base_url: str = OLLAMA_BASE_URL) -> bool:
    try:
        resp = requests.get(f"{base_url.rstrip('/')}/api/tags", timeout=3)
        return resp.status_code == 200
    except requests.RequestException:
        return False


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@app.get("/health", response_model=HealthResponse)
def health_check() -> HealthResponse:
    """Return SQLite DB status, ChromaDB document count, and Ollama reachability."""
    db_info = check_db_health(Path(app.state.db_path))
    doc_count = get_chroma_doc_count(Path(app.state.chroma_dir))
    ollama_ok = _check_ollama_reachable(OLLAMA_BASE_URL)

    overall = "ok" if (db_info["connected"] and ollama_ok) else "degraded"
    return HealthResponse(
        status=overall,
        db_connected=bool(db_info["connected"]),
        chroma_doc_count=doc_count,
        ollama_reachable=ollama_ok,
        ollama_base_url=OLLAMA_BASE_URL,
        ollama_model=OLLAMA_MODEL,
    )


@app.post("/api/diagnose", response_model=DiagnoseResponse)
def diagnose_equipment(req: DiagnoseRequest) -> DiagnoseResponse:
    """Run db_service -> rag_service -> safety_gate -> llm_service troubleshooting pipeline."""
    start_ts = time.perf_counter()
    db_path = Path(app.state.db_path)

    parsed_code = parse_alarm_code(req.query)
    if parsed_code:
        sql_ctx = get_troubleshooting_context(parsed_code, db_path=db_path)
    else:
        sql_ctx = {
            "found": False,
            "alarm_code": "",
            "alarm_info": None,
            "maintenance_history": [],
            "recur_cnt": 0,
            "suspected_parts": [],
        }

    retriever = _get_retriever()
    manual_chunks = retriever.retrieve(
        query=req.query,
        alarm_code=parsed_code,
        equip_filter=req.equip_filter,
        module_filter=req.module_filter,
    )

    gate_result = evaluate_and_respond(
        query=req.query,
        sql_ctx=sql_ctx,
        manual_chunks=manual_chunks,
        db_path=db_path,
        equipment_id=req.equipment_id,
    )

    manual_refs: list[ManualReference] = []
    for chunk in manual_chunks:
        meta = chunk.get("meta") or {}
        excerpt = str(chunk.get("content", "")).strip().replace("\n", " ")[:240]
        manual_refs.append(
            ManualReference(
                doc_id=str(meta.get("doc_id", "unknown.pdf")),
                page_number=int(meta.get("page_number", 0)),
                rerank_score=float(chunk.get("rerank_score", 0.0)),
                excerpt=excerpt,
                equip_model=meta.get("equip_model"),
                module=meta.get("module"),
            )
        )

    latency = round(time.perf_counter() - start_ts, 4)
    return DiagnoseResponse(
        status=gate_result["status"],
        reason=gate_result["reason"],
        parsed_alarm_code=parsed_code,
        top_rerank_score=float(gate_result.get("top_rerank_score", 0.0)),
        safety_banner=gate_result.get("safety_banner"),
        answer_markdown=gate_result["answer"],
        manual_references=manual_refs,
        bkm_histories=list(sql_ctx.get("maintenance_history") or []),
        parts_inventory=list(sql_ctx.get("suspected_parts") or []),
        escalation_ticket=gate_result.get("escalation_ticket"),
        latency_sec=latency,
    )


@app.post("/api/history", response_model=HistoryCreateResponse, status_code=201)
def create_maintenance_history(req: HistoryCreateRequest) -> HistoryCreateResponse:
    """Persist a new field-verified maintenance/BKM record into maintenance_history."""
    db_path = Path(app.state.db_path)
    try:
        history_id = insert_maintenance_history(
            alarm_code=req.alarm_code,
            equipment_id=req.equipment_id,
            fab_line=req.fab_line,
            root_cause=req.root_cause,
            action_taken=req.action_taken,
            mttr_minutes=req.mttr_minutes,
            engineer_id=req.engineer_id,
            part_no_replaced=req.part_no_replaced,
            is_verified_bkm=req.is_verified_bkm,
            resolved_status=req.resolved_status,
            db_path=db_path,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Failed to insert history: {exc}") from exc

    return HistoryCreateResponse(history_id=history_id, status="CREATED")


@app.get("/api/escalations", response_model=EscalationsResponse)
def list_escalations() -> EscalationsResponse:
    """Return the latest 20 escalation_logs entries."""
    items = get_recent_escalations(limit=20, db_path=Path(app.state.db_path))
    return EscalationsResponse(count=len(items), items=items)


@app.get("/api/stats", response_model=StatsResponse)
def alarm_statistics() -> StatsResponse:
    """Return per-alarm occurrence counts and average MTTR metrics."""
    stats = get_alarm_stats(db_path=Path(app.state.db_path))
    return StatsResponse(total_alarms=len(stats), stats=stats)
