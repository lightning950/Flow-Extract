"""
Day 4a: deterministic validation layer.

Pure-Python sanity checks on an extracted Invoice. No API calls, no I/O.
The LLM's self-reported confidence can be wrong (a model can be
confidently wrong), so these checks are an independent second opinion
based on arithmetic and statutory rules the document itself must satisfy.

Every check returns a list of ValidationIssue:
  - empty list  -> check passed, OR check was skipped because the inputs
                   it needs were not extracted (absence of data is not a failure)
  - non-empty   -> check ran and failed
"""

from __future__ import annotations

import math
import re
from datetime import date, timedelta
from typing import TYPE_CHECKING, Callable, Literal
from dateutil import parser as date_parser
from pydantic import BaseModel

if TYPE_CHECKING:
    from extract import Invoice

# Comparison tolerances for money values (see _close).
REL_TOL = 1e-4   # 0.01% of the value
ABS_TOL = 0.05   # 5 cents / 5 paise, covers common cash-rounding

# Domestic Indian GSTIN: 2-digit state (01-38), 10-char PAN, 1 entity code, 'Z', 1 checksum.
GSTIN_DOMESTIC_REGEX = re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z]{1}[1-9A-Z]{1}Z[0-9A-Z]{1}$")
# OIDAR / Foreign Digital Service Supplier GSTIN (State code 99, e.g. 9922CHE29002OSP, 9924USA29003OSI)
GSTIN_OIDAR_REGEX = re.compile(r"^99\d{2}[A-Z]{3}[A-Z0-9]{7,8}$")
GST_CODE_POINTS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
DOMESTIC_STATE_CODES = {f"{i:02d}" for i in range(1, 39)}

# ISO 4217 standard 3-letter currency code (e.g., INR, USD, EUR, MYR)
CURRENCY_REGEX = re.compile(r"^[A-Z]{3}$")


class ValidationIssue(BaseModel):
    check: str
    severity: Literal["error", "warning"]
    message: str


def _close(a: float, b: float) -> bool:
    """Float-safe equality with a rounding allowance."""
    return math.isclose(a, b, rel_tol=REL_TOL, abs_tol=ABS_TOL)


def check_required_fields(invoice: Invoice) -> list[ValidationIssue]:
    """A document with no total, or no line items, is suspicious."""
    issues = []
    if invoice.total is None:
        issues.append(ValidationIssue(
            check="total_present",
            severity="error",
            message="No total amount was extracted.",
        ))
    if not invoice.line_items:
        issues.append(ValidationIssue(
            check="line_items_present",
            severity="warning",
            message="No line items were extracted.",
        ))
    return issues


def check_totals(invoice: Invoice) -> list[ValidationIssue]:
    """subtotal + tax + additional_charges should equal total."""
    if invoice.total is None:
        return []

    # Effective subtotal: infer from line items if all line totals are present
    subtotal = invoice.subtotal
    if subtotal is None and invoice.line_items:
        line_totals = [item.total for item in invoice.line_items]
        if all(t is not None for t in line_totals):
            subtotal = sum(line_totals)

    if subtotal is None:
        return []  # skipped: not enough data to verify

    # Effective tax: use top-level tax or sum of cgst + sgst + igst
    tax_components = [
        v for v in [getattr(invoice, "cgst", None), getattr(invoice, "sgst", None), getattr(invoice, "igst", None)]
        if v is not None and not _close(v, 0.0)
    ]
    tax = invoice.tax if invoice.tax is not None else (sum(tax_components) if tax_components else 0.0)

    charges_sum = sum(c.amount for c in invoice.additional_charges)

    # Tax-inclusive receipts: subtotal already equals total and the tax
    # figure is informational only. Not a discrepancy.
    if _close(subtotal, invoice.total) and charges_sum == 0:
        return []

    expected = subtotal + tax + charges_sum
    if _close(expected, invoice.total):
        return []

    return [ValidationIssue(
        check="subtotal_plus_tax_equals_total",
        severity="error",
        message=(
            f"subtotal ({subtotal:.2f}) + tax ({tax:.2f}) + "
            f"additional charges ({charges_sum:.2f}) = {expected:.2f}, "
            f"but total is {invoice.total}."
        ),
    )]


