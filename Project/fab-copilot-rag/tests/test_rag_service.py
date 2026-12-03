"""Unit tests for backend/rag_service.py."""

from __future__ import annotations

import hashlib
import math
from pathlib import Path

import pymupdf

from backend.rag_service import HybridRetriever, sigmoid
from scripts.ingest_manuals import ingest_manuals


class DeterministicTestEmbedder:
    """Fast deterministic bag-of-tokens embedder for offline tests."""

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


class LexicalStubReranker:
    """Deterministic Cross-Encoder stub returning raw logits for sigmoid verification."""

    def predict(self, pairs: list[tuple[str, str]]) -> list[float]:
        scores: list[float] = []
        for query, doc in pairs:
            q_tokens = set(query.lower().split())
            d_lower = doc.lower()
            overlap = sum(1 for t in q_tokens if t in d_lower)
            # Return positive logits for strong matches and negative logits for weak ones
            if "err006" in d_lower and "err006" in query.lower():
                scores.append(2.5 + 0.2 * overlap)
            elif overlap > 0:
                scores.append(0.5 * overlap)
            else:
                scores.append(-2.0)
        return scores


def _create_pdf(path: Path, pages: list[str]) -> None:
    doc = pymupdf.open()
    for content in pages:
        page = doc.new_page()
        page.insert_text((50, 50), content, fontsize=10)
    doc.save(str(path))
    doc.close()


def test_sigmoid_bounds() -> None:
    """Verify sigmoid safely maps extreme logits into (0.0, 1.0)."""
    assert 0.0 < sigmoid(-100.0) < 0.01
    assert sigmoid(0.0) == 0.5
    assert 0.99 < sigmoid(100.0) <= 1.0


def test_hybrid_retriever_rrf_boost_rerank_and_parent_dedup(tmp_path: Path) -> None:
    """Verify HybridRetriever merges Dense+BM25 via RRF, boosts alarm, reranks, and deduplicates Parents."""
    manuals_dir = tmp_path / "manuals"
    manuals_dir.mkdir()
    chroma_dir = tmp_path / "index" / "chroma_db"
    bm25_path = tmp_path / "index" / "bm25_index.pkl"
    parent_store_path = tmp_path / "index" / "parent_store.json"

    _create_pdf(
        manuals_dir / "Pfeiffer_HiPace.pdf",
        [
            "Pfeiffer HiPace Turbopump Overview\nSection 1. General vacuum safety and installation.",
            (
                "Section 6.2 Err006 Drive Unit Overtemperature\n"
                "WARNING: Perform LOTO before servicing TC 400 drive module.\n"
                + ("Inspect cooling fan PT-TMP-001 and TC 400 drive PT-TMP-002 for Err006 fault. " * 25)
            ),
            "Section 7.1 W010 Forevacuum Pressure Warning\nCheck backing line exhaust filter.",
            "Section 8.1 E017 Rotor Speed Drop\nInspect bearing cartridge and DC bus ripple.",
        ],
    )
    _create_pdf(
        manuals_dir / "SMC_HRS.pdf",
        [
            "SMC HRS Chiller Manual\nSection 3.1 AL01 Circulating Fluid Low Level\nInspect float switch PT-CHL-001.",
            "Section 3.2 AL02 High Discharge Pressure\nVerify condenser cooling water supply.",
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
        reranker=LexicalStubReranker(),
    )

    results = retriever.retrieve("터보펌프 Err006 점검 방법 알려줘")
    assert 1 <= len(results) <= 4

    # Verify schema and deduplicated parent_ids
    parent_ids = [r["parent_id"] for r in results]
    assert len(parent_ids) == len(set(parent_ids))

    top = results[0]
    assert set(top.keys()) == {"parent_id", "content", "rerank_score", "meta"}
    assert 0.0 <= top["rerank_score"] <= 1.0
    assert top["meta"]["doc_id"] == "Pfeiffer_HiPace.pdf"
    assert "Err006" in top["meta"]["alarm_codes"]
    assert top["meta"]["has_safety_warning"] is True
    assert "TC 400" in top["content"]

    # Descending rerank_score order
    scores = [r["rerank_score"] for r in results]
    assert scores == sorted(scores, reverse=True)


def test_hybrid_retriever_edge_cases(tmp_path: Path) -> None:
    """Empty queries and missing index directories return [] without raising."""
    retriever = HybridRetriever(
        chroma_dir=tmp_path / "missing_chroma",
        bm25_path=tmp_path / "missing_bm25.pkl",
        parent_store_path=tmp_path / "missing_parent.json",
        embedder=DeterministicTestEmbedder(),
        reranker=LexicalStubReranker(),
    )
    assert retriever.retrieve("") == []
    assert retriever.retrieve("   ") == []
    assert retriever.retrieve("Err006") == []
