"""Parse semiconductor equipment manuals (PDF) and build ChromaDB + BM25 hybrid indices."""

from __future__ import annotations

import argparse
import json
import pickle
import re
import sys
from pathlib import Path
from typing import Any, Protocol

import chromadb
import pymupdf
import pymupdf4llm
from rank_bm25 import BM25Okapi

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from backend.config import (  # noqa: E402
    BM25_PATH,
    CHROMA_DIR,
    EMBED_DEVICE,
    EMBED_MODEL,
    MANUALS_DIR,
    PARENT_STORE_PATH,
)

COLLECTION_NAME = "fab_manuals"

KNOWN_MANUAL_METADATA: dict[str, tuple[str, str]] = {
    "smc_hrs.pdf": ("SMC HRS", "Chiller"),
    "pfeiffer_hipace.pdf": ("Pfeiffer HiPace", "Turbopump"),
    "edwards_nxds.pdf": ("Edwards nXDS", "Dry Pump"),
    "mks_1479a.pdf": ("MKS 1479A", "MFC"),
}

ALARM_CODE_PATTERN = re.compile(
    r"\b(?:"
    r"AL\d+"
    r"|Err\d+"
    r"|Wrn\d+"
    r"|NXDS-[A-Z]+-\d+"
    r"|MFC-[A-Z]+-\d+"
    r"|MFC_[A-Z_]+"
    r"|FAULT_\d+"
    r"|WARN_\d+"
    r"|[EW]\d{3}"
    r")\b"
)

SAFETY_KEYWORDS_ORDERED: tuple[str, ...] = (
    "DANGER",
    "WARNING",
    "CAUTION",
    "HIGH VOLTAGE",
    "TOXIC",
    "LOTO",
    "LOCKOUT",
    "TAGOUT",
)

SAFETY_PATTERN = re.compile(
    r"\b(" + "|".join(re.escape(kw) for kw in SAFETY_KEYWORDS_ORDERED) + r")\b",
    re.IGNORECASE,
)

TABLE_SEPARATOR_PATTERN = re.compile(r"^\|\s*:?-{2,}:?\s*(?:\|\s*:?-{2,}:?\s*)*\|?\s*$")


class EmbedderProtocol(Protocol):
    """Minimal protocol for dense text embedders."""

    def encode(self, texts: list[str]) -> list[list[float]]:
        """Encode a list of strings into dense vectors."""


