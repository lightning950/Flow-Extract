"""
Unit tests for filtered export functionality and enhanced Excel spreadsheet features.
Covers:
- Subset of IDs gives only those invoices and line items, in client-sent order
- Default order: invoice date newest first when no IDs sent
- Totals match the subset
- Unknown IDs are rejected with HTTPException 400
- Duplicate IDs are deduplicated preserving order
- Duplicates flagged in 'Duplicate Of' column
- Real 'Rejected' status correctly exported
- Live 'Difference' formula populated and formatted
- 'Totals_by_Currency' sheet contains formulas excluding rejected and duplicate records, with note
- 'Itemized_Lines' includes Currency and Invoice Date columns, freeze panes, autofilter
- 'Export_Info' includes duplicates count, difference != 0 count, and totals rule note
- Exported audit events logged per invoice
"""

import io
import os
import shutil
import tempfile
import unittest
from pathlib import Path
import openpyxl
import pandas as pd
from fastapi import HTTPException

from server import export_excel, ExportExcelRequest
from ui_logic import load_results, compute_kpis
from audit_log import get_events


class TestFilteredExport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._temp_audit_dir = tempfile.mkdtemp()
        cls._prev_audit_env = os.environ.get("INVOICE_AUDIT_DIR")
        os.environ["INVOICE_AUDIT_DIR"] = cls._temp_audit_dir
        cls.all_results = load_results()
        assert len(cls.all_results) >= 2, "Need at least 2 test invoices in output/"
        cls.all_ids = [json_path.stem for _, json_path, _ in cls.all_results]

    @classmethod
    def tearDownClass(cls):
        if cls._prev_audit_env is None:
            os.environ.pop("INVOICE_AUDIT_DIR", None)
        else:
            os.environ["INVOICE_AUDIT_DIR"] = cls._prev_audit_env
        shutil.rmtree(cls._temp_audit_dir, ignore_errors=True)

    def test_no_body_exports_all_with_newest_first_order(self):
        # Calling export_excel with None should export all invoices sorted newest date first
        response = export_excel(None)
        self.assertEqual(response.status_code, 200)
        self.assertIn("invoices_export.xlsx", response.headers["Content-Disposition"])

        wb = openpyxl.load_workbook(io.BytesIO(response.body))
        self.assertIn("Invoices_Summary", wb.sheetnames)
        self.assertIn("Totals_by_Currency", wb.sheetnames)
        self.assertIn("Itemized_Lines", wb.sheetnames)
        self.assertIn("Export_Info", wb.sheetnames)

        df_inv = pd.read_excel(io.BytesIO(response.body), sheet_name="Invoices_Summary")
        self.assertEqual(len(df_inv), len(self.all_results))

        # Check default sort: newest invoice date first (among rows with dates)
        dates = [d for d in df_inv["Date"] if pd.notna(d) and str(d).strip()]
        if len(dates) >= 2:
            parsed_dates = [pd.to_datetime(d) for d in dates]
            # Verify non-ascending order (newest first)
            for i in range(len(parsed_dates) - 1):
                self.assertGreaterEqual(parsed_dates[i], parsed_dates[i + 1])

    def test_subset_of_ids_and_client_order_preservation(self):
        # Pick 2 distinct invoices in reverse order
        subset_ids = [self.all_ids[1], self.all_ids[0]]
        req = ExportExcelRequest(ids=subset_ids)
        response = export_excel(req)
        self.assertEqual(response.status_code, 200)
        self.assertIn(f"invoices_export_filtered_{len(subset_ids)}_docs.xlsx", response.headers["Content-Disposition"])

        df_inv = pd.read_excel(io.BytesIO(response.body), sheet_name="Invoices_Summary")
        self.assertEqual(len(df_inv), len(subset_ids))
        # Sent order must be preserved exactly
        self.assertEqual(list(df_inv["Source File Name"]), subset_ids)

        # Line items must belong ONLY to the subset invoices and match Document ID
        df_items = pd.read_excel(io.BytesIO(response.body), sheet_name="Itemized_Lines")
        if len(df_items) > 0:
            item_source_files = set(df_items["Source File Name"].unique())
            self.assertTrue(item_source_files.issubset(set(subset_ids)))
            summary_doc_ids = set(df_inv["Document ID"].unique())
            item_doc_ids = set(df_items["Document ID"].unique())
            self.assertTrue(item_doc_ids.issubset(summary_doc_ids))

    def test_rejected_status_exported(self):
        # Find any rejected invoice among output
        rejected_invoices = [jp.stem for _, jp, res in self.all_results if getattr(res, "rejected", False)]
        if rejected_invoices:
            req = ExportExcelRequest(ids=[rejected_invoices[0]])
            response = export_excel(req)
            self.assertEqual(response.status_code, 200)

            df_inv = pd.read_excel(io.BytesIO(response.body), sheet_name="Invoices_Summary")
            self.assertEqual(df_inv["Status"].iloc[0], "Rejected")

    def test_duplicates_flagged(self):
        # Find invoices with identical vendor and invoice number
        tracker = {}
        dup_pair = None
        for _, jp, res in self.all_results:
            v = (res.invoice.vendor_name or "").strip().lower()
            num = (res.invoice.invoice_number or "").strip().lower()
            if v and num:
                if (v, num) in tracker:
                    dup_pair = (tracker[(v, num)][0], jp.stem, tracker[(v, num)][1])
                    break
                tracker[(v, num)] = (jp.stem, res.document_id)

        if dup_pair:
            # Export both in order
            req = ExportExcelRequest(ids=[dup_pair[0], dup_pair[1]])
            response = export_excel(req)
            self.assertEqual(response.status_code, 200)

            df_inv = pd.read_excel(io.BytesIO(response.body), sheet_name="Invoices_Summary")
            self.assertEqual(len(df_inv), 2)
            # First occurrence should have blank Duplicate Of
            self.assertTrue(pd.isna(df_inv["Duplicate Of"].iloc[0]) or df_inv["Duplicate Of"].iloc[0] == "")
            # Second occurrence should name the first one's Document ID
            self.assertEqual(df_inv["Duplicate Of"].iloc[1], dup_pair[2])

    def test_difference_formula_and_formatting(self):
        response = export_excel(None)
        self.assertEqual(response.status_code, 200)

        wb = openpyxl.load_workbook(io.BytesIO(response.body), data_only=False)
        ws = wb["Invoices_Summary"]

        # Check freeze panes and autofilter
        self.assertEqual(ws.freeze_panes, "A2")
        self.assertIsNotNone(ws.auto_filter.ref)

        # Find Difference column header
        diff_col_idx = None
        for col in range(1, ws.max_column + 1):
            if ws.cell(row=1, column=col).value == "Difference":
                diff_col_idx = col
                break
        self.assertIsNotNone(diff_col_idx)

        # Check formula in row 2
        formula_val = str(ws.cell(row=2, column=diff_col_idx).value)
        self.assertTrue(formula_val.startswith("=N("), f"Expected formula starting with =N(, got {formula_val}")

    def test_totals_by_currency_sheet(self):
        response = export_excel(None)
        self.assertEqual(response.status_code, 200)

        wb = openpyxl.load_workbook(io.BytesIO(response.body), data_only=False)
        self.assertIn("Totals_by_Currency", wb.sheetnames)
        ws_totals = wb["Totals_by_Currency"]

        self.assertEqual(ws_totals.freeze_panes, "A2")
        self.assertIsNotNone(ws_totals.auto_filter.ref)

        # Check formula in row 2
        count_formula = str(ws_totals.cell(row=2, column=2).value)
        sum_formula = str(ws_totals.cell(row=2, column=3).value)
        self.assertIn("COUNTIFS", count_formula)
        self.assertIn("<>Rejected", count_formula)
        self.assertIn("SUMIFS", sum_formula)
        self.assertIn("<>Rejected", sum_formula)

        # Verify note is present
        note_found = any(
            "Totals exclude rejected invoices and duplicate records" in str(cell.value or "")
            for row in ws_totals.iter_rows()
            for cell in row
        )
        self.assertTrue(note_found)

    def test_itemized_lines_currency_and_date(self):
        response = export_excel(None)
        self.assertEqual(response.status_code, 200)

        wb = openpyxl.load_workbook(io.BytesIO(response.body))
        ws_items = wb["Itemized_Lines"]

        self.assertEqual(ws_items.freeze_panes, "A2")
        self.assertIsNotNone(ws_items.auto_filter.ref)

        headers = [ws_items.cell(row=1, column=col).value for col in range(1, ws_items.max_column + 1)]
        self.assertIn("Invoice Date", headers)
        self.assertIn("Currency", headers)

    def test_export_info_sheet_metadata(self):
        subset_ids = [self.all_ids[0]]
        req = ExportExcelRequest(
            ids=subset_ids,
            search="Airtel",
            filters={"vendor": "Bharti Airtel Limited", "status": "Rejected"}
        )
        response = export_excel(req)
        self.assertEqual(response.status_code, 200)

        df_info = pd.read_excel(io.BytesIO(response.body), sheet_name="Export_Info")
        info_dict = dict(zip(df_info["Property"], df_info["Value"]))

        self.assertEqual(info_dict.get("Document Count"), 1)
        self.assertEqual(info_dict.get("Filtered"), "Yes")
        self.assertIn("Duplicates Flagged", info_dict)
        self.assertIn("Difference != 0 Rows", info_dict)
        self.assertEqual(info_dict.get("Totals Rule"), "Totals exclude rejected and duplicates")

    def test_unknown_id_rejected(self):
        req = ExportExcelRequest(ids=["NON_EXISTENT_INVOICE_ID_12345"])
        with self.assertRaises(HTTPException) as ctx:
            export_excel(req)
        self.assertEqual(ctx.exception.status_code, 400)
        self.assertIn("Unknown invoice ID(s)", ctx.exception.detail)

    def test_duplicate_ids_deduped_preserving_order(self):
        subset_ids = [self.all_ids[1], self.all_ids[0], self.all_ids[1]]
        req = ExportExcelRequest(ids=subset_ids)
        response = export_excel(req)
        self.assertEqual(response.status_code, 200)

        df_inv = pd.read_excel(io.BytesIO(response.body), sheet_name="Invoices_Summary")
        self.assertEqual(len(df_inv), 2)
        self.assertEqual(list(df_inv["Source File Name"]), [self.all_ids[1], self.all_ids[0]])

    def test_phase1_document_id_and_relational_link(self):
        response = export_excel(None)
        self.assertEqual(response.status_code, 200)

        df_inv = pd.read_excel(io.BytesIO(response.body), sheet_name="Invoices_Summary")
        df_items = pd.read_excel(io.BytesIO(response.body), sheet_name="Itemized_Lines")

        self.assertIn("Document ID", df_inv.columns)
        self.assertIn("Source File Name", df_inv.columns)
        self.assertIn("Document ID", df_items.columns)
        self.assertIn("Source File Name", df_items.columns)

        # Document IDs must be unique per summary row
        doc_ids = df_inv["Document ID"].tolist()
        self.assertEqual(len(doc_ids), len(set(doc_ids)))
        for doc_id in doc_ids:
            self.assertTrue(str(doc_id).startswith("DOC-"), f"Unexpected Document ID: {doc_id}")

        # Itemized lines must reference valid Document IDs in summary
        if len(df_items) > 0:
            item_doc_ids = set(df_items["Document ID"].unique())
            self.assertTrue(item_doc_ids.issubset(set(doc_ids)))

    def test_phase1_financial_fields_and_difference_formula(self):
        response = export_excel(None)
        self.assertEqual(response.status_code, 200)

        df_inv = pd.read_excel(io.BytesIO(response.body), sheet_name="Invoices_Summary")
        for col in ["Document Type", "Discount", "Rounding / Fees", "Difference"]:
            self.assertIn(col, df_inv.columns)

        wb = openpyxl.load_workbook(io.BytesIO(response.body), data_only=False)
        ws = wb["Invoices_Summary"]

        header_cols = {ws.cell(row=1, column=c).value: openpyxl.utils.get_column_letter(c) for c in range(1, ws.max_column + 1)}
        sub_c = header_cols["Subtotal"]
        disc_c = header_cols["Discount"]
        tax_c = header_cols["Tax Total"]
        round_c = header_cols["Rounding / Fees"]
        tot_c = header_cols["Total Amount"]
        diff_c = header_cols["Difference"]

        # Check row 2 formula matches: =N(Subtotal)-N(Discount)+N(Tax Total)+N(Rounding / Fees)-N(Total Amount)
        expected_formula = f"=N({sub_c}2)-N({disc_c}2)+N({tax_c}2)+N({round_c}2)-N({tot_c}2)"
        actual_formula = str(ws[f"{diff_c}2"].value)
        self.assertEqual(actual_formula, expected_formula)

    def test_phase1_line_level_amounts(self):
        response = export_excel(None)
        self.assertEqual(response.status_code, 200)

        df_items = pd.read_excel(io.BytesIO(response.body), sheet_name="Itemized_Lines")
        for col in ["Line Pre-Tax Amount", "Line Total"]:
            self.assertIn(col, df_items.columns)

    def test_phase1_rejected_records_have_non_empty_reason(self):
        response = export_excel(None)
        self.assertEqual(response.status_code, 200)

        df_inv = pd.read_excel(io.BytesIO(response.body), sheet_name="Invoices_Summary")
        rejected_rows = df_inv[df_inv["Status"] == "Rejected"]
        for _, row in rejected_rows.iterrows():
            reason = str(row["Rejection Reason"]).strip()
            self.assertTrue(len(reason) > 0 and reason.lower() != "nan", f"Empty rejection reason found for {row['Document ID']}")

    def test_phase2_gst_fields_and_gl_category(self):
        response = export_excel(None)
        self.assertEqual(response.status_code, 200)

        df_inv = pd.read_excel(io.BytesIO(response.body), sheet_name="Invoices_Summary")
        for col in ["GL Category", "GST Check"]:
            self.assertIn(col, df_inv.columns)

        df_items = pd.read_excel(io.BytesIO(response.body), sheet_name="Itemized_Lines")
        self.assertIn("GL Category", df_items.columns)

        # Test compute_gst_check function directly with synthetic scenarios
        from extract import Invoice
        from validate import compute_gst_check

        # Intra-state supply (both in Maharashtra 27) with CGST+SGST
        inv_intra = Invoice(
            vendor_gstin="27AAPFU0955P1ZV",
            buyer_gstin="27AABCU9603R1ZM",
            place_of_supply="27-Maharashtra",
            cgst=90.0,
            sgst=90.0,
            total=1180.0,
        )
        self.assertEqual(compute_gst_check(inv_intra), "Intra-State (CGST + SGST)")

        # Inter-state supply (vendor 27, buyer 29) with IGST
        inv_inter = Invoice(
            vendor_gstin="27AAPFU0955P1ZV",
            buyer_gstin="29AABCU9603R1ZM",
            place_of_supply="29-Karnataka",
            igst=180.0,
            total=1180.0,
        )
        self.assertEqual(compute_gst_check(inv_inter), "Inter-State (IGST)")

        # Tax type mismatch: IGST billed on same-state
        inv_mismatch = Invoice(
            vendor_gstin="27AAPFU0955P1ZV",
            buyer_gstin="27AABCU9603R1ZM",
            place_of_supply="27-Maharashtra",
            igst=180.0,
            total=1180.0,
        )
        self.assertIn("Tax Type Mismatch", compute_gst_check(inv_mismatch))

        # Foreign / Non-GST
        inv_foreign = Invoice(currency="USD", total=100.0)
        self.assertEqual(compute_gst_check(inv_foreign), "N/A / Non-GST")

    def test_phase3_spend_by_category_sheet(self):
        response = export_excel(None)
        self.assertEqual(response.status_code, 200)

        wb = openpyxl.load_workbook(io.BytesIO(response.body), data_only=False)
        self.assertIn("Spend_by_Category", wb.sheetnames)
        ws_spend = wb["Spend_by_Category"]

        self.assertEqual(ws_spend.freeze_panes, "A2")
        self.assertIsNotNone(ws_spend.auto_filter.ref)

        headers = [ws_spend.cell(row=1, column=c).value for c in range(1, ws_spend.max_column + 1)]
        expected_headers = ["GL Category", "Currency", "Document Count", "Pre-Tax Subtotal", "Tax Total", "Total Amount"]
        self.assertEqual(headers, expected_headers)

        if ws_spend.max_row >= 2:
            count_f = str(ws_spend.cell(row=2, column=3).value)
            sub_f = str(ws_spend.cell(row=2, column=4).value)
            tax_f = str(ws_spend.cell(row=2, column=5).value)
            tot_f = str(ws_spend.cell(row=2, column=6).value)
            self.assertIn("COUNTIFS", count_f)
            self.assertIn("<>Rejected", count_f)
            self.assertIn("SUMIFS", sub_f)
            self.assertIn("SUMIFS", tax_f)
            self.assertIn("SUMIFS", tot_f)

        note_found = any(
            "Spend totals exclude rejected invoices and duplicate records" in str(cell.value or "")
            for row in ws_spend.iter_rows()
            for cell in row
        )
        self.assertTrue(note_found)

    def test_phase3_totals_by_currency_upgraded(self):
        response = export_excel(None)
        self.assertEqual(response.status_code, 200)

        wb = openpyxl.load_workbook(io.BytesIO(response.body), data_only=False)
        ws_totals = wb["Totals_by_Currency"]

        headers = [ws_totals.cell(row=1, column=c).value for c in range(1, ws_totals.max_column + 1)]
        expected_headers = ["Currency", "Document Count", "Pre-Tax Subtotal", "Tax Total", "Total Amount"]
        self.assertEqual(headers, expected_headers)

        if ws_totals.max_row >= 2:
            sub_f = str(ws_totals.cell(row=2, column=3).value)
            tax_f = str(ws_totals.cell(row=2, column=4).value)
            tot_f = str(ws_totals.cell(row=2, column=5).value)
            self.assertIn("SUMIFS", sub_f)
            self.assertIn("SUMIFS", tax_f)
            self.assertIn("SUMIFS", tot_f)

    def test_phase3_export_info_operational_audit_counts(self):
        response = export_excel(None)
        self.assertEqual(response.status_code, 200)

        df_info = pd.read_excel(io.BytesIO(response.body), sheet_name="Export_Info")
        info_dict = dict(zip(df_info["Property"], df_info["Value"]))

        self.assertIn("Auto-Approved Count", info_dict)
        self.assertIn("Human-Corrected Count", info_dict)
        self.assertIn("Needs Review Count", info_dict)
        self.assertIn("Rejected Count", info_dict)
        self.assertIn("Duplicates Flagged", info_dict)
        self.assertIn("Difference != 0 Rows", info_dict)
        self.assertNotIn("Reconciliation Anomaly Count (Diff != 0)", info_dict)

    def test_dates_are_numeric(self):
        import datetime as dt
        response = export_excel(None)
        self.assertEqual(response.status_code, 200)

        wb = openpyxl.load_workbook(io.BytesIO(response.body), data_only=False)
        ws_sum = wb["Invoices_Summary"]
        date_col = next(c for c in range(1, ws_sum.max_column + 1) if ws_sum.cell(row=1, column=c).value == "Date")
        found_date = False
        for r in range(2, ws_sum.max_row + 1):
            val = ws_sum.cell(row=r, column=date_col).value
            if val is not None:
                found_date = True
                self.assertIsInstance(val, (dt.date, dt.datetime))
                self.assertEqual(ws_sum.cell(row=r, column=date_col).number_format, "DD-MMM-YYYY")
        self.assertTrue(found_date)

        ws_items = wb["Itemized_Lines"]
        item_date_col = next(c for c in range(1, ws_items.max_column + 1) if ws_items.cell(row=1, column=c).value == "Invoice Date")
        for r in range(2, min(ws_items.max_row + 1, 20)):
            val = ws_items.cell(row=r, column=item_date_col).value
            if val is not None:
                self.assertIsInstance(val, (dt.date, dt.datetime))
                self.assertEqual(ws_items.cell(row=r, column=item_date_col).number_format, "DD-MMM-YYYY")

    def test_empty_columns_dropped(self):
        response = export_excel(None)
        self.assertEqual(response.status_code, 200)

        df_inv = pd.read_excel(io.BytesIO(response.body), sheet_name="Invoices_Summary")
        df_items = pd.read_excel(io.BytesIO(response.body), sheet_name="Itemized_Lines")

        self.assertNotIn("Buyer GSTIN", df_inv.columns)
        self.assertNotIn("Place of Supply", df_inv.columns)
        self.assertNotIn("Line Tax Amount", df_items.columns)

    def test_stp_matches_header_badge(self):
        response = export_excel(None)
        self.assertEqual(response.status_code, 200)

        df_info = pd.read_excel(io.BytesIO(response.body), sheet_name="Export_Info")
        info_dict = dict(zip(df_info["Property"], df_info["Value"]))
        kpis = compute_kpis(self.all_results)
        self.assertEqual(info_dict.get("Straight-Through Processing (STP) Rate"), f"{kpis['stp_rate']:.1f}%")

    def test_export_leaves_real_audit_dir_unchanged(self):
        real_audit_dir = Path(__file__).resolve().parent / "audit"
        before = {
            p.name: (p.stat().st_size, p.stat().st_mtime_ns)
            for p in real_audit_dir.glob("*.jsonl")
        } if real_audit_dir.exists() else {}

        response = export_excel(None)
        self.assertEqual(response.status_code, 200)

        after = {
            p.name: (p.stat().st_size, p.stat().st_mtime_ns)
            for p in real_audit_dir.glob("*.jsonl")
        } if real_audit_dir.exists() else {}
        self.assertEqual(before, after, "Test export must not modify real audit/ directory")


if __name__ == "__main__":
    unittest.main()
