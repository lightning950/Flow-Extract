import os
import shutil
import threading
from pathlib import Path
from typing import Any, Optional

from langchain_text_splitters import RecursiveCharacterTextSplitter

from embedder import Embedder, get_embedder

CHUNK_SIZE = 500
CHUNK_OVERLAP = 50
DEFAULT_SEARCH_K = 10
EMBEDDING_MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"
DEFAULT_PERSIST_DIR = str(Path(__file__).resolve().parent / "rag_index")

_embeddings_lock = threading.Lock()
_embeddings_instance: Any = None

_chroma_lock = threading.Lock()
_chroma_cache: dict[str, Any] = {}

_raw_text_lock = threading.Lock()
_raw_text_cache: dict[str, tuple[int, str]] = {}

_index_progress_lock = threading.Lock()
_index_progress: dict[str, Any] = {"in_progress": False, "done": 0, "total": 0}


def get_index_status() -> dict[str, Any]:
    """Return current RAG index build progress."""
    with _index_progress_lock:
        return dict(_index_progress)


def _get_embeddings():
    """Lazy-load the local HuggingFace embedding model once in a thread-safe singleton."""
    global _embeddings_instance
    if _embeddings_instance is None:
        with _embeddings_lock:
            if _embeddings_instance is None:
                from langchain_huggingface import HuggingFaceEmbeddings

                _embeddings_instance = HuggingFaceEmbeddings(model_name=EMBEDDING_MODEL_NAME)
    return _embeddings_instance


def warm_embeddings() -> None:
    """Pre-load the embedding model at startup only when running local MiniLM."""
    if os.environ.get("STORAGE_BACKEND") == "postgres" or os.environ.get("EMBEDDER_BACKEND") == "gemini":
        return
    _get_embeddings()
    if index_exists():
        _get_chroma(DEFAULT_PERSIST_DIR)


def _get_chroma(persist_dir: str = DEFAULT_PERSIST_DIR):
    """Reuse a singleton Chroma client per persist directory, invalidated only on build_index."""
    from langchain_chroma import Chroma

    key = str(Path(persist_dir).resolve())
    with _chroma_lock:
        db = _chroma_cache.get(key)
        if db is None:
            db = Chroma(persist_directory=persist_dir, embedding_function=_get_embeddings())
            _chroma_cache[key] = db
        return db


def build_index(docs: list[tuple[str, str, dict[str, Any]]] | list[tuple[str, str]], persist_dir: str = DEFAULT_PERSIST_DIR):
    """
    docs: list of (doc_id, text) or (doc_id, text, extra_metadata) tuples.
    Splits, embeds and stores them in Chroma, replacing any stale index.
    """
    from langchain_chroma import Chroma
    from langchain_core.documents import Document

    key = str(Path(persist_dir).resolve())
    with _chroma_lock:
        _chroma_cache.pop(key, None)

        persist_path = Path(persist_dir)
        if persist_path.exists():
            shutil.rmtree(persist_path, ignore_errors=True)
        persist_path.mkdir(parents=True, exist_ok=True)

        splitter = RecursiveCharacterTextSplitter(chunk_size=CHUNK_SIZE, chunk_overlap=CHUNK_OVERLAP)
        chunks: list[Document] = []
        for entry in docs:
            if len(entry) == 3:
                doc_id, text, extra_meta = entry
            else:
                doc_id, text = entry
                extra_meta = {}
            if not text or not str(text).strip():
                continue
            meta = {"doc_id": doc_id, "embed_model": EMBEDDING_MODEL_NAME, **extra_meta}
            for piece in splitter.split_text(str(text)):
                chunks.append(Document(page_content=piece, metadata=meta))

        if not chunks:
            db = Chroma(persist_directory=str(persist_path), embedding_function=_get_embeddings())
        else:
            db = Chroma.from_documents(chunks, _get_embeddings(), persist_directory=str(persist_path))
        _chroma_cache[key] = db
        return db


