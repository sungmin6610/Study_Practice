"""Unit tests for Phase 1-1 foundation: backend/config.py and scripts/seed_fab_db.py."""

from __future__ import annotations

import importlib
import sqlite3
from pathlib import Path

import pytest

import backend.config as config
from scripts.seed_fab_db import (
    TABLE_NAMES,
    query_alarm_parts_summary,
    seed_database,
)


def test_config_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify default configuration values align with project rules."""
    for var in (
        "OLLAMA_BASE_URL",
        "OLLAMA_MODEL",
        "TEMPERATURE",
        "EMBED_DEVICE",
        "RERANK_PASS_THRESHOLD",
        "RERANK_MIN_THRESHOLD",
    ):
        monkeypatch.delenv(var, raising=False)

    reloaded = importlib.reload(config)
    try:
        assert reloaded.OLLAMA_BASE_URL == "http://localhost:11434"
        assert reloaded.OLLAMA_MODEL == "gemma4:latest"
        assert reloaded.TEMPERATURE == 0.0
        assert reloaded.EMBED_MODEL == "BAAI/bge-m3"
        assert reloaded.RERANK_MODEL == "BAAI/bge-reranker-v2-m3"
        assert reloaded.EMBED_DEVICE == "cpu"
        assert reloaded.RERANK_PASS_THRESHOLD == 0.75
        assert reloaded.RERANK_MIN_THRESHOLD == 0.60
        assert reloaded.DB_PATH.name == "fab_cs_rag.db"
        assert reloaded.MANUALS_DIR.name == "manuals"
        assert reloaded.CHROMA_DIR.name == "chroma_db"
        assert reloaded.BM25_PATH.name == "bm25_index.pkl"
        assert reloaded.PARENT_STORE_PATH.name == "parent_store.json"
        reloaded.validate_config()
    finally:
        importlib.reload(config)


def test_config_embed_device_cuda_override(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify EMBED_DEVICE can be switched to 'cuda' via environment variable."""
    monkeypatch.setenv("EMBED_DEVICE", "CUDA")
    reloaded = importlib.reload(config)
    try:
        assert reloaded.EMBED_DEVICE == "cuda"
        reloaded.validate_config()
    finally:
        monkeypatch.delenv("EMBED_DEVICE", raising=False)
        importlib.reload(config)


@pytest.mark.parametrize(
    ("env_var", "bad_value"),
    [
        ("TEMPERATURE", "0.5"),
        ("OLLAMA_BASE_URL", "https://api.openai.com/v1"),
        ("EMBED_DEVICE", "mps"),
        ("RERANK_MIN_THRESHOLD", "0.90"),
    ],
)
def test_validate_config_rejects_invalid_values(
    monkeypatch: pytest.MonkeyPatch, env_var: str, bad_value: str
) -> None:
    """Ensure validate_config catches air-gapped, temperature, and threshold violations."""
    monkeypatch.setenv(env_var, bad_value)
    reloaded = importlib.reload(config)
    try:
        with pytest.raises(ValueError):
            reloaded.validate_config()
    finally:
        monkeypatch.delenv(env_var, raising=False)
        importlib.reload(config)


def test_seed_database_counts_and_idempotency(tmp_path: Path) -> None:
    """Verify exact table record counts and safe idempotent re-seeding."""
    db_file = tmp_path / "fab_test.db"
    sql_file = tmp_path / "seed_test.sql"

    counts_first = seed_database(db_path=db_file, sql_out_path=sql_file)
    assert counts_first["alarm_master"] == 12
    assert counts_first["parts_inventory"] == 12
    assert counts_first["alarm_part_mapping"] >= 12
    assert counts_first["maintenance_history"] == 45
    assert counts_first["escalation_logs"] == 2
    assert db_file.exists()
    assert sql_file.exists()

    # Second run must produce identical counts without duplication
    counts_second = seed_database(db_path=db_file, sql_out_path=sql_file)
    assert counts_second == counts_first


def test_err006_join_query_priority_stock_and_mttr(tmp_path: Path) -> None:
    """Verify Err006 returns prioritized parts, stock statuses, and positive avg MTTR."""
    db_file = tmp_path / "fab_test.db"
    sql_file = tmp_path / "seed_test.sql"
    seed_database(db_path=db_file, sql_out_path=sql_file)

    conn = sqlite3.connect(db_file)
    try:
        rows = query_alarm_parts_summary(conn, "Err006")
        assert len(rows) == 3
        assert [r["check_priority"] for r in rows] == [1, 2, 3]
        assert [r["stock_status"] for r in rows] == [
            "AVAILABLE",
            "OUT_OF_STOCK",
            "LOW_STOCK",
        ]
        for row in rows:
            assert row["replacement_count"] > 0
            assert row["avg_mttr_min"] is not None
            assert row["avg_mttr_min"] > 0

        # Edge case: unknown alarm returns empty list
        assert query_alarm_parts_summary(conn, "UNKNOWN-999") == []
    finally:
        conn.close()


def test_mysql_seed_sql_dump_contents(tmp_path: Path) -> None:
    """Verify exported MySQL SQL dump contains DDL, DML, and FK toggles for all 5 tables."""
    db_file = tmp_path / "fab_test.db"
    sql_file = tmp_path / "seed_fab_cs.sql"
    seed_database(db_path=db_file, sql_out_path=sql_file)

    sql_text = sql_file.read_text(encoding="utf-8")
    assert "SET FOREIGN_KEY_CHECKS = 0;" in sql_text
    assert "SET FOREIGN_KEY_CHECKS = 1;" in sql_text
    for table in TABLE_NAMES:
        assert f"CREATE TABLE {table}" in sql_text
        assert f"INSERT INTO {table} VALUES" in sql_text
