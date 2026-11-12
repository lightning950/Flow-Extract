"""
api/explainers.py

Translates deterministic validation issues and low-confidence model predictions
into clear, actionable, plain-English notifications for human reviewers.
Eliminates all raw python syntax, assertions, and machine error strings.
"""

from __future__ import annotations
from typing import Any
from validate import ValidationIssue, _close


def _get_category(check: str) -> str:
    if "gst" in check:
        return "STATUTORY_GST"
    if any(k in check for k in ("subtotal", "line_items", "total", "amount_paid")):
        return "RECONCILIATION"
    if "duplicate" in check:
        return "DUPLICATE"
    return "SANITY"


def humanize_issue(issue: ValidationIssue, invoice: Any) -> dict[str, str]:
    """
    Translates a ValidationIssue into a structured human-friendly notification:
    {
      "check": str,
      "severity": "error" | "warning",
      "category": str,
      "title": str,
      "message": str,
      "what_is_wrong": str,
      "action": str,
      "action_needed": str
    }
    """
    check = issue.check
    severity = issue.severity.upper() if hasattr(issue.severity, 'upper') else str(issue.severity)
    category = _get_category(check)

    title = check.replace("_", " ").title()
    message = issue.message
    action = "Review the highlighted fields and confirm accuracy against the source document."

    if check == "subtotal_plus_tax_equals_total":
        subtotal = invoice.subtotal or 0.0
        tax = invoice.tax or 0.0
        charges = sum(c.amount for c in getattr(invoice, "additional_charges", []))
        actual = invoice.total or 0.0
        candidates = [
            subtotal + tax,
            subtotal + tax + charges,
            subtotal + tax - charges,
        ]
        expected = min(candidates, key=lambda c: abs(c - actual))
        diff = actual - expected
        currency = getattr(invoice, "currency", "INR") or "INR"

        sign = "+" if diff > 0 else ""
        title = f"Calculation Mismatch ({sign}{currency} {diff:,.2f})"
        message = (
            f"Subtotal ({currency} {subtotal:,.2f}) plus tax ({currency} {tax:,.2f}) "
            f"and adjustments ({currency} {charges:,.2f}) sum to {currency} {expected:,.2f}, "
            f"but the printed total payable is {currency} {actual:,.2f}."
        )
        action = (
            "Review the invoice to check if an account credit, previous payment balance, "
            "or bill discount was omitted from the additional charges table."
        )

    elif check == "line_items_sum":
        items = getattr(invoice, "line_items", [])
        items_sum = sum(i.total for i in items if i.total is not None)
        subtotal = invoice.subtotal or 0.0
        currency = getattr(invoice, "currency", "INR") or "INR"
        diff = subtotal - items_sum

        title = f"Line Items Do Not Reconcile ({currency} {diff:,.2f} variance)"
        message = (
            f"The extracted line items add up to {currency} {items_sum:,.2f}, "
            f"which does not match the pre-tax subtotal of {currency} {subtotal:,.2f}."
        )
        action = (
            "Inspect itemized lines: a recurring service charge, proration, "
            "or plan discount may be missing or assigned to the wrong row."
        )

    elif check == "gstin_validity":
        title = "Invalid Tax Registration (GSTIN)"
        message = issue.message
        action = "Check the vendor GST number for OCR typos (e.g. '0' vs 'O' or '8' vs 'B')."

    elif check == "gst_tax_consistency":
        title = "GST Component Imbalance"
        message = issue.message
        action = (
            "Verify whether the supply is intra-state (requires twin CGST + SGST) "
            "or inter-state (requires IGST only). Adjust the tax components accordingly."
        )

    elif check == "line_quantity_times_price":
        title = "Line Item Rate Variance"
        message = issue.message
        action = (
            "The unit price multiplied by quantity does not equal the line total. "
            "Verify if a discount, tax inclusion, or prorated rate applies."
        )

    elif check == "amount_paid_covers_total":
        title = "Partial Settlement Detected"
        message = issue.message
        action = (
            "The amount paid is less than the total dues. "
            "If this is a partial payment or security deposit, set payment status to 'partial'."
        )

    elif check == "date_sanity":
        title = "Unusual or Unparseable Date"
        message = issue.message
        action = "Check the document date format to ensure day and month were not transposed."

    elif check == "currency_sanity":
        title = "Currency Standard Warning"
        message = issue.message
        action = "Ensure the currency is entered as an official 3-letter ISO code (e.g. INR, USD, EUR)."

    elif check == "total_present":
        title = "Missing Invoice Total"
        message = "No grand total amount could be extracted from this document."
        action = "Locate the final payable amount on the document and enter it in the Total field."

    elif check == "duplicate_invoice":
        title = "Duplicate invoice"
        message = issue.message
        action = "Check against the existing record before approving."

    return {
        "check": check,
        "severity": severity,
        "category": category,
        "title": title,
        "message": message,
        "what_is_wrong": message,
        "action": action,
        "action_needed": action,
        "raw_code": check,
        "field": getattr(issue, "field", "invoice"),
        "match_id": getattr(issue, "match_id", None),
    }


def humanize_confidence_warning(fc: Any) -> dict[str, str]:
    """Translates a low-confidence LLM field rating into a human-friendly note."""
    field_name = fc.field.replace("_", " ").title()
    reason = fc.reason or "The text was unclear, blurred, or inferred from context."
    return {
        "field": fc.field,
        "title": f"Low Extraction Confidence: {field_name}",
        "message": reason,
        "action": f"Double-check the {field_name} value against the document preview.",
    }

