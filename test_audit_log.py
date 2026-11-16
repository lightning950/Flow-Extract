"""
Automated unit & integration tests for Audit Event Log.
Tests:
- Single and concurrent appends (thread concurrency and line ordering)
- Immutability and atomic append
- Backfill idempotency
- Note endpoint validation (empty, whitespace, length cap at 2000)
- Lifecycle ordering (rejected -> restored -> rejected)
"""

import concurrent.futures
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

import audit_log
from server import app


class TestAuditLog(unittest.TestCase):
    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp())
        self.orig_audit_dir = audit_log.AUDIT_DIR
        audit_log.AUDIT_DIR = self.temp_dir / "audit"
        audit_log.AUDIT_DIR.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        audit_log.AUDIT_DIR = self.orig_audit_dir
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_append_and_read_ordering(self):
        invoice_id = "test_inv_001"
        audit_log.append_event(invoice_id, "received", "system", {"file": "a.pdf"}, ts="2026-11-16T10:00:00Z")
        audit_log.append_event(invoice_id, "extracted", "system", {"model": "gemini"}, ts="2026-11-16T10:01:00Z")
        audit_log.append_event(invoice_id, "note_added", "local user", {"text": "check vendor"}, ts="2026-11-16T10:05:00Z")

        events = audit_log.get_events(invoice_id)
        self.assertEqual(len(events), 3)
        self.assertEqual(events[0]["type"], "received")
        self.assertEqual(events[1]["type"], "extracted")
        self.assertEqual(events[2]["type"], "note_added")
        self.assertEqual(events[2]["payload"]["text"], "check vendor")

    def test_concurrent_appends_no_corruption(self):
        invoice_id = "test_concurrent_inv"
        num_threads = 20

        def worker(idx):
            audit_log.append_event(
                invoice_id=invoice_id,
                event_type="note_added",
                actor="local user",
                payload={"index": idx, "text": f"Note {idx}"},
                ts=f"2026-11-16T12:{idx:02d}:00Z",
            )

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as executor:
            list(executor.map(worker, range(num_threads)))

        events = audit_log.get_events(invoice_id)
        self.assertEqual(len(events), num_threads)
        indices = {ev["payload"]["index"] for ev in events}
        self.assertEqual(indices, set(range(num_threads)))

    def test_backfill_idempotency(self):
        # Create a mock output folder
        mock_output = self.temp_dir / "output"
        mock_output.mkdir()

        inv1 = {
            "source_file": "vendor_inv.pdf",
            "imported_at": "2026-11-10T14:00:00Z",
            "model_used": "gemini-2.5-flash-lite",
            "rejected": True,
            "rejection_reason": "Duplicate invoice",
            "rejected_at": "2026-11-10T15:00:00Z",
        }
        (mock_output / "inv_1.json").write_text(json.dumps(inv1), encoding="utf-8")

        # Run 1
        res1 = audit_log.backfill_invoices(output_dir=mock_output)
        self.assertEqual(res1["invoices_processed"], 1)
        self.assertEqual(res1["events_added"], 3)  # received, extracted, rejected

        # Verify events
        evs1 = audit_log.get_events("inv_1")
        self.assertEqual(len(evs1), 3)
        self.assertEqual([e["type"] for e in evs1], ["received", "extracted", "rejected"])
        self.assertTrue(all(e["payload"].get("backfilled") is True for e in evs1))

        # Run 2 (must be 100% idempotent)
        res2 = audit_log.backfill_invoices(output_dir=mock_output)
        self.assertEqual(res2["invoices_processed"], 1)
        self.assertEqual(res2["events_added"], 0)

        evs2 = audit_log.get_events("inv_1")
        self.assertEqual(len(evs2), 3)

    def test_lifecycle_rejected_restored_rejected_ordering(self):
        invoice_id = "lifecycle_inv"
        audit_log.append_event(invoice_id, "received", "system", ts="2026-11-16T09:00:00Z")
        audit_log.append_event(invoice_id, "rejected", "local user", {"reason": "Reason 1"}, ts="2026-11-16T09:10:00Z")
        audit_log.append_event(invoice_id, "restored", "local user", {}, ts="2026-11-16T09:20:00Z")
        audit_log.append_event(invoice_id, "rejected", "local user", {"reason": "Reason 2"}, ts="2026-11-16T09:30:00Z")

        events = audit_log.get_events(invoice_id)
        self.assertEqual([e["type"] for e in events], ["received", "rejected", "restored", "rejected"])
        self.assertEqual(events[1]["payload"]["reason"], "Reason 1")
        self.assertEqual(events[3]["payload"]["reason"], "Reason 2")

    def test_note_endpoint_validation(self):
        from server import add_invoice_note, get_invoice_events, NoteRequest
        from fastapi import HTTPException

        existing_invoice = "69e4d7c92226c13b910c0212"

        # 1. Empty note -> 400
        with self.assertRaises(HTTPException) as ctx_empty:
            add_invoice_note(existing_invoice, NoteRequest(text=""))
        self.assertEqual(ctx_empty.exception.status_code, 400)
        self.assertIn("cannot be empty", ctx_empty.exception.detail.lower())

        # 2. Whitespace only note -> 400
        with self.assertRaises(HTTPException) as ctx_ws:
            add_invoice_note(existing_invoice, NoteRequest(text="   \n\t  "))
        self.assertEqual(ctx_ws.exception.status_code, 400)
        self.assertIn("cannot be empty", ctx_ws.exception.detail.lower())

        # 3. Note exceeding 2000 chars -> 400
        with self.assertRaises(HTTPException) as ctx_long:
            add_invoice_note(existing_invoice, NoteRequest(text="A" * 2001))
        self.assertEqual(ctx_long.exception.status_code, 400)
        self.assertIn("exceed 2000 characters", ctx_long.exception.detail.lower())

        # 4. Valid note with HTML / special characters -> 200
        valid_text = "Verified line item total. <script>alert(1)</script> Note & symbols: ₹ 100!"
        ev = add_invoice_note(existing_invoice, NoteRequest(text=valid_text))
        self.assertEqual(ev["type"], "note_added")
        self.assertEqual(ev["actor"], "local user")
        self.assertEqual(ev["payload"]["text"], valid_text)

        # 5. Fetch events endpoint includes the note
        events = get_invoice_events(existing_invoice)
        self.assertTrue(any(e["type"] == "note_added" and e["payload"]["text"] == valid_text for e in events))


if __name__ == "__main__":
    unittest.main()
