"""Quick self-checks for validate.py. Run: python test_validate.py"""
from datetime import date, timedelta
from extract import AdditionalCharge, Invoice, LineItem
from validate import validate_invoice

def names(issues):
    return {i.check for i in issues}

# 1. A clean, consistent invoice produces no issues.
clean = Invoice(
    vendor_name="Shop",
    invoice_date="2025-05-10",
    invoice_number="INV-001",
    currency="INR",
    line_items=[LineItem(description="Widget", quantity=2, unit_price=5, total=10)],
    subtotal=10, tax=1, total=11,
)
assert validate_invoice(clean) == [], "clean invoice should pass"

# 2. A confidently-wrong total is caught.
bad_total = clean.model_copy(update={"total": 15})
assert "subtotal_plus_tax_equals_total" in names(validate_invoice(bad_total))

# 3. A missing line item is caught (items sum to 10, subtotal says 100).
missing_item = clean.model_copy(update={"subtotal": 100, "tax": 6, "total": 106})
assert "line_items_sum" in names(validate_invoice(missing_item))

# 4. Tax-inclusive receipt shape (like the McDonald's one): no subtotal,
#    line totals not extracted. Nothing to verify, so no errors.
receipt = Invoice(
    vendor_name="Burger place",
    line_items=[
        LineItem(description="2 M McChicken", quantity=2, total=19.0),
        LineItem(description="2 M Coke", quantity=2),
        LineItem(description="2 M Fries", quantity=2),
    ],
    tax=1.08, total=19.0,
)
assert not [i for i in validate_invoice(receipt) if i.severity == "error"]

# 5. Small rounding differences are tolerated.
rounded = Invoice(line_items=[LineItem(description="a", total=10.0)],
                  subtotal=10.0, tax=0.60, total=10.63)
assert validate_invoice(rounded) == [], "3-cent rounding should be tolerated"

# 6. Missing total is an error.
no_total = Invoice(line_items=[LineItem(description="a", total=10.0)])
assert "total_present" in names(validate_invoice(no_total))

# 7. quantity x price mismatch is a warning, not an error.
bad_line = Invoice(
    line_items=[LineItem(description="Widget", quantity=2, unit_price=5, total=12)],
    subtotal=12, tax=0, total=12,
)
issues = validate_invoice(bad_line)
assert names(issues) == {"line_quantity_times_price"}
assert issues[0].severity == "warning"

# 8. GSTIN validation: valid passes, bad format or bad checksum fails.
valid_gst_invoice = clean.model_copy(update={"vendor_gstin": "09AAAUP8175A1ZG"})
assert "gstin_validity" not in names(validate_invoice(valid_gst_invoice))

bad_gst_format = clean.model_copy(update={"vendor_gstin": "123INVALID"})
assert "gstin_validity" in names(validate_invoice(bad_gst_format))

bad_gst_checksum = clean.model_copy(update={"vendor_gstin": "09AAAUP8175A1ZZ"})
assert "gstin_validity" in names(validate_invoice(bad_gst_checksum))

# 9. Line items sum: if items sum to neither subtotal nor total, it must fail line_items_sum
bad_items_sum = Invoice(
    line_items=[LineItem(description="Item", total=50.0)],
    subtotal=100.0,
    tax=18.0,
    total=118.0,
)
assert "line_items_sum" in names(validate_invoice(bad_items_sum))

# 10. CGST / SGST / IGST consistency
# Intra-state: CGST must equal SGST
gst_balanced = clean.model_copy(update={"cgst": 0.5, "sgst": 0.5, "tax": 1.0})
assert "gst_tax_consistency" not in names(validate_invoice(gst_balanced))

gst_imbalanced = clean.model_copy(update={"cgst": 0.4, "sgst": 0.6, "tax": 1.0})
assert "gst_tax_consistency" in names(validate_invoice(gst_imbalanced))

# Both IGST and CGST cannot be present on the same invoice
gst_both = clean.model_copy(update={"cgst": 0.5, "sgst": 0.5, "igst": 1.0})
assert "gst_tax_consistency" in names(validate_invoice(gst_both))

# State mismatch: same state (09 and 09) cannot charge IGST
gst_state_clash = clean.model_copy(update={
    "vendor_gstin": "09AAAUP8175A1ZG",  # UP (09)
    "customer_gstin": "09AAAUP8175A1ZG",  # UP (09)
    "igst": 1.0,
    "tax": 1.0,
})
assert "gst_tax_consistency" in names(validate_invoice(gst_state_clash))

# 11. Date sanity: implausible date and pre-2010 date fail, valid dates (including future flight tickets) pass
inv_ticket_future = clean.model_copy(update={"invoice_date": (date.today() + timedelta(days=20)).isoformat()})
assert "date_sanity" not in names(validate_invoice(inv_ticket_future)), "Future booking/ticket date should pass"

inv_implausible_future = clean.model_copy(update={"invoice_date": "2099-01-01"})
assert "date_sanity" in names(validate_invoice(inv_implausible_future))

inv_ancient = clean.model_copy(update={"invoice_date": "1999-01-01"})
assert "date_sanity" in names(validate_invoice(inv_ancient))

inv_gibberish_date = clean.model_copy(update={"invoice_date": "not-a-date"})
assert "date_sanity" in names(validate_invoice(inv_gibberish_date))

# 12. OIDAR foreign service provider GSTIN (state 99) passes, and can use USD
inv_oidar = clean.model_copy(update={
    "vendor_gstin": "9922CHE29002OSP",
    "currency": "USD",
})
assert "gstin_validity" not in names(validate_invoice(inv_oidar))
assert "currency_sanity" not in names(validate_invoice(inv_oidar))

# Domestic Indian GSTIN with non-INR currency fails
inv_gst_foreign_curr = clean.model_copy(update={
    "vendor_gstin": "09AAAUP8175A1ZG",
    "currency": "USD",
})
assert "currency_sanity" in names(validate_invoice(inv_gst_foreign_curr))

# 13. Duplicate detection
existing = [
    clean,
    Invoice(vendor_name="Other Store", invoice_number="INV-999", total=50.0),
]
duplicate_inv = Invoice(
    vendor_name="shop",  # lower case normalization test
    invoice_number="inv-001",  # lower case normalization test
    total=11.0,
)
assert "duplicate_invoice" in names(validate_invoice(duplicate_inv, existing_invoices=existing))

# Non-duplicate passes
diff_inv = Invoice(
    vendor_name="shop",
    invoice_number="inv-002",
    total=11.0,
)
assert "duplicate_invoice" not in names(validate_invoice(diff_inv, existing_invoices=existing))

# 14. Pre-tax discount / basket discount (e.g. redBus ticket)
# Bus Fare 6144.00 - Discount 614.40 = Subtotal 5529.60 + Tax 276.48 = Total 5806.08
inv_pretax_discount = Invoice(
    vendor_name="MAKEMYTRIP (INDIA) PRIVATE LIMITED",
    invoice_number="RGA26-A000102596",
    invoice_date="2026-05-31",
    currency="INR",
    line_items=[LineItem(description="Bus Fare", total=6144.0)],
    additional_charges=[AdditionalCharge(label="Operator discount", amount=-614.40)],
    subtotal=5529.60,
    cgst=138.24,
    sgst=138.24,
    tax=276.48,
    total=5806.08,
)
assert len(validate_invoice(inv_pretax_discount)) == 0, f"Expected 0 issues for pre-tax discount, got {validate_invoice(inv_pretax_discount)}"

print("All validation checks (including GST, line item sum, date/currency sanity, duplicates, pre-tax discounts) behaved as expected.")