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
            "invoice_id": "12",
            "vendor": "Real Vendor",
            "date": "2026-10-01",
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
        side_effects = [tool_resp] * chat.MAX_TOOL_TURNS + [summary_resp]
        with patch("chat._call_model_turn", side_effect=side_effects), patch(
            "analytics.load_results", return_value=[]
        ):
            res = chat.ask_invoices("Complex question")

        self.assertEqual(res["complete"], False)
        self.assertEqual(res["rows"], [])
        self.assertEqual(res["sources"], ["DOC-0001"])
        self.assertIn("Gathered DOC-0001", res["answer"])
        self.assertGreaterEqual(res["total_ms"], 0)
        self.assertEqual(len(res["timings"]), chat.MAX_TOOL_TURNS * 2 + 1)


if __name__ == "__main__":
    unittest.main()
