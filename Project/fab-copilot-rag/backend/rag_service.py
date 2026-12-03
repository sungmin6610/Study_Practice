"""Unstructured hybrid RAG retrieval (ChromaDB Dense + BM25 Sparse + RRF + CrossEncoder Reranker)."""

from __future__ import annotations

import json
import math
import pickle
import re
from pathlib import Path
from typing import Any, Optional, Protocol

import chromadb

from backend.config import (
    BM25_PATH,
    CHROMA_DIR,
    EMBED_DEVICE,
    EMBED_MODEL,
    PARENT_STORE_PATH,
    RERANK_MODEL,
)

COLLECTION_NAME = "fab_manuals"

_ALARM_HINT_REGEX = re.compile(
    r"(?<![A-Za-z0-9_-])("
    r"NXDS-[A-Z]+-\d+"
    r"|MFC-[A-Z]+-\d+"
    r"|MFC_[A-Z0-9_]+"
    r"|ERR\d+"
    r"|WRN\d+"
    r"|AL\d+"
    r"|E-\d+"
    r"|W-\d+"
    r"|[EW]\d{3}"
    r")(?!([A-Za-z0-9_-]))",
    re.IGNORECASE,
)


class EmbedderProtocol(Protocol):
    """Protocol for dense query embedding."""

    def encode(self, texts: list[str]) -> list[list[float]]:
        """Encode input texts into dense float vectors."""


class RerankerProtocol(Protocol):
    """Protocol for Cross-Encoder pair scoring."""

    def predict(self, pairs: list[tuple[str, str]]) -> list[float]:
        """Score (query, document) pairs; raw logits will be sigmoid-normalized."""


def sigmoid(value: float) -> float:
    """Numerically stable sigmoid mapping raw logits into (0.0, 1.0)."""
    if value >= 0:
        z = math.exp(-value)
        return 1.0 / (1.0 + z)
    z = math.exp(value)
    return z / (1.0 + z)


