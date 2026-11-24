"""
Non-UI logic for the review app: matching each sample to its output JSON,
loading all results, KPI metric aggregation, batch export generation,
and saving a human correction back to disk.
"""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path
from typing import Any

import pandas as pd
from extract import ExtractionResult
from validate import validate_invoice, compute_needs_review

ROOT_DIR = Path(__file__).resolve().parent
SAMPLES_DIR = ROOT_DIR / "samples"
OUTPUT_DIR = ROOT_DIR / "output"

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}
PDF_EXTENSIONS = {".pdf"}
EMAIL_EXTENSIONS = {".eml"}


def find_sample_file(stem: str) -> Path | None:
    """Find the matching source file by stem, regardless of extension."""
    for ext in IMAGE_EXTENSIONS | PDF_EXTENSIONS | EMAIL_EXTENSIONS:
        candidate = SAMPLES_DIR / f"{stem}{ext}"
        if candidate.exists():
            return candidate
    return None


def load_results() -> list[tuple[Path | None, Path, ExtractionResult]]:
    """Load every output JSON, paired with its source file."""
    raw_entries: list[tuple[Path | None, Path, ExtractionResult]] = []
    if not OUTPUT_DIR.exists():
        return []

    for json_path in sorted(OUTPUT_DIR.glob("*.json")):
        try:
            data = json.loads(json_path.read_text(encoding="utf-8"))
            result = ExtractionResult(**data)
            source_path = find_sample_file(json_path.stem)
            raw_entries.append((source_path, json_path, result))
        except Exception as e:
            print(f"Error loading {json_path.name}: {e}")

    # Build index of existing invoices for cross-document duplicate detection (excluding rejected)
    existing_index = [
        {
            "id": jp.stem,
            "source_file": sp.name if sp else jp.stem,
            "vendor_name": r.invoice.vendor_name,
            "invoice_number": r.invoice.invoice_number,
            "total": r.invoice.total,
            "human_reviewed": r.human_reviewed,
            "mtime": jp.stat().st_mtime if jp.exists() else 0.0,
        }
        for sp, jp, r in raw_entries
        if not getattr(r, "rejected", False)
    ]

    results = []
    for source_path, json_path, result in raw_entries:
        # Dynamic re-validation: keep unreviewed non-rejected files synchronized with engine rules
        if not result.human_reviewed and not getattr(result, "rejected", False):
            fresh_issues = validate_invoice(
                result.invoice,
                existing_invoices=existing_index,
                current_id=json_path.stem,
                current_mtime=json_path.stat().st_mtime if json_path.exists() else None,
            )
            fresh_needs_review = compute_needs_review(
                fresh_issues,
                result.field_confidences,
                result.human_reviewed,
            )
            if fresh_needs_review != result.needs_review or len(fresh_issues) != len(result.validation_issues):
                result.validation_issues = fresh_issues
                result.needs_review = fresh_needs_review
                try:
                    json_path.write_text(result.model_dump_json(indent=2), encoding="utf-8")
                except Exception:
                    pass
        elif getattr(result, "rejected", False):
            # Clean duplicate issues from already rejected invoices if any remained
            if any(getattr(i, "check", None) == "duplicate_invoice" for i in result.validation_issues):
                result.validation_issues = [i for i in result.validation_issues if getattr(i, "check", None) != "duplicate_invoice"]
                try:
                    json_path.write_text(result.model_dump_json(indent=2), encoding="utf-8")
                except Exception:
                    pass
        results.append((source_path, json_path, result))

    return results