def split_text_chunks(text: str) -> list[str]:
    if not text or not text.strip():
        return []
    splitter = RecursiveCharacterTextSplitter(chunk_size=CHUNK_SIZE, chunk_overlap=CHUNK_OVERLAP)
    return splitter.split_text(str(text))


def index_invoice_chunks_with_embedder(
    workspace_id: str,
    invoice_id: str,
    raw_text: str,
    embedder: Optional[Embedder] = None,
) -> int:
    """Chunk, embed, and store an invoice's text in ChunkRepo tagged with embed_model."""
    from storage import get_repos

    emb = embedder or get_embedder()
    pieces = split_text_chunks(raw_text)
    if not pieces:
        get_repos().chunks.delete_by_invoice(workspace_id, invoice_id)
        return 0
    vecs = emb.embed_documents(pieces)
    payload = [(idx, piece, vec) for idx, (piece, vec) in enumerate(zip(pieces, vecs))]
    return get_repos().chunks.replace_invoice_chunks(workspace_id, invoice_id, payload, emb.model_name)


def search_invoice_text_with_embedder(
    workspace_id: str,
    query: str,
    k: int = DEFAULT_SEARCH_K,
    embedder: Optional[Embedder] = None,
) -> list[dict[str, Any]]:
    """Search ChunkRepo using the active embedder's model only (never mixing embed_models)."""
    from storage import get_repos

    if not query or not query.strip():
        return []
    emb = embedder or get_embedder()
    qvec = emb.embed_query(query.strip())
    repos = get_repos()
    hits = repos.chunks.search(workspace_id, qvec, embed_model=emb.model_name, k=max(k * 3, 20))
    inv_map = {r.id: r for r in repos.invoices.list_all(workspace_id)}

    results: list[dict[str, Any]] = []
    seen_doc_ids: set[str] = set()
    for h in hits:
        inv_rec = inv_map.get(h["invoice_id"])
        if inv_rec and (inv_rec.extracted or {}).get("rejected"):
            continue
        doc_id = inv_rec.document_id if inv_rec else h["invoice_id"]
        if doc_id in seen_doc_ids:
            continue
        seen_doc_ids.add(doc_id)
        vendor = ((inv_rec.extracted or {}).get("invoice") or {}).get("vendor_name", "") if inv_rec else ""
        results.append({
            "document_id": doc_id,
            "invoice_id": h["invoice_id"],
            "vendor": vendor,
            "text": h["text"],
            "embed_model": h.get("embed_model", emb.model_name),
        })
        if len(results) >= k:
            break
    return results


def search(query: str, k: int = 4, persist_dir: str = DEFAULT_PERSIST_DIR):
    db = _get_chroma(persist_dir=persist_dir)
    return db.similarity_search(query, k=k)


def _extract_raw_text_for_result(src_path: Path | None, res: Any) -> str:
    """Extract searchable raw text for a single invoice result, falling back to structured fields."""
    from ingest import ingest_file

    parts: list[str] = []
    inv = res.invoice
    doc_id = getattr(res, "document_id", None) or ""
    header = (
        f"Document ID: {doc_id}\n"
        f"Vendor: {inv.vendor_name or ''}\n"
        f"Invoice Number: {inv.invoice_number or ''}\n"
        f"Date: {inv.invoice_date or ''}\n"
        f"GL Category: {getattr(inv, 'gl_category', None) or 'Other'}"
    )
    parts.append(header)

    if src_path and src_path.exists():
        try:
            ingested = ingest_file(src_path)
            if ingested.text and ingested.text.strip():
                parts.append(ingested.text.strip())
                return "\n".join(parts)
        except Exception:
            pass

    # Fallback for scanned images/PDFs without embedded text layer
    if inv.line_items:
        lines = [
            f"- {item.description} (qty: {item.quantity}, rate: {item.unit_price}, total: {item.total})"
            for item in inv.line_items
        ]
        parts.append("Line items:\n" + "\n".join(lines))
    return "\n".join(parts)


