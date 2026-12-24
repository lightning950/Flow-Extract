"""
Unit tests for analytics tools (find_text_exact, exclusions) and rag.search_invoice_text deduplication.
"""

import unittest
from pathlib import Path
from unittest.mock import patch

import analytics
import rag
from extract import ExtractionResult, Invoice


class TestAnalyticsAndRag(unittest.TestCase):
    def test_find_text_exact_returns_all_matches_and_excludes_rejected_and_duplicates(self):
        r1 = ExtractionResult(
            document_id="DOC-0001",
            invoice=Invoice(vendor_name="Vendor A", invoice_number="INV-1", total=100.0),
        )
        r2 = ExtractionResult(
            document_id="DOC-0002",
            invoice=Invoice(vendor_name="Vendor B", invoice_number="INV-2", total=200.0),
        )
        r_dup = ExtractionResult(
            document_id="DOC-0003",
            invoice=Invoice(vendor_name="Vendor A", invoice_number="INV-1", total=100.0),
        )
        r_rej = ExtractionResult(
            document_id="DOC-0004",
            invoice=Invoice(vendor_name="Vendor C", invoice_number="INV-3", total=300.0),
            rejected=True,
        )
        fake_results = [
            (None, Path("a.json"), r1),
            (None, Path("b.json"), r2),
            (None, Path("a_dup.json"), r_dup),
            (None, Path("c_rej.json"), r_rej),
        ]

        def fake_raw(sp, res):
            return f"Billed to Shivraj Chirmure | {res.document_id}"

        with patch("analytics.load_results", return_value=fake_results), patch(
            "rag.get_cached_raw_text", side_effect=lambda sp, jp, res: fake_raw(sp, res)
        ):
            out = analytics.find_text_exact("shivraj")

        self.assertEqual(out["count"], 2)
        self.assertEqual([m["document_id"] for m in out["matches"]], ["DOC-0001", "DOC-0002"])
        self.assertTrue(all("Shivraj" in m["snippet"] for m in out["matches"]))

    def test_search_invoice_text_dedupes_by_document_id(self):
        class FakeDoc:
            def __init__(self, doc_id: str, text: str):
                self.metadata = {"doc_id": doc_id, "invoice_id": doc_id, "vendor": "V"}
                self.page_content = text

        fake_hits = [
            FakeDoc("DOC-0001", "chunk 1"),
            FakeDoc("DOC-0001", "chunk 2"),
            FakeDoc("DOC-0002", "chunk 3"),
            FakeDoc("DOC-0002", "chunk 4"),
            FakeDoc("DOC-0003", "chunk 5"),
        ]

        with patch("rag.index_exists", return_value=True), patch("rag.search", return_value=fake_hits):
            res = rag.search_invoice_text("query", k=3)

        self.assertEqual([r["document_id"] for r in res], ["DOC-0001", "DOC-0002", "DOC-0003"])
        self.assertEqual([r["text"] for r in res], ["chunk 1", "chunk 3", "chunk 5"])

    def test_chat_structured_rows_and_cited_sources(self):
        import chat
        from datetime import date

        r1 = ExtractionResult(
            document_id="DOC-0001",
            invoice=Invoice(vendor_name="Real Vendor", invoice_number="INV-1", invoice_date=date(2026, 10, 1), total=949.0, currency="INR"),
        )
        with patch("chat.load_results", return_value=[(None, Path("12.json"), r1)]):
            rows = chat._build_structured_rows(
                [{"name": "find_text_exact", "args": {"term": "shivraj"}}],
                [{"count": 1, "matches": [{"document_id": "DOC-0001"}]}],
            )
        self.assertEqual(rows, [{
            "document_id": "DOC-0001",
            "doc_id": "DOC-0001",
            "invoice_id": "12",
            "invoice_number": "INV-1",
            "vendor": "Real Vendor",
            "date": "2026-10-01",
            "subtotal": 0.0,
            "cgst": 0.0,
            "sgst": 0.0,
            "igst": 0.0,
            "tax_total": 0.0,
            "total": 949.0,
            "currency": "INR",
        }])
        self.assertEqual(chat._extract_cited_doc_ids("See DOC-0001 and DOC-0001."), ["DOC-0001"])

    def test_tax_breakdown_line_totals_and_billing_address_guard(self):
        from extract import LineItem

        r1 = ExtractionResult(
            document_id="DOC-0001",
            invoice=Invoice(
                vendor_name="Clicktech Retail",
                invoice_number="INV-1",
                gl_category="IT Hardware",
                currency="INR",
                cgst=50.0,
                sgst=50.0,
                igst=0.0,
                tax=100.0,
                subtotal=500.0,
                total=600.0,
                line_items=[LineItem(description="Item 1", total=600.0)],
            ),
        )
        r2 = ExtractionResult(
            document_id="DOC-0002",
            invoice=Invoice(
                vendor_name="Other Vendor",
                invoice_number="INV-2",
                gl_category="Other",
                currency="INR",
                cgst=0.0,
                sgst=0.0,
                igst=90.0,
                tax=90.0,
                subtotal=500.0,
                total=590.0,
                line_items=[LineItem(description="Item 2", total=500.0)],  # 90.00 diff vs total
            ),
        )
        r_rej = ExtractionResult(
            document_id="DOC-0003",
            invoice=Invoice(vendor_name="Clicktech Retail", invoice_number="INV-3", tax=999.0, total=999.0),
            rejected=True,
        )
        fake_results = [(None, Path("1.json"), r1), (None, Path("2.json"), r2), (None, Path("3.json"), r_rej)]

        with patch("analytics.load_results", return_value=fake_results):
            tb = analytics.get_tax_breakdown(vendor="Clicktech", gl_category="IT Hardware", group_by="document")
            self.assertEqual(tb["doc_ids"], ["DOC-0001"])
            self.assertEqual(tb["summary"]["document_count"], 1)
            self.assertEqual(tb["summary"]["total_cgst"], 50.0)
            self.assertEqual(tb["summary"]["total_sgst"], 50.0)
            self.assertEqual(tb["summary"]["tax_total"], 100.0)
            self.assertEqual(tb["documents"][0]["cgst"], 50.0)
            self.assertEqual(tb["documents"][0]["sgst"], 50.0)
            self.assertEqual(tb["documents"][0]["tax_total"], 100.0)

            tb_excl = analytics.get_tax_breakdown(exclude_gl_category="IT Hardware")
            self.assertEqual(tb_excl["doc_ids"], ["DOC-0002"])
            self.assertEqual(tb_excl["summary"]["total_igst"], 90.0)

            lt = analytics.check_line_item_totals()
            self.assertEqual(lt["checked_count"], 2)
            self.assertEqual(lt["mismatch_count"], 1)
            self.assertEqual(lt["doc_ids"], ["DOC-0002"])
            self.assertEqual(lt["discrepancies"][0]["diff"], -90.0)

            r1.invoice.billing_address = "Pune, MH"
            r2.invoice.billing_address = "Belgaum, KA"
            ba = analytics.get_spend_summary(group_by="billing_address")
            self.assertEqual([g["group"] for g in ba["groups"]], ["Pune, MH", "Belgaum, KA"])

    def test_load_results_cache_invalidation(self):
        import tempfile
        import time
        import ui_logic

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            p1 = tmp_dir / "1.json"
            r1 = ExtractionResult(
                document_id="DOC-0001",
                invoice=Invoice(vendor_name="First Vendor", invoice_number="INV-1", total=100.0),
            )
            p1.write_text(r1.model_dump_json(indent=2), encoding="utf-8")

            orig_out = ui_logic.OUTPUT_DIR
            try:
                ui_logic.OUTPUT_DIR = tmp_dir
                ui_logic.invalidate_results_cache()

                first = ui_logic.load_results()
                self.assertEqual(len(first), 1)
                self.assertEqual(first[0][2].invoice.vendor_name, "First Vendor")

                # Cache hit returns identical object list
                second = ui_logic.load_results()
                self.assertEqual(second[0][2].invoice.vendor_name, "First Vendor")

                # Modify file on disk (ensure mtime_ns changes) -> cache invalidates automatically
                time.sleep(0.02)
                r1.invoice.vendor_name = "Updated Vendor"
                p1.write_text(r1.model_dump_json(indent=2), encoding="utf-8")
                third = ui_logic.load_results()
                self.assertEqual(third[0][2].invoice.vendor_name, "Updated Vendor")
            finally:
                ui_logic.OUTPUT_DIR = orig_out
                ui_logic.invalidate_results_cache()

    def test_structured_rows_include_tax_breakdown_and_line_item_totals(self):
        import chat
        from datetime import date

        r1 = ExtractionResult(
            document_id="DOC-0001",
            invoice=Invoice(vendor_name="V1", invoice_number="INV-1", invoice_date=date(2026, 10, 1), total=100.0),
        )
        r2 = ExtractionResult(
            document_id="DOC-0002",
            invoice=Invoice(vendor_name="V2", invoice_number="INV-2", invoice_date=date(2026, 10, 2), total=200.0),
        )
        with patch("chat.load_results", return_value=[(None, Path("1.json"), r1), (None, Path("2.json"), r2)]):
            rows = chat._build_structured_rows(
                [{"name": "get_tax_breakdown", "args": {}}, {"name": "check_line_item_totals", "args": {}}],
                [{"documents": [{"document_id": "DOC-0001"}]}, {"discrepancies": [{"document_id": "DOC-0002"}]}],
            )
        self.assertEqual([r["document_id"] for r in rows], ["DOC-0001", "DOC-0002"])

    def test_chat_cap_hit_returns_complete_false_and_no_fallback_rows(self):
        import chat
        from types import SimpleNamespace

        fc = SimpleNamespace(name="find_invoices", args={})
        tool_part = SimpleNamespace(function_call=fc)
        tool_cand = SimpleNamespace(content=SimpleNamespace(parts=[tool_part]))
        tool_resp = SimpleNamespace(candidates=[tool_cand], text=None)

        summary_resp = SimpleNamespace(
            candidates=[SimpleNamespace(content=SimpleNamespace(parts=[]))],
            text="Gathered DOC-0001 so far; billing address is not structured.",
        )

        # Return tool calls for MAX_TOOL_TURNS, then the tools-disabled summary response
        dummy_valid = [(None, Path("dummy.json"), ExtractionResult(document_id="DOC-0001", invoice=Invoice(vendor_name="V", total=100.0)))]
        side_effects = [tool_resp] * chat.MAX_TOOL_TURNS + [summary_resp]
        with patch("chat._call_model_turn", side_effect=side_effects), patch(
            "chat.load_results", return_value=dummy_valid
        ), patch("analytics.load_results", return_value=[]):
            res = chat.ask_invoices("Complex question")

        self.assertEqual(res["complete"], False)
        self.assertEqual(res["rows"], [])
        self.assertEqual(res["sources"], ["DOC-0001"])
        self.assertIn("Gathered DOC-0001", res["answer"])
        self.assertGreaterEqual(res["total_ms"], 0)
        self.assertEqual(len(res["timings"]), chat.MAX_TOOL_TURNS * 2 + 1)

    def test_chat_all_backend_kinds_and_guards(self):
        import chat
        from types import SimpleNamespace

        # 1. Empty workspace
        with patch("chat.load_results", return_value=[]):
            res_empty = chat.ask_invoices("Total spend?")
        self.assertEqual(res_empty["kind"], "empty_workspace")

        # 2. No valid invoices (all rejected or duplicate)
        r_rej = ExtractionResult(document_id="DOC-0001", invoice=Invoice(vendor_name="V", invoice_number="1"), rejected=True)
        r_ok1 = ExtractionResult(document_id="DOC-0002", invoice=Invoice(vendor_name="V", invoice_number="2"))
        r_ok2 = ExtractionResult(document_id="DOC-0003", invoice=Invoice(vendor_name="V", invoice_number="2"))
        with patch("chat.load_results", return_value=[(None, Path("1.json"), r_rej)]):
            res_novalid = chat.ask_invoices("Total spend?")
        self.assertEqual(res_novalid["kind"], "no_valid_invoices")
        self.assertEqual(res_novalid["counts"], {"rejected": 1, "duplicates": 0})

        # 3. Indexing in progress
        with patch("chat.load_results", return_value=[(None, Path("2.json"), r_ok1)]), patch(
            "chat.rag.get_index_status", return_value={"in_progress": True, "done": 3, "total": 11}
        ):
            res_idx = chat.ask_invoices("Total spend?")
        self.assertEqual(res_idx["kind"], "indexing")
        self.assertEqual(res_idx["done"], 3)
        self.assertEqual(res_idx["total"], 11)

        # 4. Greeting / identity routes to model with tools disabled + low thinking + low max_output_tokens
        greet_resp = SimpleNamespace(
            candidates=[SimpleNamespace(content=SimpleNamespace(parts=[]))],
            text="I'm Arc, FlowExtract's assistant.",
        )
        with patch("chat.load_results", return_value=[(None, Path("2.json"), r_ok1)]), patch(
            "chat.rag.get_index_status", return_value={"in_progress": False, "done": 0, "total": 0}
        ), patch("chat._call_model_turn", return_value=greet_resp) as mock_turn:
            res_hi = chat.ask_invoices("hi!")
            res_who = chat.ask_invoices("who are you?")
        self.assertEqual(res_hi["kind"], "greeting")
        self.assertEqual(res_who["kind"], "greeting")
        self.assertEqual(mock_turn.call_args.kwargs.get("config") or mock_turn.call_args.args[1].tools, None)
        self.assertEqual(mock_turn.call_args.args[1].max_output_tokens, 180)
        self.assertIn("I'm Arc", chat._build_stable_system_prompt())
        self.assertIn(chat.extract.MODEL_CHAIN[0], chat._build_stable_system_prompt())

        # 5. Input > 1000 chars rejected
        with self.assertRaises(ValueError):
            chat.ask_invoices("a" * (chat.MAX_QUESTION_CHARS + 1))

        # 6. Off-topic (no tool called, non-invoice question)
        off_resp = SimpleNamespace(
            candidates=[SimpleNamespace(content=SimpleNamespace(parts=[]))],
            text="This tool only answers questions about the imported invoices. Try 'Total spend by category' or 'What still needs review?'.",
        )
        with patch("chat.load_results", return_value=[(None, Path("2.json"), r_ok1)]), patch(
            "chat.rag.get_index_status", return_value={"in_progress": False, "done": 0, "total": 0}
        ), patch("chat._call_model_turn", return_value=off_resp):
            res_off = chat.ask_invoices("What is the capital of France?")
        self.assertEqual(res_off["kind"], "off_topic")

        # 7. Tools returned no results -> no_results
        fc_empty = SimpleNamespace(name="find_invoices", args={"vendor": "NonExistent"})
        tool_resp = SimpleNamespace(candidates=[SimpleNamespace(content=SimpleNamespace(parts=[SimpleNamespace(function_call=fc_empty)]))], text=None)
        final_empty = SimpleNamespace(candidates=[SimpleNamespace(content=SimpleNamespace(parts=[]))], text="")
        with patch("chat.load_results", return_value=[(None, Path("2.json"), r_ok1)]), patch(
            "analytics.load_results", return_value=[(None, Path("2.json"), r_ok1)]
        ), patch("chat.rag.get_index_status", return_value={"in_progress": False, "done": 0, "total": 0}), patch(
            "chat._call_model_turn", side_effect=[tool_resp, final_empty]
        ):
            res_none = chat.ask_invoices("Show invoices from NonExistent")
        self.assertEqual(res_none["kind"], "no_results")
        self.assertEqual(res_none["rows"], [])

        # 8. Error (missing API key / rate limit) -> kind: "error", no stack trace
        with patch("chat.load_results", return_value=[(None, Path("2.json"), r_ok1)]), patch(
            "chat.rag.get_index_status", return_value={"in_progress": False, "done": 0, "total": 0}
        ), patch("chat._call_model_turn", side_effect=RuntimeError("Missing GOOGLE_API_KEY")):
            res_err = chat.ask_invoices("Total spend?")
        self.assertEqual(res_err["kind"], "error")
        self.assertEqual(res_err["error_code"], "missing_api_key")
        self.assertNotIn("Traceback", res_err["answer"])
        self.assertEqual(r_ok2.document_id, "DOC-0003")

    def test_chat_outcome_field_mapping(self):
        import chat

        # Matched when check_line_item_totals has checked_count > 0 and mismatch_count == 0
        matched = chat._build_outcome(
            [{"name": "check_line_item_totals", "args": {}}],
            [{"checked_count": 11, "mismatch_count": 0, "doc_ids": []}],
        )
        self.assertEqual(
            matched,
            {"type": "matched", "fields": ["line_items", "subtotal", "total"], "count": 11, "doc_ids": []},
        )

        # Review when mismatch_count > 0
        rev_lt = chat._build_outcome(
            [{"name": "check_line_item_totals", "args": {}}],
            [{"checked_count": 11, "mismatch_count": 2, "doc_ids": ["DOC-0003", "DOC-0008"]}],
        )
        self.assertEqual(rev_lt["type"], "review")
        self.assertEqual(rev_lt["count"], 2)
        self.assertEqual(rev_lt["doc_ids"], ["DOC-0003", "DOC-0008"])

        # Review when list_exceptions is non-empty
        rev_ex = chat._build_outcome(
            [{"name": "list_exceptions", "args": {"kind": "needs_review"}}],
            [{"kind": "needs_review", "count": 1, "doc_ids": ["DOC-0004"]}],
        )
        self.assertEqual(rev_ex["type"], "review")
        self.assertEqual(rev_ex["kind"], "needs_review")
        self.assertEqual(rev_ex["doc_ids"], ["DOC-0004"])

        # None when no comparison/exception tool ran
        none_out = chat._build_outcome(
            [{"name": "get_spend_summary", "args": {}}],
            [{"groups": []}],
        )
        self.assertIsNone(none_out)

    def test_run_ap_audit_gstin_spelling_missing_gstin_warnings_concentration_and_monthly(self):
        import chat
        from datetime import date
        from validate import ValidationIssue

        r1 = ExtractionResult(
            document_id="DOC-0001",
            invoice=Invoice(
                vendor_name="Clicktech Retail",
                vendor_gstin="27AAJCC9783E1Z7",
                invoice_number="INV-101",
                invoice_date=date(2026, 1, 10),
                subtotal=1000.0,
                cgst=90.0,
                sgst=90.0,
                tax=180.0,
                total=1180.0,
                currency="INR",
                gl_category="IT Hardware",
            ),
            validation_issues=[
                ValidationIssue(check="line_quantity_times_price", severity="warning", message="qty x price mismatch")
            ],
        )
        r2 = ExtractionResult(
            document_id="DOC-0002",
            invoice=Invoice(
                vendor_name="CLICKTECH RETAIL PRIVATE LIMITED",
                vendor_gstin="27AAJCC9783E1Z7",
                invoice_number="INV-102",
                invoice_date=date(2026, 3, 15),
                subtotal=500.0,
                igst=90.0,
                tax=90.0,
                total=590.0,
                currency="INR",
                gl_category="IT Hardware",
            ),
        )
        r3 = ExtractionResult(
            document_id="DOC-0003",
            invoice=Invoice(
                vendor_name="Local Unregistered Supplier",
                vendor_gstin=None,
                invoice_number="INV-103",
                invoice_date=date(2026, 3, 20),
                subtotal=100.0,
                tax=0.0,
                total=100.0,
                currency="INR",
                gl_category="Other",
            ),
        )
        fake_results = [
            (None, Path("1.json"), r1),
            (None, Path("2.json"), r2),
            (None, Path("3.json"), r3),
        ]

        with patch("analytics.load_results", return_value=fake_results), patch(
            "rag.get_cached_raw_text", return_value="Payment Mode: UPI\nTransaction ID: TXN123"
        ):
            audit = analytics.run_ap_audit()

        # Scope
        self.assertEqual(audit["scope"]["included_count"], 3)
        self.assertEqual(audit["doc_ids"], ["DOC-0001", "DOC-0002", "DOC-0003"])

        # Vendors grouped by GSTIN: 2 spell variants under 27AAJCC9783E1Z7, plus NO GSTIN group
        by_gstin = {v["gstin"]: v for v in audit["vendors"]}
        self.assertIn("27AAJCC9783E1Z7", by_gstin)
        self.assertIn("NO GSTIN", by_gstin)
        self.assertEqual(by_gstin["27AAJCC9783E1Z7"]["count"], 2)
        self.assertEqual(
            set(by_gstin["27AAJCC9783E1Z7"]["name_spellings"]),
            {"Clicktech Retail", "CLICKTECH RETAIL PRIVATE LIMITED"},
        )
        self.assertEqual(by_gstin["NO GSTIN"]["doc_ids"], ["DOC-0003"])

        # Monthly chronological ascending with zero-month 2026-02
        self.assertEqual(
            [(m["month"], m["count"], m["total"]) for m in audit["monthly"]],
            [("2026-01", 1, 1180.0), ("2026-02", 0, 0.0), ("2026-03", 2, 690.0)],
        )

        # Anomalies: concentration (>25%), validation_warnings (line_quantity_times_price), and amount_outliers (not_enough_data)
        anom_map = {a["rule"]: a for a in audit["anomalies"]}
        self.assertEqual(anom_map["vendor_concentration"]["status"], "findings")
        self.assertEqual(anom_map["validation_warnings"]["status"], "findings")
        self.assertIn("DOC-0001", anom_map["validation_warnings"]["doc_ids"])
        self.assertEqual(anom_map["amount_outliers"]["status"], "not_enough_data")

        # Raw text unextracted detection
        raw_fields = {x["field"] for x in audit["not_determinable"]["raw_text_present_not_extracted"]}
        self.assertIn("payment_mode", raw_fields)
        self.assertIn("transaction_id", raw_fields)

        # Outcome & structured rows integration in chat.py
        outcome = chat._build_outcome([{"name": "run_ap_audit", "args": {}}], [audit])
        self.assertEqual(outcome["type"], "review")
        self.assertIn("DOC-0001", outcome["doc_ids"])
        with patch("chat.load_results", return_value=fake_results):
            rows = chat._build_structured_rows([{"name": "run_ap_audit", "args": {}}], [audit])
        self.assertEqual(rows, [])
        report = chat._build_report([{"name": "run_ap_audit", "args": {}}], [audit])
        self.assertEqual(report["scope"]["included_count"], 3)

    def test_audit_three_fixes_gap_gst_bucketing_and_discounted_tax_inclusive_qty_rate(self):
        from datetime import date
        from extract import LineItem
        from validate import check_line_arithmetic

        # (a) DOC-0006 gap detection + (b) 18.01% vs 18.00% slab bucketing within 0.05pp
        r1 = ExtractionResult(
            document_id="DOC-0005",
            invoice=Invoice(
                vendor_name="V1",
                invoice_number="INV-5",
                invoice_date=date(2026, 3, 1),
                subtotal=100.0,
                tax=18.0,  # 18.00%
                total=118.0,
            ),
        )
        r2 = ExtractionResult(
            document_id="DOC-0007",
            invoice=Invoice(
                vendor_name="V1",
                invoice_number="INV-7",
                invoice_date=date(2026, 3, 2),
                subtotal=195.93,
                tax=35.28,  # 18.0064% -> within 0.05pp of 18.0%
                total=231.21,
            ),
        )
        fake_results = [(None, Path("4.json"), r1), (None, Path("6.json"), r2)]
        with patch("analytics.load_results", return_value=fake_results), patch(
            "rag.get_cached_raw_text", return_value=""
        ):
            audit = analytics.run_ap_audit()

        self.assertNotIn("missing_doc_ids", audit["scope"])
        self.assertNotIn("doc_id_range", audit["scope"])
        self.assertEqual(len(audit["gst"]["totals_by_effective_rate"]), 1)
        self.assertEqual(audit["gst"]["totals_by_effective_rate"][0]["count"], 2)

        # (c) Discounted tax-inclusive line item (Amazon style: list unit_price 1237.14, subtotal 1200.03, 5% tax 60.00, total 1260.03)
        inv_disc = Invoice(
            vendor_name="BLUE TYGA",
            subtotal=1200.03,
            tax=60.00,
            total=1260.03,
            line_items=[LineItem(description="Jacket", quantity=1.0, unit_price=1237.14, total=1260.03)],
        )
        self.assertEqual(check_line_arithmetic(inv_disc), [])

    def test_find_invoices_sorting_tie_break_limit_totals_and_duplicate_prose_guard(self):
        import chat
        from datetime import date

        # 1. Sample 11 invoices descending and ascending by total (fallback to synthetic in CI when output/ is absent)
        expected_desc = [3598.0, 1893.0, 1260.03, 949.0, 939.0, 868.0, 759.0, 446.5, 399.0, 231.21, 195.02]
        if analytics.load_results():
            desc = analytics.find_invoices(sort_by="total", order="desc")
            asc = analytics.find_invoices(sort_by="total", order="asc")
        else:
            synth_11 = [
                (
                    None,
                    Path(f"{i}.json"),
                    ExtractionResult(
                        document_id=f"DOC-{i:04d}",
                        invoice=Invoice(vendor_name=f"Vendor {i}", total=amt),
                    ),
                )
                for i, amt in enumerate([399.0, 3598.0, 195.02, 939.0, 1893.0, 231.21, 868.0, 1260.03, 446.5, 949.0, 759.0], 1)
            ]
            with patch("analytics.load_results", return_value=synth_11):
                desc = analytics.find_invoices(sort_by="total", order="desc")
                asc = analytics.find_invoices(sort_by="total", order="asc")
        self.assertEqual([r["total"] for r in desc["invoices"]], expected_desc)
        self.assertEqual([r["total"] for r in asc["invoices"]], list(reversed(expected_desc)))
        self.assertEqual(desc["totals"]["count"], 11)
        self.assertEqual(desc["totals"]["total"], 11537.76)

        # 2. Tie-breaking by doc_id ascending + limit + _build_structured_rows order preservation
        r_a = ExtractionResult(document_id="DOC-0002", invoice=Invoice(vendor_name="V", invoice_date=date(2026, 1, 1), subtotal=100.0, tax=18.0, total=118.0))
        r_b = ExtractionResult(document_id="DOC-0001", invoice=Invoice(vendor_name="V", invoice_date=date(2026, 1, 2), subtotal=100.0, tax=18.0, total=118.0))
        r_c = ExtractionResult(document_id="DOC-0003", invoice=Invoice(vendor_name="V", invoice_date=date(2026, 1, 3), subtotal=200.0, tax=36.0, total=236.0))
        fake = [(None, Path("2.json"), r_a), (None, Path("1.json"), r_b), (None, Path("3.json"), r_c)]

        with patch("analytics.load_results", return_value=fake), patch("chat.load_results", return_value=fake):
            top = analytics.find_invoices(sort_by="total", order="desc", limit=3)
            self.assertEqual([r["doc_id"] for r in top["invoices"]], ["DOC-0003", "DOC-0001", "DOC-0002"])

            top2 = analytics.find_invoices(sort_by="total", order="desc", limit=2)
            self.assertEqual([r["doc_id"] for r in top2["invoices"]], ["DOC-0003", "DOC-0001"])

            rows = chat._build_structured_rows([{"name": "find_invoices", "args": {"sort_by": "total"}}], [top])
            self.assertEqual([r["document_id"] for r in rows], ["DOC-0003", "DOC-0001", "DOC-0002"])
            totals = chat._build_rows_totals(rows)
            self.assertEqual(totals["subtotal"], 400.0)
            self.assertEqual(totals["tax_total"], 72.0)
            self.assertEqual(totals["total"], 472.0)

            # Duplicate prose guard replaces prose repeating 3+ row Doc IDs
            guarded = chat._guard_duplicate_prose(
                "Here they are: DOC-0003, DOC-0001, DOC-0002.",
                rows,
                totals,
                [{"name": "find_invoices", "args": {"sort_by": "total", "order": "desc"}}],
            )
            self.assertNotIn("DOC-0003", guarded)
            self.assertIn("Listed 3 documents", guarded)

    def test_doc_id_never_reused_after_delete(self):
        import tempfile
        import server

        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            out_dir = tmp_root / "output"
            samp_dir = tmp_root / "samples"
            out_dir.mkdir()
            samp_dir.mkdir()

            orig_out, orig_samp = server.OUTPUT_DIR, server.SAMPLES_DIR
            try:
                server.OUTPUT_DIR = out_dir
                server.SAMPLES_DIR = samp_dir
                server._reserved_doc_nums.clear()
                server._reserved_stems.clear()

                _, p1, did1, num1 = server._reserve_upload_slot("a", ".pdf")
                (out_dir / "a.json").write_text('{"document_id": "' + did1 + '"}', encoding="utf-8")
                server._release_upload_slot("a", num1)
                self.assertEqual(did1, "DOC-0001")

                # Simulate deleting DOC-0001 from disk
                (out_dir / "a.json").unlink()

                # Next upload must NOT reuse DOC-0001; must allocate DOC-0002
                _, _, did2, num2 = server._reserve_upload_slot("b", ".pdf")
                server._release_upload_slot("b", num2)
                self.assertEqual(did2, "DOC-0002")
            finally:
                server.OUTPUT_DIR = orig_out
                server.SAMPLES_DIR = orig_samp
                server._reserved_doc_nums.clear()
                server._reserved_stems.clear()

    def test_single_call_template_summary_answer_cache_and_sse_events(self):
        import chat
        from types import SimpleNamespace

        chat.invalidate_answer_cache()
        r1 = ExtractionResult(
            document_id="DOC-0001",
            invoice=Invoice(vendor_name="V1", invoice_number="INV-1", subtotal=100.0, tax=18.0, total=118.0, currency="INR"),
        )
        fake_res = [(None, Path("1.json"), r1)]
        fc = SimpleNamespace(name="find_invoices", args={"sort_by": "total", "order": "desc"})
        tool_turn = SimpleNamespace(candidates=[SimpleNamespace(content=SimpleNamespace(parts=[SimpleNamespace(function_call=fc)]))], text=None)

        events: list[dict] = []
        with patch("chat.load_results", return_value=fake_res), patch("analytics.load_results", return_value=fake_res), patch(
            "chat.rag.get_index_status", return_value={"in_progress": False, "done": 0, "total": 0}
        ), patch("chat.get_output_version", return_value="v1"), patch(
            "chat._call_model_turn", return_value=tool_turn
        ) as mock_turn:
            # 1st call: only 1 model turn (2nd call skipped via template summary!)
            res1 = chat.ask_invoices("list invoices sorted by total", on_event=events.append)
            self.assertEqual(mock_turn.call_count, 1)
            self.assertIn("1 documents", res1["answer"])
            self.assertEqual([e["type"] for e in events], ["status", "data", "delta", "final"])

            # 2nd call with same version: cache hit -> 0 model calls!
            res2 = chat.ask_invoices("list invoices sorted by total")
            self.assertEqual(mock_turn.call_count, 1)
            self.assertTrue(res2.get("cached"))

        # Version change invalidates cache -> 1 model call again
        with patch("chat.load_results", return_value=fake_res), patch("analytics.load_results", return_value=fake_res), patch(
            "chat.rag.get_index_status", return_value={"in_progress": False, "done": 0, "total": 0}
        ), patch("chat.get_output_version", return_value="v2"), patch(
            "chat._call_model_turn", return_value=tool_turn
        ) as mock_turn2:
            chat.ask_invoices("list invoices sorted by total")
            self.assertEqual(mock_turn2.call_count, 1)


if __name__ == "__main__":
    unittest.main()