def compute_kpis(results: list[tuple[Path | None, Path, ExtractionResult]]) -> dict[str, Any]:
    """Calculate executive metrics across all processed invoices."""
    total_docs = len(results)
    if total_docs == 0:
        return {
            "total_docs": 0,
            "needs_review": 0,
            "auto_approved": 0,
            "rejected_count": 0,
            "stp_rate": 0.0,
            "total_spend_inr": 0.0,
            "total_spend_usd": 0.0,
        }

    rejected_count = sum(1 for _, _, r in results if getattr(r, "rejected", False))
    needs_review = sum(1 for _, _, r in results if r.needs_review and not getattr(r, "rejected", False))
    auto_approved = sum(
        1 for _, _, r in results
        if not r.needs_review and not getattr(r, "rejected", False) and not getattr(r, "human_reviewed", False)
    )
    stp_rate = ((auto_approved) / total_docs * 100) if total_docs > 0 else 0.0

    spend_inr = 0.0
    spend_usd = 0.0
    for _, _, r in results:
        if getattr(r, "rejected", False):
            continue  # Don't aggregate spend from rejected bills
        tot = r.invoice.total or 0.0
        curr = (r.invoice.currency or "INR").upper()
        if curr == "USD":
            spend_usd += tot
        else:
            spend_inr += tot

    return {
        "total_docs": total_docs,
        "needs_review": needs_review,
        "auto_approved": auto_approved,
        "rejected_count": rejected_count,
        "stp_rate": round(stp_rate, 1),
        "total_spend_inr": spend_inr,
        "total_spend_usd": spend_usd,
    }


def generate_export_zip(results: list[tuple[Path | None, Path, ExtractionResult]]) -> bytes:
    """
    Generate an in-memory ZIP package containing:
    1. invoices_summary.csv - 1 row per invoice with status and totals
    2. line_items_detail.csv - 1 row per extracted item with pricing
    """
    inv_rows = []
    item_rows = []

    for src_path, json_path, res in results:
        inv = res.invoice
        status = "Needs Review" if res.needs_review else ("Human Corrected" if res.human_reviewed else "Auto-Approved")
        inv_rows.append({
            "File Name": json_path.stem,
            "Source Type": src_path.suffix.lower().replace(".", "") if src_path else "unknown",
            "Vendor": inv.vendor_name,
            "Invoice Number": inv.invoice_number,
            "Date": inv.invoice_date,
            "Currency": inv.currency,
            "Document Type": inv.document_type,
            "Vendor GSTIN": inv.vendor_gstin,
            "Subtotal": inv.subtotal,
            "CGST": inv.cgst,
            "SGST": inv.sgst,
            "IGST": inv.igst,
            "Tax Total": inv.tax,
            "Total Amount": inv.total,
            "Validation Status": status,
            "Issues Count": len(res.validation_issues),
            "Model Used": res.model_used,
        })

        for idx, item in enumerate(inv.line_items, 1):
            item_rows.append({
                "File Name": json_path.stem,
                "Invoice Number": inv.invoice_number,
                "Vendor": inv.vendor_name,
                "Line Item #": idx,
                "Description": item.description,
                "Quantity": item.quantity,
                "Unit Price": item.unit_price,
                "Item Total": item.total,
                "Grouped With": item.grouped_with,
            })

    df_inv = pd.DataFrame(inv_rows)
    df_items = pd.DataFrame(item_rows)

    zip_buffer = io.BytesIO()
    with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("invoices_summary.csv", df_inv.to_csv(index=False, encoding="utf-8"))
        zf.writestr("line_items_detail.csv", df_items.to_csv(index=False, encoding="utf-8"))

    return zip_buffer.getvalue()