def get_cached_raw_text(src_path: Path | None, json_path: Path | None, res: Any) -> str:
    """
    Return cached raw text for an invoice (in-memory dict backed by a .txt sidecar next to the JSON),
    avoiding reopening PDFs on every find_text_exact call.
    """
    src_mtime = src_path.stat().st_mtime_ns if (src_path and src_path.exists()) else 0
    cache_key = str(json_path) if json_path is not None else None

    if cache_key:
        with _raw_text_lock:
            cached = _raw_text_cache.get(cache_key)
            if cached is not None and cached[0] == src_mtime:
                return cached[1]

        sidecar = json_path.with_suffix(".txt")
        if sidecar.exists() and sidecar.stat().st_mtime_ns >= src_mtime:
            try:
                txt = sidecar.read_text(encoding="utf-8")
                with _raw_text_lock:
                    _raw_text_cache[cache_key] = (src_mtime, txt)
                return txt
            except Exception:
                pass

    txt = _extract_raw_text_for_result(src_path, res)
    if cache_key and json_path is not None and json_path.parent.exists():
        sidecar = json_path.with_suffix(".txt")
        try:
            sidecar.write_text(txt, encoding="utf-8")
        except Exception:
            pass
        with _raw_text_lock:
            _raw_text_cache[cache_key] = (src_mtime, txt)
    return txt


def invalidate_raw_text_cache(json_path: Path | None = None) -> None:
    """Clear in-memory raw text cache (and delete sidecar .txt if a specific json_path is provided)."""
    with _raw_text_lock:
        if json_path is None:
            _raw_text_cache.clear()
        else:
            _raw_text_cache.pop(str(json_path), None)
            sidecar = json_path.with_suffix(".txt")
            if sidecar.exists():
                try:
                    sidecar.unlink()
                except Exception:
                    pass


def build_index_from_results(results: list[tuple[Path | None, Path, Any]], persist_dir: str = DEFAULT_PERSIST_DIR) -> int:
    """
    Build the RAG index from valid (non-rejected, non-duplicate) invoices, keyed by Document ID.
    Returns the number of indexed documents.
    """
    from ui_logic import filter_valid_results

    valid_results = filter_valid_results(results)
    total = len(valid_results)
    with _index_progress_lock:
        _index_progress["in_progress"] = True
        _index_progress["done"] = 0
        _index_progress["total"] = total

    try:
        docs: list[tuple[str, str, dict[str, Any]]] = []
        for idx, (src_path, json_path, res) in enumerate(valid_results, 1):
            doc_id = getattr(res, "document_id", None) or f"DOC-{json_path.stem}"
            raw_text = get_cached_raw_text(src_path, json_path, res)
            docs.append((doc_id, raw_text, {"invoice_id": json_path.stem, "vendor": res.invoice.vendor_name or ""}))
            with _index_progress_lock:
                _index_progress["done"] = idx

        build_index(docs, persist_dir=persist_dir)
        return len(docs)
    finally:
        with _index_progress_lock:
            _index_progress["in_progress"] = False


def index_exists(persist_dir: str = DEFAULT_PERSIST_DIR) -> bool:
    p = Path(persist_dir)
    return p.exists() and any(p.iterdir())


def search_invoice_text(query: str, k: int = DEFAULT_SEARCH_K, persist_dir: str = DEFAULT_PERSIST_DIR) -> list[dict[str, Any]]:
    """
    Search indexed raw invoice text chunks, deduplicating by Document ID to return
    one best matching chunk per invoice up to k invoices.
    """
    if not query or not query.strip() or not index_exists(persist_dir):
        return []
    matches = search(query.strip(), k=max(k * 3, 20), persist_dir=persist_dir)
    results: list[dict[str, Any]] = []
    seen_doc_ids: set[str] = set()
    for doc in matches:
        doc_id = doc.metadata.get("doc_id", "")
        if doc_id and doc_id in seen_doc_ids:
            continue
        if doc_id:
            seen_doc_ids.add(doc_id)
        results.append({
            "document_id": doc_id,
            "invoice_id": doc.metadata.get("invoice_id", ""),
            "vendor": doc.metadata.get("vendor", ""),
            "text": doc.page_content,
        })
        if len(results) >= k:
            break
    return results
