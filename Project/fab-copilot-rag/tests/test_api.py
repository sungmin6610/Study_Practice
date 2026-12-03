"""Integration tests for FastAPI backend/main.py using TestClient."""

from __future__ import annotations

import hashlib
import math
from pathlib import Path
from unittest.mock import MagicMock, patch

import pymupdf
import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.rag_service import HybridRetriever
from scripts.ingest_manuals import ingest_manuals
from scripts.seed_fab_db import seed_database


class DeterministicTestEmbedder:
    def __init__(self, dim: int = 64) -> None:
        self.dim = dim

    def encode(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for text in texts:
            vec = [0.0] * self.dim
            for tok in text.lower().split():
                digest = hashlib.sha256(tok.encode("utf-8")).digest()
                idx = int.from_bytes(digest[:2], "big") % self.dim
                vec[idx] += 1.0
            norm = math.sqrt(sum(v * v for v in vec)) or 1.0
            vectors.append([v / norm for v in vec])
        return vectors


class StubReranker:
    def predict(self, pairs: list[tuple[str, str]]) -> list[float]:
        scores: list[float] = []
        for query, doc in pairs:
            if "err006" in query.lower() and "err006" in doc.lower():
                scores.append(2.2)
            elif "al21" in query.lower() and "al21" in doc.lower():
                scores.append(2.4)
            else:
                scores.append(-1.5)
        return scores


def _create_pdf(path: Path, pages: list[str]) -> None:
    doc = pymupdf.open()
    for content in pages:
        page = doc.new_page()
        page.insert_text((50, 50), content, fontsize=10)
    doc.save(str(path))
    doc.close()


@pytest.fixture()
def api_client(tmp_path: Path) -> TestClient:
    db_file = tmp_path / "fab_cs_rag.db"
    sql_file = tmp_path / "seed_fab_cs.sql"
    seed_database(db_path=db_file, sql_out_path=sql_file)

    manuals_dir = tmp_path / "manuals"
    manuals_dir.mkdir()
    chroma_dir = tmp_path / "index" / "chroma_db"
    bm25_path = tmp_path / "index" / "bm25_index.pkl"
    parent_store_path = tmp_path / "index" / "parent_store.json"

    _create_pdf(
        manuals_dir / "Pfeiffer_HiPace.pdf",
        [
            "Pfeiffer HiPace Overview\nSection 1. General vacuum safety.",
            (
                "Section 6.2 Err006 Drive Unit Overtemperature\n"
                "WARNING: Perform LOTO before servicing TC 400 drive module.\n"
                "Check cooling fan PT-TMP-001 and TC 400 drive electronics PT-TMP-002."
            ),
            "Section 7.1 W010 Forevacuum Pressure High\nCheck backing line exhaust filter.",
            "Section 8.1 E017 Rotor Speed Drop\nInspect bearing cartridge.",
        ],
    )
    _create_pdf(
        manuals_dir / "SMC_HRS.pdf",
        [
            "SMC HRS Overview\nSection 1. Coolant level and pressure safety.",
            (
                "Section 4.5 AL21 DC Fuse Blown\n"
                "DANGER: HIGH VOLTAGE DC bus. Perform LOTO and verify 0V discharge.\n"
                "Inspect DC fuse and circulating pump motor insulation."
            ),
        ],
    )

    embedder = DeterministicTestEmbedder()
    ingest_manuals(
        manuals_dir=manuals_dir,
        chroma_dir=chroma_dir,
        bm25_path=bm25_path,
        parent_store_path=parent_store_path,
        embedder=embedder,
    )

    retriever = HybridRetriever(
        chroma_dir=chroma_dir,
        bm25_path=bm25_path,
        parent_store_path=parent_store_path,
        embedder=embedder,
        reranker=StubReranker(),
    )

    orig_db = app.state.db_path
    orig_chroma = app.state.chroma_dir
    orig_retriever = app.state.retriever

    app.state.db_path = db_file
    app.state.chroma_dir = chroma_dir
    app.state.retriever = retriever
    try:
        yield TestClient(app)
    finally:
        app.state.db_path = orig_db
        app.state.chroma_dir = orig_chroma
        app.state.retriever = orig_retriever


def test_health_endpoint(api_client: TestClient) -> None:
    """Verify /health returns DB status, ChromaDB count, and Ollama reachability."""
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    with patch("backend.main.requests.get", return_value=mock_resp):
        resp = api_client.get("/health")

    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert data["db_connected"] is True
    assert data["chroma_doc_count"] > 0
    assert data["ollama_reachable"] is True


def test_diagnose_err006_and_escalate_e9999(api_client: TestClient) -> None:
    """Verify /api/diagnose runs full pipeline for Err006 and escalates E-9999."""
    valid_answer = (
        "### 1. 공식 매뉴얼 기준 점검\n"
        "- TC 400 냉각팬과 드라이브 모듈 상태를 점검하십시오 [p.2].\n"
    )
    with patch(
        "backend.safety_gate.generate_troubleshooting_answer",
        return_value=valid_answer,
    ):
        resp = api_client.post(
            "/api/diagnose",
            json={
                "query": "터보펌프 Err006 알람 점검 절차 알려줘",
                "equip_filter": "Pfeiffer",
                "equipment_id": "TMP-02",
            },
        )

    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "CONFLICT_NOTICE"
    assert body["parsed_alarm_code"] == "Err006"
    assert body["top_rerank_score"] > 0.75
    assert body["safety_banner"] is not None
    assert "[p.2]" in body["answer_markdown"]
    assert len(body["manual_references"]) >= 1
    assert body["manual_references"][0]["doc_id"] == "Pfeiffer_HiPace.pdf"
    assert len(body["bkm_histories"]) >= 1
    assert len(body["parts_inventory"]) == 3
    assert body["latency_sec"] >= 0.0

    # E-9999 low confidence + 0 SQL history -> ESCALATE without calling LLM
    with patch("backend.safety_gate.generate_troubleshooting_answer") as mock_llm:
        esc_resp = api_client.post(
            "/api/diagnose",
            json={"query": "미등록 알람 E-9999 조치 방법", "equipment_id": "EQ-999"},
        )
    mock_llm.assert_not_called()
    assert esc_resp.status_code == 200
    esc_body = esc_resp.json()
    assert esc_body["status"] == "ESCALATE"
    assert esc_body["escalation_ticket"] is not None


def test_history_escalations_stats_and_swagger_docs(api_client: TestClient) -> None:
    """Verify /api/history, /api/escalations, /api/stats, and /docs Swagger UI."""
    hist_resp = api_client.post(
        "/api/history",
        json={
            "alarm_code": "AL01",
            "equipment_id": "CHL-07",
            "fab_line": "FAB1-ETCH",
            "root_cause": "Float switch oxidized",
            "action_taken": "Replaced PT-CHL-001 float switch",
            "mttr_minutes": 35,
            "engineer_id": "ENG-201",
            "part_no_replaced": "PT-CHL-001",
            "is_verified_bkm": 1,
        },
    )
    assert hist_resp.status_code == 201
    assert hist_resp.json()["history_id"].startswith("HIST-")

    esc_resp = api_client.get("/api/escalations")
    assert esc_resp.status_code == 200
    assert esc_resp.json()["count"] >= 2

    stats_resp = api_client.get("/api/stats")
    assert stats_resp.status_code == 200
    stats_body = stats_resp.json()
    assert stats_body["total_alarms"] == 12
    assert any(row["alarm_code"] == "Err006" for row in stats_body["stats"])

    docs_resp = api_client.get("/docs")
    assert docs_resp.status_code == 200
    assert "Swagger UI" in docs_resp.text

    openapi_resp = api_client.get("/openapi.json")
    assert openapi_resp.status_code == 200
    paths = openapi_resp.json()["paths"]
    for endpoint in ("/health", "/api/diagnose", "/api/history", "/api/escalations", "/api/stats"):
        assert endpoint in paths
