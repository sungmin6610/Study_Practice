"""Unit tests for Phase 1-2 manual ingestion and hybrid indexing."""

from __future__ import annotations

import hashlib
import json
import math
import pickle
from pathlib import Path

import pymupdf
import pytest

from scripts.ingest_manuals import (
    build_parent_child_chunks,
    extract_alarm_codes,
    extract_safety_metadata,
    ingest_manuals,
    main as ingest_cli_main,
    split_table_with_header,
    verify_query,
)


class DeterministicTestEmbedder:
    """Lightweight deterministic bag-of-tokens embedder for fast offline tests."""

    def __init__(self, dim: int = 64) -> None:
        self.dim = dim

    def encode(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for text in texts:
            vec = [0.0] * self.dim
            tokens = text.lower().split()
            for tok in tokens:
                digest = hashlib.sha256(tok.encode("utf-8")).digest()
                idx = int.from_bytes(digest[:2], "big") % self.dim
                vec[idx] += 1.0
            norm = math.sqrt(sum(v * v for v in vec)) or 1.0
            vectors.append([v / norm for v in vec])
        return vectors


def _create_sample_pdf(pdf_path: Path, pages_text: list[str]) -> None:
    doc = pymupdf.open()
    for text in pages_text:
        page = doc.new_page()
        page.insert_text((50, 50), text, fontsize=10)
    doc.save(str(pdf_path))
    doc.close()


def test_ingest_manuals_empty_dir_raises_clear_error(tmp_path: Path) -> None:
    """Verify missing PDFs produce a clear, actionable FileNotFoundError and CLI exit 1."""
    empty_manuals = tmp_path / "manuals"
    empty_manuals.mkdir()

    with pytest.raises(FileNotFoundError, match="No PDF manuals found"):
        ingest_manuals(
            manuals_dir=empty_manuals,
            chroma_dir=tmp_path / "chroma_db",
            bm25_path=tmp_path / "bm25_index.pkl",
            parent_store_path=tmp_path / "parent_store.json",
            embedder=DeterministicTestEmbedder(),
        )

    exit_code = ingest_cli_main(["--manuals-dir", str(empty_manuals)])
    assert exit_code == 1


def test_alarm_code_and_safety_keyword_tagging() -> None:
    """Verify regex alarm extraction and safety keyword detection."""
    sample = (
        "WARNING: HIGH VOLTAGE present. Perform LOTO before servicing.\n"
        "See Err006, AL06, NXDS-FLT-02, and MFC-VAL-01. TOXIC gas risk."
    )
    alarms = extract_alarm_codes(sample)
    assert alarms == ["Err006", "AL06", "NXDS-FLT-02", "MFC-VAL-01"]

    has_safety, keywords = extract_safety_metadata(sample)
    assert has_safety is True
    assert set(keywords) == {"WARNING", "HIGH VOLTAGE", "LOTO", "TOXIC"}


def test_markdown_table_splits_duplicate_header_row() -> None:
    """Verify every split chunk from a large Markdown table retains its header row."""
    rows = [
        "| Alarm Code | Component | Action Required |",
        "| --- | --- | --- |",
    ]
    for i in range(1, 26):
        rows.append(
            f"| Err{i:03d} | Level Switch Assembly Unit {i} | Inspect wiring continuity and replace float switch if open |"
        )
    table_md = "\n".join(rows)

    split_parts = split_table_with_header(table_md, max_tokens=140)
    assert len(split_parts) > 1
    for part in split_parts:
        lines = part.splitlines()
        assert lines[0] == "| Alarm Code | Component | Action Required |"
        assert lines[1] == "| --- | --- | --- |"

    # Also validate chunk_type='table' via build_parent_child_chunks
    _, children = build_parent_child_chunks(
        pages=[{"page_number": 7, "text": table_md}],
        doc_id="SMC_HRS.pdf",
        equip_model="SMC HRS",
        module="Chiller",
        child_min_tokens=80,
        child_max_tokens=140,
    )
    assert len(children) > 1
    for child in children:
        assert child["chunk_type"] == "table"
        assert child["page_number"] == 7
        assert child["text"].startswith("| Alarm Code | Component | Action Required |")


def test_full_ingest_and_verify_query_with_sample_pdf(tmp_path: Path) -> None:
    """End-to-end test: build sample PDF -> ingest -> verify 3 index artifacts and query."""
    manuals_dir = tmp_path / "manuals"
    manuals_dir.mkdir()
    chroma_dir = tmp_path / "index" / "chroma_db"
    bm25_path = tmp_path / "index" / "bm25_index.pkl"
    parent_store_path = tmp_path / "index" / "parent_store.json"

    sample_pdf = manuals_dir / "SMC_HRS.pdf"
    page_1 = (
        "SMC Thermo-chiller HRS Series Operation Manual\n"
        "Section 1. Overview and General Precautions.\n"
        + ("Routine inspection procedures and cooling fluid specifications.\n" * 10)
    )
    page_2 = (
        "Section 4.2 Alarm Err006 Circulating Fluid Level Drop\n"
        "WARNING: Lockout/Tagout (LOTO) and isolate power before opening panel.\n"
        "Cause: Tank float level switch Err006 triggered or pump seal leak.\n"
        "Action: Inspect SMC-HRS-LS01 float switch, check SMC-HRS-MP02 seal, verify auto-fill valve."
    )
    page_3 = (
        "Section 4.3 Alarm Err002 High Discharge Pressure\n"
        "CAUTION: Check condenser cooling water flow rate and bypass valve.\n"
        "Cause: Insufficient cooling water supply or fouled heat exchanger.\n"
        "Action: Restore facility PCW supply valve and inspect condenser circuit."
    )
    page_4 = (
        "Section 5.1 Routine Preventive Maintenance Schedule\n"
        "Inspect filter mesh monthly and verify coolant conductivity within specification.\n"
        "Record operating pressure and flow telemetry after every PM cycle."
    )
    _create_sample_pdf(sample_pdf, [page_1, page_2, page_3, page_4])

    embedder = DeterministicTestEmbedder()
    summary = ingest_manuals(
        manuals_dir=manuals_dir,
        chroma_dir=chroma_dir,
        bm25_path=bm25_path,
        parent_store_path=parent_store_path,
        embedder=embedder,
    )

    assert summary["pdf_count"] == 1
    assert summary["parent_count"] >= 1
    assert summary["child_count"] >= 1
    assert parent_store_path.exists()
    assert chroma_dir.exists()
    assert bm25_path.exists()

    parent_data = json.loads(parent_store_path.read_text(encoding="utf-8"))
    assert len(parent_data) == summary["parent_count"]

    with bm25_path.open("rb") as fh:
        bm25_data = pickle.load(fh)
    chunks = bm25_data["chunks"]
    assert len(chunks) == summary["child_count"]
    assert all(c["parent_id"] in parent_data for c in chunks)
    assert any(c["page_number"] == 2 and "Err006" in c["alarm_codes"] for c in chunks)

    hits = verify_query(
        query="Err006",
        chroma_dir=chroma_dir,
        bm25_path=bm25_path,
        top_k=3,
        embedder=embedder,
    )
    assert len(hits["chroma"]) >= 1
    assert len(hits["bm25"]) >= 1
    assert hits["bm25"][0]["doc_id"] == "SMC_HRS.pdf"
    assert hits["bm25"][0]["page_number"] == 2
    assert "Err006" in hits["bm25"][0]["alarm_codes"]
    assert hits["bm25"][0]["has_safety_warning"] is True
