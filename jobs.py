"""
Durable background extraction jobs, storage/page/budget limits, and crash recovery.
Supports EXTRACTION_MODE=sync (dev & tests) or async (in-process worker pool, concurrency=2).
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import tempfile
import threading
import time
from typing import Optional

from storage import get_repos

MAX_FILE_BYTES = 5 * 1024 * 1024  # 5 MB
MAX_BATCH_FILES = 10
MAX_WORKSPACE_INVOICES = 25
MAX_WORKSPACE_BYTES = 30 * 1024 * 1024  # 30 MB
MAX_PDF_PAGES = 10
GLOBAL_DB_CAP_BYTES = int(os.environ.get("GLOBAL_DB_CAP_MB", "700")) * 1024 * 1024
DAILY_GEMINI_BUDGET = int(os.environ.get("DAILY_GEMINI_BUDGET", "500"))
WORKSPACE_DAILY_CHAT_LIMIT = int(os.environ.get("WORKSPACE_DAILY_CHAT_LIMIT", "100"))
IP_UPLOADS_PER_MIN = int(os.environ.get("IP_UPLOADS_PER_MIN", "20"))
IP_UPLOADS_PER_DAY = int(os.environ.get("IP_UPLOADS_PER_DAY", "60"))
IP_CHAT_PER_MIN = int(os.environ.get("IP_CHAT_PER_MIN", "20"))
IP_CHAT_PER_DAY = int(os.environ.get("IP_CHAT_PER_DAY", "120"))
MAX_JOB_ATTEMPTS = 3


def validate_magic_bytes(data: bytes, ext: str) -> Optional[str]:
    """Verify uploaded file header bytes match the declared extension."""
    e = (ext or "").lower()
    if e == ".pdf":
        if not data.startswith(b"%PDF-"):
            return "File does not look like a valid PDF (bad magic bytes)."
    elif e == ".png":
        if not data.startswith(b"\x89PNG\r\n\x1a\n"):
            return "File does not look like a valid PNG image."
    elif e in {".jpg", ".jpeg"}:
        if not data.startswith(b"\xff\xd8\xff"):
            return "File does not look like a valid JPEG image."
    elif e == ".webp":
        if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
            return "File does not look like a valid WEBP image."
    elif e == ".eml":
        if b"\x00" in data[:1024]:
            return "Email file contains invalid binary bytes."
    return None


def check_global_gemini_budget() -> Optional[str]:
    """Return an Arc-voiced limit message if the global daily Gemini budget is exhausted."""
    repos = get_repos()
    day = today_utc_str()
    if repos.usage.get_count(day, "global", "gemini_calls") >= DAILY_GEMINI_BUDGET:
        return "I've reached today's Gemini processing budget. Browsing existing invoices still works — please try again tomorrow."
    return None


def check_and_increment_ip_limit(client_ip: str, action: str) -> Optional[str]:
    """Enforce per-IP per-minute and daily limits persisted in usage_counters."""
    ip_norm = (client_ip or "unknown").strip()
    ip_hash = hashlib.sha256(ip_norm.encode("utf-8")).hexdigest()[:16]
    now = datetime.now(timezone.utc)
    day = now.strftime("%Y-%m-%d")
    minute_bucket = now.strftime("%H%M")
    repos = get_repos()

    per_min = IP_UPLOADS_PER_MIN if action == "upload" else IP_CHAT_PER_MIN
    per_day = IP_UPLOADS_PER_DAY if action == "upload" else IP_CHAT_PER_DAY

    min_count = repos.usage.get_count(day, f"ip_min:{ip_hash}:{minute_bucket}", action)
    if min_count >= per_min:
        return "Too many requests from your connection right now. Please wait a minute and try again."

    day_count = repos.usage.get_count(day, f"ip_day:{ip_hash}", action)
    if day_count >= per_day:
        return "Daily request limit reached for this connection. Please try again tomorrow."

    repos.usage.increment(day, f"ip_min:{ip_hash}:{minute_bucket}", action, 1)
    repos.usage.increment(day, f"ip_day:{ip_hash}", action, 1)
    return None


def today_utc_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def check_pdf_page_limit(data: bytes, file_name: str) -> Optional[str]:
    if not file_name.lower().endswith(".pdf"):
        return None
    import pymupdf as fitz

    doc = fitz.open(stream=data, filetype="pdf")
    try:
        if len(doc) > MAX_PDF_PAGES:
            return f"PDF has {len(doc)} pages (max {MAX_PDF_PAGES} pages allowed)."
        return None
    finally:
        doc.close()


def check_upload_limits(workspace_id: str, file_size: int, file_name: str, data: bytes) -> Optional[str]:
    if file_size > MAX_FILE_BYTES:
        return f"{file_name} exceeds the 5 MB per-file limit."

    ext = Path(file_name).suffix.lower()
    magic_err = validate_magic_bytes(data, ext)
    if magic_err:
        return magic_err

    page_err = check_pdf_page_limit(data, file_name)
    if page_err:
        return page_err

    repos = get_repos()
    db_bytes = repos.usage.global_db_bytes()
    if db_bytes > GLOBAL_DB_CAP_BYTES:
        return "I'm at my shared storage limit right now and can't accept new uploads. Try deleting old invoices or check back later."

    inv_count, ws_bytes = repos.invoices.count_and_bytes(workspace_id)
    if inv_count >= MAX_WORKSPACE_INVOICES:
        return f"Workspace limit reached ({MAX_WORKSPACE_INVOICES} invoices max). Delete an invoice to import more."
    if ws_bytes + file_size > MAX_WORKSPACE_BYTES:
        return "Workspace storage limit reached (30 MB max). Delete older invoices to free space."

    day = today_utc_str()
    if repos.usage.get_count(day, "global", "gemini_calls") >= DAILY_GEMINI_BUDGET:
        return "I've reached today's Gemini processing budget. Please try again tomorrow."

    return None


def process_invoice_job(workspace_id: str, invoice_id: str) -> None:
    """Run ingestion, Gemini extraction, validation, audit logging, and chunk embedding for one queued invoice."""
    from extract import extract_invoice
    from ingest import ingest_file
    import rag
    from validate import compute_needs_review, validate_invoice, validate_invoice_detailed

    repos = get_repos()
    rec = repos.invoices.get(workspace_id, invoice_id)
    if rec is None:
        return
    blob = repos.blobs.get(workspace_id, invoice_id)
    if blob is None:
        raise RuntimeError(f"Missing blob for invoice {invoice_id}")

    ext = Path(rec.file_name).suffix or ".pdf"
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp) / f"{invoice_id}{ext}"
        tmp_path.write_bytes(blob)
        ingested = ingest_file(tmp_path)

    repos.usage.increment(today_utc_str(), "global", "gemini_calls", 1)
    result = extract_invoice(ingested)
    if result is None:
        raise RuntimeError("Could not extract structured invoice fields.")

    result.document_id = rec.document_id
    existing_index = []
    for other in repos.invoices.list_all(workspace_id):
        if other.id == invoice_id or not other.extracted:
            continue
        if other.extracted.get("rejected"):
            continue
        inv_d = other.extracted.get("invoice") or {}
        existing_index.append({
            "id": other.id,
            "source_file": other.file_name,
            "vendor_name": inv_d.get("vendor_name"),
            "invoice_number": inv_d.get("invoice_number"),
            "total": inv_d.get("total"),
            "human_reviewed": other.extracted.get("human_reviewed", False),
            "mtime": 0.0,
        })

    issues = validate_invoice(result.invoice, existing_invoices=existing_index, current_id=invoice_id)
    result.validation_issues = issues
    result.needs_review = compute_needs_review(issues, result.field_confidences, result.human_reviewed, invoice=result.invoice)

    raw_text = ingested.text.strip() if ingested.text else ""
    if not raw_text and result.invoice.line_items:
        raw_text = "\n".join(f"- {li.description} ({li.total})" for li in result.invoice.line_items)
    header_text = (
        f"Document ID: {rec.document_id}\n"
        f"Vendor: {result.invoice.vendor_name or ''}\n"
        f"Invoice Number: {result.invoice.invoice_number or ''}\n"
        f"Date: {result.invoice.invoice_date or ''}\n"
        f"GL Category: {getattr(result.invoice, 'gl_category', None) or 'Other'}\n"
    )
    full_raw_text = header_text + raw_text

    repos.invoices.save_extracted(
        workspace_id,
        invoice_id,
        extracted=result.model_dump(mode="json"),
        raw_text=full_raw_text,
        status="ready",
    )

    _, rule_results = validate_invoice_detailed(result.invoice)
    repos.audit.append_event(workspace_id, invoice_id, "received", actor="system", payload={"source_file": rec.file_name})
    repos.audit.append_event(workspace_id, invoice_id, "extracted", actor="system", payload={"model_used": result.model_used})
    repos.audit.append_event(workspace_id, invoice_id, "validated", actor="system", payload={"rules": rule_results, "issues_count": len(issues)})

    try:
        rag.index_invoice_chunks_with_embedder(workspace_id, invoice_id, full_raw_text)
    except Exception:
        pass


class JobWorkerPool:
    def __init__(self, concurrency: int = 2) -> None:
        self.concurrency = concurrency
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []

    def start(self) -> None:
        if self._threads:
            return
        repos = get_repos()
        repos.jobs.reset_stuck_running()
        self._stop.clear()
        for i in range(self.concurrency):
            t = threading.Thread(target=self._run_loop, name=f"job-worker-{i}", daemon=True)
            t.start()
            self._threads.append(t)

    def stop(self) -> None:
        self._stop.set()
        self._threads.clear()

    def _run_loop(self) -> None:
        while not self._stop.is_set():
            repos = get_repos()
            job = repos.jobs.claim_next()
            if job is None:
                self._stop.wait(0.5)
                continue
            try:
                process_invoice_job(job.workspace_id, job.invoice_id)
                repos.jobs.mark_done(job.id, job.workspace_id)
            except Exception as exc:
                updated = repos.jobs.mark_retry_or_failed(
                    job.id, job.workspace_id, str(exc)[:300], max_attempts=MAX_JOB_ATTEMPTS
                )
                if updated.status == "failed":
                    repos.invoices.set_status(job.workspace_id, job.invoice_id, "failed", str(exc)[:300])
                else:
                    # Backoff before next claim
                    time.sleep(2 * updated.attempts)


worker_pool = JobWorkerPool(concurrency=2)
