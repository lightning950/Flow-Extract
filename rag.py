import shutil
from pathlib import Path
from typing import Any

from langchain_chroma import Chroma
from langchain_huggingface import HuggingFaceEmbeddings
from langchain_text_splitters import RecursiveCharacterTextSplitter
from langchain_core.documents import Document

CHUNK_SIZE = 500
CHUNK_OVERLAP = 50
DEFAULT_SEARCH_K = 10
EMBEDDING_MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"
DEFAULT_PERSIST_DIR = str(Path(__file__).resolve().parent / "rag_index")

_embeddings_instance: HuggingFaceEmbeddings | None = None


def _get_embeddings() -> HuggingFaceEmbeddings:
    """Lazy-load the local HuggingFace embedding model so importing rag.py is instant."""
    global _embeddings_instance
    if _embeddings_instance is None:
        _embeddings_instance = HuggingFaceEmbeddings(model_name=EMBEDDING_MODEL_NAME)
    return _embeddings_instance


def build_index(docs: list[tuple[str, str, dict[str, Any]]] | list[tuple[str, str]], persist_dir: str = DEFAULT_PERSIST_DIR):
    """
    docs: list of (doc_id, text) or (doc_id, text, extra_metadata) tuples.
    Splits, embeds and stores them in Chroma, replacing any stale index.
    """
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
        meta = {"doc_id": doc_id, **extra_meta}
        for piece in splitter.split_text(str(text)):
            chunks.append(Document(page_content=piece, metadata=meta))

    if not chunks:
        return Chroma(persist_directory=str(persist_path), embedding_function=_get_embeddings())
    return Chroma.from_documents(chunks, _get_embeddings(), persist_directory=str(persist_path))


def search(query: str, k: int = 4, persist_dir: str = DEFAULT_PERSIST_DIR):
    db = Chroma(persist_directory=persist_dir, embedding_function=_get_embeddings())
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


def build_index_from_results(results: list[tuple[Path | None, Path, Any]], persist_dir: str = DEFAULT_PERSIST_DIR) -> int:
    """
    Build the RAG index from valid (non-rejected, non-duplicate) invoices, keyed by Document ID.
    Returns the number of indexed documents.
    """
    from ui_logic import filter_valid_results

    valid_results = filter_valid_results(results)
    docs: list[tuple[str, str, dict[str, Any]]] = []
    for src_path, json_path, res in valid_results:
        doc_id = getattr(res, "document_id", None) or f"DOC-{json_path.stem}"
        raw_text = _extract_raw_text_for_result(src_path, res)
        docs.append((doc_id, raw_text, {"invoice_id": json_path.stem, "vendor": res.invoice.vendor_name or ""}))

    build_index(docs, persist_dir=persist_dir)
    return len(docs)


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


def build_index_from_results(results: list[tuple[Path | None, Path, Any]], persist_dir: str = DEFAULT_PERSIST_DIR) -> int:
    """
    Build the RAG index from valid (non-rejected, non-duplicate) invoices, keyed by Document ID.
    Returns the number of indexed documents.
    """
    from ui_logic import filter_valid_results

    valid_results = filter_valid_results(results)
    docs: list[tuple[str, str, dict[str, Any]]] = []
    for src_path, json_path, res in valid_results:
        doc_id = getattr(res, "document_id", None) or f"DOC-{json_path.stem}"
        raw_text = _extract_raw_text_for_result(src_path, res)
        docs.append((doc_id, raw_text, {"invoice_id": json_path.stem, "vendor": res.invoice.vendor_name or ""}))

    build_index(docs, persist_dir=persist_dir)
    return len(docs)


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