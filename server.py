"""
server.py - FlowExtract Production FastAPI Backend

Exposes REST APIs for:
- Real-time document queue with 1-click loading
- Plain-English issue explanations (zero python syntax)
- High-res PyMuPDF PDF page streaming
- One-click batch accounting export (ZIP with summary + itemized lines)
- Human-in-the-loop audit and correction persistence
"""

from __future__ import annotations

from collections import OrderedDict
import hashlib
import io
import json
import logging
import os
import re
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import pymupdf as fitz
from fastapi import Depends, FastAPI, File, HTTPException, Query, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel

from api.explainers import humanize_confidence_warning, humanize_issue
from audit_log import _get_audit_dir, append_event, get_events
import chat as invoice_chat
import jobs as invoice_jobs
import rag as invoice_rag
import suggestions as invoice_suggestions
from review_policy import GATING_CONFIDENCE_FIELDS, compute_needs_review
from storage import get_repos
from workspace_auth import RETENTION_DAYS, clear_workspace_cookie, get_workspace
from extract import ExtractionResult, Invoice, RateLimitError, extract_invoice
from ingest import ingest_file, parse_eml_text
from validate import validate_invoice, validate_invoice_detailed, compute_gst_check
from ui_logic import (
    OUTPUT_DIR,
    SAMPLES_DIR,
    compute_kpis,
    find_sample_file,
    generate_export_excel,
    generate_export_zip,
    get_workspace_data_version,
    invalidate_results_cache,
    is_postgres_backend,
    load_results,
    load_workspace_results,
    save_correction,
)

app = FastAPI(
    title="FlowExtract API",
    description="Intelligent AP Extraction & Deterministic Statutory Compliance Engine",
    version="2.0.0",
)

def _allowed_origins() -> list[str]:
    raw = os.environ.get("ALLOWED_ORIGINS", "").strip()
    if raw:
        return [o.strip() for o in raw.split(",") if o.strip()]
    return [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:3000",
        "http://localhost:8000",
    ]


# Enable CORS for configured origins
app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

_req_logger = logging.getLogger("flowextract.http")


@app.middleware("http")
async def security_and_logging_middleware(request: Request, call_next):
    req_id = uuid.uuid4().hex[:12]
    t0 = time.perf_counter()
    resp = await call_next(request)
    dur_ms = round((time.perf_counter() - t0) * 1000, 1)

    resp.headers.setdefault("X-Request-ID", req_id)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    resp.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")

    path = request.url.path
    if path.startswith("/assets/"):
        resp.headers.setdefault("Cache-Control", "public, max-age=31536000, immutable")

    if path.startswith("/api/") and path != "/api/health":
        ws_cookie = request.cookies.get("flowextract_ws", "")
        ws_hash = hashlib.sha256(ws_cookie.encode("utf-8")).hexdigest()[:12] if ws_cookie else "anon"
        _req_logger.info(
            json.dumps({
                "event": "http_request",
                "request_id": req_id,
                "workspace_hash": ws_hash,
                "method": request.method,
                "path": path,
                "status": resp.status_code,
                "duration_ms": dur_ms,
            })
        )
    return resp


_DEFAULT_OUTPUT_DIR = Path(__file__).resolve().parent / "output"
_rag_lock = threading.Lock()


def _rebuild_rag_index_safe() -> None:
    """Rebuild the Chroma RAG index when operating on the live output directory."""
    if OUTPUT_DIR != _DEFAULT_OUTPUT_DIR:
        return
    try:
        with _rag_lock:
            results = load_results()
            if results:
                invoice_rag.build_index_from_results(results)
    except Exception as e:
        print(f"[RAG Warning] Failed to rebuild index: {e}")


def _is_async_extraction() -> bool:
    mode = (os.environ.get("EXTRACTION_MODE") or "").strip().lower()
    if mode == "sync":
        return False
    if mode == "async":
        return True
    return (os.environ.get("STORAGE_BACKEND") or "files").strip().lower() == "postgres"


@app.on_event("startup")
def _ensure_rag_index_on_startup():
    try:
        repos = get_repos()
        repos.workspaces.delete_inactive_older_than(RETENTION_DAYS)
        if _is_async_extraction():
            invoice_jobs.worker_pool.start()
        invoice_rag.warm_embeddings()
        if (os.environ.get("STORAGE_BACKEND") or "files").strip().lower() == "files":
            if not invoice_rag.index_exists() and OUTPUT_DIR.exists() and any(OUTPUT_DIR.glob("*.json")):
                _rebuild_rag_index_safe()
    except Exception as e:
        print(f"[Startup Warning] {e}")

    def _retention_loop():
        while True:
            time.sleep(6 * 3600)
            try:
                repos = get_repos()
                repos.workspaces.delete_inactive_older_than(RETENTION_DAYS)
                repos.conversations.purge_deleted(older_than_seconds=30)
            except Exception:
                pass

    threading.Thread(target=_retention_loop, name="workspace-retention", daemon=True).start()


@app.on_event("shutdown")
def _shutdown_worker_pool():
    try:
        invoice_jobs.worker_pool.stop()
    except Exception:
        pass


@app.api_route("/api/health", methods=["GET", "HEAD"])
def health_check():
    """Constant-time liveness endpoint with zero DB, Gemini, or secret I/O."""
    return {"status": "ok", "service": "FlowExtract API"}


@app.get("/api/ready")
def readiness_check():
    """Verify DB reachability and Gemini API key presence."""
    has_key = bool(os.environ.get("GOOGLE_API_KEY") or os.environ.get("GEMINI_API_KEY"))
    db_ok = True
    db_err = None
    if is_postgres_backend():
        try:
            get_repos().usage.global_db_bytes()
        except Exception as exc:
            db_ok = False
            db_err = type(exc).__name__
    if not has_key or not db_ok:
        return JSONResponse(
            status_code=503,
            content={"status": "not_ready", "db_ok": db_ok, "has_api_key": has_key, "db_error": db_err},
        )
    return {"status": "ready", "db_ok": True, "has_api_key": True}


class ChatRequest(BaseModel):
    message: str
    history: Optional[list[dict[str, Any]]] = None
    conversation_id: Optional[str] = None
    focus_doc_id: Optional[str] = None


class ConversationRenameRequest(BaseModel):
    title: str


def _ws_hash(workspace_id: str) -> str:
    return hashlib.sha256(workspace_id.encode("utf-8")).hexdigest()[:16]


def _conv_to_dict(c) -> dict[str, Any]:
    return {
        "id": c.id,
        "title": c.title,
        "title_source": c.title_source,
        "created_at": c.created_at,
        "updated_at": c.updated_at,
        "message_count": c.message_count,
        "preview": c.preview,
    }


@app.delete("/api/workspace")
def delete_my_workspace(response: Response, workspace_id: str = Depends(get_workspace)):
    """Delete all data for the current workspace immediately and clear the workspace cookie."""
    repos = get_repos()
    repos.workspaces.delete_workspace(workspace_id)
    clear_workspace_cookie(response)
    return {"status": "deleted", "workspace_id": workspace_id}


@app.get("/api/conversations")
def list_conversations(workspace_id: str = Depends(get_workspace)):
    """List non-deleted conversations for the current workspace (most recently updated first)."""
    repos = get_repos()
    convs = repos.conversations.list_conversations(workspace_id)
    recent_qs = repos.chat.list_recent_user_questions(workspace_id, limit=50)
    return {
        "workspace_hash": _ws_hash(workspace_id),
        "conversations": [_conv_to_dict(c) for c in convs],
        "recent_questions": recent_qs,
    }


@app.post("/api/conversations")
def create_conversation(workspace_id: str = Depends(get_workspace)):
    """Create a new conversation or return the active empty one; evicts oldest if >= 30."""
    repos = get_repos()
    conv, evicted_title = repos.conversations.create_or_reuse_empty(workspace_id)
    return {"conversation": _conv_to_dict(conv), "evicted_title": evicted_title}


@app.patch("/api/conversations/{conversation_id}")
def rename_conversation(
    conversation_id: str,
    body: ConversationRenameRequest,
    workspace_id: str = Depends(get_workspace),
):
    """Rename a conversation as user-edited (never overwritten by auto-titling)."""
    clean = (body.title or "").strip()
    if not clean:
        raise HTTPException(status_code=400, detail="Title cannot be empty")
    conv = get_repos().conversations.rename(workspace_id, conversation_id, clean, title_source="user")
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return {"conversation": _conv_to_dict(conv)}


