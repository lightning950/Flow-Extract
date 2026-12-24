"""
Non-UI logic for the review app: matching each sample to its output JSON,
loading all results, KPI metric aggregation, batch export generation,
and saving a human correction back to disk.
"""

from __future__ import annotations

import io
import json
import os
import threading
import zipfile
from pathlib import Path
from typing import Any

import pandas as pd
from extract import ExtractionResult
from validate import validate_invoice, compute_needs_review, compute_gst_check

ROOT_DIR = Path(__file__).resolve().parent
SAMPLES_DIR = ROOT_DIR / "samples"
OUTPUT_DIR = ROOT_DIR / "output"

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}
PDF_EXTENSIONS = {".pdf"}
EMAIL_EXTENSIONS = {".eml"}

_results_cache_lock = threading.RLock()
_results_cache: dict[str, Any] = {
    "dir": None,
    "snapshot": None,
    "results": None,
}


def _output_snapshot() -> tuple[tuple[str, int], ...]:
    if not OUTPUT_DIR.exists():
        return ()
    return tuple((jp.name, jp.stat().st_mtime_ns) for jp in sorted(OUTPUT_DIR.glob("*.json")))


def get_output_version() -> str:
    """Return a deterministic version string for the current output/ files."""
    return f"{OUTPUT_DIR}:{hash(_output_snapshot())}"


def is_postgres_backend() -> bool:
    """Return True when STORAGE_BACKEND is configured for Postgres."""
    return (os.environ.get("STORAGE_BACKEND") or "files").strip().lower() == "postgres"


def get_workspace_data_version(workspace_id: str = "default") -> str:
    """Return a data-version token for cache invalidation in either storage backend."""
    if is_postgres_backend():
        from storage import get_repos
        return get_repos().invoices.data_version(workspace_id)
    return get_output_version()


def load_workspace_results(workspace_id: str = "default") -> list[tuple[Path | None, Path, ExtractionResult]]:
    """Load extracted invoices for the active workspace from Postgres or local files."""
    if not is_postgres_backend():
        return load_results()
    from storage import get_repos
    recs = get_repos().invoices.list_all(workspace_id)
    entries: list[tuple[Path | None, Path, ExtractionResult]] = []
    for rec in recs:
        if not rec.extracted:
            continue
        try:
            res = ExtractionResult(**rec.extracted)
            if not getattr(res, "document_id", None):
                res.document_id = rec.document_id
            src = Path(rec.file_name) if rec.file_name else None
            entries.append((src, Path(f"{rec.id}.json"), res))
        except Exception as e:
            print(f"Error loading workspace invoice {rec.id}: {e}")
    return entries


def invalidate_results_cache() -> None:
    """Clear the in-memory load_results cache (called on upload, edit, reject, restore, delete)."""
    with _results_cache_lock:
        _results_cache["dir"] = None
        _results_cache["snapshot"] = None
        _results_cache["results"] = None


def find_sample_file(stem: str) -> Path | None:
    """Find the matching source file by stem, regardless of extension."""
    for ext in IMAGE_EXTENSIONS | PDF_EXTENSIONS | EMAIL_EXTENSIONS:
        candidate = SAMPLES_DIR / f"{stem}{ext}"
        if candidate.exists():
            return candidate
    return None


def load_results() -> list[tuple[Path | None, Path, ExtractionResult]]:
    """Load every output JSON, paired with its source file, cached by output/*.json mtimes."""
    out_dir_str = str(OUTPUT_DIR)
    with _results_cache_lock:
        snap = _output_snapshot()
        if (
            _results_cache["dir"] == out_dir_str
            and _results_cache["snapshot"] == snap
            and _results_cache["results"] is not None
        ):
            return list(_results_cache["results"])

        raw_entries: list[tuple[Path | None, Path, ExtractionResult]] = []
        if not OUTPUT_DIR.exists():
            _results_cache["dir"] = out_dir_str
            _results_cache["snapshot"] = ()
            _results_cache["results"] = []
            return []

        for idx, json_path in enumerate(sorted(OUTPUT_DIR.glob("*.json")), 1):
            try:
                data = json.loads(json_path.read_text(encoding="utf-8"))
                result = ExtractionResult(**data)
                if not getattr(result, "document_id", None):
                    result.document_id = f"DOC-{idx:04d}"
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
                    invoice=result.invoice,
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

        _results_cache["dir"] = out_dir_str
        _results_cache["snapshot"] = _output_snapshot()
        _results_cache["results"] = list(results)
        return results