def generate_export_excel(
    results: list[tuple[Path | None, Path, ExtractionResult]],
    export_info: dict[str, Any] | None = None,
) -> bytes:
    """
    Generate an in-memory Microsoft Excel (.xlsx) workbook containing:
    1. Invoices_Summary - Top-level financial & statutory compliance records
    2. Itemized_Lines - Granular line items breakdown
    3. Export_Info - Metadata regarding active filters, counts, and timestamp
    Styled with professional header formatting and auto-fitted columns.
    """
    import openpyxl
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    inv_rows = []
    item_rows = []

    for src_path, json_path, res in results:
        inv = res.invoice
        status = "Needs Review" if res.needs_review else ("Human Corrected" if res.human_reviewed else "Auto-Approved")
        inv_rows.append({
            "File Name": json_path.stem,
            "Source Type": src_path.suffix.lower().replace(".", "") if src_path else "unknown",
            "Vendor": inv.vendor_name or "Unknown",
            "Invoice Number": inv.invoice_number or "—",
            "Date": inv.invoice_date or "—",
            "Currency": (inv.currency or "INR").upper(),
            "Vendor GSTIN": inv.vendor_gstin or "—",
            "Customer GSTIN": inv.customer_gstin or "—",
            "Subtotal": inv.subtotal,
            "CGST": inv.cgst,
            "SGST": inv.sgst,
            "IGST": inv.igst,
            "Tax Total": inv.tax,
            "Total Amount": inv.total,
            "Status": status,
            "Issues Count": len(res.validation_issues),
            "Line Items Count": len(inv.line_items),
            "Model Used": res.model_used or "gemini",
        })

        for idx, item in enumerate(inv.line_items, 1):
            item_rows.append({
                "Invoice ID": json_path.stem,
                "Invoice Number": inv.invoice_number or "—",
                "Vendor": inv.vendor_name or "Unknown",
                "Line #": idx,
                "Description": item.description,
                "Quantity": item.quantity,
                "Unit Price": item.unit_price,
                "Item Total": item.total,
                "Grouped With": item.grouped_with or "",
            })

    output_buffer = io.BytesIO()
    with pd.ExcelWriter(output_buffer, engine="openpyxl") as writer:
        df_inv = pd.DataFrame(inv_rows)
        df_items = pd.DataFrame(item_rows)

        df_inv.to_excel(writer, sheet_name="Invoices_Summary", index=False)
        df_items.to_excel(writer, sheet_name="Itemized_Lines", index=False)

        sheets_to_format = ["Invoices_Summary", "Itemized_Lines"]
        if export_info:
            info_rows = [
                {"Property": "Export Time (UTC)", "Value": export_info.get("export_time_utc", "")},
                {"Property": "Export Time (Local)", "Value": export_info.get("export_time_local", "")},
                {"Property": "Document Count", "Value": export_info.get("document_count", len(results))},
                {"Property": "Filtered", "Value": export_info.get("is_filtered", "No")},
                {"Property": "Active Search", "Value": export_info.get("search", "None")},
                {"Property": "Active Filters", "Value": export_info.get("filters", "None")},
            ]
            df_info = pd.DataFrame(info_rows)
            df_info.to_excel(writer, sheet_name="Export_Info", index=False)
            sheets_to_format.append("Export_Info")

        wb = writer.book
        header_fill = PatternFill(start_color="18181B", end_color="18181B", fill_type="solid")
        header_font = Font(name="Segoe UI", size=10, bold=True, color="FFFFFF")
        regular_font = Font(name="Segoe UI", size=10)
        border_thin = Border(
            bottom=Side(style="thin", color="E4E4E7"),
            right=Side(style="thin", color="E4E4E7"),
        )

        for sheet_name in sheets_to_format:
            ws = wb[sheet_name]
            for col in range(1, ws.max_column + 1):
                cell = ws.cell(row=1, column=col)
                cell.fill = header_fill
                cell.font = header_font
                cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

            for row in range(2, ws.max_row + 1):
                for col in range(1, ws.max_column + 1):
                    cell = ws.cell(row=row, column=col)
                    cell.font = regular_font
                    cell.border = border_thin

            for col in ws.columns:
                max_len = max(len(str(cell.value or '')) for cell in col)
                col_letter = get_column_letter(col[0].column)
                ws.column_dimensions[col_letter].width = max(14, min(max_len + 4, 50))

    return output_buffer.getvalue()

    return output_buffer.getvalue()


def save_correction(
    json_path: Path,
    corrected_result: ExtractionResult,
    existing_invoices: list[dict] | None = None,
) -> ExtractionResult:
    """
    Persist a human-edited ExtractionResult and re-run deterministic validation.
    """
    corrected_result.validation_issues = validate_invoice(
        corrected_result.invoice,
        existing_invoices=existing_invoices,
        current_id=json_path.stem,
    )
    corrected_result.human_reviewed = True
    corrected_result.needs_review = compute_needs_review(
        corrected_result.validation_issues,
        corrected_result.field_confidences,
        corrected_result.human_reviewed,
    )
    json_path.write_text(corrected_result.model_dump_json(indent=2), encoding="utf-8")
    return corrected_result
