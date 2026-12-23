"""
Deterministic AP analytics tools for the Ask your invoices assistant.
Reuses filter_valid_results() from ui_logic.py so all numbers match Totals_by_Currency.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Optional

import rag
from rag import DEFAULT_SEARCH_K
from ui_logic import filter_valid_results, load_results
from validate import compute_gst_check


def _doc_id_for(json_path, res) -> str:
    return getattr(res, "document_id", None) or f"DOC-{json_path.stem}"


def _date_iso(inv) -> str:
    d = inv.invoice_date
    if d is None:
        return ""
    return d.isoformat() if hasattr(d, "isoformat") else str(d)


def _in_date_range(inv, date_from: Optional[str], date_to: Optional[str]) -> bool:
    if not date_from and not date_to:
        return True
    d_str = _date_iso(inv)
    if not d_str:
        return False
    if date_from and d_str < date_from:
        return False
    if date_to and d_str > date_to:
        return False
    return True


def get_spend_summary(
    group_by: str = "gl_category",
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
) -> dict[str, Any]:
    """
    Aggregate document count, pre-tax subtotal, tax, and total amount grouped by
    'gl_category', 'vendor', 'currency', 'month' (YYYY-MM), 'billing_address', or 'buyer_name',
    excluding rejected and duplicate invoices.
    """
    valid = filter_valid_results(load_results())
    buckets: dict[tuple[str, str], dict[str, Any]] = {}
    all_doc_ids: list[str] = []

    for _, jp, res in valid:
        inv = res.invoice
        if not _in_date_range(inv, date_from, date_to):
            continue

        d_str = _date_iso(inv)
        doc_id = _doc_id_for(jp, res)
        all_doc_ids.append(doc_id)
        curr = (inv.currency or "INR").upper()
        if group_by == "vendor":
            key_label = inv.vendor_name or "Unknown Vendor"
        elif group_by == "currency":
            key_label = curr
        elif group_by == "month":
            key_label = d_str[:7] if len(d_str) >= 7 else "Unknown"
        elif group_by in ("billing_address", "bill_to"):
            addr = getattr(inv, "billing_address", None)
            key_label = " ".join(str(addr).split()) if addr and str(addr).strip() else "Unknown Billing Address"
        elif group_by == "buyer_name":
            bname = getattr(inv, "buyer_name", None)
            key_label = str(bname).strip() if bname and str(bname).strip() else "Unknown Buyer"
        else:
            key_label = getattr(inv, "gl_category", None) or "Other"

        bucket_key = (key_label, curr)
        if bucket_key not in buckets:
            buckets[bucket_key] = {
                "group": key_label,
                "currency": curr,
                "document_count": 0,
                "subtotal": 0.0,
                "tax": 0.0,
                "total": 0.0,
                "document_ids": [],
                "doc_ids": [],
            }
        b = buckets[bucket_key]
        b["document_count"] += 1
        b["subtotal"] = round(b["subtotal"] + (inv.subtotal or 0.0), 2)
        b["tax"] = round(b["tax"] + (inv.tax or 0.0), 2)
        b["total"] = round(b["total"] + (inv.total or 0.0), 2)
        b["document_ids"].append(doc_id)
        b["doc_ids"].append(doc_id)

    rows = sorted(buckets.values(), key=lambda r: (-r["total"], r["group"]))
    return {
        "group_by": group_by,
        "excluded_rule": "Excludes rejected and duplicate invoices (matches Totals_by_Currency)",
        "doc_ids": all_doc_ids,
        "groups": rows,
    }


def get_tax_summary(
    currency: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
) -> dict[str, Any]:
    """
    Summarize CGST, SGST, IGST, and total tax across valid (non-rejected, non-duplicate) invoices.
    """
    valid = filter_valid_results(load_results())
    by_curr: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"document_count": 0, "cgst": 0.0, "sgst": 0.0, "igst": 0.0, "tax_total": 0.0}
    )
    doc_ids: list[str] = []

    for _, jp, res in valid:
        inv = res.invoice
        if not _in_date_range(inv, date_from, date_to):
            continue
        curr = (inv.currency or "INR").upper()
        if currency and curr != currency.upper():
            continue
        doc_ids.append(_doc_id_for(jp, res))
        entry = by_curr[curr]
        entry["document_count"] += 1
        entry["cgst"] = round(entry["cgst"] + (inv.cgst or 0.0), 2)
        entry["sgst"] = round(entry["sgst"] + (inv.sgst or 0.0), 2)
        entry["igst"] = round(entry["igst"] + (inv.igst or 0.0), 2)
        entry["tax_total"] = round(entry["tax_total"] + (inv.tax or 0.0), 2)

    return {
        "excluded_rule": "Excludes rejected and duplicate invoices",
        "doc_ids": doc_ids,
        "currencies": [{"currency": c, **vals} for c, vals in sorted(by_curr.items())],
    }


def get_tax_breakdown(
    vendor: Optional[str] = None,
    gl_category: Optional[str] = None,
    exclude_gl_category: Optional[str] = None,
    group_by: str = "document",
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
) -> dict[str, Any]:
    """
    Compute per-document CGST, SGST, IGST, and total tax, plus top-level summary and grouped totals
    ('document', 'gl_category', or 'vendor'), excluding rejected and duplicate invoices.
    """
    valid = filter_valid_results(load_results())
    documents: list[dict[str, Any]] = []
    buckets: dict[tuple[str, str], dict[str, Any]] = {}
    doc_ids: list[str] = []

    total_cgst = 0.0
    total_sgst = 0.0
    total_igst = 0.0
    total_tax = 0.0

    for _, jp, res in valid:
        inv = res.invoice
        if not _in_date_range(inv, date_from, date_to):
            continue
        v_name = inv.vendor_name or "Unknown Vendor"
        cat = getattr(inv, "gl_category", None) or "Other"
        if vendor and vendor.lower() not in v_name.lower():
            continue
        if gl_category and gl_category.lower() != cat.lower():
            continue
        if exclude_gl_category and exclude_gl_category.lower() == cat.lower():
            continue

        doc_id = _doc_id_for(jp, res)
        doc_ids.append(doc_id)
        curr = (inv.currency or "INR").upper()
        cgst = round(inv.cgst or 0.0, 2)
        sgst = round(inv.sgst or 0.0, 2)
        igst = round(inv.igst or 0.0, 2)
        tax_total = round(inv.tax or 0.0, 2)

        total_cgst = round(total_cgst + cgst, 2)
        total_sgst = round(total_sgst + sgst, 2)
        total_igst = round(total_igst + igst, 2)
        total_tax = round(total_tax + tax_total, 2)

        if igst > 0 and (cgst > 0 or sgst > 0):
            tax_type = "Mixed"
        elif igst > 0:
            tax_type = "IGST"
        elif cgst > 0 or sgst > 0:
            tax_type = "CGST+SGST"
        else:
            tax_type = "None"

        documents.append({
            "document_id": doc_id,
            "invoice_id": jp.stem,
            "vendor": v_name,
            "gl_category": cat,
            "currency": curr,
            "cgst": cgst,
            "sgst": sgst,
            "igst": igst,
            "tax_total": tax_total,
            "tax_type": tax_type,
        })

        if group_by == "gl_category":
            g_label = cat
        elif group_by == "vendor":
            g_label = v_name
        else:
            g_label = doc_id

        bkey = (g_label, curr)
        if bkey not in buckets:
            buckets[bkey] = {
                "group": g_label,
                "currency": curr,
                "document_count": 0,
                "cgst": 0.0,
                "sgst": 0.0,
                "igst": 0.0,
                "tax_total": 0.0,
                "doc_ids": [],
            }
        b = buckets[bkey]
        b["document_count"] += 1
        b["cgst"] = round(b["cgst"] + cgst, 2)
        b["sgst"] = round(b["sgst"] + sgst, 2)
        b["igst"] = round(b["igst"] + igst, 2)
        b["tax_total"] = round(b["tax_total"] + tax_total, 2)
        b["doc_ids"].append(doc_id)

    groups = sorted(buckets.values(), key=lambda r: (-r["tax_total"], r["group"]))
    return {
        "group_by": group_by,
        "filters": {
            "vendor": vendor,
            "gl_category": gl_category,
            "exclude_gl_category": exclude_gl_category,
            "date_from": date_from,
            "date_to": date_to,
        },
        "excluded_rule": "Excludes rejected and duplicate invoices",
        "summary": {
            "document_count": len(documents),
            "total_cgst": total_cgst,
            "total_sgst": total_sgst,
            "total_igst": total_igst,
            "tax_total": total_tax,
        },
        "doc_ids": doc_ids,
        "groups": groups,
        "documents": documents,
    }


def check_line_item_totals() -> dict[str, Any]:
    """
    Compare the sum of line_items.total against subtotal/total per valid document.
    Returns only documents where abs(diff) > 0.01, plus checked_count, mismatch_count, and doc_ids.
    """
    valid = filter_valid_results(load_results())
    checked_count = 0
    discrepancies: list[dict[str, Any]] = []

    for _, jp, res in valid:
        inv = res.invoice
        checked_count += 1
        doc_id = _doc_id_for(jp, res)
        items = inv.line_items or []
        line_sum = round(sum((li.total or 0.0) for li in items), 2)
        pricing = (getattr(inv, "pricing_structure", None) or "").lower()

        if pricing == "tax_exclusive" and inv.subtotal is not None:
            expected = round(inv.subtotal, 2)
            compared_against = "subtotal"
        elif inv.total is not None:
            expected = round(inv.total, 2)
            compared_against = "total"
        elif inv.subtotal is not None:
            expected = round(inv.subtotal, 2)
            compared_against = "subtotal"
        else:
            continue

        diff = round(line_sum - expected, 2)
        if abs(diff) > 0.01:
            discrepancies.append({
                "document_id": doc_id,
                "invoice_id": jp.stem,
                "vendor": inv.vendor_name or "Unknown Vendor",
                "currency": (inv.currency or "INR").upper(),
                "line_items_sum": line_sum,
                "expected_amount": expected,
                "compared_against": compared_against,
                "diff": diff,
            })

    return {
        "checked_count": checked_count,
        "mismatch_count": len(discrepancies),
        "discrepancy_count": len(discrepancies),
        "doc_ids": [d["document_id"] for d in discrepancies],
        "discrepancies": discrepancies,
        "excluded_rule": "Excludes rejected and duplicate invoices",
    }


def list_exceptions(kind: str = "all") -> dict[str, Any]:
    """
    List invoices with exceptions: 'needs_review', 'duplicates', 'gst_mismatch', 'diff_nonzero', or 'all'.
    """
    results = load_results()
    matches: list[dict[str, Any]] = []

    for _, jp, res in results:
        inv = res.invoice
        if getattr(res, "rejected", False):
            continue
        doc_id = _doc_id_for(jp, res)
        gst_status = compute_gst_check(inv)
        has_dup = any(getattr(i, "check", None) == "duplicate_invoice" for i in res.validation_issues)
        has_gst_mismatch = "Mismatch" in gst_status
        diff = round(
            (inv.subtotal or 0.0)
            - (getattr(inv, "discount", 0.0) or 0.0)
            + (inv.tax or 0.0)
            + (getattr(inv, "rounding_or_fees", 0.0) or 0.0)
            - (inv.total or 0.0),
            2,
        )
        has_diff = abs(diff) > 0.01

        include = False
        if kind == "needs_review" and res.needs_review:
            include = True
        elif kind == "duplicates" and has_dup:
            include = True
        elif kind == "gst_mismatch" and has_gst_mismatch:
            include = True
        elif kind == "diff_nonzero" and has_diff:
            include = True
        elif kind == "all" and (res.needs_review or has_dup or has_gst_mismatch or has_diff):
            include = True

        if include:
            matches.append({
                "document_id": doc_id,
                "invoice_id": jp.stem,
                "vendor": inv.vendor_name or "Unknown Vendor",
                "invoice_number": inv.invoice_number or "",
                "total": inv.total,
                "currency": (inv.currency or "INR").upper(),
                "needs_review": res.needs_review,
                "gst_check": gst_status,
                "difference": diff,
                "issues": [i.message for i in res.validation_issues],
            })

    return {"kind": kind, "count": len(matches), "doc_ids": [m["document_id"] for m in matches], "invoices": matches}


def find_invoices(
    vendor: Optional[str] = None,
    gl_category: Optional[str] = None,
    exclude_gl_category: Optional[str] = None,
    currency: Optional[str] = None,
    min_amount: Optional[float] = None,
    max_amount: Optional[float] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
) -> dict[str, Any]:
    """
    Search valid (non-rejected, non-duplicate) invoices by vendor substring, GL category,
    excluded GL category, currency, amount range, or date range (YYYY-MM-DD).
    """
    valid = filter_valid_results(load_results())
    found: list[dict[str, Any]] = []

    for _, jp, res in valid:
        inv = res.invoice
        if not _in_date_range(inv, date_from, date_to):
            continue
        if vendor and vendor.lower() not in (inv.vendor_name or "").lower():
            continue
        cat = getattr(inv, "gl_category", None) or "Other"
        if gl_category and gl_category.lower() != cat.lower():
            continue
        if exclude_gl_category and exclude_gl_category.lower() == cat.lower():
            continue
        curr = (inv.currency or "INR").upper()
        if currency and currency.upper() != curr:
            continue
        tot = inv.total or 0.0
        if min_amount is not None and tot < min_amount:
            continue
        if max_amount is not None and tot > max_amount:
            continue

        found.append({
            "document_id": _doc_id_for(jp, res),
            "invoice_id": jp.stem,
            "vendor": inv.vendor_name or "Unknown Vendor",
            "invoice_number": inv.invoice_number or "",
            "date": _date_iso(inv),
            "currency": curr,
            "gl_category": cat,
            "total": tot,
            "needs_review": res.needs_review,
        })

    return {"count": len(found), "doc_ids": [f["document_id"] for f in found], "invoices": found[:25]}


def find_text_exact(term: str) -> dict[str, Any]:
    """
    Exhaustive case-insensitive substring search over the cached raw extracted text of every valid
    (non-rejected, non-duplicate) invoice. Returns ALL matching Document IDs, snippets, and count.
    """
    needle = (term or "").strip().lower()
    if not needle:
        return {"term": term, "count": 0, "doc_ids": [], "matches": []}

    valid = filter_valid_results(load_results())
    matches: list[dict[str, Any]] = []
    for sp, jp, res in valid:
        raw_text = rag.get_cached_raw_text(sp, jp, res)
        idx = raw_text.lower().find(needle)
        if idx >= 0:
            start = max(0, idx - 60)
            end = min(len(raw_text), idx + len(needle) + 80)
            snippet = raw_text[start:end].replace("\n", " ").strip()
            matches.append({
                "document_id": _doc_id_for(jp, res),
                "invoice_id": jp.stem,
                "vendor": res.invoice.vendor_name or "Unknown Vendor",
                "snippet": snippet,
            })

    return {"term": term, "count": len(matches), "doc_ids": [m["document_id"] for m in matches], "matches": matches}


def search_invoice_text(query: str, k: int = DEFAULT_SEARCH_K) -> dict[str, Any]:
    """
    Search raw invoice text chunks for open-ended content questions (payment terms, late fees, etc.).
    """
    hits = rag.search_invoice_text(query=query, k=k)
    return {"query": query, "count": len(hits), "chunks": hits}
