"""Central configuration constants and validation for FabCopilot."""

from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import urlparse

# Project directory layout
BASE_DIR: Path = Path(__file__).resolve().parent.parent
DATA_DIR: Path = BASE_DIR / "data"
DB_PATH: Path = Path(os.getenv("DB_PATH", str(DATA_DIR / "db" / "fab_cs_rag.db")))
MANUALS_DIR: Path = Path(os.getenv("MANUALS_DIR", str(DATA_DIR / "manuals")))
INDEX_DIR: Path = DATA_DIR / "index"
CHROMA_DIR: Path = Path(os.getenv("CHROMA_DIR", str(INDEX_DIR / "chroma_db")))
BM25_PATH: Path = Path(os.getenv("BM25_PATH", str(INDEX_DIR / "bm25_index.pkl")))
PARENT_STORE_PATH: Path = Path(
    os.getenv("PARENT_STORE_PATH", str(INDEX_DIR / "parent_store.json"))
)
EVAL_DIR: Path = DATA_DIR / "eval"

# Retrieval and reranking thresholds
RERANK_PASS_THRESHOLD: float = float(os.getenv("RERANK_PASS_THRESHOLD", "0.75"))
RERANK_MIN_THRESHOLD: float = float(os.getenv("RERANK_MIN_THRESHOLD", "0.60"))

# Air-gapped local Ollama LLM settings
OLLAMA_BASE_URL: str = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
OLLAMA_MODEL: str = os.getenv("OLLAMA_MODEL", "gemma4:latest")
TEMPERATURE: float = float(os.getenv("TEMPERATURE", "0.0"))

# Embedding and reranker models (default CPU to avoid 12GB VRAM OOM)
EMBED_MODEL: str = os.getenv("EMBED_MODEL", "BAAI/bge-m3")
RERANK_MODEL: str = os.getenv("RERANK_MODEL", "BAAI/bge-reranker-v2-m3")
EMBED_DEVICE: str = os.getenv("EMBED_DEVICE", "cpu").strip().lower()


def validate_config() -> None:
    """Validate air-gapped safety and runtime invariants."""
    parsed = urlparse(OLLAMA_BASE_URL)
    if parsed.scheme not in {"http", "https"} or parsed.hostname not in {
        "localhost",
        "127.0.0.1",
    }:
        raise ValueError(
            f"OLLAMA_BASE_URL must point to localhost/127.0.0.1 for air-gapped operation, got: {OLLAMA_BASE_URL!r}"
        )

    if not (0.0 <= TEMPERATURE <= 0.1):
        raise ValueError(
            f"TEMPERATURE must be between 0.0 and 0.1 for deterministic troubleshooting, got: {TEMPERATURE}"
        )

    if not (0.0 <= RERANK_MIN_THRESHOLD < RERANK_PASS_THRESHOLD <= 1.0):
        raise ValueError(
            "Invalid rerank thresholds: require 0.0 <= RERANK_MIN_THRESHOLD < RERANK_PASS_THRESHOLD <= 1.0, "
            f"got min={RERANK_MIN_THRESHOLD}, pass={RERANK_PASS_THRESHOLD}"
        )

    if EMBED_DEVICE not in {"cpu", "cuda"}:
        raise ValueError(
            f"EMBED_DEVICE must be 'cpu' or 'cuda', got: {EMBED_DEVICE!r}"
        )