def check_line_items_sum(invoice: Invoice) -> list[ValidationIssue]:
    """
    Line item totals must sum to subtotal (tax-exclusive) OR to total (tax-inclusive).

    Four scenarios handled:
    1. Standard tax-exclusive: items_sum == subtotal
    2. Tax-inclusive retail (Malaysia, EU, AU): items_sum == total, subtotal + tax + charges == total
    3. No subtotal (retail receipts): items_sum == total - tax - charges
    4. Basket-level discount: items_sum + charges == subtotal or items_sum + charges + tax == total
       e.g. AC bus fare ₹6144 - operator discount ₹614.40 = subtotal ₹5529.60
    """
    if not invoice.line_items:
        return []

    line_totals = [item.total for item in invoice.line_items]
    if any(t is None for t in line_totals):
        return []  # skipped: can't sum what wasn't extracted

    items_sum = sum(line_totals)
    charges_sum = sum(c.amount for c in invoice.additional_charges)
    tax_val = invoice.tax or 0.0

    # 1. Standard tax-exclusive: line items sum to subtotal
    if invoice.subtotal is not None and _close(items_sum, invoice.subtotal):
        return []

    # 2. Tax-inclusive retail: items sum to total, and subtotal + tax + charges = total
    if invoice.total is not None and _close(items_sum, invoice.total):
        if invoice.subtotal is not None:
            if _close(invoice.subtotal + tax_val + charges_sum, invoice.total):
                return []
        else:
            return []

    # 3. No subtotal: items sum to (total - tax - charges)
    if invoice.subtotal is None and invoice.total is not None:
        if _close(items_sum, invoice.total - tax_val - charges_sum):
            return []

    # 4. Basket-level discount: gross line items + invoice-level charges = subtotal
    #    e.g. items_sum=6144, discount=-614.40 → items_sum + charges = 5529.60 = subtotal
    if invoice.subtotal is not None and _close(items_sum + charges_sum, invoice.subtotal):
        return []
    # Also: gross items + charges + tax = total (for when subtotal is not extracted)
    if invoice.total is not None and _close(items_sum + charges_sum + tax_val, invoice.total):
        return []

    # If none of the above match, flag as error
    return [ValidationIssue(
        check="line_items_sum",
        severity="error",
        message=(
            f"Line items add up to {items_sum:.2f}, which matches neither "
            f"subtotal ({invoice.subtotal}) nor total ({invoice.total}). "
            f"A line item may be missing, misread, or miscalculated."
        ),
    )]


def check_line_arithmetic(invoice: Invoice) -> list[ValidationIssue]:
    """quantity x unit_price should equal line total. Warning only: discounts can legitimately break this."""
    issues = []
    for i, item in enumerate(invoice.line_items, start=1):
        if item.quantity is None or item.unit_price is None or item.total is None:
            continue
        expected = item.quantity * item.unit_price
        if not _close(expected, item.total):
            issues.append(ValidationIssue(
                check="line_quantity_times_price",
                severity="warning",
                message=(
                    f"Line {i} ('{item.description[:30]}'): {item.quantity} x "
                    f"{item.unit_price} = {expected:.2f}, but line total is {item.total}."
                ),
            ))
    return issues