class BgeM3Embedder:
    """Lazy wrapper around sentence-transformers for BAAI/bge-m3 on CPU/CUDA."""

    def __init__(
        self,
        model_name: str = EMBED_MODEL,
        device: str = EMBED_DEVICE,
    ) -> None:
        from sentence_transformers import SentenceTransformer

        self.model_name = model_name
        self.device = device
        self._model = SentenceTransformer(model_name, device=device)

    def encode(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        vectors = self._model.encode(
            texts,
            batch_size=16,
            normalize_embeddings=True,
            show_progress_bar=False,
        )
        return vectors.tolist()


def estimate_tokens(text: str) -> int:
    """Estimate token count without requiring a remote tokenizer download."""
    return len(re.findall(r"[A-Za-z0-9_-]+|[^\sA-Za-z0-9_-]", text))


def tokenize_for_bm25(text: str) -> list[str]:
    """Tokenize text for BM25 while keeping hyphenated/underscored alarm codes intact."""
    return re.findall(r"[a-z0-9]+(?:[-_][a-z0-9]+)*", text.lower())


def extract_alarm_codes(text: str) -> list[str]:
    """Extract unique equipment alarm codes preserving first-seen order."""
    seen: set[str] = set()
    codes: list[str] = []
    for match in ALARM_CODE_PATTERN.findall(text):
        if match not in seen:
            seen.add(match)
            codes.append(match)
    return codes


def extract_safety_metadata(text: str) -> tuple[bool, list[str]]:
    """Detect safety warning markers and return (has_safety_warning, safety_keywords)."""
    seen: set[str] = set()
    keywords: list[str] = []
    for match in SAFETY_PATTERN.findall(text):
        normalized = match.upper()
        if normalized not in seen:
            seen.add(normalized)
            keywords.append(normalized)
    return (len(keywords) > 0, keywords)


def infer_equipment_metadata(pdf_path: Path, sample_text: str = "") -> tuple[str, str]:
    """Infer (equip_model, module) from filename or sample text."""
    lower_name = pdf_path.name.lower()
    if lower_name in KNOWN_MANUAL_METADATA:
        return KNOWN_MANUAL_METADATA[lower_name]

    combined = f"{lower_name}\n{sample_text[:1500].lower()}"
    if any(k in combined for k in ("smc", "hrs", "chiller", "err006")):
        return ("SMC HRS", "Chiller")
    if any(k in combined for k in ("pfeiffer", "hipace", "turbopump")):
        return ("Pfeiffer HiPace", "Turbopump")
    if any(k in combined for k in ("edwards", "nxds", "dry pump", "scroll")):
        return ("Edwards nXDS", "Dry Pump")
    if any(k in combined for k in ("mks", "1479a", "mfc", "mass flow")):
        return ("MKS 1479A", "MFC")
    return (pdf_path.stem, "Equipment")


def _extract_pages_with_pymupdf_fallback(pdf_path: Path) -> list[dict[str, Any]]:
    pages: list[dict[str, Any]] = []
    with pymupdf.open(str(pdf_path)) as doc:
        for idx, page in enumerate(doc, start=1):
            text = (page.get_text("text") or "").strip()
            pages.append({"page_number": idx, "text": text})
    return pages


def parse_pdf_pages(pdf_path: Path) -> list[dict[str, Any]]:
    """Extract per-page markdown text preserving 1-based page numbers."""
    pages: list[dict[str, Any]] = []
    try:
        raw_chunks = pymupdf4llm.to_markdown(str(pdf_path), page_chunks=True)
    except Exception:
        raw_chunks = []

    if isinstance(raw_chunks, list) and raw_chunks:
        for idx, chunk in enumerate(raw_chunks, start=1):
            if isinstance(chunk, dict):
                text = str(chunk.get("text") or "").strip()
                meta = chunk.get("metadata") or {}
                raw_page = meta.get("page")
                if isinstance(raw_page, int):
                    # pymupdf4llm uses 1-based page numbers in newer releases and 0-based in older ones
                    page_num = raw_page if raw_page >= 1 and idx == 1 else (
                        raw_page + 1 if raw_page == 0 else raw_page
                    )
                else:
                    page_num = idx
                pages.append({"page_number": page_num, "text": text})

    if not pages or all(not p["text"] for p in pages):
        return _extract_pages_with_pymupdf_fallback(pdf_path)

    # Normalize 1-based monotonic page numbers if chunk count matches document pages
    with pymupdf.open(str(pdf_path)) as doc:
        if len(pages) == len(doc):
            for idx, page_dict in enumerate(pages, start=1):
                page_dict["page_number"] = idx
                if not page_dict["text"]:
                    page_dict["text"] = (doc[idx - 1].get_text("text") or "").strip()

    return pages


def split_markdown_blocks(text: str) -> list[dict[str, str]]:
    """Split markdown text into contiguous 'text' and 'table' blocks."""
    lines = text.splitlines()
    blocks: list[dict[str, str]] = []
    text_buf: list[str] = []
    i = 0

    def flush_text() -> None:
        joined = "\n".join(text_buf).strip()
        if joined:
            blocks.append({"type": "text", "content": joined})
        text_buf.clear()

    while i < len(lines):
        line = lines[i]
        is_table_start = (
            line.strip().startswith("|")
            and i + 1 < len(lines)
            and bool(TABLE_SEPARATOR_PATTERN.match(lines[i + 1].strip()))
        )
        if is_table_start:
            flush_text()
            table_lines = [lines[i], lines[i + 1]]
            i += 2
            while i < len(lines) and lines[i].strip().startswith("|"):
                table_lines.append(lines[i])
                i += 1
            blocks.append({"type": "table", "content": "\n".join(table_lines).strip()})
        else:
            text_buf.append(line)
            i += 1

    flush_text()
    return blocks


def _split_oversized_text(text: str, max_tokens: int) -> list[str]:
    """Split a long text block by paragraphs, then sentences/words, within max_tokens."""
    if estimate_tokens(text) <= max_tokens:
        return [text.strip()] if text.strip() else []

    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    pieces: list[str] = []
    current: list[str] = []
    current_tokens = 0

    for para in paragraphs:
        p_tokens = estimate_tokens(para)
        if p_tokens > max_tokens:
            if current:
                pieces.append("\n\n".join(current))
                current.clear()
                current_tokens = 0
            words = para.split()
            word_buf: list[str] = []
            for word in words:
                candidate = " ".join(word_buf + [word])
                if word_buf and estimate_tokens(candidate) > max_tokens:
                    pieces.append(" ".join(word_buf))
                    word_buf = [word]
                else:
                    word_buf.append(word)
            if word_buf:
                pieces.append(" ".join(word_buf))
            continue

        if current and current_tokens + p_tokens > max_tokens:
            pieces.append("\n\n".join(current))
            current = [para]
            current_tokens = p_tokens
        else:
            current.append(para)
            current_tokens += p_tokens

    if current:
        pieces.append("\n\n".join(current))
    return pieces


def split_table_with_header(table_md: str, max_tokens: int) -> list[str]:
    """Split a Markdown table into chunks, duplicating header+separator on every chunk."""
    lines = [ln for ln in table_md.splitlines() if ln.strip()]
    if len(lines) <= 2 or estimate_tokens(table_md) <= max_tokens:
        return [table_md.strip()]

    header_lines = lines[:2]
    data_rows = lines[2:]
    header_text = "\n".join(header_lines)
    header_tokens = estimate_tokens(header_text)

    chunks: list[str] = []
    current_rows: list[str] = []
    current_tokens = header_tokens

    for row in data_rows:
        row_tokens = estimate_tokens(row)
        if current_rows and current_tokens + row_tokens > max_tokens:
            chunks.append("\n".join(header_lines + current_rows))
            current_rows = [row]
            current_tokens = header_tokens + row_tokens
        else:
            current_rows.append(row)
            current_tokens += row_tokens

    if current_rows:
        chunks.append("\n".join(header_lines + current_rows))
    return chunks


def _build_child_chunks_for_parent(
    parent_id: str,
    parent_blocks: list[dict[str, Any]],
    doc_id: str,
    equip_model: str,
    module: str,
    child_min_tokens: int,
    child_max_tokens: int,
) -> list[dict[str, Any]]:
    raw_children: list[dict[str, Any]] = []
    pending_text_parts: list[str] = []
    pending_text_tokens = 0
    pending_page: int | None = None

    def flush_pending_text() -> None:
        nonlocal pending_text_tokens, pending_page
        if not pending_text_parts:
            return
        combined = "\n\n".join(pending_text_parts).strip()
        if combined:
            raw_children.append(
                {
                    "text": combined,
                    "page_number": pending_page or 1,
                    "chunk_type": "text",
                }
            )
        pending_text_parts.clear()
        pending_text_tokens = 0
        pending_page = None

    for block in parent_blocks:
        b_type = block["type"]
        b_text = block["content"]
        b_page = int(block["page_number"])

        if b_type == "table":
            flush_pending_text()
            for table_part in split_table_with_header(b_text, child_max_tokens):
                raw_children.append(
                    {
                        "text": table_part,
                        "page_number": b_page,
                        "chunk_type": "table",
                    }
                )
        else:
            if pending_page is not None and b_page != pending_page:
                flush_pending_text()
            for piece in _split_oversized_text(b_text, child_max_tokens):
                p_tokens = estimate_tokens(piece)
                if (
                    pending_text_parts
                    and pending_text_tokens + p_tokens > child_max_tokens
                ):
                    flush_pending_text()
                if pending_page is None:
                    pending_page = b_page
                pending_text_parts.append(piece)
                pending_text_tokens += p_tokens
                if pending_text_tokens >= child_min_tokens:
                    flush_pending_text()

    flush_pending_text()

    children: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_children, start=1):
        text = item["text"]
        alarm_codes = extract_alarm_codes(text)
        has_safety, safety_kws = extract_safety_metadata(text)
        children.append(
            {
                "child_id": f"{parent_id}_C{idx:04d}",
                "parent_id": parent_id,
                "doc_id": doc_id,
                "equip_model": equip_model,
                "module": module,
                "page_number": int(item["page_number"]),
                "alarm_codes": alarm_codes,
                "chunk_type": item["chunk_type"],
                "has_safety_warning": has_safety,
                "safety_keywords": safety_kws,
                "token_count": estimate_tokens(text),
                "text": text,
            }
        )
    return children