def _tokenize_for_bm25(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+(?:[-_][a-z0-9]+)*", text.lower())


def _extract_alarm_hint(query: str) -> Optional[str]:
    match = _ALARM_HINT_REGEX.search(query or "")
    return match.group(1) if match else None


def _split_csv_meta(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    if not value:
        return []
    return [item.strip() for item in str(value).split(",") if item.strip()]


class BgeM3QueryEmbedder:
    """Lazy wrapper for BAAI/bge-m3 query embedding on configured device."""

    def __init__(
        self,
        model_name: str = EMBED_MODEL,
        device: str = EMBED_DEVICE,
    ) -> None:
        self.model_name = model_name
        self.device = device
        self._model: Any = None

    def _get_model(self) -> Any:
        if self._model is None:
            from sentence_transformers import SentenceTransformer

            self._model = SentenceTransformer(self.model_name, device=self.device)
        return self._model

    def encode(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        model = self._get_model()
        vectors = model.encode(
            texts,
            normalize_embeddings=True,
            show_progress_bar=False,
        )
        return vectors.tolist()


class BgeCrossEncoderReranker:
    """Lazy wrapper for BAAI/bge-reranker-v2-m3 Cross-Encoder on configured device."""

    def __init__(
        self,
        model_name: str = RERANK_MODEL,
        device: str = EMBED_DEVICE,
    ) -> None:
        self.model_name = model_name
        self.device = device
        self._model: Any = None

    def _get_model(self) -> Any:
        if self._model is None:
            from sentence_transformers import CrossEncoder

            self._model = CrossEncoder(self.model_name, device=self.device)
        return self._model

    def predict(self, pairs: list[tuple[str, str]]) -> list[float]:
        if not pairs:
            return []
        model = self._get_model()
        scores = model.predict(pairs, show_progress_bar=False)
        return [float(s) for s in scores]


class HybridRetriever:
    """Hybrid Dense (ChromaDB) + Sparse (BM25) + RRF + Cross-Encoder retriever."""

    def __init__(
        self,
        chroma_dir: Path = CHROMA_DIR,
        bm25_path: Path = BM25_PATH,
        parent_store_path: Path = PARENT_STORE_PATH,
        embedder: Optional[EmbedderProtocol] = None,
        reranker: Optional[RerankerProtocol] = None,
        rrf_k: int = 60,
        dense_top_k: int = 15,
        sparse_top_k: int = 15,
        rerank_candidates: int = 15,
        alarm_boost: float = 1.5,
        top_k: int = 4,
    ) -> None:
        self.chroma_dir = Path(chroma_dir)
        self.bm25_path = Path(bm25_path)
        self.parent_store_path = Path(parent_store_path)
        self.embedder: EmbedderProtocol = embedder or BgeM3QueryEmbedder()
        self.reranker: RerankerProtocol = reranker or BgeCrossEncoderReranker()
        self.rrf_k = rrf_k
        self.dense_top_k = dense_top_k
        self.sparse_top_k = sparse_top_k
        self.rerank_candidates = rerank_candidates
        self.alarm_boost = alarm_boost
        self.top_k = top_k

        self._collection: Any = None
        self._bm25: Any = None
        self._bm25_chunks: list[dict[str, Any]] = []
        self._tokenized_corpus: list[list[str]] = []
        self._parent_store: dict[str, dict[str, Any]] = {}

    def _ensure_loaded(self) -> bool:
        if not (
            self.chroma_dir.exists()
            and self.bm25_path.exists()
            and self.parent_store_path.exists()
        ):
            return False

        if self._collection is None:
            client = chromadb.PersistentClient(path=str(self.chroma_dir))
            self._collection = client.get_collection(name=COLLECTION_NAME)

        if self._bm25 is None:
            with self.bm25_path.open("rb") as fh:
                payload = pickle.load(fh)
            self._bm25 = payload["bm25"]
            self._bm25_chunks = payload["chunks"]
            self._tokenized_corpus = payload.get("tokenized_corpus") or [
                _tokenize_for_bm25(c["text"]) for c in self._bm25_chunks
            ]

        if not self._parent_store:
            self._parent_store = json.loads(
                self.parent_store_path.read_text(encoding="utf-8")
            )
        return True

    def retrieve(
        self,
        query: str,
        alarm_code: Optional[str] = None,
        top_k: Optional[int] = None,
        equip_filter: Optional[str] = None,
        module_filter: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        """Run hybrid retrieval + RRF + alarm boost + CrossEncoder reranking -> unique Parents."""
        if not query or not query.strip():
            return []
        if not self._ensure_loaded():
            return []

        target_top_k = top_k or self.top_k
        target_alarm = (alarm_code or _extract_alarm_hint(query) or "").strip().lower()

        # 1. Dense search (ChromaDB top-15)
        collection_count = int(self._collection.count())
        if collection_count == 0 or not self._bm25_chunks:
            return []

        dense_n = min(self.dense_top_k, collection_count)
        query_vec = self.embedder.encode([query])[0]
        chroma_res = self._collection.query(
            query_embeddings=[query_vec],
            n_results=dense_n,
            include=["metadatas", "documents"],
        )

        candidates: dict[str, dict[str, Any]] = {}
        rrf_scores: dict[str, float] = {}

        dense_ids = (chroma_res.get("ids") or [[]])[0]
        dense_metas = (chroma_res.get("metadatas") or [[]])[0]
        dense_docs = (chroma_res.get("documents") or [[]])[0]

        for rank, (cid, meta, doc) in enumerate(
            zip(dense_ids, dense_metas, dense_docs), start=1
        ):
            rrf_scores[cid] = rrf_scores.get(cid, 0.0) + 1.0 / (self.rrf_k + rank)
            candidates[cid] = {
                "child_id": cid,
                "parent_id": str(meta.get("parent_id", "")),
                "doc_id": str(meta.get("doc_id", "")),
                "equip_model": str(meta.get("equip_model", "")),
                "module": str(meta.get("module", "")),
                "page_number": int(meta.get("page_number", 0)),
                "alarm_codes": _split_csv_meta(meta.get("alarm_codes", "")),
                "chunk_type": str(meta.get("chunk_type", "text")),
                "has_safety_warning": bool(meta.get("has_safety_warning", False)),
                "safety_keywords": _split_csv_meta(meta.get("safety_keywords", "")),
                "text": str(doc),
            }

        # 2. Sparse search (BM25 top-15)
        query_tokens = _tokenize_for_bm25(query)
        bm25_raw_scores = self._bm25.get_scores(query_tokens)
        ranked_bm25_idx = sorted(
            range(len(self._bm25_chunks)),
            key=lambda i: (
                float(bm25_raw_scores[i]),
                sum(1 for t in query_tokens if t in self._tokenized_corpus[i]),
            ),
            reverse=True,
        )[: min(self.sparse_top_k, len(self._bm25_chunks))]

        for rank, idx in enumerate(ranked_bm25_idx, start=1):
            chunk = self._bm25_chunks[idx]
            cid = str(chunk["child_id"])
            rrf_scores[cid] = rrf_scores.get(cid, 0.0) + 1.0 / (self.rrf_k + rank)
            if cid not in candidates:
                candidates[cid] = {
                    "child_id": cid,
                    "parent_id": str(chunk.get("parent_id", "")),
                    "doc_id": str(chunk.get("doc_id", "")),
                    "equip_model": str(chunk.get("equip_model", "")),
                    "module": str(chunk.get("module", "")),
                    "page_number": int(chunk.get("page_number", 0)),
                    "alarm_codes": list(chunk.get("alarm_codes") or []),
                    "chunk_type": str(chunk.get("chunk_type", "text")),
                    "has_safety_warning": bool(chunk.get("has_safety_warning", False)),
                    "safety_keywords": list(chunk.get("safety_keywords") or []),
                    "text": str(chunk.get("text", "")),
                }

        # 3. Optional equip/module filtering and alarm-code metadata boost
        if equip_filter:
            ef = equip_filter.strip().lower()
            candidates = {
                cid: chunk
                for cid, chunk in candidates.items()
                if ef in chunk["equip_model"].lower() or ef in chunk["doc_id"].lower()
            }
        if module_filter:
            mf = module_filter.strip().lower()
            candidates = {
                cid: chunk
                for cid, chunk in candidates.items()
                if mf in chunk["module"].lower()
            }

        if target_alarm:
            for cid, chunk in candidates.items():
                chunk_alarms = {code.lower() for code in chunk["alarm_codes"]}
                if target_alarm in chunk_alarms:
                    rrf_scores[cid] = rrf_scores[cid] * self.alarm_boost + 0.01

        ordered_cids = sorted(
            candidates.keys(), key=lambda cid: rrf_scores[cid], reverse=True
        )[: self.rerank_candidates]

        if not ordered_cids:
            return []

        # 4. Cross-Encoder reranking + sigmoid normalization (0.0~1.0)
        pairs = [(query, candidates[cid]["text"]) for cid in ordered_cids]
        raw_logits = self.reranker.predict(pairs)

        scored_children: list[tuple[float, dict[str, Any]]] = []
        for cid, logit in zip(ordered_cids, raw_logits):
            norm_score = round(sigmoid(float(logit)), 4)
            scored_children.append((norm_score, candidates[cid]))

        scored_children.sort(key=lambda item: item[0], reverse=True)

        # 5. Take top-k Child chunks and map to deduplicated Parent chunks
        top_children = scored_children[:target_top_k]
        seen_parents: set[str] = set()
        results: list[dict[str, Any]] = []

        for rerank_score, child in top_children:
            parent_id = child["parent_id"]
            if parent_id in seen_parents:
                continue
            seen_parents.add(parent_id)

            parent_record = self._parent_store.get(parent_id)
            if parent_record is not None:
                content = str(parent_record.get("text", child["text"]))
                meta = {
                    "doc_id": parent_record.get("doc_id", child["doc_id"]),
                    "equip_model": parent_record.get("equip_model", child["equip_model"]),
                    "module": parent_record.get("module", child["module"]),
                    "page_number": int(child["page_number"]),
                    "page_numbers": list(
                        parent_record.get("page_numbers", [child["page_number"]])
                    ),
                    "alarm_codes": list(
                        parent_record.get("alarm_codes", child["alarm_codes"])
                    ),
                    "has_safety_warning": bool(
                        parent_record.get(
                            "has_safety_warning", child["has_safety_warning"]
                        )
                    ),
                    "safety_keywords": list(
                        parent_record.get("safety_keywords", child["safety_keywords"])
                    ),
                    "matched_child_id": child["child_id"],
                    "chunk_type": child["chunk_type"],
                    "rrf_score": round(rrf_scores[child["child_id"]], 6),
                }
            else:
                content = child["text"]
                meta = {
                    "doc_id": child["doc_id"],
                    "equip_model": child["equip_model"],
                    "module": child["module"],
                    "page_number": int(child["page_number"]),
                    "page_numbers": [int(child["page_number"])],
                    "alarm_codes": list(child["alarm_codes"]),
                    "has_safety_warning": bool(child["has_safety_warning"]),
                    "safety_keywords": list(child["safety_keywords"]),
                    "matched_child_id": child["child_id"],
                    "chunk_type": child["chunk_type"],
                    "rrf_score": round(rrf_scores[child["child_id"]], 6),
                }

            results.append(
                {
                    "parent_id": parent_id,
                    "content": content,
                    "rerank_score": rerank_score,
                    "meta": meta,
                }
            )

        return results


def get_chroma_doc_count(chroma_dir: Path = CHROMA_DIR) -> int:
    """Safely return the document count stored in ChromaDB fab_manuals collection."""
    path = Path(chroma_dir)
    if not path.exists():
        return 0
    try:
        client = chromadb.PersistentClient(path=str(path))
        collection = client.get_collection(name=COLLECTION_NAME)
        return int(collection.count())
    except Exception:
        return 0