@app.delete("/api/conversations/{conversation_id}")
def delete_conversation(conversation_id: str, workspace_id: str = Depends(get_workspace)):
    """Soft-delete a conversation (restorable during undo window)."""
    ok = get_repos().conversations.soft_delete(workspace_id, conversation_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return {"status": "deleted", "id": conversation_id}


@app.post("/api/conversations/{conversation_id}/restore")
def restore_conversation(conversation_id: str, workspace_id: str = Depends(get_workspace)):
    """Restore a soft-deleted conversation."""
    conv = get_repos().conversations.restore(workspace_id, conversation_id)
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return {"conversation": _conv_to_dict(conv)}


@app.get("/api/conversations/{conversation_id}/messages")
def get_conversation_messages(conversation_id: str, workspace_id: str = Depends(get_workspace)):
    """Return messages for a specific conversation."""
    repos = get_repos()
    conv = repos.conversations.get(workspace_id, conversation_id)
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return {
        "conversation": _conv_to_dict(conv),
        "messages": repos.chat.list_messages(workspace_id, conversation_id=conversation_id),
    }


class PersonalizationRequest(BaseModel):
    enabled: bool


def _build_suggestions_payload(
    workspace_id: str,
    conversation_id: Optional[str] = None,
    last_outcome: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    repos = get_repos()
    results = load_workspace_results(workspace_id)
    data_ver = get_workspace_data_version(workspace_id)
    latest_snap = repos.memory.get_latest_snapshot(workspace_id)
    ask_events = repos.memory.list_ask_events(workspace_id, limit=200)
    enabled = repos.memory.get_personalization_enabled(workspace_id)
    facts = invoice_suggestions.compute_workspace_facts(results, latest_snap)
    sugg = invoice_suggestions.compute_suggestions(
        facts=facts,
        ask_events=ask_events,
        current_conv_id=conversation_id,
        last_outcome=last_outcome,
        data_version=data_ver,
        personalization_enabled=enabled,
    )
    # Find last non-empty chat updated within 7 days
    continue_chat = None
    convs = repos.conversations.list_conversations(workspace_id)
    cutoff = datetime.now(timezone.utc).timestamp() - 7 * 86400
    for c in convs:
        if c.message_count > 0:
            try:
                t = datetime.fromisoformat(str(c.updated_at).replace("Z", "+00:00")).timestamp()
                if t >= cutoff:
                    continue_chat = _conv_to_dict(c)
                    break
            except Exception:
                continue_chat = _conv_to_dict(c)
                break
    return {
        "start_chips": sugg["start_chips"],
        "followups": sugg["followups"],
        "since_last_visit": sugg["since_last_visit"],
        "continue_chat": continue_chat,
        "personalization_enabled": enabled,
    }


@app.get("/api/suggestions")
def get_suggestions(
    conversation_id: Optional[str] = None,
    workspace_id: str = Depends(get_workspace),
):
    """Return deterministic start chips, follow-ups, since-last-visit delta, and continue-chat."""
    return _build_suggestions_payload(workspace_id, conversation_id=conversation_id)


@app.post("/api/chat/snapshot")
def record_chat_snapshot(workspace_id: str = Depends(get_workspace)):
    """Record a visit snapshot for 'Since your last visit' deltas."""
    repos = get_repos()
    results = load_workspace_results(workspace_id)
    data_ver = get_workspace_data_version(workspace_id)
    facts = invoice_suggestions.compute_workspace_facts(results)
    snap = repos.memory.record_visit_snapshot(
        workspace_id,
        data_ver,
        facts["total_count"],
        facts["needs_review_count"],
        facts["mismatch_count"],
    )
    return {"status": "ok", "snapshot": snap}


@app.get("/api/memory")
def get_usage_memory(workspace_id: str = Depends(get_workspace)):
    """Return transparency summary of what Arc remembers for this workspace."""
    return get_repos().memory.get_memory_summary(workspace_id)


@app.delete("/api/memory")
def clear_usage_memory(workspace_id: str = Depends(get_workspace)):
    """Delete ask_events and visit_snapshots for this workspace."""
    get_repos().memory.clear_memory(workspace_id)
    return {"status": "cleared"}


@app.patch("/api/memory/personalization")
def set_usage_personalization(
    body: PersonalizationRequest,
    workspace_id: str = Depends(get_workspace),
):
    """Toggle personalization on/off for this workspace."""
    enabled = get_repos().memory.set_personalization_enabled(workspace_id, body.enabled)
    return {"personalization_enabled": enabled}


@app.get("/api/chat/history")
def get_chat_history(workspace_id: str = Depends(get_workspace)):
    """Return persistent chat history for the active (most recently updated) conversation."""
    repos = get_repos()
    active = repos.conversations.get_active(workspace_id)
    msgs = repos.chat.list_messages(workspace_id, conversation_id=active.id if active else None)
    return {
        "workspace_hash": _ws_hash(workspace_id),
        "active_conversation_id": active.id if active else None,
        "messages": msgs,
    }


@app.delete("/api/chat/history")
def clear_chat_history(
    conversation_id: Optional[str] = None,
    workspace_id: str = Depends(get_workspace),
):
    """Clear chat history for the active/specified conversation or entire workspace."""
    repos = get_repos()
    if conversation_id:
        repos.chat.clear(workspace_id, conversation_id=conversation_id)
    else:
        repos.chat.clear(workspace_id)
    return {"status": "cleared"}


@app.get("/api/jobs")
def list_workspace_jobs(workspace_id: str = Depends(get_workspace)):
    """List extraction jobs for the current workspace (for UI polling)."""
    jobs = get_repos().jobs.list_jobs(workspace_id)
    return [
        {
            "id": j.id,
            "invoice_id": j.invoice_id,
            "status": j.status,
            "attempts": j.attempts,
            "last_error": j.last_error,
        }
        for j in jobs
    ]


@app.post("/api/jobs/{job_id}/retry")
def retry_workspace_job(job_id: str, workspace_id: str = Depends(get_workspace)):
    """Re-queue a failed extraction job."""
    repos = get_repos()
    job = repos.jobs.retry_failed(workspace_id, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Failed job not found")
    repos.invoices.set_status(workspace_id, job.invoice_id, "queued", None)
    return {"id": job.id, "invoice_id": job.invoice_id, "status": job.status}


def _client_ip_from_request(request: Optional[Request]) -> str:
    if request is None:
        return "local"
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _persist_chat_turn(
    workspace_id: str,
    conversation_id: Optional[str],
    question: str,
    res: dict[str, Any],
) -> tuple[Optional[str], list[dict[str, Any]]]:
    """Persist a completed user/assistant turn, auto-title new conversations, and record usage memory."""
    repos = get_repos()
    cid = conversation_id
    conv = repos.conversations.get(workspace_id, cid) if cid else repos.conversations.get_active(workspace_id)
    if conv is None:
        conv, _ = repos.conversations.create_or_reuse_empty(workspace_id)
    cid = conv.id
    repos.chat.append_message(workspace_id, {"role": "user", "content": question}, conversation_id=cid)
    repos.chat.append_message(
        workspace_id,
        {"role": "assistant", "content": res.get("answer", ""), "payload": res},
        conversation_id=cid,
    )
    if conv.title_source == "auto" and (conv.title == "New chat" or conv.message_count == 0):
        auto_title = invoice_chat.generate_conversation_title(question, res.get("tool_calls"))
        repos.conversations.rename(workspace_id, cid, auto_title, title_source="auto")

    # Record deterministic usage memory + 30m session snapshot
    data_ver = get_workspace_data_version(workspace_id)
    intent_key, params = invoice_suggestions.extract_intent(res.get("tool_calls"), question)
    prev_events = repos.memory.list_ask_events(workspace_id, limit=1)
    if prev_events:
        try:
            prev_ts = datetime.fromisoformat(str(prev_events[0]["asked_at"]).replace("Z", "+00:00"))
            if (datetime.now(timezone.utc) - prev_ts).total_seconds() > 1800:
                results_now = load_workspace_results(workspace_id)
                facts_now = invoice_suggestions.compute_workspace_facts(results_now)
                repos.memory.record_visit_snapshot(
                    workspace_id,
                    data_ver,
                    facts_now["total_count"],
                    facts_now["needs_review_count"],
                    facts_now["mismatch_count"],
                )
        except Exception:
            pass
    if not res.get("grounding_failed"):
        repos.memory.record_ask_event(workspace_id, cid, intent_key, params, data_ver)

    outcome_for_sugg = dict(res.get("outcome") or {})
    if intent_key in {"spend_summary", "audit"} and not outcome_for_sugg.get("kind"):
        outcome_for_sugg["kind"] = intent_key
    sugg = _build_suggestions_payload(workspace_id, conversation_id=cid, last_outcome=outcome_for_sugg or None)
    return cid, sugg["followups"]


@app.post("/api/chat")
def chat_with_invoices(
    body: ChatRequest,
    workspace_id: str = Depends(get_workspace),
    request: Request = None,
):
    """Answer AP analysis questions using deterministic analytics tools and RAG retrieval."""
    repos = get_repos()
    day = invoice_jobs.today_utc_str()
    ip_err = invoice_jobs.check_and_increment_ip_limit(_client_ip_from_request(request), "chat") if request is not None else None
    if ip_err:
        return {
            "kind": "error",
            "error_code": "rate_limited",
            "answer": ip_err,
            "tool_calls": [],
            "sources": [],
            "rows": [],
            "complete": False,
        }
    budget_err = invoice_jobs.check_global_gemini_budget()
    if budget_err:
        return {
            "kind": "error",
            "error_code": "rate_limited",
            "answer": budget_err,
            "tool_calls": [],
            "sources": [],
            "rows": [],
            "complete": False,
        }
    if repos.usage.get_count(day, f"ws:{workspace_id}", "chat") >= invoice_jobs.WORKSPACE_DAILY_CHAT_LIMIT:
        return {
            "kind": "error",
            "error_code": "rate_limited",
            "answer": "I've reached today's question limit for this workspace. Please try again tomorrow.",
            "tool_calls": [],
            "sources": [],
            "rows": [],
            "complete": False,
        }
    try:
        res = invoice_chat.ask_invoices(
            body.message,
            history=body.history,
            workspace_id=workspace_id,
            focus_doc_id=body.focus_doc_id,
        )
        repos.usage.increment(day, f"ws:{workspace_id}", "chat", 1)
        if res.get("kind") in {"answer", "greeting", "off_topic", "no_results"}:
            cid, followups = _persist_chat_turn(workspace_id, body.conversation_id, body.message, res)
            res["conversation_id"] = cid
            res["suggestions"] = followups
        return res
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception:
        return {
            "kind": "error",
            "error_code": "server_error",
            "answer": "I couldn't process your request right now. Please click Retry.",
            "tool_calls": [],
            "sources": [],
            "rows": [],
            "complete": False,
        }


@app.post("/api/chat/stream")
def chat_with_invoices_stream(
    body: ChatRequest,
    workspace_id: str = Depends(get_workspace),
    request: Request = None,
):
    """Stream Arc's response over SSE: status -> data (rows/report) -> delta -> final."""
    import queue as _queue

    repos = get_repos()
    day = invoice_jobs.today_utc_str()
    pre_err = (
        (invoice_jobs.check_and_increment_ip_limit(_client_ip_from_request(request), "chat") if request is not None else None)
        or invoice_jobs.check_global_gemini_budget()
        or (
            "I've reached today's question limit for this workspace. Please try again tomorrow."
            if repos.usage.get_count(day, f"ws:{workspace_id}", "chat") >= invoice_jobs.WORKSPACE_DAILY_CHAT_LIMIT
            else None
        )
    )
    if pre_err:
        def _err_gen():
            yield f"event: final\ndata: {json.dumps({'type': 'final', 'kind': 'error', 'error_code': 'rate_limited', 'answer': pre_err, 'complete': False, 'sources': [], 'tool_calls': []})}\n\n"
        return StreamingResponse(
            _err_gen(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    q_events: _queue.Queue[tuple[str, dict[str, Any]] | None] = _queue.Queue()
    buffered_final: dict[str, Any] = {}

    def _emit(ev: dict[str, Any]) -> None:
        ev_type = str(ev.get("type") or "message")
        if ev_type == "final":
            buffered_final.clear()
            buffered_final.update(ev)
            return
        q_events.put((ev_type, ev))

    def _worker() -> None:
        try:
            res = invoice_chat.ask_invoices(
                body.message,
                history=body.history,
                on_event=_emit,
                workspace_id=workspace_id,
                focus_doc_id=body.focus_doc_id,
            )
            repos.usage.increment(day, f"ws:{workspace_id}", "chat", 1)
            cid = body.conversation_id
            followups: list[dict[str, Any]] = []
            if res.get("kind") in {"answer", "greeting", "off_topic", "no_results"}:
                cid, followups = _persist_chat_turn(workspace_id, body.conversation_id, body.message, res)

            if buffered_final:
                buffered_final["conversation_id"] = cid
                buffered_final["suggestions"] = followups
                q_events.put(("final", buffered_final))
            elif res.get("kind") in {"empty_workspace", "no_valid_invoices", "indexing", "error"}:
                q_events.put((
                    "final",
                    {
                        "type": "final",
                        "kind": res.get("kind"),
                        "answer": res.get("answer", ""),
                        "complete": res.get("complete", True),
                        "outcome": res.get("outcome"),
                        "sources": res.get("sources") or [],
                        "tool_calls": res.get("tool_calls") or [],
                        "counts": res.get("counts"),
                        "done": res.get("done"),
                        "total": res.get("total"),
                        "error_code": res.get("error_code"),
                        "total_ms": res.get("total_ms"),
                        "conversation_id": cid,
                        "suggestions": followups,
                    },
                ))
        except ValueError as ve:
            q_events.put((
                "final",
                {
                    "type": "final",
                    "kind": "error",
                    "answer": str(ve),
                    "complete": False,
                    "sources": [],
                    "tool_calls": [],
                },
            ))
        except Exception:
            q_events.put((
                "final",
                {
                    "type": "final",
                    "kind": "error",
                    "answer": "I couldn't process your request right now. Please click Retry.",
                    "complete": False,
                    "sources": [],
                    "tool_calls": [],
                },
            ))
        finally:
            q_events.put(None)

    threading.Thread(target=_worker, daemon=True).start()

    def _gen():
        while True:
            item = q_events.get()
            if item is None:
                break
            ev_type, payload = item
            yield f"event: {ev_type}\ndata: {json.dumps(payload)}\n\n"

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _load_one_ws(
    workspace_id: str, invoice_id: str
) -> tuple[ExtractionResult, str, Optional[float], Optional[Path], Optional[Path]]:
    """Load a single invoice from Postgres or local files, raising 404 if missing."""
    if is_postgres_backend():
        rec = get_repos().invoices.get(workspace_id, invoice_id)
        if rec is None or not rec.extracted:
            raise HTTPException(status_code=404, detail="Invoice record not found")
        res = ExtractionResult(**rec.extracted)
        if not getattr(res, "document_id", None):
            res.document_id = rec.document_id
        src_path = Path(rec.file_name) if rec.file_name else None
        return res, rec.raw_text or "", None, None, src_path

    json_path = OUTPUT_DIR / f"{invoice_id}.json"
    if not json_path.exists():
        raise HTTPException(status_code=404, detail="Invoice record not found")
    data = json.loads(json_path.read_text(encoding="utf-8"))
    res = ExtractionResult(**data)
    mtime = json_path.stat().st_mtime if json_path.exists() else None
    src_path = find_sample_file(invoice_id)
    return res, "", mtime, json_path, src_path


def _save_one_ws(
    workspace_id: str,
    invoice_id: str,
    res: ExtractionResult,
    raw_text: str = "",
    json_path: Optional[Path] = None,
) -> None:
    """Persist an updated ExtractionResult to Postgres or local files."""
    if is_postgres_backend():
        get_repos().invoices.save_extracted(
            workspace_id,
            invoice_id,
            res.model_dump(mode="json"),
            raw_text=raw_text,
            status="ready",
        )
        return
    target = json_path or (OUTPUT_DIR / f"{invoice_id}.json")
    target.write_text(res.model_dump_json(indent=2), encoding="utf-8")


def _append_audit_ws(
    workspace_id: str,
    invoice_id: str,
    event_type: str,
    actor: str = "system",
    payload: Optional[dict[str, Any]] = None,
    ts: Optional[str] = None,
) -> dict[str, Any]:
    """Append an audit event to Postgres or local JSONL."""
    if is_postgres_backend():
        return get_repos().audit.append_event(
            workspace_id, invoice_id, event_type, actor=actor, payload=payload or {}, ts=ts
        )
    return append_event(invoice_id, event_type, actor=actor, payload=payload or {}, ts=ts)


def _revalidate_remaining_ws(
    workspace_id: str,
    exclude_id: Optional[str],
    only_if_has_dup: bool = True,
) -> None:
    """Re-evaluate duplicate flags across remaining active invoices after delete/reject/restore."""
    existing_index = _get_existing_invoices_index(exclude_id=exclude_id, workspace_id=workspace_id)
    if is_postgres_backend():
        repos = get_repos()
        for rec in repos.invoices.list_all(workspace_id):
            if exclude_id and rec.id == exclude_id:
                continue
            if not rec.extracted:
                continue
            try:
                o_res = ExtractionResult(**rec.extracted)
                if o_res.rejected:
                    continue
                has_dup = any(getattr(i, "check", None) == "duplicate_invoice" for i in o_res.validation_issues)
                if only_if_has_dup and not has_dup:
                    continue
                fresh = validate_invoice(
                    o_res.invoice,
                    existing_invoices=existing_index,
                    current_id=rec.id,
                    current_mtime=None,
                )
                if only_if_has_dup or len(fresh) != len(o_res.validation_issues):
                    o_res.validation_issues = fresh
                    o_res.needs_review = compute_needs_review(
                        fresh,
                        o_res.field_confidences,
                        o_res.human_reviewed,
                        invoice=o_res.invoice,
                    )
                    repos.invoices.save_extracted(
                        workspace_id,
                        rec.id,
                        o_res.model_dump(mode="json"),
                        raw_text=rec.raw_text or "",
                        status="ready",
                    )
            except Exception:
                pass
        return

    if not OUTPUT_DIR.exists():
        return
    for other_path in OUTPUT_DIR.glob("*.json"):
        if exclude_id and other_path.stem == exclude_id:
            continue
        try:
            o_data = json.loads(other_path.read_text(encoding="utf-8"))
            o_res = ExtractionResult(**o_data)
            if o_res.rejected:
                continue
            has_dup = any(getattr(i, "check", None) == "duplicate_invoice" for i in o_res.validation_issues)
            if only_if_has_dup and not has_dup:
                continue
            fresh = validate_invoice(
                o_res.invoice,
                existing_invoices=existing_index,
                current_id=other_path.stem,
                current_mtime=other_path.stat().st_mtime if other_path.exists() else None,
            )
            if only_if_has_dup or len(fresh) != len(o_res.validation_issues):
                o_res.validation_issues = fresh
                o_res.needs_review = compute_needs_review(
                    fresh,
                    o_res.field_confidences,
                    o_res.human_reviewed,
                    invoice=o_res.invoice,
                )
                other_path.write_text(o_res.model_dump_json(indent=2), encoding="utf-8")
        except Exception:
            pass


@app.get("/api/metrics")
def get_metrics(workspace_id: str = Depends(get_workspace)):
    """Returns top executive KPI statistics across all processed documents."""
    results = load_workspace_results(workspace_id)
    return compute_kpis(results)


@app.get("/api/invoices")
def list_invoices(
    filter_status: Optional[str] = None,
    search: Optional[str] = None,
    workspace_id: str = Depends(get_workspace),
):
    """
    Returns high-density queue items for the left pane master document list.
    Enables 1-click document selection without dropdown menus.
    """
    results = load_workspace_results(workspace_id)
    items = []

    for src_path, json_path, res in results:
        inv = res.invoice
        is_rejected = getattr(res, "rejected", False)
        rejection_reason = getattr(res, "rejection_reason", None)

        if is_rejected:
            status = "rejected"
        elif res.needs_review:
            status = "needs_review"
        elif res.human_reviewed:
            status = "approved"
        else:
            status = "auto_approved"

        if filter_status and isinstance(filter_status, str):
            fs = filter_status.lower()
            if fs == "needs_review" and (is_rejected or not res.needs_review):
                continue
            if fs == "approved" and (is_rejected or res.needs_review):
                continue
            if fs == "rejected" and not is_rejected:
                continue

        if search and isinstance(search, str):
            q = search.lower().strip()
            v_match = (inv.vendor_name or "").lower()
            n_match = (inv.invoice_number or "").lower()
            if q not in v_match and q not in n_match and q not in json_path.stem.lower():
                continue

        source_type = src_path.suffix.lower().replace(".", "") if src_path else "unknown"
        is_duplicate = False if is_rejected else any(getattr(i, "check", None) == "duplicate_invoice" for i in res.validation_issues)
        inv_date_str = inv.invoice_date.isoformat() if hasattr(inv.invoice_date, "isoformat") else (str(inv.invoice_date) if inv.invoice_date else None)

        fc_list = getattr(res, "field_confidences", []) or []
        low_conf = sum(
            1 for fc in fc_list
            if str(getattr(fc, "confidence", None) or (fc.get("confidence") if isinstance(fc, dict) else "")).lower() == "low"
        )
        med_conf = sum(
            1 for fc in fc_list
            if str(getattr(fc, "confidence", None) or (fc.get("confidence") if isinstance(fc, dict) else "")).lower() == "medium"
        )

        b_gstin = getattr(inv, "buyer_gstin", None) or getattr(inv, "customer_gstin", None)
        pos = getattr(inv, "place_of_supply", None)
        gl_cat = getattr(inv, "gl_category", None) or "Other"
        gst_check_status = compute_gst_check(inv)

        items.append({
            "id": json_path.stem,
            "document_id": getattr(res, "document_id", None) or f"DOC-{json_path.stem}",
            "vendor_name": inv.vendor_name or "Unknown Vendor",
            "invoice_number": inv.invoice_number or "—",
            "invoice_date": inv_date_str,
            "raw_invoice_date": getattr(inv, "raw_invoice_date", None),
            "imported_at": getattr(res, "imported_at", None),
            "currency": (inv.currency or "INR").upper(),
            "total": inv.total or 0.0,
            "discount": getattr(inv, "discount", 0.0) or 0.0,
            "rounding_or_fees": getattr(inv, "rounding_or_fees", 0.0) or 0.0,
            "gl_category": gl_cat,
            "buyer_gstin": b_gstin,
            "place_of_supply": pos,
            "gst_check": gst_check_status,
            "status": status,
            "needs_review": res.needs_review,
            "human_reviewed": res.human_reviewed,
            "rejected": is_rejected,
            "rejection_reason": rejection_reason,
            "issues_count": len(res.validation_issues),
            "low_confidence_count": low_conf,
            "medium_confidence_count": med_conf,
            "vendor_gstin": getattr(inv, "vendor_gstin", None),
            "customer_gstin": getattr(inv, "customer_gstin", None),
            "source_type": source_type,
            "is_duplicate": is_duplicate,
        })

    return items


def _get_existing_invoices_index(
    exclude_id: str | None = None,
    workspace_id: str = "default",
) -> list[dict]:
    """Index existing invoices for cross-document duplicate detection (excluding rejected)."""
    index = []
    if is_postgres_backend():
        for rec in get_repos().invoices.list_all(workspace_id):
            if exclude_id and rec.id == exclude_id:
                continue
            if not rec.extracted or rec.extracted.get("rejected", False):
                continue
            inv = rec.extracted.get("invoice", {})
            index.append({
                "id": rec.id,
                "source_file": rec.file_name or rec.id,
                "vendor_name": inv.get("vendor_name"),
                "invoice_number": inv.get("invoice_number"),
                "total": inv.get("total"),
                "human_reviewed": rec.extracted.get("human_reviewed", False),
                "mtime": 0.0,
            })
        return index

    if not OUTPUT_DIR.exists():
        return index
    for p in OUTPUT_DIR.glob("*.json"):
        if exclude_id and p.stem == exclude_id:
            continue
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            if d.get("rejected", False):
                continue  # Rejected invoices must not cause duplicate collisions
            inv = d.get("invoice", {})
            src = find_sample_file(p.stem)
            mtime = p.stat().st_mtime if p.exists() else 0.0
            index.append({
                "id": p.stem,
                "source_file": src.name if src else p.stem,
                "vendor_name": inv.get("vendor_name"),
                "invoice_number": inv.get("invoice_number"),
                "total": inv.get("total"),
                "human_reviewed": d.get("human_reviewed", False),
                "mtime": mtime,
            })
        except Exception:
            pass
    return index


@app.get("/api/invoices/{invoice_id}")
def get_invoice_detail(invoice_id: str, workspace_id: str = Depends(get_workspace)):
    """
    Returns full invoice data, rendered page counts, and translated
    plain-English humanized issue cards.
    """
    res, raw_text, current_mtime, json_path, src_path = _load_one_ws(workspace_id, invoice_id)
    inv = res.invoice

    # Dynamic re-validation if not human-reviewed and not rejected (files mode; Postgres writes already validate)
    if not is_postgres_backend() and not res.human_reviewed and not getattr(res, "rejected", False):
        existing_index = _get_existing_invoices_index(exclude_id=invoice_id, workspace_id=workspace_id)
        fresh_issues = validate_invoice(
            inv,
            existing_invoices=existing_index,
            current_id=invoice_id,
            current_mtime=current_mtime,
        )
        fresh_needs_review = compute_needs_review(
            fresh_issues,
            res.field_confidences,
            res.human_reviewed,
            invoice=inv,
        )
        if fresh_needs_review != res.needs_review or len(fresh_issues) != len(res.validation_issues):
            res.validation_issues = fresh_issues
            res.needs_review = fresh_needs_review
            try:
                _save_one_ws(workspace_id, invoice_id, res, raw_text=raw_text, json_path=json_path)
            except Exception:
                pass

    # 1. Translate validation issues into plain-English human guidance
    humanized_issues = [humanize_issue(issue, inv) for issue in res.validation_issues]

    # 2. Translate low-confidence warnings
    confidence_notes = [
        humanize_confidence_warning(fc)
        for fc in res.field_confidences
        if str(getattr(fc, "confidence", "")).lower() == "low"
    ]

    # 3. Detect document preview metadata
    source_type = "unknown"
    pages_count = 0
    email_text = None

    if src_path:
        ext = src_path.suffix.lower()
        if is_postgres_backend():
            blob = get_repos().blobs.get(workspace_id, invoice_id)
            if ext == ".pdf":
                source_type = "pdf"
                if blob:
                    try:
                        doc = fitz.open(stream=blob, filetype="pdf")
                        pages_count = len(doc)
                        doc.close()
                    except Exception:
                        pages_count = 1
                else:
                    pages_count = 1
            elif ext == ".eml":
                source_type = "eml"
                email_text = blob.decode("utf-8", errors="replace") if blob else ""
            else:
                source_type = "image"
                pages_count = 1
        elif ext == ".pdf":
            source_type = "pdf"
            try:
                doc = fitz.open(src_path)
                pages_count = len(doc)
                doc.close()
            except Exception:
                pages_count = 1
        elif ext == ".eml":
            source_type = "eml"
            try:
                email_text = parse_eml_text(src_path)
            except Exception as e:
                email_text = f"Error reading email: {e}"
        else:
            source_type = "image"
            pages_count = 1

    return {
        "id": invoice_id,
        "document_id": getattr(res, "document_id", None) or f"DOC-{invoice_id}",
        "source_file": src_path.name if src_path else None,
        "source_type": source_type,
        "pages_count": pages_count,
        "email_text": email_text,
        "invoice": inv.model_dump(),
        "gst_check": compute_gst_check(inv),
        "needs_review": res.needs_review,
        "human_reviewed": res.human_reviewed,
        "rejected": getattr(res, "rejected", False),
        "rejection_reason": getattr(res, "rejection_reason", None),
        "rejected_at": getattr(res, "rejected_at", None),
        "imported_at": getattr(res, "imported_at", None),
        "model_used": res.model_used,
        "validation_issues": [i.model_dump() for i in res.validation_issues],
        "humanized_issues": humanized_issues,
        "confidence_notes": confidence_notes,
        "field_confidences": [fc.model_dump() for fc in res.field_confidences],
    }


# Single-process concurrency guards for bulk uploads (for multi-worker deployments, use a file lock or external store)
_upload_lock = threading.Lock()
_reserved_stems: set[str] = set()
_reserved_doc_nums: set[int] = set()
_MAX_CONCURRENT_EXTRACTIONS = max(1, int(os.environ.get("MAX_CONCURRENT_EXTRACTIONS", "2")))
_gemini_semaphore = threading.BoundedSemaphore(value=_MAX_CONCURRENT_EXTRACTIONS)


def _max_existing_doc_num() -> int:
    """Scan OUTPUT_DIR for the highest DOC-XXXX numeric suffix on disk."""
    max_num = 0
    if not OUTPUT_DIR.exists():
        return 0
    for p in OUTPUT_DIR.glob("*.json"):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            doc_id = str(data.get("document_id") or "")
            m = re.match(r"^DOC-(\d+)$", doc_id)
            if m:
                max_num = max(max_num, int(m.group(1)))
        except Exception:
            continue
    return max_num


def _reserve_upload_slot(base_stem: str, ext: str) -> tuple[str, Path, str, int]:
    """
    Atomically reserve a unique file stem and DOC-XXXX ID under _upload_lock.
    Prevents filename or DOC-XXXX collisions across concurrent uploads.
    """
    with _upload_lock:
        SAMPLES_DIR.mkdir(parents=True, exist_ok=True)
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

        target_stem = base_stem
        target_sample_path = SAMPLES_DIR / f"{target_stem}{ext}"
        counter = 1
        while (
            target_stem in _reserved_stems
            or target_sample_path.exists()
            or (OUTPUT_DIR / f"{target_stem}.json").exists()
        ):
            target_stem = f"{base_stem}_{counter}"
            target_sample_path = SAMPLES_DIR / f"{target_stem}{ext}"
            counter += 1

        _reserved_stems.add(target_stem)

        max_disk = _max_existing_doc_num()
        seq_file = OUTPUT_DIR / ".doc_seq"
        max_seq = 0
        if seq_file.exists():
            try:
                max_seq = int(seq_file.read_text(encoding="utf-8").strip() or "0")
            except Exception:
                max_seq = 0
        max_reserved = max(_reserved_doc_nums) if _reserved_doc_nums else 0
        next_num = max(max_disk, max_seq, max_reserved) + 1
        _reserved_doc_nums.add(next_num)
        try:
            seq_file.write_text(str(next_num), encoding="utf-8")
        except Exception:
            pass
        doc_id = f"DOC-{next_num:04d}"

        return target_stem, target_sample_path, doc_id, next_num


def _release_upload_slot(target_stem: str, doc_num: int) -> None:
    """Release in-memory reservations once a file is persisted or aborted."""
    with _upload_lock:
        _reserved_stems.discard(target_stem)
        _reserved_doc_nums.discard(doc_num)


@app.post("/api/invoices/upload")
def upload_invoice(
    file: UploadFile = File(...),
    workspace_id: str = Depends(get_workspace),
    response: Response = None,
    request: Request = None,
):
    """
    Accepts an uploaded invoice file (.pdf, .png, .jpg, .jpeg, .webp, .eml).
    In async/postgres mode: validates limits, checks content_hash idempotency, stores blob,
    creates queued invoice row, enqueues durable job, and returns HTTP 202.
    In sync/files mode: runs synchronous extraction and returns the audited invoice.
    """
    if request is not None:
        ip_err = invoice_jobs.check_and_increment_ip_limit(_client_ip_from_request(request), "upload")
        if ip_err:
            raise HTTPException(status_code=429, detail=ip_err)

    if _is_async_extraction():
        try:
            orig_name = Path(file.filename or "upload.pdf").name
            ext = Path(orig_name).suffix.lower()
            if ext not in {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".eml"}:
                raise HTTPException(status_code=400, detail=f"Unsupported file type '{ext}'.")
            raw_bytes = file.file.read()
            if not raw_bytes:
                raise HTTPException(status_code=400, detail="Uploaded file is empty.")

            limit_err = invoice_jobs.check_upload_limits(workspace_id, len(raw_bytes), orig_name, raw_bytes)
            if limit_err:
                raise HTTPException(status_code=413, detail=limit_err)

            repos = get_repos()
            c_hash = invoice_jobs.sha256_bytes(raw_bytes)
            existing = repos.invoices.find_by_content_hash(workspace_id, c_hash)
            if existing is not None:
                ext_data = existing.extracted or {}
                ext_inv = ext_data.get("invoice") if isinstance(ext_data, dict) else {}
                return {
                    "id": existing.id,
                    "document_id": existing.document_id,
                    "status": existing.status,
                    "vendor_name": (ext_inv or {}).get("vendor_name"),
                    "rejected": bool(ext_data.get("rejected", False)) if isinstance(ext_data, dict) else False,
                    "duplicate_of_hash": True,
                }

            doc_seq = repos.invoices.allocate_doc_seq(workspace_id)
            inv_id = f"inv_{doc_seq}_{c_hash[:8]}"
            mime = file.content_type or "application/pdf"
            rec = repos.invoices.create_queued(workspace_id, inv_id, doc_seq, c_hash, orig_name, mime)
            repos.blobs.put(workspace_id, inv_id, raw_bytes, file_name=orig_name)
            job = repos.jobs.enqueue(workspace_id, inv_id)
            if response is not None:
                response.status_code = 202
            return {
                "id": rec.id,
                "document_id": rec.document_id,
                "status": "queued",
                "job_id": job.id,
            }
        except HTTPException:
            raise
        except Exception as exc:
            import traceback
            traceback.print_exc()
            raise HTTPException(status_code=500, detail=f"Upload failed: {type(exc).__name__}: {exc}")

    target_stem: Optional[str] = None
    target_sample_path: Optional[Path] = None
    doc_num: Optional[int] = None
    persisted = False

    try:
        if not file.filename:
            raise HTTPException(status_code=400, detail="File name is missing")

        filename = Path(file.filename).name
        ext = Path(filename).suffix.lower()
        allowed_exts = {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".eml"}
        if ext not in allowed_exts:
            raise HTTPException(
                status_code=400,
                detail=f"Unsupported file type '{ext}'. Allowed: PDF, PNG, JPG, WEBP, EML.",
            )

        contents = file.file.read()
        if not contents:
            raise HTTPException(status_code=400, detail="Uploaded file is empty (0 bytes).")

        base_stem = Path(filename).stem
        target_stem, target_sample_path, doc_id, doc_num = _reserve_upload_slot(base_stem, ext)
        target_sample_path.write_bytes(contents)

        # 1. Ingest file into normalized format
        try:
            ingested = ingest_file(target_sample_path)
        except Exception as e:
            print(f"[Upload Error] Ingest failed for {filename}: {e}")
            raise HTTPException(status_code=422, detail=f"Could not read this file: {e}")

        # 2. Extract structured fields with Gemini (bounded by semaphore)
        try:
            with _gemini_semaphore:
                extraction_result = extract_invoice(ingested)
            if not extraction_result:
                raise HTTPException(
                    status_code=422,
                    detail="Could not read structured invoice fields from this file.",
                )
        except HTTPException:
            raise
        except RateLimitError:
            return JSONResponse(
                status_code=429,
                content={"error": "rate_limited", "retry_after": 15},
                headers={"Retry-After": "15"},
            )
        except Exception as e:
            if "429" in str(e) or "resource_exhausted" in str(e).lower():
                return JSONResponse(
                    status_code=429,
                    content={"error": "rate_limited", "retry_after": 15},
                    headers={"Retry-After": "15"},
                )
            print(f"[Upload Error] Extraction failed for {filename}: {e}")
            raise HTTPException(status_code=500, detail=f"Extraction failed: {e}")

        # 3. Atomic duplicate check, validation, and persistence under _upload_lock
        try:
            with _upload_lock:
                extraction_result.document_id = doc_id
                existing_index = _get_existing_invoices_index(exclude_id=target_stem)
                issues, rule_results = validate_invoice_detailed(
                    extraction_result.invoice,
                    existing_invoices=existing_index,
                    current_id=target_stem,
                    current_mtime=time.time(),
                )
                extraction_result.validation_issues = issues
                extraction_result.human_reviewed = False
                extraction_result.needs_review = compute_needs_review(
                    extraction_result.validation_issues,
                    extraction_result.field_confidences,
                    extraction_result.human_reviewed,
                    invoice=extraction_result.invoice,
                )
                if not extraction_result.imported_at:
                    extraction_result.imported_at = datetime.now(timezone.utc).isoformat()

                OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
                json_path = OUTPUT_DIR / f"{target_stem}.json"
                json_path.write_text(extraction_result.model_dump_json(indent=2), encoding="utf-8")
                persisted = True

            # 4. Record immutable audit events
            try:
                append_event(
                    target_stem,
                    "received",
                    actor="system",
                    payload={"source_file": filename},
                    ts=extraction_result.imported_at,
                )
                append_event(
                    target_stem,
                    "extracted",
                    actor="system",
                    payload={"model_used": extraction_result.model_used},
                    ts=extraction_result.imported_at,
                )
                append_event(
                    target_stem,
                    "validated",
                    actor="system",
                    payload={"rules": rule_results, "issues_count": len(issues)},
                    ts=extraction_result.imported_at,
                )
            except Exception as audit_err:
                print(f"[Upload Warning] Audit event logging failed: {audit_err}")

            invalidate_results_cache()
            _rebuild_rag_index_safe()
            return get_invoice_detail(target_stem)
        except HTTPException:
            raise
        except Exception as e:
            print(f"[Upload Error] Validation/Save failed: {e}")
            raise HTTPException(status_code=500, detail=f"Post-processing failed: {e}")

    except HTTPException:
        raise
    except Exception as e:
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Server error: {e}")
    finally:
        if not persisted and target_sample_path is not None and target_sample_path.exists():
            try:
                target_sample_path.unlink()
            except Exception:
                pass
        if target_stem is not None and doc_num is not None:
            _release_upload_slot(target_stem, doc_num)


class RejectRequest(BaseModel):
    reason: Optional[str] = None


@app.delete("/api/invoices/{invoice_id}")
def delete_invoice(invoice_id: str, workspace_id: str = Depends(get_workspace)):
    """
    Permanently deletes an imported invoice's extracted JSON, source file, and audit log,
    and re-evaluates remaining active documents so stale duplicate flags clear.
    """
    if is_postgres_backend():
        repos = get_repos()
        repos.blobs.delete(workspace_id, invoice_id)
        deleted = repos.invoices.delete(workspace_id, invoice_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Invoice record not found")
        _evict_preview_cache(workspace_id, invoice_id)
        _revalidate_remaining_ws(workspace_id, exclude_id=invoice_id, only_if_has_dup=True)
        return {"status": "deleted", "id": invoice_id}

    with _upload_lock:
        json_path = OUTPUT_DIR / f"{invoice_id}.json"
        if not json_path.exists():
            raise HTTPException(status_code=404, detail="Invoice record not found")

        json_path.unlink(missing_ok=True)
        for ext in (".pdf", ".png", ".jpg", ".jpeg", ".webp", ".eml"):
            candidate = SAMPLES_DIR / f"{invoice_id}{ext}"
            if candidate.exists():
                candidate.unlink(missing_ok=True)

        audit_path = _get_audit_dir() / f"{invoice_id}.jsonl"
        if audit_path.exists():
            audit_path.unlink(missing_ok=True)

    _revalidate_remaining_ws(workspace_id, exclude_id=invoice_id, only_if_has_dup=True)
    invalidate_results_cache()
    invoice_rag.invalidate_raw_text_cache(OUTPUT_DIR / f"{invoice_id}.json")
    _rebuild_rag_index_safe()
    return {"status": "deleted", "id": invoice_id}


@app.post("/api/invoices/{invoice_id}/reject")
def reject_invoice(
    invoice_id: str,
    body: RejectRequest = RejectRequest(),
    workspace_id: str = Depends(get_workspace),
):
    """
    Marks an invoice as rejected with an optional audit reason, removing it from
    active review and moving it to the Rejected tab. Also clears duplicate flags on
    both this invoice and surviving active copies.
    """
    from datetime import datetime, timezone

    res, raw_text, _, json_path, _ = _load_one_ws(workspace_id, invoice_id)
    res.rejected = True

    # Enforce non-empty rejection reason
    rej_reason = (body.reason or "").strip()
    if not rej_reason:
        if any(getattr(i, "check", None) == "duplicate_invoice" for i in res.validation_issues):
            rej_reason = "Duplicate invoice"
        else:
            rej_reason = "Rejected during review"
    res.rejection_reason = rej_reason
    res.rejected_at = datetime.now(timezone.utc).isoformat()
    res.needs_review = False
    res.human_reviewed = False
    # Clear duplicate_invoice issues from this rejected document
    res.validation_issues = [i for i in res.validation_issues if getattr(i, "check", None) != "duplicate_invoice"]
    _save_one_ws(workspace_id, invoice_id, res, raw_text=raw_text, json_path=json_path)

    # Record immutable audit event
    try:
        _append_audit_ws(
            workspace_id,
            invoice_id,
            "rejected",
            actor="local user",
            payload={"reason": res.rejection_reason},
            ts=res.rejected_at,
        )
    except Exception as e:
        print(f"[Audit Warning] Failed to log reject event: {e}")

    _revalidate_remaining_ws(workspace_id, exclude_id=invoice_id, only_if_has_dup=True)

    if not is_postgres_backend():
        invalidate_results_cache()
        _rebuild_rag_index_safe()
    return get_invoice_detail(invoice_id, workspace_id=workspace_id)


@app.post("/api/invoices/{invoice_id}/restore")
def restore_invoice(invoice_id: str, workspace_id: str = Depends(get_workspace)):
    """
    Restores a rejected invoice back to the active review queue and re-evaluates validation.
    """
    res, raw_text, current_mtime, json_path, _ = _load_one_ws(workspace_id, invoice_id)
    res.rejected = False
    res.rejection_reason = None
    res.rejected_at = None
    res.human_reviewed = False

    existing_index = _get_existing_invoices_index(exclude_id=invoice_id, workspace_id=workspace_id)
    fresh_issues, fresh_rules = validate_invoice_detailed(
        res.invoice,
        existing_invoices=existing_index,
        current_id=invoice_id,
        current_mtime=current_mtime,
    )
    res.validation_issues = fresh_issues
    res.needs_review = compute_needs_review(
        fresh_issues,
        res.field_confidences,
        res.human_reviewed,
        invoice=res.invoice,
    )
    _save_one_ws(workspace_id, invoice_id, res, raw_text=raw_text, json_path=json_path)

    # Record immutable audit events
    try:
        _append_audit_ws(workspace_id, invoice_id, "restored", actor="local user", payload={})
        _append_audit_ws(
            workspace_id,
            invoice_id,
            "validated",
            actor="system",
            payload={"rules": fresh_rules, "issues_count": len(fresh_issues)},
        )
    except Exception as e:
        print(f"[Audit Warning] Failed to log restore event: {e}")

    _revalidate_remaining_ws(workspace_id, exclude_id=invoice_id, only_if_has_dup=False)

    if not is_postgres_backend():
        invalidate_results_cache()
        _rebuild_rag_index_safe()
    return get_invoice_detail(invoice_id, workspace_id=workspace_id)


@app.post("/api/invoices/{invoice_id}")
def update_invoice(
    invoice_id: str,
    payload: dict[str, Any],
    workspace_id: str = Depends(get_workspace),
):
    """
    Persists reviewer corrections, re-validates with deterministic rules,
    and returns the freshly audited record.
    """
    result, raw_text, current_mtime, json_path, _ = _load_one_ws(workspace_id, invoice_id)

    force_approve = payload.pop("__approve", False)
    confirmed_fields = payload.pop("confirmed_fields", [])
    if isinstance(confirmed_fields, list):
        confirmed_fields_set = set(confirmed_fields)
    else:
        confirmed_fields_set = set()

    old_inv = result.invoice

    # Reconstruct updated Invoice
    updated_inv = Invoice(**payload)
    result.invoice = updated_inv

    # Resolve low-confidence flags for fields that were edited or explicitly confirmed
    edited_fields: list[str] = []
    confirmed_logged: list[str] = []
    cleared_field_records: list[dict[str, Any]] = []
    for fc in result.field_confidences:
        if str(getattr(fc, "confidence", "")).lower() == "low":
            f_name = fc.field
            orig_conf = str(getattr(fc, "confidence", "")).lower()
            old_val = getattr(old_inv, f_name, None)
            old_str = old_val.isoformat() if hasattr(old_val, "isoformat") else (str(old_val) if old_val is not None else "")
            if f_name in confirmed_fields_set:
                fc.confidence = "high"
                fc.reason = "Confirmed by reviewer"
                confirmed_logged.append(f_name)
                cleared_field_records.append({
                    "name": f_name,
                    "action": "confirmed",
                    "before": old_str,
                    "after": old_str,
                    "confidence": orig_conf,
                })
            else:
                new_val = payload.get(f_name, None)
                new_str = new_val.isoformat() if hasattr(new_val, "isoformat") else (str(new_val) if new_val is not None else "")
                # If field value was changed, mark as corrected
                if str(old_val or "").strip() != str(new_val or "").strip():
                    fc.confidence = "high"
                    fc.reason = "Corrected by reviewer"
                    edited_fields.append(f_name)
                    cleared_field_records.append({
                        "name": f_name,
                        "action": "corrected",
                        "before": old_str,
                        "after": new_str,
                        "confidence": orig_conf,
                    })

    # human_reviewed becomes true only when no gating low-confidence flags remain
    has_remaining_gating = any(
        str(getattr(fc, "confidence", "")).lower() == "low" and fc.field in GATING_CONFIDENCE_FIELDS
        for fc in result.field_confidences
    )
    result.human_reviewed = not has_remaining_gating

    existing_index = _get_existing_invoices_index(exclude_id=invoice_id, workspace_id=workspace_id)
    if is_postgres_backend():
        fresh_issues = validate_invoice(
            result.invoice,
            existing_invoices=existing_index,
            current_id=invoice_id,
            current_mtime=None,
        )
        result.validation_issues = fresh_issues
        result.needs_review = compute_needs_review(
            fresh_issues,
            result.field_confidences,
            result.human_reviewed,
            invoice=result.invoice,
        )
        saved_result = result
        _save_one_ws(workspace_id, invoice_id, saved_result, raw_text=raw_text)
    else:
        saved_result = save_correction(json_path, result, existing_invoices=existing_index)

    if force_approve:
        saved_result.rejected = False
        saved_result.rejection_reason = None
        saved_result.rejected_at = None
        saved_result.needs_review = False
        saved_result.human_reviewed = True
        _save_one_ws(workspace_id, invoice_id, saved_result, raw_text=raw_text, json_path=json_path)
        try:
            _append_audit_ws(
                workspace_id,
                invoice_id,
                "approved",
                actor="local user",
                payload={},
            )
        except Exception as e:
            print(f"[Audit Warning] Failed to log approve event: {e}")
    else:
        # Audit event for cleared confidence flags if any were edited or confirmed
        if edited_fields or confirmed_logged:
            try:
                _append_audit_ws(
                    workspace_id,
                    invoice_id,
                    "confidence_cleared",
                    actor="local user",
                    payload={
                        "fields": cleared_field_records,
                        "edited_fields": edited_fields,
                        "confirmed_fields": confirmed_logged,
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                    },
                )
            except Exception as e:
                print(f"[Audit Warning] Failed to log confidence_cleared event: {e}")

        try:
            _, update_rules = validate_invoice_detailed(
                saved_result.invoice,
                existing_invoices=existing_index,
                current_id=invoice_id,
            )
            _append_audit_ws(
                workspace_id,
                invoice_id,
                "validated",
                actor="system",
                payload={"rules": update_rules, "issues_count": len(saved_result.validation_issues)},
            )
        except Exception as e:
            print(f"[Audit Warning] Failed to log update validated event: {e}")

    if not is_postgres_backend():
        invalidate_results_cache()
    humanized_issues = [humanize_issue(i, saved_result.invoice) for i in saved_result.validation_issues]
    confidence_notes = [
        humanize_confidence_warning(fc)
        for fc in saved_result.field_confidences
        if str(getattr(fc, "confidence", "")).lower() == "low"
    ]

    return {
        "status": "success",
        "needs_review": saved_result.needs_review,
        "human_reviewed": saved_result.human_reviewed,
        "invoice": saved_result.invoice.model_dump(),
        "field_confidences": [fc.model_dump() for fc in saved_result.field_confidences],
        "confidence_notes": confidence_notes,
        "humanized_issues": humanized_issues,
    }


@app.get("/api/invoices/{invoice_id}/events")
def get_invoice_events(invoice_id: str, workspace_id: str = Depends(get_workspace)):
    """
    Returns the immutable audit event log for the invoice sorted by ts ascending.
    """
    if is_postgres_backend():
        rec = get_repos().invoices.get(workspace_id, invoice_id)
        if rec is None:
            raise HTTPException(status_code=404, detail="Invoice record not found")
        return get_repos().audit.get_events(workspace_id, invoice_id)

    json_path = OUTPUT_DIR / f"{invoice_id}.json"
    if not json_path.exists():
        raise HTTPException(status_code=404, detail="Invoice record not found")
    return get_events(invoice_id)


class NoteRequest(BaseModel):
    text: str


@app.post("/api/invoices/{invoice_id}/notes")
def add_invoice_note(
    invoice_id: str,
    body: NoteRequest,
    workspace_id: str = Depends(get_workspace),
):
    """
    Appends an immutable audit note event to the invoice's audit log.
    Trims whitespace, rejects empty notes, caps length at 2000 chars.
    """
    text = (body.text or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="Note text cannot be empty.")
    if len(text) > 2000:
        raise HTTPException(status_code=400, detail="Note text cannot exceed 2000 characters.")

    if is_postgres_backend():
        rec = get_repos().invoices.get(workspace_id, invoice_id)
        if rec is None:
            raise HTTPException(status_code=404, detail="Invoice record not found")
        return get_repos().audit.append_event(
            workspace_id, invoice_id, "note_added", actor="local user", payload={"text": text}
        )

    json_path = OUTPUT_DIR / f"{invoice_id}.json"
    if not json_path.exists():
        raise HTTPException(status_code=404, detail="Invoice record not found")

    event = append_event(
        invoice_id=invoice_id,
        event_type="note_added",
        actor="local user",
        payload={"text": text},
    )
    return event


_PREVIEW_CACHE_LOCK = threading.Lock()
_PREVIEW_CACHE: OrderedDict[tuple[str, str, int], tuple[bytes, str]] = OrderedDict()
_PREVIEW_CACHE_MAX = 16


def _evict_preview_cache(workspace_id: str, invoice_id: str) -> None:
    with _PREVIEW_CACHE_LOCK:
        for k in [k for k in _PREVIEW_CACHE if k[0] == workspace_id and k[1] == invoice_id]:
            _PREVIEW_CACHE.pop(k, None)


@app.get("/api/invoices/{invoice_id}/preview")
def get_invoice_preview(
    invoice_id: str,
    page: int = Query(0, ge=0, description="Page index (0-based) for multi-page PDFs"),
    workspace_id: str = Depends(get_workspace),
):
    """
    Renders high-res PDF pages on-the-fly or streams raw image files.
    """
    cache_headers = {"Cache-Control": "private, max-age=3600"}

    if is_postgres_backend():
        cache_key = (workspace_id, invoice_id, page)
        with _PREVIEW_CACHE_LOCK:
            cached = _PREVIEW_CACHE.get(cache_key)
            if cached is not None:
                _PREVIEW_CACHE.move_to_end(cache_key)
                return Response(content=cached[0], media_type=cached[1], headers=cache_headers)

        repos = get_repos()
        rec = repos.invoices.get(workspace_id, invoice_id)
        blob = repos.blobs.get(workspace_id, invoice_id)
        if rec is None or blob is None:
            raise HTTPException(status_code=404, detail="Source document not found")
        ext = Path(rec.file_name or "doc.pdf").suffix.lower()
        if ext == ".pdf":
            try:
                doc = fitz.open(stream=blob, filetype="pdf")
                if page >= len(doc):
                    doc.close()
                    raise HTTPException(status_code=400, detail="Page index out of bounds")
                pdf_page = doc[page]
                pix = pdf_page.get_pixmap(matrix=fitz.Matrix(150 / 72, 150 / 72))
                png_bytes = pix.tobytes("png")
                doc.close()
                with _PREVIEW_CACHE_LOCK:
                    _PREVIEW_CACHE[cache_key] = (png_bytes, "image/png")
                    if len(_PREVIEW_CACHE) > _PREVIEW_CACHE_MAX:
                        _PREVIEW_CACHE.popitem(last=False)
                return Response(content=png_bytes, media_type="image/png", headers=cache_headers)
            except HTTPException:
                raise
            except Exception as e:
                raise HTTPException(status_code=500, detail=f"Failed to render PDF page: {e}")
        elif ext in {".png", ".jpg", ".jpeg", ".webp"}:
            media_type = "image/png" if ext == ".png" else ("image/webp" if ext == ".webp" else "image/jpeg")
            with _PREVIEW_CACHE_LOCK:
                _PREVIEW_CACHE[cache_key] = (blob, media_type)
                if len(_PREVIEW_CACHE) > _PREVIEW_CACHE_MAX:
                    _PREVIEW_CACHE.popitem(last=False)
            return Response(content=blob, media_type=media_type, headers=cache_headers)
        else:
            raise HTTPException(status_code=400, detail="Preview not available as image for this document type")

    src_path = find_sample_file(invoice_id)
    if not src_path or not src_path.exists():
        raise HTTPException(status_code=404, detail="Source document not found on disk")

    ext = src_path.suffix.lower()

    if ext == ".pdf":
        try:
            doc = fitz.open(src_path)
            if page >= len(doc):
                doc.close()
                raise HTTPException(status_code=400, detail="Page index out of bounds")

            pdf_page = doc[page]
            pix = pdf_page.get_pixmap(matrix=fitz.Matrix(200 / 72, 200 / 72))
            png_bytes = pix.tobytes("png")
            doc.close()
            return Response(content=png_bytes, media_type="image/png")
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Failed to render PDF page: {e}")

    elif ext in {".png", ".jpg", ".jpeg", ".webp"}:
        media_type = "image/png" if ext == ".png" else "image/jpeg"
        return FileResponse(src_path, media_type=media_type)

    else:
        raise HTTPException(status_code=400, detail="Preview not available as image for this document type")


@app.get("/api/export")
def download_export(workspace_id: str = Depends(get_workspace)):
    """Generates and streams the 2-sheet batch accounting ZIP export."""
    results = load_workspace_results(workspace_id)
    if not results:
        raise HTTPException(status_code=400, detail="No extracted records to export")

    zip_bytes = generate_export_zip(results)
    return Response(
        content=zip_bytes,
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="invoices_batch_export.zip"'},
    )


class ExportExcelRequest(BaseModel):
    ids: Optional[list[str]] = None
    search: Optional[str] = None
    filters: Optional[dict[str, Any]] = None


@app.post("/api/export/excel")
def export_excel(
    req: Optional[ExportExcelRequest] = None,
    workspace_id: str = Depends(get_workspace),
):
    """
    Generates and streams the structured Microsoft Excel (.xlsx) accounting workbook.
    Accepts an optional list of invoice IDs to export in client-specified order.
    Validates IDs, removes duplicates, and logs an append-only audit event per exported document.
    """
    results = load_workspace_results(workspace_id)
    if not results:
        raise HTTPException(status_code=400, detail="No extracted records to export")

    result_map = {json_path.stem: (src_path, json_path, res) for src_path, json_path, res in results}

    is_filtered = False
    active_search = None
    active_filters_desc = None

    if req is not None and req.ids is not None:
        if len(req.ids) > 5000:
            raise HTTPException(status_code=400, detail="Export batch exceeds maximum limit of 5,000 invoices")

        # Drop duplicates while keeping client order
        seen = set()
        deduped_ids = []
        for doc_id in req.ids:
            if doc_id not in seen:
                seen.add(doc_id)
                deduped_ids.append(doc_id)

        if not deduped_ids:
            raise HTTPException(status_code=400, detail="No documents to export")

        # Reject unknown ids
        unknown_ids = [doc_id for doc_id in deduped_ids if doc_id not in result_map]
        if unknown_ids:
            raise HTTPException(status_code=400, detail=f"Unknown invoice ID(s): {', '.join(unknown_ids[:5])}")

        ordered_results = [result_map[doc_id] for doc_id in deduped_ids]
        is_client_order = True
        is_filtered = len(ordered_results) < len(results)
        active_search = req.search
        if req.filters:
            filter_parts = []
            for k, v in req.filters.items():
                if v:
                    filter_parts.append(f"{k}: {v}")
            active_filters_desc = "; ".join(filter_parts) if filter_parts else None
    else:
        ordered_results = results
        is_client_order = False

    if is_filtered:
        filename = f"invoices_export_filtered_{len(ordered_results)}_docs.xlsx"
    else:
        filename = "invoices_export.xlsx"

    export_info = {
        "export_time_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "export_time_local": datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z"),
        "document_count": len(ordered_results),
        "is_filtered": "Yes" if is_filtered else "No",
        "search": active_search if active_search else "None",
        "filters": active_filters_desc if active_filters_desc else "None",
    }

    excel_bytes = generate_export_excel(
        ordered_results,
        export_info=export_info,
        is_client_order=is_client_order,
    )

    # Append audit event per exported invoice
    for _, json_path, _ in ordered_results:
        inv_id = json_path.stem
        try:
            _append_audit_ws(
                workspace_id,
                inv_id,
                "exported",
                actor="user",
                payload={
                    "filename": filename,
                    "is_filtered": is_filtered,
                    "exported_count": len(ordered_results),
                },
            )
        except Exception:
            pass

    return Response(
        content=excel_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Access-Control-Expose-Headers": "Content-Disposition",
        },
    )


@app.get("/api/export/excel")
def download_export_excel(workspace_id: str = Depends(get_workspace)):
    """Backward-compatible GET handler (exports all invoices)."""
    return export_excel(None, workspace_id=workspace_id)


# Mount pre-built React frontend if present (assets long-cached; index.html no-cache; never shadow /api)
FRONTEND_DIST = Path(__file__).parent / "frontend" / "dist"
if FRONTEND_DIST.exists():
    from fastapi.staticfiles import StaticFiles

    assets_dir = FRONTEND_DIST / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/{full_path:path}")
    def serve_spa(full_path: str):
        if full_path == "api" or full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not Found")
        if full_path:
            candidate = (FRONTEND_DIST / full_path).resolve()
            if candidate.is_file() and FRONTEND_DIST.resolve() in candidate.parents:
                return FileResponse(candidate)
        return FileResponse(
            FRONTEND_DIST / "index.html",
            headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
        )


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("server:app", host="127.0.0.1", port=8000, reload=True)