def build_parent_child_chunks(
    pages: list[dict[str, Any]],
    doc_id: str,
    equip_model: str,
    module: str,
    parent_min_tokens: int = 1000,
    parent_max_tokens: int = 1500,
    child_min_tokens: int = 250,
    child_max_tokens: int = 400,
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    """Group page blocks into Parent chunks (1000-1500 tok) and Child chunks (250-400 tok)."""
    all_blocks: list[dict[str, Any]] = []
    for page in pages:
        page_num = int(page["page_number"])
        text = str(page.get("text") or "").strip()
        if not text:
            continue
        for block in split_markdown_blocks(text):
            all_blocks.append(
                {
                    "type": block["type"],
                    "content": block["content"],
                    "page_number": page_num,
                    "tokens": estimate_tokens(block["content"]),
                }
            )

    if not all_blocks:
        return ({}, [])

    doc_slug = re.sub(r"[^A-Za-z0-9]+", "_", Path(doc_id).stem).strip("_") or "doc"
    parent_groups: list[list[dict[str, Any]]] = []
    cur_group: list[dict[str, Any]] = []
    cur_tokens = 0

    for block in all_blocks:
        b_tokens = block["tokens"]
        is_heading = block["type"] == "text" and bool(
            re.match(r"^\s*#{1,4}\s", block["content"])
        )
        should_split = False
        if cur_group:
            if cur_tokens + b_tokens > parent_max_tokens:
                should_split = True
            elif is_heading and cur_tokens >= parent_min_tokens:
                should_split = True

        if should_split:
            parent_groups.append(cur_group)
            cur_group = [block]
            cur_tokens = b_tokens
        else:
            cur_group.append(block)
            cur_tokens += b_tokens

    if cur_group:
        parent_groups.append(cur_group)

    parent_store: dict[str, dict[str, Any]] = {}
    all_children: list[dict[str, Any]] = []

    for p_idx, group in enumerate(parent_groups, start=1):
        parent_id = f"{doc_slug}_P{p_idx:04d}"
        parent_text = "\n\n".join(b["content"] for b in group).strip()
        page_numbers = sorted({int(b["page_number"]) for b in group})
        alarm_codes = extract_alarm_codes(parent_text)
        has_safety, safety_kws = extract_safety_metadata(parent_text)

        parent_store[parent_id] = {
            "parent_id": parent_id,
            "doc_id": doc_id,
            "equip_model": equip_model,
            "module": module,
            "page_number": page_numbers[0],
            "page_numbers": page_numbers,
            "alarm_codes": alarm_codes,
            "has_safety_warning": has_safety,
            "safety_keywords": safety_kws,
            "token_count": estimate_tokens(parent_text),
            "text": parent_text,
        }

        children = _build_child_chunks_for_parent(
            parent_id=parent_id,
            parent_blocks=group,
            doc_id=doc_id,
            equip_model=equip_model,
            module=module,
            child_min_tokens=child_min_tokens,
            child_max_tokens=child_max_tokens,
        )
        all_children.extend(children)

    return (parent_store, all_children)


def _to_chroma_metadata(chunk: dict[str, Any]) -> dict[str, str | int | float | bool]:
    return {
        "child_id": str(chunk["child_id"]),
        "parent_id": str(chunk["parent_id"]),
        "doc_id": str(chunk["doc_id"]),
        "equip_model": str(chunk["equip_model"]),
        "module": str(chunk["module"]),
        "page_number": int(chunk["page_number"]),
        "alarm_codes": ",".join(chunk["alarm_codes"]),
        "chunk_type": str(chunk["chunk_type"]),
        "has_safety_warning": bool(chunk["has_safety_warning"]),
        "safety_keywords": ",".join(chunk["safety_keywords"]),
    }


def ingest_manuals(
    manuals_dir: Path = MANUALS_DIR,
    chroma_dir: Path = CHROMA_DIR,
    bm25_path: Path = BM25_PATH,
    parent_store_path: Path = PARENT_STORE_PATH,
    embedder: EmbedderProtocol | None = None,
) -> dict[str, Any]:
    """Parse all PDFs in manuals_dir and build parent_store.json, ChromaDB, and BM25 index."""
    if not manuals_dir.exists():
        raise FileNotFoundError(
            f"Manuals directory does not exist: '{manuals_dir}'. "
            "Create it and place the 4 equipment manual PDFs inside."
        )

    pdf_files = sorted(manuals_dir.glob("*.pdf"))
    if not pdf_files:
        raise FileNotFoundError(
            f"No PDF manuals found in '{manuals_dir}'. "
            "Place SMC_HRS.pdf, Pfeiffer_HiPace.pdf, Edwards_nXDS.pdf, and/or MKS_1479A.pdf in data/manuals/ before running ingestion."
        )

    parent_store: dict[str, dict[str, Any]] = {}
    all_children: list[dict[str, Any]] = []

    for pdf_path in pdf_files:
        pages = parse_pdf_pages(pdf_path)
        sample_text = "\n".join(p["text"] for p in pages[:2])
        equip_model, module = infer_equipment_metadata(pdf_path, sample_text)
        doc_parents, doc_children = build_parent_child_chunks(
            pages=pages,
            doc_id=pdf_path.name,
            equip_model=equip_model,
            module=module,
        )
        parent_store.update(doc_parents)
        all_children.extend(doc_children)

    if not all_children:
        raise ValueError(
            f"PDF files were found in '{manuals_dir}', but no extractable text was produced."
        )

    # 1. Save parent_store.json
    parent_store_path.parent.mkdir(parents=True, exist_ok=True)
    parent_store_path.write_text(
        json.dumps(parent_store, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    # 2. Dense indexing in ChromaDB
    active_embedder = embedder or BgeM3Embedder(
        model_name=EMBED_MODEL, device=EMBED_DEVICE
    )
    texts = [c["text"] for c in all_children]
    embeddings = active_embedder.encode(texts)

    chroma_dir.mkdir(parents=True, exist_ok=True)
    client = chromadb.PersistentClient(path=str(chroma_dir))
    try:
        client.delete_collection(name=COLLECTION_NAME)
    except Exception:
        pass
    collection = client.create_collection(
        name=COLLECTION_NAME,
        metadata={"hnsw:space": "cosine"},
    )

    batch_size = 64
    for start in range(0, len(all_children), batch_size):
        batch = all_children[start : start + batch_size]
        batch_embeds = embeddings[start : start + batch_size]
        collection.add(
            ids=[c["child_id"] for c in batch],
            documents=[c["text"] for c in batch],
            embeddings=batch_embeds,
            metadatas=[_to_chroma_metadata(c) for c in batch],
        )

    # 3. Sparse indexing with rank-bm25
    tokenized_corpus = [tokenize_for_bm25(c["text"]) for c in all_children]
    bm25 = BM25Okapi(tokenized_corpus)
    bm25_path.parent.mkdir(parents=True, exist_ok=True)
    with bm25_path.open("wb") as fh:
        pickle.dump(
            {
                "bm25": bm25,
                "chunks": all_children,
                "tokenized_corpus": tokenized_corpus,
            },
            fh,
        )

    return {
        "pdf_count": len(pdf_files),
        "parent_count": len(parent_store),
        "child_count": len(all_children),
        "parent_store_path": str(parent_store_path),
        "chroma_dir": str(chroma_dir),
        "bm25_path": str(bm25_path),
    }


def _split_csv_meta(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(v) for v in value if v]
    if not value:
        return []
    return [item.strip() for item in str(value).split(",") if item.strip()]


def verify_query(
    query: str,
    chroma_dir: Path = CHROMA_DIR,
    bm25_path: Path = BM25_PATH,
    top_k: int = 3,
    embedder: EmbedderProtocol | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """Query both ChromaDB and BM25 and return top-k hit metadata."""
    if not chroma_dir.exists() or not bm25_path.exists():
        raise FileNotFoundError(
            f"Hybrid index files not found (chroma_dir={chroma_dir}, bm25_path={bm25_path}). "
            "Run scripts/ingest_manuals.py first."
        )

    active_embedder = embedder or BgeM3Embedder(
        model_name=EMBED_MODEL, device=EMBED_DEVICE
    )
    query_vec = active_embedder.encode([query])[0]

    client = chromadb.PersistentClient(path=str(chroma_dir))
    collection = client.get_collection(name=COLLECTION_NAME)
    chroma_res = collection.query(
        query_embeddings=[query_vec],
        n_results=top_k,
        include=["metadatas", "distances", "documents"],
    )

    chroma_hits: list[dict[str, Any]] = []
    ids_row = (chroma_res.get("ids") or [[]])[0]
    metas_row = (chroma_res.get("metadatas") or [[]])[0]
    dists_row = (chroma_res.get("distances") or [[]])[0]
    docs_row = (chroma_res.get("documents") or [[]])[0]

    for cid, meta, dist, doc in zip(ids_row, metas_row, dists_row, docs_row):
        chroma_hits.append(
            {
                "child_id": cid,
                "parent_id": meta.get("parent_id", ""),
                "doc_id": meta.get("doc_id", ""),
                "page_number": int(meta.get("page_number", 0)),
                "alarm_codes": _split_csv_meta(meta.get("alarm_codes", "")),
                "has_safety_warning": bool(meta.get("has_safety_warning", False)),
                "chunk_type": meta.get("chunk_type", "text"),
                "score": round(1.0 - float(dist), 4),
                "preview": str(doc)[:120].replace("\n", " "),
            }
        )

    with bm25_path.open("rb") as fh:
        bm25_payload = pickle.load(fh)
    bm25: BM25Okapi = bm25_payload["bm25"]
    chunks: list[dict[str, Any]] = bm25_payload["chunks"]
    tokenized_corpus: list[list[str]] = bm25_payload.get("tokenized_corpus") or [
        tokenize_for_bm25(c["text"]) for c in chunks
    ]
    query_tokens = tokenize_for_bm25(query)
    scores = bm25.get_scores(query_tokens)
    ranked_indices = sorted(
        range(len(chunks)),
        key=lambda i: (
            float(scores[i]),
            sum(1 for t in query_tokens if t in tokenized_corpus[i]),
        ),
        reverse=True,
    )[:top_k]

    bm25_hits: list[dict[str, Any]] = []
    for idx in ranked_indices:
        chunk = chunks[idx]
        bm25_hits.append(
            {
                "child_id": chunk["child_id"],
                "parent_id": chunk["parent_id"],
                "doc_id": chunk["doc_id"],
                "page_number": int(chunk["page_number"]),
                "alarm_codes": list(chunk["alarm_codes"]),
                "has_safety_warning": bool(chunk["has_safety_warning"]),
                "chunk_type": chunk["chunk_type"],
                "score": round(float(scores[idx]), 4),
                "preview": chunk["text"][:120].replace("\n", " "),
            }
        )

    return {"chroma": chroma_hits, "bm25": bm25_hits}


def _print_verify_results(query: str, results: dict[str, list[dict[str, Any]]]) -> None:
    print(f"\n=== Hybrid Verify Query: {query!r} ===")
    for source_name in ("chroma", "bm25"):
        print(f"\n[{source_name.upper()} Top {len(results[source_name])}]")
        for rank, hit in enumerate(results[source_name], start=1):
            print(
                f"  #{rank} file={hit['doc_id']} | page=p.{hit['page_number']} | "
                f"alarms={hit['alarm_codes']} | safety_warning={hit['has_safety_warning']} | "
                f"type={hit['chunk_type']} | score={hit['score']}"
            )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Ingest semiconductor equipment PDF manuals into ChromaDB + BM25."
    )
    parser.add_argument("--manuals-dir", type=Path, default=MANUALS_DIR)
    parser.add_argument("--chroma-dir", type=Path, default=CHROMA_DIR)
    parser.add_argument("--bm25-path", type=Path, default=BM25_PATH)
    parser.add_argument("--parent-store-path", type=Path, default=PARENT_STORE_PATH)
    parser.add_argument("--verify-query", type=str, default=None)
    parser.add_argument("--top-k", type=int, default=3)
    args = parser.parse_args(argv)

    if args.verify_query and not (
        args.chroma_dir.exists() and args.bm25_path.exists()
    ):
        print(
            f"[ERROR] Index files missing. Cannot run --verify-query before ingesting PDFs from '{args.manuals_dir}'."
        )
        return 1

    if not args.verify_query:
        try:
            summary = ingest_manuals(
                manuals_dir=args.manuals_dir,
                chroma_dir=args.chroma_dir,
                bm25_path=args.bm25_path,
                parent_store_path=args.parent_store_path,
            )
        except (FileNotFoundError, ValueError) as exc:
            print(f"[ERROR] {exc}")
            return 1

        print("[OK] Hybrid manual ingestion completed.")
        print(f"  - PDFs parsed : {summary['pdf_count']}")
        print(f"  - Parent chunks: {summary['parent_count']} -> {summary['parent_store_path']}")
        print(f"  - Child chunks : {summary['child_count']} -> {summary['chroma_dir']} & {summary['bm25_path']}")
        return 0

    try:
        results = verify_query(
            query=args.verify_query,
            chroma_dir=args.chroma_dir,
            bm25_path=args.bm25_path,
            top_k=args.top_k,
        )
    except FileNotFoundError as exc:
        print(f"[ERROR] {exc}")
        return 1

    _print_verify_results(args.verify_query, results)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