def filter_valid_results(
    results: list[tuple[Path | None, Path, ExtractionResult]],
) -> list[tuple[Path | None, Path, ExtractionResult]]:
    """
    Exclude rejected invoices and duplicate (vendor + invoice_number) records,
    matching the Totals_by_Currency and Spend_by_Category exclusion rules.
    """
    valid: list[tuple[Path | None, Path, ExtractionResult]] = []
    seen_keys: set[tuple[str, str]] = set()
    for src_path, json_path, res in results:
        if getattr(res, "rejected", False):
            continue
        inv = res.invoice
        vendor_clean = (inv.vendor_name or "").strip().lower()
        inv_num_clean = (inv.invoice_number or "").strip().lower()
        if vendor_clean and inv_num_clean:
            key = (vendor_clean, inv_num_clean)
            if key in seen_keys:
                continue
            seen_keys.add(key)
        valid.append((src_path, json_path, res))
    return valid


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
    non_rejected = total_docs - rejected_count
    stp_rate = ((auto_approved) / non_rejected * 100) if non_rejected > 0 else 0.0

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
    is_client_order: bool = False,
) -> bytes:
    """
    Generate an in-memory Microsoft Excel (.xlsx) workbook containing:
    1. Invoices_Summary - Top-level financial & statutory compliance records with live Difference formula
    2. Totals_by_Currency - Financial totals and doc counts grouped by currency via SUMIFS/COUNTIFS
    3. Itemized_Lines - Granular line items breakdown with Currency and Date
    4. Export_Info - Metadata regarding active filters, duplicate flags, differences, and timestamp
    Styled with professional header formatting, freeze panes, autofilters, and auto-fitted columns.
    """
    import openpyxl
    from openpyxl.formatting.rule import CellIsRule
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
    from datetime import date as dt_date, datetime as dt_datetime

    # Helper for sorting by invoice date newest first
    def get_sort_key(item):
        _, _, res = item
        d = res.invoice.invoice_date
        if d is None:
            return dt_date.min
        if isinstance(d, dt_date):
            return d
        try:
            return dt_datetime.fromisoformat(str(d)).date()
        except Exception:
            return dt_date.min

    # Default order: invoice date newest first; when ids/client order sent, keep client order
    if not is_client_order:
        results = sorted(results, key=get_sort_key, reverse=True)

    # Check Customer GSTIN presence across exported rows
    has_customer_gstin = any(
        res.invoice.customer_gstin and str(res.invoice.customer_gstin).strip()
        for _, _, res in results
    )

    DOC_TYPE_MAP = {
        "tax_invoice": "Tax Invoice",
        "invoice": "Tax Invoice",
        "receipt": "Receipt",
        "ticket": "Ticket",
        "credit_note": "Credit Note",
        "quote": "Other",
        "other": "Other",
    }

    inv_rows = []
    item_rows = []
    seen_duplicates: dict[tuple[str, str], str] = {}
    duplicate_count = 0
    diff_count = 0

    for src_path, json_path, res in results:
        inv = res.invoice
        doc_id = getattr(res, "document_id", None) or f"DOC-{json_path.stem}"
        doc_type_raw = str(inv.document_type or "").lower().replace("-", "_").replace(" ", "_")
        doc_type = DOC_TYPE_MAP.get(doc_type_raw, "Tax Invoice" if inv.document_type else "Other")

        # Real status: Rejected / Needs Review / Auto-Approved / Human Corrected
        if getattr(res, "rejected", False):
            status = "Rejected"
        elif res.human_reviewed:
            status = "Human Corrected"
        elif res.needs_review:
            status = "Needs Review"
        else:
            status = "Auto-Approved"

        # Duplicate detection (vendor + invoice number)
        vendor_clean = (inv.vendor_name or "").strip().lower()
        inv_num_clean = (inv.invoice_number or "").strip().lower()
        key = (vendor_clean, inv_num_clean) if vendor_clean and inv_num_clean else None
        duplicate_of = ""
        if key:
            if key in seen_duplicates:
                duplicate_of = seen_duplicates[key]
                duplicate_count += 1
            else:
                seen_duplicates[key] = doc_id

        # Track Difference for export info (Subtotal - Discount + Tax Total + Rounding/Fees - Total Amount)
        sub_val = inv.subtotal if inv.subtotal is not None else 0.0
        disc_val = getattr(inv, "discount", 0.0) or 0.0
        tax_val = inv.tax if inv.tax is not None else 0.0
        round_val = getattr(inv, "rounding_or_fees", 0.0) or 0.0
        tot_val = inv.total if inv.total is not None else 0.0
        diff_val = sub_val - disc_val + tax_val + round_val - tot_val
        if abs(diff_val) > 0.01:
            diff_count += 1

        # Parse date as real Python date object for numeric Excel date cells
        date_val: dt_date | None = None
        if inv.invoice_date:
            if isinstance(inv.invoice_date, dt_datetime):
                date_val = inv.invoice_date.date()
            elif isinstance(inv.invoice_date, dt_date):
                date_val = inv.invoice_date
            else:
                try:
                    date_val = dt_datetime.fromisoformat(str(inv.invoice_date)).date()
                except Exception:
                    date_val = None

        # Enforce non-empty rejection reason on Rejected records
        rej_reason = getattr(res, "rejection_reason", None)
        if status == "Rejected" and not (rej_reason and rej_reason.strip()):
            rej_reason = f"Duplicate of {duplicate_of}" if duplicate_of else "Rejected during review"
        elif rej_reason:
            rej_reason = rej_reason.strip()
        else:
            rej_reason = ""

        gst_status = compute_gst_check(inv)
        gl_cat = getattr(inv, "gl_category", None) or "Other"
        buyer_gstin = getattr(inv, "buyer_gstin", None) or getattr(inv, "customer_gstin", None) or ""
        pos = getattr(inv, "place_of_supply", None) or ""

        source_display_name = src_path.stem if src_path else json_path.stem

        row_dict: dict[str, Any] = {
            "Document ID": doc_id,
            "Source File Name": source_display_name,
            "Vendor": inv.vendor_name or "",
            "Invoice Number": inv.invoice_number or "",
            "Date": date_val,
            "Currency": (inv.currency or "INR").upper(),
            "Status": status,
            "Document Type": doc_type,
            "GL Category": gl_cat,
            "Vendor GSTIN": inv.vendor_gstin or "",
            "Buyer GSTIN": buyer_gstin,
            "Place of Supply": pos,
            "GST Check": gst_status,
            "Subtotal": inv.subtotal,
            "Discount": disc_val,
            "CGST": inv.cgst,
            "SGST": inv.sgst,
            "IGST": inv.igst,
            "Tax Total": inv.tax,
            "Rounding / Fees": round_val,
            "Total Amount": inv.total,
            "Difference": None,  # Will be populated with live Excel formula below
            "Rejection Reason": rej_reason,
            "Duplicate Of": duplicate_of,
            "Issues Count": len(res.validation_issues),
            "Line Items Count": len(inv.line_items),
            "Source Type": src_path.suffix.lower().replace(".", "") if src_path else "",
            "Model Used": res.model_used or "gemini",
        }
        inv_rows.append(row_dict)

        for idx, item in enumerate(inv.line_items, 1):
            pre_tax = getattr(item, "pre_tax_amount", None)
            if pre_tax is None and item.unit_price is not None and item.quantity is not None:
                pre_tax = round(item.unit_price * item.quantity, 2)
            elif pre_tax is None and item.total is not None:
                pre_tax = item.total

            item_rows.append({
                "Document ID": doc_id,
                "Source File Name": source_display_name,
                "Invoice Number": inv.invoice_number or "",
                "Vendor": inv.vendor_name or "",
                "Invoice Date": date_val,
                "Currency": (inv.currency or "INR").upper(),
                "Line #": idx,
                "Description": item.description or "",
                "GL Category": getattr(item, "gl_category", None) or gl_cat,
                "Quantity": item.quantity,
                "Unit Price": item.unit_price,
                "Line Pre-Tax Amount": pre_tax,
                "Line Tax Amount": getattr(item, "tax_amount", None),
                "Line Total": item.total,
                "Grouped With": item.grouped_with or "",
            })

    output_buffer = io.BytesIO()
    with pd.ExcelWriter(output_buffer, engine="openpyxl") as writer:
        df_inv = pd.DataFrame(inv_rows)
        item_columns = [
            "Document ID", "Source File Name", "Invoice Number", "Vendor",
            "Invoice Date", "Currency", "Line #", "Description", "GL Category",
            "Quantity", "Unit Price", "Line Pre-Tax Amount", "Line Tax Amount",
            "Line Total", "Grouped With",
        ]
        df_items = pd.DataFrame(item_rows) if item_rows else pd.DataFrame(columns=item_columns)

        # Drop columns that are empty for every exported row (preserving core formula/status columns)
        def _is_col_empty(series: pd.Series) -> bool:
            for v in series:
                if v is not None and not pd.isna(v):
                    if isinstance(v, str):
                        if v.strip() != "":
                            return False
                    else:
                        return False
            return True

        core_inv_cols = {
            "Document ID", "Source File Name", "Vendor", "Invoice Number", "Date",
            "Currency", "Document Type", "GL Category", "GST Check",
            "Subtotal", "Discount", "Tax Total", "Rounding / Fees", "Total Amount",
            "Difference", "Status", "Rejection Reason", "Duplicate Of",
            "Issues Count", "Line Items Count", "Model Used",
        }
        empty_inv_cols = [c for c in df_inv.columns if c not in core_inv_cols and _is_col_empty(df_inv[c])]
        if empty_inv_cols:
            df_inv = df_inv.drop(columns=empty_inv_cols)

        if not df_items.empty:
            empty_item_cols = [c for c in df_items.columns if _is_col_empty(df_items[c])]
            if empty_item_cols:
                df_items = df_items.drop(columns=empty_item_cols)

        df_inv.to_excel(writer, sheet_name="Invoices_Summary", index=False)
        df_items.to_excel(writer, sheet_name="Itemized_Lines", index=False)

        wb = writer.book

        # Styles
        header_fill = PatternFill(start_color="18181B", end_color="18181B", fill_type="solid")
        header_font = Font(name="Segoe UI", size=10, bold=True, color="FFFFFF")
        regular_font = Font(name="Segoe UI", size=10)
        border_thin = Border(
            bottom=Side(style="thin", color="E4E4E7"),
            right=Side(style="thin", color="E4E4E7"),
        )
        red_fill = PatternFill(start_color="FEE2E2", end_color="FEE2E2", fill_type="solid")
        red_font = Font(name="Segoe UI", size=10, color="991B1B", bold=True)

        ws_sum = wb["Invoices_Summary"]
        summary_max_row = max(ws_sum.max_row, 1)
        summary_formula_row = max(summary_max_row, 2)

        # Mapping column names to letters for Invoices_Summary
        sum_col_letters = {col_name: get_column_letter(idx + 1) for idx, col_name in enumerate(df_inv.columns)}
        gl_col = sum_col_letters.get("GL Category", "I")
        sub_col = sum_col_letters.get("Subtotal", "N")
        disc_col = sum_col_letters.get("Discount", "O")
        tax_col = sum_col_letters.get("Tax Total", "T")
        round_col = sum_col_letters.get("Rounding / Fees", "U")
        tot_col = sum_col_letters.get("Total Amount", "V")
        diff_col = sum_col_letters.get("Difference", "W")
        status_col = sum_col_letters.get("Status", "X")
        dup_col = sum_col_letters.get("Duplicate Of", "Z")
        curr_col = sum_col_letters.get("Currency", "G")

        # Money columns to format on Summary
        money_cols = {"Subtotal", "Discount", "CGST", "SGST", "IGST", "Tax Total", "Rounding / Fees", "Total Amount", "Difference"}
        int_cols = {"Issues Count", "Line Items Count"}

        for row in range(2, summary_max_row + 1):
            # Inject live Difference formula: Subtotal - Discount + Tax Total + Rounding / Fees - Total Amount
            diff_cell = ws_sum[f"{diff_col}{row}"]
            diff_cell.value = f"=N({sub_col}{row})-N({disc_col}{row})+N({tax_col}{row})+N({round_col}{row})-N({tot_col}{row})"

            # Direct highlight if diff != 0 in exported data (0.01 tolerance)
            row_data = inv_rows[row - 2]
            s_val = row_data.get("Subtotal") or 0.0
            d_val = row_data.get("Discount") or 0.0
            t_val = row_data.get("Tax Total") or 0.0
            r_val = row_data.get("Rounding / Fees") or 0.0
            m_val = row_data.get("Total Amount") or 0.0
            if abs(s_val - d_val + t_val + r_val - m_val) > 0.01:
                diff_cell.fill = red_fill
                diff_cell.font = red_font

            for col_idx, col_name in enumerate(df_inv.columns, start=1):
                cell = ws_sum.cell(row=row, column=col_idx)
                if col_name in money_cols:
                    cell.number_format = "#,##0.00"
                    cell.alignment = Alignment(horizontal="right")
                elif col_name in int_cols:
                    cell.number_format = "#,##0"
                    cell.alignment = Alignment(horizontal="right")
                elif col_name == "Date":
                    cell.number_format = "DD-MMM-YYYY"
                    cell.alignment = Alignment(horizontal="center")
                elif col_name in {"Currency", "Status", "Source Type", "Document Type", "GL Category", "Place of Supply"}:
                    cell.alignment = Alignment(horizontal="center", vertical="center")
                elif col_name in {"Vendor", "GST Check", "Rejection Reason"}:
                    cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)

        # Conditional formatting rule on Difference column for dynamic spreadsheet recalculations
        if summary_max_row >= 2:
            diff_range = f"{diff_col}2:{diff_col}{summary_max_row}"
            rule_pos = CellIsRule(operator='greaterThan', formula=['0.01'], fill=red_fill, font=red_font)
            rule_neg = CellIsRule(operator='lessThan', formula=['-0.01'], fill=red_fill, font=red_font)
            ws_sum.conditional_formatting.add(diff_range, rule_pos)
            ws_sum.conditional_formatting.add(diff_range, rule_neg)

        # Freeze header and autofilter on Invoices_Summary
        ws_sum.freeze_panes = "A2"
        ws_sum.auto_filter.ref = f"A1:{get_column_letter(ws_sum.max_column)}{summary_max_row}"

        # -------------------------------------------------------------
        # 2. Spend_by_Category Sheet
        # -------------------------------------------------------------
        ws_spend = wb.create_sheet(title="Spend_by_Category", index=1)
        ws_spend.append(["GL Category", "Currency", "Document Count", "Pre-Tax Subtotal", "Tax Total", "Total Amount"])

        category_pairs = sorted(list({(r.get("GL Category") or "Other", r.get("Currency") or "INR") for r in inv_rows}))
        if not category_pairs:
            category_pairs = [("Other", "INR")]

        for r_idx, (cat, curr) in enumerate(category_pairs, start=2):
            count_f = (
                f"=COUNTIFS('Invoices_Summary'!${gl_col}$2:${gl_col}${summary_formula_row}, A{r_idx}, "
                f"'Invoices_Summary'!${curr_col}$2:${curr_col}${summary_formula_row}, B{r_idx}, "
                f"'Invoices_Summary'!${status_col}$2:${status_col}${summary_formula_row}, \"<>Rejected\", "
                f"'Invoices_Summary'!${dup_col}$2:${dup_col}${summary_formula_row}, \"=\")"
            )
            sub_f = (
                f"=SUMIFS('Invoices_Summary'!${sub_col}$2:${sub_col}${summary_formula_row}, "
                f"'Invoices_Summary'!${gl_col}$2:${gl_col}${summary_formula_row}, A{r_idx}, "
                f"'Invoices_Summary'!${curr_col}$2:${curr_col}${summary_formula_row}, B{r_idx}, "
                f"'Invoices_Summary'!${status_col}$2:${status_col}${summary_formula_row}, \"<>Rejected\", "
                f"'Invoices_Summary'!${dup_col}$2:${dup_col}${summary_formula_row}, \"=\")"
            )
            tax_f = (
                f"=SUMIFS('Invoices_Summary'!${tax_col}$2:${tax_col}${summary_formula_row}, "
                f"'Invoices_Summary'!${gl_col}$2:${gl_col}${summary_formula_row}, A{r_idx}, "
                f"'Invoices_Summary'!${curr_col}$2:${curr_col}${summary_formula_row}, B{r_idx}, "
                f"'Invoices_Summary'!${status_col}$2:${status_col}${summary_formula_row}, \"<>Rejected\", "
                f"'Invoices_Summary'!${dup_col}$2:${dup_col}${summary_formula_row}, \"=\")"
            )
            tot_f = (
                f"=SUMIFS('Invoices_Summary'!${tot_col}$2:${tot_col}${summary_formula_row}, "
                f"'Invoices_Summary'!${gl_col}$2:${gl_col}${summary_formula_row}, A{r_idx}, "
                f"'Invoices_Summary'!${curr_col}$2:${curr_col}${summary_formula_row}, B{r_idx}, "
                f"'Invoices_Summary'!${status_col}$2:${status_col}${summary_formula_row}, \"<>Rejected\", "
                f"'Invoices_Summary'!${dup_col}$2:${dup_col}${summary_formula_row}, \"=\")"
            )
            ws_spend.append([cat, curr, count_f, sub_f, tax_f, tot_f])

        ws_spend.freeze_panes = "A2"
        ws_spend.auto_filter.ref = f"A1:F{len(category_pairs) + 1}"

        for r_i in range(2, len(category_pairs) + 2):
            ws_spend.cell(row=r_i, column=1).alignment = Alignment(horizontal="left")
            ws_spend.cell(row=r_i, column=2).alignment = Alignment(horizontal="center")
            ws_spend.cell(row=r_i, column=3).number_format = "#,##0"
            ws_spend.cell(row=r_i, column=3).alignment = Alignment(horizontal="right")
            for c_i in (4, 5, 6):
                cell = ws_spend.cell(row=r_i, column=c_i)
                cell.number_format = "#,##0.00"
                cell.alignment = Alignment(horizontal="right")

        spend_note_row = len(category_pairs) + 3
        ws_spend.merge_cells(start_row=spend_note_row, start_column=1, end_row=spend_note_row, end_column=6)
        ws_spend.cell(
            row=spend_note_row,
            column=1,
            value="* Note: Spend totals exclude rejected invoices and duplicate records.",
        ).font = Font(name="Segoe UI", size=9, italic=True, color="52525B")
        ws_spend.row_dimensions[spend_note_row].height = 20

        # -------------------------------------------------------------
        # 3. Totals_by_Currency Sheet
        # -------------------------------------------------------------
        ws_totals = wb.create_sheet(title="Totals_by_Currency", index=2)
        ws_totals.append(["Currency", "Document Count", "Pre-Tax Subtotal", "Tax Total", "Total Amount"])

        currencies = sorted(list({(r.get("Currency") or "INR") for r in inv_rows}))
        if not currencies:
            currencies = ["INR"]

        for r_idx, curr in enumerate(currencies, start=2):
            count_f = (
                f"=COUNTIFS('Invoices_Summary'!${curr_col}$2:${curr_col}${summary_formula_row}, A{r_idx}, "
                f"'Invoices_Summary'!${status_col}$2:${status_col}${summary_formula_row}, \"<>Rejected\", "
                f"'Invoices_Summary'!${dup_col}$2:${dup_col}${summary_formula_row}, \"=\")"
            )
            sub_f = (
                f"=SUMIFS('Invoices_Summary'!${sub_col}$2:${sub_col}${summary_formula_row}, "
                f"'Invoices_Summary'!${curr_col}$2:${curr_col}${summary_formula_row}, A{r_idx}, "
                f"'Invoices_Summary'!${status_col}$2:${status_col}${summary_formula_row}, \"<>Rejected\", "
                f"'Invoices_Summary'!${dup_col}$2:${dup_col}${summary_formula_row}, \"=\")"
            )
            tax_f = (
                f"=SUMIFS('Invoices_Summary'!${tax_col}$2:${tax_col}${summary_formula_row}, "
                f"'Invoices_Summary'!${curr_col}$2:${curr_col}${summary_formula_row}, A{r_idx}, "
                f"'Invoices_Summary'!${status_col}$2:${status_col}${summary_formula_row}, \"<>Rejected\", "
                f"'Invoices_Summary'!${dup_col}$2:${dup_col}${summary_formula_row}, \"=\")"
            )
            sum_f = (
                f"=SUMIFS('Invoices_Summary'!${tot_col}$2:${tot_col}${summary_formula_row}, "
                f"'Invoices_Summary'!${curr_col}$2:${curr_col}${summary_formula_row}, A{r_idx}, "
                f"'Invoices_Summary'!${status_col}$2:${status_col}${summary_formula_row}, \"<>Rejected\", "
                f"'Invoices_Summary'!${dup_col}$2:${dup_col}${summary_formula_row}, \"=\")"
            )
            ws_totals.append([curr, count_f, sub_f, tax_f, sum_f])

        ws_totals.freeze_panes = "A2"
        ws_totals.auto_filter.ref = f"A1:E{len(currencies) + 1}"

        for r_i in range(2, len(currencies) + 2):
            ws_totals.cell(row=r_i, column=1).alignment = Alignment(horizontal="center")
            ws_totals.cell(row=r_i, column=2).number_format = "#,##0"
            ws_totals.cell(row=r_i, column=2).alignment = Alignment(horizontal="right")
            for c_i in (3, 4, 5):
                cell = ws_totals.cell(row=r_i, column=c_i)
                cell.number_format = "#,##0.00"
                cell.alignment = Alignment(horizontal="right")

        totals_note_row = len(currencies) + 3
        ws_totals.merge_cells(start_row=totals_note_row, start_column=1, end_row=totals_note_row, end_column=5)
        ws_totals.cell(
            row=totals_note_row,
            column=1,
            value="* Note: Totals exclude rejected invoices and duplicate records.",
        ).font = Font(name="Segoe UI", size=9, italic=True, color="52525B")
        ws_totals.row_dimensions[totals_note_row].height = 20

        # -------------------------------------------------------------
        # 4. Itemized_Lines Sheet Formatting
        # -------------------------------------------------------------
        ws_items = wb["Itemized_Lines"]
        items_max_row = max(ws_items.max_row, 1)
        ws_items.freeze_panes = "A2"
        ws_items.auto_filter.ref = f"A1:{get_column_letter(ws_items.max_column)}{items_max_row}"

        item_money_cols = {"Quantity", "Unit Price", "Line Pre-Tax Amount", "Line Tax Amount", "Line Total"}
        for row in range(2, items_max_row + 1):
            for col_idx, col_name in enumerate(df_items.columns, start=1):
                cell = ws_items.cell(row=row, column=col_idx)
                if col_name in item_money_cols:
                    cell.number_format = "#,##0.00"
                    cell.alignment = Alignment(horizontal="right")
                elif col_name == "Invoice Date":
                    cell.number_format = "DD-MMM-YYYY"
                    cell.alignment = Alignment(horizontal="center")
                elif col_name in {"Currency", "Line #", "GL Category"}:
                    cell.alignment = Alignment(horizontal="center")

        # -------------------------------------------------------------
        # 5. Export_Info Sheet
        # -------------------------------------------------------------
        kpis = compute_kpis(results)
        auto_appr_count = kpis["auto_approved"]
        human_corr_count = sum(1 for r in inv_rows if r.get("Status") == "Human Corrected")
        needs_rev_count = kpis["needs_review"]
        rejected_count = kpis["rejected_count"]
        stp_pct = f"{kpis['stp_rate']:.1f}%"
        distinct_gl_cats = sorted(list({r.get("GL Category") or "Other" for r in inv_rows}))

        info_rows = [
            {"Property": "Export Time (UTC)", "Value": (export_info or {}).get("export_time_utc", "")},
            {"Property": "Export Time (Local)", "Value": (export_info or {}).get("export_time_local", "")},
            {"Property": "Document Count", "Value": (export_info or {}).get("document_count", len(results))},
            {"Property": "Filtered", "Value": (export_info or {}).get("is_filtered", "No")},
            {"Property": "Active Search", "Value": (export_info or {}).get("search", "None")},
            {"Property": "Active Filters", "Value": (export_info or {}).get("filters", "None")},
            {"Property": "Auto-Approved Count", "Value": auto_appr_count},
            {"Property": "Human-Corrected Count", "Value": human_corr_count},
            {"Property": "Needs Review Count", "Value": needs_rev_count},
            {"Property": "Rejected Count", "Value": rejected_count},
            {"Property": "Straight-Through Processing (STP) Rate", "Value": stp_pct},
            {"Property": "Itemized Lines Count", "Value": len(item_rows)},
            {"Property": "Currencies Present", "Value": ", ".join(currencies)},
            {"Property": "GL Categories Active", "Value": len(distinct_gl_cats)},
            {"Property": "Duplicates Flagged", "Value": duplicate_count},
            {"Property": "Difference != 0 Rows", "Value": diff_count},
            {"Property": "Totals Rule", "Value": "Totals exclude rejected and duplicates"},
        ]
        df_info = pd.DataFrame(info_rows)
        df_info.to_excel(writer, sheet_name="Export_Info", index=False)
        ws_info = wb["Export_Info"]
        ws_info.freeze_panes = "A2"

        # Apply header formatting, borders, and column widths across all sheets
        all_sheets = [ws_sum, ws_spend, ws_totals, ws_items, ws_info]
        for ws in all_sheets:
            ws.row_dimensions[1].height = 28
            for col in range(1, ws.max_column + 1):
                cell = ws.cell(row=1, column=col)
                cell.fill = header_fill
                cell.font = header_font
                cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

            for row in range(2, ws.max_row + 1):
                # Don't overwrite the note row's font/border on Totals_by_Currency and Spend_by_Category
                if (ws == ws_totals and row == totals_note_row) or (ws == ws_spend and row == spend_note_row):
                    continue
                for col in range(1, ws.max_column + 1):
                    cell = ws.cell(row=row, column=col)
                    if not cell.font or cell.font.color is None or cell.font.color.rgb != "991B1B":
                        cell.font = regular_font
                    cell.border = border_thin
                    if ws == ws_info:
                        cell.alignment = Alignment(horizontal="left", vertical="center")

            for col in ws.columns:
                col_letter = get_column_letter(col[0].column)
                header_val = str(col[0].value or "")
                max_len = len(header_val)
                for cell in col:
                    if cell.row == 1 or cell.row > 100:
                        continue
                    if (ws == ws_totals and cell.row == totals_note_row) or (ws == ws_spend and cell.row == spend_note_row):
                        continue
                    v = cell.value
                    if v is None:
                        continue
                    s = str(v)
                    # Do not let raw Excel formulas inflate column widths
                    if s.startswith("="):
                        max_len = max(max_len, 14)
                    else:
                        max_len = max(max_len, len(s))

                # Cap widths sensibly - no 50-wide columns
                if header_val in {"Currency", "Line #", "Status"}:
                    ws.column_dimensions[col_letter].width = min(max(max_len + 4, 12), 18)
                elif header_val in {"File Name", "Source File Name", "Invoice ID", "Document ID", "GL Category", "Place of Supply"}:
                    ws.column_dimensions[col_letter].width = min(max(max_len + 4, 16), 30)
                elif header_val in {"GST Check", "Description"}:
                    ws.column_dimensions[col_letter].width = min(max(max_len + 3, 18), 40)
                elif header_val in {"Vendor", "Rejection Reason", "Duplicate Of"}:
                    ws.column_dimensions[col_letter].width = min(max(max_len + 3, 16), 32)
                elif header_val in {"Property", "Value"}:
                    ws.column_dimensions[col_letter].width = min(max(max_len + 4, 20), 42)
                else:
                    ws.column_dimensions[col_letter].width = min(max(max_len + 4, 14), 24)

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
        invoice=corrected_result.invoice,
    )
    json_path.write_text(corrected_result.model_dump_json(indent=2), encoding="utf-8")
    return corrected_result
