"""
Unit tests for filtered export functionality and API validation.
Covers:
- Subset of IDs gives only those invoices and line items, in the client-sent order
- Totals match the subset
- Unknown IDs are rejected with HTTPException 400
- Duplicate IDs are deduplicated preserving order
- No body still exports everything (backward compatibility)
- Export_Info sheet contains expected metadata
- Exported audit events logged per invoice
"""

import io
import unittest
import openpyxl
import pandas as pd
from fastapi import HTTPException

from server import export_excel, ExportExcelRequest
from ui_logic import load_results
from audit_log import get_events


class TestFilteredExport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.all_results = load_results()
        assert len(cls.all_results) >= 2, "Need at least 2 test invoices in output/"
        cls.all_ids = [json_path.stem for _, json_path, _ in cls.all_results]

    def test_no_body_exports_all(self):
        # Calling export_excel with None should export all invoices
        response = export_excel(None)
        self.assertEqual(response.status_code, 200)
        self.assertIn("invoices_export.xlsx", response.headers["Content-Disposition"])

        wb = openpyxl.load_workbook(io.BytesIO(response.body))
        self.assertIn("Invoices_Summary", wb.sheetnames)
        self.assertIn("Itemized_Lines", wb.sheetnames)
        self.assertIn("Export_Info", wb.sheetnames)

        df_inv = pd.read_excel(io.BytesIO(response.body), sheet_name="Invoices_Summary")
        self.assertEqual(len(df_inv), len(self.all_results))

    def test_subset_of_ids_and_order_preservation(self):
        # Pick 2 distinct invoices in reverse order
        subset_ids = [self.all_ids[1], self.all_ids[0]]
        req = ExportExcelRequest(ids=subset_ids)
        response = export_excel(req)
        self.assertEqual(response.status_code, 200)
        self.assertIn(f"invoices_export_filtered_{len(subset_ids)}_docs.xlsx", response.headers["Content-Disposition"])

        df_inv = pd.read_excel(io.BytesIO(response.body), sheet_name="Invoices_Summary")
        self.assertEqual(len(df_inv), len(subset_ids))
        # Sent order must be preserved exactly
        self.assertEqual(list(df_inv["File Name"]), subset_ids)

        # Line items must belong ONLY to the subset invoices
        df_items = pd.read_excel(io.BytesIO(response.body), sheet_name="Itemized_Lines")
        if len(df_items) > 0:
            item_invoice_ids = set(df_items["Invoice ID"].unique())
            self.assertTrue(item_invoice_ids.issubset(set(subset_ids)))

    def test_totals_match_subset(self):
        subset_ids = [self.all_ids[0]]
        req = ExportExcelRequest(ids=subset_ids)
        response = export_excel(req)
        self.assertEqual(response.status_code, 200)

        df_inv = pd.read_excel(io.BytesIO(response.body), sheet_name="Invoices_Summary")
        # Find expected total from all_results
        expected_total = None
        for _, json_path, res in self.all_results:
            if json_path.stem == subset_ids[0]:
                expected_total = res.invoice.total
                break

        actual_total = df_inv["Total Amount"].iloc[0]
        self.assertAlmostEqual(actual_total, expected_total, places=2)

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
        self.assertEqual(list(df_inv["File Name"]), [self.all_ids[1], self.all_ids[0]])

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
        self.assertEqual(info_dict.get("Active Search"), "Airtel")
        self.assertIn("vendor: Bharti Airtel Limited", str(info_dict.get("Active Filters")))

    def test_audit_event_logged(self):
        subset_ids = [self.all_ids[0]]
        req = ExportExcelRequest(ids=subset_ids)
        response = export_excel(req)
        self.assertEqual(response.status_code, 200)

        events = get_events(subset_ids[0])
        export_events = [e for e in events if e.get("type") == "exported"]
        self.assertGreater(len(export_events), 0)
        last_event = export_events[-1]
        self.assertEqual(last_event.get("payload", {}).get("is_filtered"), True)


if __name__ == "__main__":
    unittest.main()
