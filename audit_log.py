"""
Append-only Audit Event Log for Invoices.

Stores immutable lifecycle events in per-invoice JSON Lines (JSONL) files
under the audit/ directory.
Events are never edited or deleted.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

AUDIT_DIR = Path(__file__).parent / "audit"

_thread_lock = threading.Lock()


def _get_audit_dir() -> Path:
    env_dir = os.environ.get("INVOICE_AUDIT_DIR")
    if env_dir:
        return Path(env_dir)
    return AUDIT_DIR


def append_event(
    invoice_id: str,
    event_type: str,
    actor: str = "system",
    payload: Optional[dict[str, Any]] = None,
    ts: Optional[str] = None,
    event_id: Optional[str] = None,
) -> dict[str, Any]:
    """
    Appends a single immutable audit event to audit/{invoice_id}.jsonl.
    Uses concurrency locks to prevent corruption on simultaneous writes.
    """
    audit_dir = _get_audit_dir()
    audit_dir.mkdir(parents=True, exist_ok=True)
    target_file = audit_dir / f"{invoice_id}.jsonl"

    event: dict[str, Any] = {
        "id": event_id or str(uuid.uuid4()),
        "invoice_id": invoice_id,
        "type": event_type,
        "ts": ts or datetime.now(timezone.utc).isoformat(),
        "actor": actor,
        "payload": payload or {},
    }

    line = json.dumps(event, ensure_ascii=False) + "\n"

    with _thread_lock:
        with open(target_file, "a", encoding="utf-8") as f:
            f.write(line)
            f.flush()

    return event


def get_events(invoice_id: str) -> list[dict[str, Any]]:
    """
    Reads all audit events for an invoice from audit/{invoice_id}.jsonl,
    returning them sorted by timestamp (ts) ascending.
    """
    target_file = _get_audit_dir() / f"{invoice_id}.jsonl"
    if not target_file.exists():
        return []

    events: list[dict[str, Any]] = []
    with _thread_lock:
        with open(target_file, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                    events.append(ev)
                except Exception:
                    continue

    events.sort(key=lambda x: x.get("ts", ""))
    return events


def backfill_invoices(output_dir: Path | None = None) -> dict[str, int]:
    """
    One-time idempotent backfill of audit events for existing invoices on disk.
    Reads fields from output/{id}.json (imported_at, model_used, rejected, etc.)
    and appends backfilled events.
    Running multiple times does NOT duplicate existing events.
    """
    if output_dir is None:
        output_dir = Path(__file__).parent / "output"

    AUDIT_DIR.mkdir(parents=True, exist_ok=True)
    stats = {"invoices_processed": 0, "events_added": 0}

    for json_file in output_dir.glob("*.json"):
        invoice_id = json_file.stem
        try:
            data = json.loads(json_file.read_text(encoding="utf-8"))
        except Exception:
            continue

        stats["invoices_processed"] += 1
        existing_events = get_events(invoice_id)
        existing_keys = {(ev.get("type"), ev.get("ts")) for ev in existing_events}

        # 1. Ingestion / Received event
        imported_at = data.get("imported_at")
        if not imported_at:
            mtime = json_file.stat().st_mtime
            imported_at = datetime.fromtimestamp(mtime, tz=timezone.utc).isoformat()

        source_file = data.get("source_file") or invoice_id

        if ("received", imported_at) not in existing_keys:
            append_event(
                invoice_id=invoice_id,
                event_type="received",
                actor="system",
                payload={"source_file": source_file, "backfilled": True},
                ts=imported_at,
            )
            existing_keys.add(("received", imported_at))
            stats["events_added"] += 1

        # 2. Extracted event (if model_used is recorded)
        model_used = data.get("model_used")
        if model_used:
            if ("extracted", imported_at) not in existing_keys:
                append_event(
                    invoice_id=invoice_id,
                    event_type="extracted",
                    actor="system",
                    payload={"model_used": model_used, "backfilled": True},
                    ts=imported_at,
                )
                existing_keys.add(("extracted", imported_at))
                stats["events_added"] += 1

        # Note: Do NOT backfill "validated" unless real per-rule results were recorded.
        # As per spec: "Do not backfill 'validated' unless real results exist;
        # otherwise the UI shows 'Validation details weren't recorded for this invoice.'"

        # 3. Rejected event (if invoice was marked rejected)
        if data.get("rejected", False):
            rejected_at = data.get("rejected_at") or imported_at
            reason = data.get("rejection_reason")
            if ("rejected", rejected_at) not in existing_keys:
                append_event(
                    invoice_id=invoice_id,
                    event_type="rejected",
                    actor="local user",
                    payload={"reason": reason, "backfilled": True},
                    ts=rejected_at,
                )
                existing_keys.add(("rejected", rejected_at))
                stats["events_added"] += 1

        # 4. Approved event (if invoice was human-reviewed and not rejected)
        elif data.get("human_reviewed", False):
            if ("approved", imported_at) not in existing_keys:
                append_event(
                    invoice_id=invoice_id,
                    event_type="approved",
                    actor="local user",
                    payload={"backfilled": True},
                    ts=imported_at,
                )
                existing_keys.add(("approved", imported_at))
                stats["events_added"] += 1

    return stats


if __name__ == "__main__":
    res = backfill_invoices()
    print(f"Backfill complete: {res}")
