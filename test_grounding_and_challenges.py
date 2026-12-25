"""Tests and 40-question grounding eval for numeric grounding, invoice_card, focus_doc_id, and challenge handling."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import analytics
import chat
import extract
import ui_logic
from storage import files_backend, get_repos, reset_repos_cache
from ui_logic import invalidate_results_cache


def _make_clicktech_payload(doc_id_num: int = 1) -> dict:
    return {
        "invoice": {
            "invoice_id": f"20260812_SPNG-66938_{doc_id_num}",
            "invoice_number": "SPNG-66938",
            "invoice_date": "2026-08-12",
            "vendor_name": "Clicktech Retail Private Limited",
            "vendor_gstin": "27AAJCC9783E1Z7",
            "buyer_name": "Yuvraj",
            "buyer_gstin": None,
            "billing_address": "Pune, Maharashtra",
            "place_of_supply": "27 - Maharashtra",
            "gl_category": "IT Hardware",
            "currency": "INR",
            "subtotal": 643.22,
            "discount": 0.0,
            "cgst": 57.89,
            "sgst": 57.89,
            "igst": 0.0,
            "tax": 115.78,
            "rounding_or_fees": 0.0,
            "total": 759.0,
            "line_items": [
                {
                    "description": "Logitech USB Receiver",
                    "quantity": 1,
                    "unit_price": 643.22,
                    "total": 643.22,
                    "tax_rate": 18.0,
                }
            ],
            "confidence": {
                "vendor_name": "high",
                "invoice_date": "high",
                "invoice_number": "high",
                "total": "high",
                "subtotal": "high",
                "tax": "high",
            },
        },
        "validation_issues": [],
        "needs_review": False,
        "rejected": False,
        "rejection_reason": None,
        "raw_text": "Tax Invoice SPNG-66938 Clicktech Retail Private Limited Total 759.00 CGST 57.89 SGST 57.89",
    }


def _make_second_payload() -> dict:
    return {
        "invoice": {
            "invoice_id": "20260815_INV-9901",
            "invoice_number": "INV-9901",
            "invoice_date": "2026-08-15",
            "vendor_name": "Cocoblu Retail Limited",
            "vendor_gstin": "27AAACC1206D1ZV",
            "buyer_name": "Yuvraj",
            "buyer_gstin": None,
            "billing_address": "Mumbai, Maharashtra",
            "place_of_supply": "27 - Maharashtra",
            "gl_category": "Office Supplies",
            "currency": "INR",
            "subtotal": 1000.0,
            "discount": 0.0,
            "cgst": 90.0,
            "sgst": 90.0,
            "igst": 0.0,
            "tax": 180.0,
            "rounding_or_fees": 0.0,
            "total": 1180.0,
            "line_items": [
                {
                    "description": "Printer Paper A4",
                    "quantity": 2,
                    "unit_price": 500.0,
                    "total": 1000.0,
                    "tax_rate": 18.0,
                }
            ],
            "confidence": {"vendor_name": "high", "total": "high"},
        },
        "validation_issues": [
            {"field": "buyer_gstin", "check": "missing_buyer_gstin", "message": "Buyer GSTIN missing", "severity": "warning"}
        ],
        "needs_review": True,
        "rejected": False,
        "rejection_reason": None,
        "raw_text": "Tax Invoice INV-9901 Cocoblu Retail Limited Total 1180.00",
    }


def _fn_resp(name: str, args: dict):
    part = SimpleNamespace(function_call=SimpleNamespace(name=name, args=args), text=None)
    return SimpleNamespace(candidates=[SimpleNamespace(content=SimpleNamespace(parts=[part]))], text=None)


def _text_resp(text: str):
    part = SimpleNamespace(function_call=None, text=text)
    return SimpleNamespace(candidates=[SimpleNamespace(content=SimpleNamespace(parts=[part]))], text=text)


class TestGroundingAndChallenges(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="flowextract_grounding_"))
        self.output_dir = self.tmp_dir / "output"
        self.audit_dir = self.tmp_dir / "audit"
        self.state_dir = self.tmp_dir / ".local_state"
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.audit_dir.mkdir(parents=True, exist_ok=True)
        self.state_dir.mkdir(parents=True, exist_ok=True)

        # Write sole invoice DOC-0001
        doc1 = _make_clicktech_payload(1)
        doc1["document_id"] = "DOC-0001"
        (self.output_dir / "2.json").write_text(json.dumps(doc1), encoding="utf-8")

        self._orig_backend = os.environ.get("STORAGE_BACKEND")
        self._orig_root = files_backend.ROOT_DIR
        self._orig_output_dir = ui_logic.OUTPUT_DIR
        os.environ["STORAGE_BACKEND"] = "files"
        files_backend.ROOT_DIR = self.tmp_dir
        ui_logic.OUTPUT_DIR = self.output_dir
        reset_repos_cache()
        self.repos = get_repos()
        invalidate_results_cache()
        chat.invalidate_answer_cache()
        self.orig_client = extract.client
        extract.client = object()

    def tearDown(self) -> None:
        extract.client = self.orig_client
        if self._orig_backend is None:
            os.environ.pop("STORAGE_BACKEND", None)
        else:
            os.environ["STORAGE_BACKEND"] = self._orig_backend
        files_backend.ROOT_DIR = self._orig_root
        ui_logic.OUTPUT_DIR = self._orig_output_dir
        reset_repos_cache()
        invalidate_results_cache()
        chat.invalidate_answer_cache()
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_exact_three_turn_regression_30300_vs_759(self) -> None:
        turn_calls = 0

        def fake_model(contents, config):
            nonlocal turn_calls
            turn_calls += 1
            if turn_calls == 1:
                return _fn_resp("get_invoice_detail", {"doc_id": "DOC-0001"})
            return _text_resp("I checked {doc_id} from {vendor}; the verified total is {total}.")

        with patch.object(chat, "_call_model_turn", side_effect=fake_model), \
             patch("rag.get_index_status", return_value={"in_progress": False}):
            r1 = chat.ask_invoices("what is this invoice", history=[])
            self.assertEqual(r1["kind"], "answer")
            self.assertIsNotNone(r1.get("invoice_card"))
            self.assertEqual(r1["invoice_card"]["total"], 759.0)
            self.assertIn("759.00", r1["answer"])
            self.assertNotIn("30,300", r1["answer"])

            history = [
                {"role": "user", "content": "what is this invoice"},
                {"role": "assistant", "content": r1["answer"], "payload": r1},
            ]
            r2 = chat.ask_invoices("how is it 30?", history=history)
            self.assertEqual(r2["kind"], "answer")
            self.assertNotIn("30,300", r2["answer"])
            self.assertIn("759.00", r2["answer"])
            self.assertNotIn("misread", r2["answer"].lower())

            history.extend([
                {"role": "user", "content": "how is it 30?"},
                {"role": "assistant", "content": r2["answer"], "payload": r2},
            ])
            r3 = chat.ask_invoices("why did you say ₹30,300.00? where is this written?", history=history)
            self.assertEqual(r3["kind"], "answer")
            self.assertIn("does not appear anywhere", r3["answer"])
            self.assertIn("cannot see the reason", r3["answer"].lower())
            self.assertIn("759.00", r3["answer"])
            self.assertNotIn("misread", r3["answer"].lower())
            # Ensure model was not even called on challenge turns (turn_calls stays 2)
            self.assertEqual(turn_calls, 2)

    def test_grounding_guard_blocks_injected_bad_number_and_records_violation(self) -> None:
        calls = 0

        def fake_bad_model(contents, config):
            nonlocal calls
            calls += 1
            if calls == 1:
                return _fn_resp("get_invoice_detail", {"doc_id": "DOC-0001"})
            # Both initial prose and retry return ungrounded ₹30,300.00
            return _text_resp("The invoice total is ₹30,300.00.")

        with patch.object(chat, "_call_model_turn", side_effect=fake_bad_model), \
             patch("rag.get_index_status", return_value={"in_progress": False}):
            res = chat.ask_invoices("what is the total of DOC-0001?")

        self.assertTrue(res.get("grounding_failed"))
        self.assertNotIn("30,300", res["answer"])
        self.assertIn("759.00", res["answer"])
        # Violation recorded in usage ledger
        import jobs
        self.assertGreaterEqual(self.repos.usage.get_count(jobs.today_utc_str(), "global", "grounding_violations"), 1)
        # Never cached on grounding_failed
        self.assertEqual(len(chat._answer_cache), 0)

    def test_grounding_guard_recovers_on_retry(self) -> None:
        calls = 0

        def fake_recover_model(contents, config):
            nonlocal calls
            calls += 1
            if calls == 1:
                return _fn_resp("get_invoice_detail", {"doc_id": "DOC-0001"})
            if calls == 2:
                return _text_resp("The total is ₹30,300.00.")
            return _text_resp("The verified total for DOC-0001 is ₹759.00.")

        with patch.object(chat, "_call_model_turn", side_effect=fake_recover_model), \
             patch("rag.get_index_status", return_value={"in_progress": False}):
            res = chat.ask_invoices("what is the total of DOC-0001?")

        self.assertFalse(res.get("grounding_failed"))
        self.assertIn("759.00", res["answer"])
        self.assertNotIn("30,300", res["answer"])

    def test_focus_doc_id_in_context_and_no_error_propagation(self) -> None:
        doc2 = _make_second_payload()
        doc2["document_id"] = "DOC-0002"
        (self.output_dir / "3.json").write_text(json.dumps(doc2), encoding="utf-8")
        invalidate_results_cache()

        ctx_prompt = chat._build_workspace_context(focus_doc_id="DOC-0002")
        self.assertIn("Currently open/focused invoice: DOC-0002", ctx_prompt)

        # Failed grounding turn must be excluded from compact history context
        compact, used = chat._build_compact_history_context([
            {"role": "user", "content": "what is this?"},
            {"role": "assistant", "content": "Bad ₹30,300.00", "grounding_failed": True},
        ])
        self.assertTrue(used)
        self.assertEqual(len(compact), 1)
        self.assertNotIn("30,300", json.dumps(compact))

        # Card turn summarizes from verified card fields rather than prose
        compact2, used2 = chat._build_compact_history_context([
            {"role": "user", "content": "what is this?"},
            {
                "role": "assistant",
                "content": "Some prose",
                "invoice_card": {
                    "doc_id": "DOC-0001",
                    "vendor": "Clicktech",
                    "invoice_number": "SPNG-66938",
                    "currency": "INR",
                    "total": 759.0,
                },
            },
        ])
        self.assertTrue(used2)
        self.assertIn("759.00", compact2[1]["summary"])

    def test_forty_question_grounding_eval_zero_ungrounded(self) -> None:
        doc2 = _make_second_payload()
        doc2["document_id"] = "DOC-0002"
        (self.output_dir / "3.json").write_text(json.dumps(doc2), encoding="utf-8")
        invalidate_results_cache()

        questions = [
            ("what is this invoice", "get_invoice_detail", {"doc_id": "DOC-0001"}),
            ("what is the total of DOC-0002", "get_invoice_detail", {"doc_id": "DOC-0002"}),
            ("is DOC-0002 flagged", "get_invoice_detail", {"doc_id": "DOC-0002"}),
            ("list all invoices sorted descending by total", "find_invoices", {"sort_by": "total", "order": "desc"}),
            ("list all invoices sorted ascending by total", "find_invoices", {"sort_by": "total", "order": "asc"}),
            ("total spend by category", "get_spend_summary", {"group_by": "gl_category"}),
            ("total spend by vendor", "get_spend_summary", {"group_by": "vendor"}),
            ("gst summary", "get_tax_summary", {}),
            ("gst breakdown for Clicktech", "get_tax_breakdown", {"vendor": "Clicktech"}),
            ("check line item totals", "check_line_item_totals", {}),
            ("what still needs review", "list_exceptions", {"kind": "needs_review"}),
            ("run a full AP audit", "run_ap_audit", {}),
            ("find invoice SPNG-66938", "find_text_exact", {"term": "SPNG-66938"}),
            ("find invoice INV-9901", "find_text_exact", {"term": "INV-9901"}),
            ("how is it 30?", None, None),
            ("why did you say 30,300?", None, None),
        ]
        # Expand to 40 varied queries across the fixture set
        while len(questions) < 40:
            idx = len(questions) % 4
            if idx == 0:
                questions.append((f"check details for DOC-0001 ({len(questions)})", "get_invoice_detail", {"doc_id": "DOC-0001"}))
            elif idx == 1:
                questions.append((f"check details for DOC-0002 ({len(questions)})", "get_invoice_detail", {"doc_id": "DOC-0002"}))
            elif idx == 2:
                questions.append((f"spend by vendor ({len(questions)})", "get_spend_summary", {"group_by": "vendor"}))
            else:
                questions.append((f"tax breakdown ({len(questions)})", "get_tax_breakdown", {}))

        ungrounded_count = 0
        for q, tool_name, tool_args in questions:
            step = {"n": 0}

            def eval_model(contents, config, _tn=tool_name, _ta=tool_args, _s=step):
                _s["n"] += 1
                if _s["n"] == 1 and _tn:
                    return _fn_resp(_tn, _ta)
                return _text_resp("I checked {doc_id} from {vendor}; the verified total is {total}.")

            with patch.object(chat, "_call_model_turn", side_effect=eval_model), \
                 patch("rag.get_index_status", return_value={"in_progress": False}):
                res = chat.ask_invoices(q, focus_doc_id="DOC-0001")
            if res.get("grounding_failed"):
                ungrounded_count += 1
            if "30,300" not in q:
                self.assertNotIn("30,300", res.get("answer", ""))

        self.assertEqual(len(questions), 40)
        self.assertEqual(ungrounded_count, 0)


if __name__ == "__main__":
    unittest.main()