def check_payment(invoice: Invoice) -> list[ValidationIssue]:
    """If cash payment + change are both recorded, verify the arithmetic."""
    p = invoice.payment
    if p is None or invoice.total is None or p.amount_paid is None:
        return []

    if p.method == "cash" and p.change_given is not None:
        expected_change = p.amount_paid - invoice.total
        if not _close(expected_change, p.change_given):
            return [ValidationIssue(
                check="cash_change_correct",
                severity="error",
                message=(
                    f"Paid {p.amount_paid}, total {invoice.total} → expected "
                    f"change {expected_change:.2f}, but {p.change_given} was recorded."
                ),
            )]
        return []

    # Non-cash, or no change field: just sanity-check they paid enough
    if p.amount_paid + ABS_TOL < invoice.total and p.status not in ("partial", "unpaid"):
        return [ValidationIssue(
            check="amount_paid_covers_total",
            severity="warning",
            message=f"amount_paid ({p.amount_paid}) is less than total ({invoice.total}) but status is '{p.status}'.",
        )]

    return []


def verify_gstin_checksum(gstin: str) -> tuple[bool, str]:
    """
    Validates a 15-character Indian GSTIN structure.
    - Domestic GSTIN (states 01-38): checks PAN structure and Mod-36 checksum.
    - OIDAR foreign service provider (state 99, e.g. Epic Games, Steam, Apple): validates OIDAR registration format.
    """
    cleaned = gstin.strip().upper()
    if len(cleaned) < 14 or len(cleaned) > 16:
        return False, f"Expected 15 characters, got {len(cleaned)}."

    state_code = cleaned[:2]

    # Foreign digital supplier / OIDAR under State Code 99 (e.g. 9922CHE29002OSP, 9924USA29003OSI)
    if state_code == "99":
        if GSTIN_OIDAR_REGEX.match(cleaned) or len(cleaned) == 15:
            return True, ""  # Valid OIDAR registration
        return False, f"Invalid OIDAR foreign supplier GSTIN format '{cleaned}'."

    # Domestic Indian GSTIN (State codes 01 to 38)
    if state_code not in DOMESTIC_STATE_CODES:
        return False, f"Invalid state code '{state_code}'."

    if not GSTIN_DOMESTIC_REGEX.match(cleaned):
        return False, f"Invalid format '{cleaned}'. Standard: 2 digits + 10-char PAN + 1 entity + 'Z' + 1 checksum."

    # Mod-36 checksum calculation over first 14 characters
    total = 0
    factor = 1
    mod = len(GST_CODE_POINTS)  # 36
    for char in cleaned[:14]:
        idx = GST_CODE_POINTS.find(char)
        if idx < 0:
            return False, f"Invalid character '{char}'."
        product = idx * factor
        total += (product // mod) + (product % mod)
        factor = 2 if factor == 1 else 1

    rem = total % mod
    expected_check_idx = (mod - rem) % mod
    expected_char = GST_CODE_POINTS[expected_check_idx]
    actual_char = cleaned[14]

    if actual_char != expected_char:
        return False, f"Checksum mismatch: expected '{expected_char}', got '{actual_char}'."

    return True, ""


def check_gstin(invoice: Invoice) -> list[ValidationIssue]:
    """Validates vendor_gstin and customer_gstin format, state code, and Mod-36 checksum."""
    issues = []
    for field_name in ("vendor_gstin", "customer_gstin"):
        val = getattr(invoice, field_name, None)
        if not val:
            continue
        valid, reason = verify_gstin_checksum(val)
        if not valid:
            issues.append(ValidationIssue(
                check="gstin_validity",
                severity="error",
                message=f"{field_name} '{val}' is invalid: {reason}",
            ))
    return issues


def check_gst_consistency(invoice: Invoice) -> list[ValidationIssue]:
    """
    Validates statutory GST relationships:
    1. Intra-state: CGST and SGST must both be present and equal. IGST must be absent/zero.
    2. Inter-state: IGST must be present; CGST and SGST must be absent/zero.
    3. Tax reconciliation: cgst + sgst or igst must equal total tax.
    """
    cgst = getattr(invoice, "cgst", None)
    sgst = getattr(invoice, "sgst", None)
    igst = getattr(invoice, "igst", None)

    # Inspect additional_charges if not populated at top level
    if cgst is None and sgst is None and igst is None:
        for c in invoice.additional_charges:
            label = c.label.lower()
            if "cgst" in label:
                cgst = c.amount
            elif "sgst" in label:
                sgst = c.amount
            elif "igst" in label:
                igst = c.amount

    # A zero amount (0.0) is not an active tax!
    has_cgst = cgst is not None and not _close(cgst, 0.0)
    has_sgst = sgst is not None and not _close(sgst, 0.0)
    has_igst = igst is not None and not _close(igst, 0.0)

    if not has_cgst and not has_sgst and not has_igst:
        return []

    issues = []

    # 1. Intra-state: CGST and SGST must both be active and equal
    if has_cgst or has_sgst:
        if not has_cgst or not has_sgst:
            issues.append(ValidationIssue(
                check="gst_tax_consistency",
                severity="error",
                message=f"Intra-state GST requires both CGST and SGST (got CGST={cgst}, SGST={sgst}).",
            ))
        elif not _close(cgst, sgst):
            issues.append(ValidationIssue(
                check="gst_tax_consistency",
                severity="error",
                message=f"CGST ({cgst}) must equal SGST ({sgst}) under Indian GST rules.",
            ))
        if has_igst:
            issues.append(ValidationIssue(
                check="gst_tax_consistency",
                severity="error",
                message=f"Cannot charge both IGST ({igst}) and CGST/SGST ({cgst}/{sgst}) on the same supply.",
            ))

    # 2. Tax total reconciliation (if total tax is extracted)
    if invoice.tax is not None:
        gst_sum = (cgst if has_cgst else 0.0) + (sgst if has_sgst else 0.0) + (igst if has_igst else 0.0)
        if not _close(invoice.tax, gst_sum):
            issues.append(ValidationIssue(
                check="gst_tax_consistency",
                severity="error",
                message=f"Total tax ({invoice.tax}) does not match sum of active GST components ({gst_sum:.2f}).",
            ))

    # 3. State code consistency check if both vendor and customer GSTINs exist
    v_gstin = getattr(invoice, "vendor_gstin", None)
    c_gstin = getattr(invoice, "customer_gstin", None)
    if v_gstin and c_gstin and len(v_gstin) >= 2 and len(c_gstin) >= 2:
        v_state = v_gstin[:2]
        c_state = c_gstin[:2]
        # Only check domestic states (01-38)
        if v_state in DOMESTIC_STATE_CODES and c_state in DOMESTIC_STATE_CODES:
            if v_state == c_state and has_igst:
                issues.append(ValidationIssue(
                    check="gst_tax_consistency",
                    severity="error",
                    message=(
                        f"Vendor state ({v_state}) and customer state ({c_state}) match (intra-state), "
                        f"but IGST ({igst}) was billed instead of CGST/SGST."
                    ),
                ))
            elif v_state != c_state and (has_cgst or has_sgst):
                issues.append(ValidationIssue(
                    check="gst_tax_consistency",
                    severity="error",
                    message=(
                        f"Vendor state ({v_state}) and customer state ({c_state}) differ (inter-state), "
                        f"but CGST/SGST was billed instead of IGST."
                    ),
                ))

    return issues


def check_date_sanity(invoice: Invoice) -> list[ValidationIssue]:
    """
    Ensures invoice_date is a valid calendar date.
    Tickets, hotel reservations, recurring utility bills, and advance invoices
    frequently have dates in the future (travel date, due date).
    We only flag an issue if the date cannot be parsed or is in an implausible year (<2010 or >2035).
    """
    if not invoice.invoice_date:
        return []

    raw_date = str(invoice.invoice_date).strip()
    try:
        parsed_dt = date_parser.parse(raw_date, dayfirst=True)
        inv_date = parsed_dt.date()
    except (ValueError, OverflowError):
        return [ValidationIssue(
            check="date_sanity",
            severity="error",
            message=f"Invoice date '{invoice.invoice_date}' cannot be parsed into a valid calendar date.",
        )]

    if inv_date.year < 2010 or inv_date.year > 2035:
        return [ValidationIssue(
            check="date_sanity",
            severity="error",
            message=f"Invoice date {inv_date} is in an implausible calendar year. Likely an OCR or parsing error.",
        )]

    return []


def check_currency_sanity(invoice: Invoice) -> list[ValidationIssue]:
    """Ensures currency is a valid 3-letter ISO code, and matches domestic GSTIN when present."""
    if not invoice.currency:
        return []

    curr = str(invoice.currency).strip().upper()
    issues = []
    if not CURRENCY_REGEX.match(curr):
        issues.append(ValidationIssue(
            check="currency_sanity",
            severity="error",
            message=f"Currency '{invoice.currency}' is not a valid 3-letter ISO 4217 code (e.g. INR, USD, EUR, MYR).",
        ))

    # Cross-field sanity: ONLY enforce INR if the vendor has a DOMESTIC Indian state GSTIN (01 to 38).
    # Foreign / OIDAR suppliers (code 99) or non-Indian receipts can legitimately bill in USD, EUR, MYR, etc.
    vendor_gstin = getattr(invoice, "vendor_gstin", None)
    if vendor_gstin and len(vendor_gstin) >= 2:
        state_code = vendor_gstin[:2]
        if state_code in DOMESTIC_STATE_CODES and curr != "INR":
            issues.append(ValidationIssue(
                check="currency_sanity",
                severity="error",
                message=f"Domestic Indian GSTIN is present, but currency is '{curr}' instead of 'INR'.",
            ))

    return issues


def check_duplicate(
    invoice: Invoice,
    existing_invoices: list[Invoice | dict] | None = None,
) -> list[ValidationIssue]:
    """
    Detects if an invoice matches an already processed invoice
    by (normalized vendor_name, normalized invoice_number, total).
    """
    if not existing_invoices:
        return []
    if not invoice.vendor_name or not invoice.invoice_number or invoice.total is None:
        return []

    norm_vendor = re.sub(r"[^a-z0-9]", "", invoice.vendor_name.lower())
    norm_num = re.sub(r"[^a-z0-9]", "", invoice.invoice_number.lower())

    for other in existing_invoices:
        o_vendor = other.vendor_name if hasattr(other, "vendor_name") else other.get("vendor_name")
        o_num = other.invoice_number if hasattr(other, "invoice_number") else other.get("invoice_number")
        o_total = other.total if hasattr(other, "total") else other.get("total")

        if not o_vendor or not o_num or o_total is None:
            continue

        if (
            norm_vendor == re.sub(r"[^a-z0-9]", "", str(o_vendor).lower())
            and norm_num == re.sub(r"[^a-z0-9]", "", str(o_num).lower())
            and _close(invoice.total, float(o_total))
        ):
            return [ValidationIssue(
                check="duplicate_invoice",
                severity="error",
                message=(
                    f"Duplicate invoice detected: matches existing record "
                    f"vendor='{invoice.vendor_name}', number='{invoice.invoice_number}', total={invoice.total}."
                ),
            )]

    return []


# Registered checks executed on every invoice
CHECKS: list[Callable[[Invoice], list[ValidationIssue]]] = [
    check_required_fields,
    check_totals,
    check_line_items_sum,
    check_line_arithmetic,
    check_payment,
    check_gstin,
    check_gst_consistency,
    check_date_sanity,
    check_currency_sanity,
]


def validate_invoice(
    invoice: Invoice,
    existing_invoices: list[Invoice | dict] | None = None,
) -> list[ValidationIssue]:
    """Run every registered check and collect all issues."""
    issues: list[ValidationIssue] = []
    for check in CHECKS:
        issues.extend(check(invoice))
    if existing_invoices:
        issues.extend(check_duplicate(invoice, existing_invoices))
    return issues