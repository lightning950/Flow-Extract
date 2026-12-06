"""
Concurrency and rate-limit safety tests for POST /api/invoices/upload.
Uses temporary SAMPLES_DIR, OUTPUT_DIR, and INVOICE_AUDIT_DIR with mocked extraction.
"""

import concurrent.futures
import io
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from fastapi import UploadFile
from fastapi.responses import JSONResponse

import server
from extract import ExtractionResult, Invoice, RateLimitError


def _make_png_bytes() -> bytes:
    """Minimal valid 10x10 PNG bytes."""
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (10, 10), color=(255, 255, 255)).save(buf, format="PNG")
    return buf.getvalue()


def _make_upload_file(filename: str, data: bytes) -> UploadFile:
    return UploadFile(filename=filename, file=io.BytesIO(data))


class TestUploadConcurrency(unittest.TestCase):
    def setUp(self):
        self.temp_root = Path(tempfile.mkdtemp())
        self.samples_dir = self.temp_root / "samples"
        self.output_dir = self.temp_root / "output"
        self.audit_dir = self.temp_root / "audit"
        self.samples_dir.mkdir(parents=True, exist_ok=True)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.audit_dir.mkdir(parents=True, exist_ok=True)

        self.orig_samples = server.SAMPLES_DIR
        self.orig_output = server.OUTPUT_DIR
        self.orig_audit_env = os.environ.get("INVOICE_AUDIT_DIR")

        server.SAMPLES_DIR = self.samples_dir
        server.OUTPUT_DIR = self.output_dir
        os.environ["INVOICE_AUDIT_DIR"] = str(self.audit_dir)

        with server._upload_lock:
            server._reserved_stems.clear()
            server._reserved_doc_nums.clear()

        self.png_bytes = _make_png_bytes()

    def tearDown(self):
        server.SAMPLES_DIR = self.orig_samples
        server.OUTPUT_DIR = self.orig_output
        if self.orig_audit_env is None:
            os.environ.pop("INVOICE_AUDIT_DIR", None)
        else:
            os.environ["INVOICE_AUDIT_DIR"] = self.orig_audit_env
        shutil.rmtree(self.temp_root, ignore_errors=True)

    def test_concurrent_uploads_unique_doc_ids_and_semaphore_cap(self):
        # Seed DOC-0005 on disk so new IDs must start at DOC-0006 (max + 1, not count + 1)
        seed = ExtractionResult(
            document_id="DOC-0005",
            invoice=Invoice(vendor_name="Seed Vendor", invoice_number="SEED-1", total=100.0, subtotal=100.0),
        )
        (self.output_dir / "seed.json").write_text(seed.model_dump_json(), encoding="utf-8")

        active_calls = 0
        max_active = 0
        call_lock = threading.Lock()

        def fake_extract(ingested):
            nonlocal active_calls, max_active
            with call_lock:
                active_calls += 1
                max_active = max(max_active, active_calls)
            time.sleep(0.05)
            with call_lock:
                active_calls -= 1
            stem = ingested.path.stem
            return ExtractionResult(
                invoice=Invoice(
                    vendor_name=f"Vendor {stem}",
                    invoice_number=f"INV-{stem}",
                    invoice_date=date(2026, 11, 1),
                    currency="INR",
                    subtotal=100.0,
                    tax=0.0,
                    total=100.0,
                ),
                model_used="mock-gemini",
            )

        def upload_one(idx: int):
            return server.upload_invoice(_make_upload_file(f"bill_{idx}.png", self.png_bytes))

        with patch("server.extract_invoice", side_effect=fake_extract):
            with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
                results = list(pool.map(upload_one, range(8)))

        doc_ids = [body["document_id"] for body in results]
        self.assertEqual(len(doc_ids), 8)
        self.assertEqual(len(set(doc_ids)), 8, f"Duplicate DOC IDs detected: {doc_ids}")
        self.assertEqual(sorted(doc_ids), [f"DOC-{n:04d}" for n in range(6, 14)])
        self.assertLessEqual(max_active, server._MAX_CONCURRENT_EXTRACTIONS)

        # All 8 output JSONs + 1 seed = 9 files
        self.assertEqual(len(list(self.output_dir.glob("*.json"))), 9)

    def test_concurrent_duplicate_pair_caught_exactly_once(self):
        def fake_extract_dup(ingested):
            time.sleep(0.03)
            return ExtractionResult(
                invoice=Invoice(
                    vendor_name="Acme Corp",
                    invoice_number="DUP-999",
                    invoice_date=date(2026, 11, 1),
                    currency="INR",
                    subtotal=500.0,
                    tax=0.0,
                    total=500.0,
                ),
                model_used="mock-gemini",
            )

        def upload_dup(name: str):
            return server.upload_invoice(_make_upload_file(name, self.png_bytes))

        with patch("server.extract_invoice", side_effect=fake_extract_dup):
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                r1, r2 = list(pool.map(upload_dup, ["same_bill.png", "same_bill.png"]))

        self.assertIsInstance(r1, dict)
        self.assertIsInstance(r2, dict)

        dup_flags = []
        for p in self.output_dir.glob("*.json"):
            data = json.loads(p.read_text(encoding="utf-8"))
            has_dup = any(i.get("check") == "duplicate_invoice" for i in data.get("validation_issues", []))
            dup_flags.append(has_dup)

        self.assertEqual(len(dup_flags), 2)
        self.assertEqual(sum(dup_flags), 1, f"Expected duplicate caught exactly once, got {dup_flags}")

    def test_rate_limit_returns_429_with_retry_after(self):
        with patch("server.extract_invoice", side_effect=RateLimitError("429 RESOURCE_EXHAUSTED")):
            resp = server.upload_invoice(_make_upload_file("limited.png", self.png_bytes))

        self.assertIsInstance(resp, JSONResponse)
        self.assertEqual(resp.status_code, 429)
        self.assertEqual(resp.headers.get("Retry-After"), "15")
        self.assertEqual(json.loads(resp.body.decode("utf-8")), {"error": "rate_limited", "retry_after": 15})
        # Temp sample should be cleaned up and no JSON written
        self.assertEqual(list(self.samples_dir.glob("*")), [])
        self.assertEqual(list(self.output_dir.glob("*.json")), [])

    def test_delete_invoice_removes_files_and_clears_duplicate_flag(self):
        from fastapi import HTTPException

        def fake_extract_dup(ingested):
            return ExtractionResult(
                invoice=Invoice(
                    vendor_name="Acme Corp",
                    invoice_number="DEL-100",
                    invoice_date=date(2026, 11, 1),
                    currency="INR",
                    subtotal=200.0,
                    tax=0.0,
                    total=200.0,
                ),
                model_used="mock-gemini",
            )

        with patch("server.extract_invoice", side_effect=fake_extract_dup):
            r1 = server.upload_invoice(_make_upload_file("del_test.png", self.png_bytes))
            r2 = server.upload_invoice(_make_upload_file("del_test.png", self.png_bytes))

        id1, id2 = r1["id"], r2["id"]
        self.assertTrue((self.output_dir / f"{id1}.json").exists())
        self.assertTrue((self.audit_dir / f"{id1}.jsonl").exists())

        # Delete the original invoice
        res = server.delete_invoice(id1)
        self.assertEqual(res, {"status": "deleted", "id": id1})
        self.assertFalse((self.output_dir / f"{id1}.json").exists())
        self.assertFalse((self.samples_dir / f"{id1}.png").exists())
        self.assertFalse((self.audit_dir / f"{id1}.jsonl").exists())

        # Surviving copy should no longer have a duplicate_invoice flag
        surviving = json.loads((self.output_dir / f"{id2}.json").read_text(encoding="utf-8"))
        self.assertFalse(any(i.get("check") == "duplicate_invoice" for i in surviving.get("validation_issues", [])))

        # Deleting missing ID raises 404
        with self.assertRaises(HTTPException) as ctx:
            server.delete_invoice("nonexistent_id")
        self.assertEqual(ctx.exception.status_code, 404)


if __name__ == "__main__":
    unittest.main()
