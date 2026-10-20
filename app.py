"""
Day 4: human-review UI.

Lists every processed file in the sidebar, flagging ones that need a
human look. The main panel shows the source document next to an
editable form. Saving writes the correction back through
ui_logic.save_correction, which re-validates rather than trusting the
human's edit blindly.
"""

import streamlit as st

from extract import AdditionalCharge, Invoice, LineItem, Payment
from ui_logic import load_results, save_correction

st.set_page_config(page_title="Invoice Review", layout="wide")
st.title("Invoice Extraction Review")

results = load_results()

if not results:
    st.info("No extracted files found. Run `python extract.py` first.")
    st.stop()

# --- Sidebar: pick a file -------------------------------------------------

show_flagged_only = st.sidebar.checkbox("Show only flagged files", value=False)

visible = [r for r in results if (r[2].needs_review or not show_flagged_only)]
flagged_count = sum(1 for r in results if r[2].needs_review)
st.sidebar.caption(f"{flagged_count} of {len(results)} file(s) need review")

labels = []
for source_path, json_path, result in visible:
    icon = "⚠️" if result.needs_review else ("✅" if result.human_reviewed else "·")
    labels.append(f"{icon} {json_path.stem}")

if not labels:
    st.sidebar.success("Nothing flagged.")
    st.stop()

selected_label = st.sidebar.radio("Files", labels, label_visibility="collapsed")
selected_index = labels.index(selected_label)
source_path, json_path, result = visible[selected_index]
invoice = result.invoice

# --- Main panel: source document + editable form --------------------------

col_preview, col_form = st.columns([1, 1.4])

with col_preview:
    st.subheader("Source document")
    if source_path is None:
        st.warning("No matching source file found in samples/ (renamed or deleted?).")
    elif source_path.suffix.lower() == ".pdf":
        st.caption(f"{source_path.name} (PDF preview not rendered — open the file directly)")
    elif source_path.suffix.lower() == ".eml":
        st.caption(f"{source_path.name} (Email receipt)")
        from ingest import parse_eml_text
        eml_preview = parse_eml_text(source_path)
        st.text_area("Email Content", eml_preview, height=450, disabled=True)
    else:
        st.image(str(source_path), use_container_width=True)

    if result.field_confidences:
        st.subheader("Model confidence")
        for fc in result.field_confidences:
            if fc.confidence == "low":
                st.error(f"**{fc.field}**: low — {fc.reason or 'no reason given'}")
            elif fc.confidence == "medium":
                st.warning(f"**{fc.field}**: medium — {fc.reason or 'no reason given'}")

    if result.validation_issues:
        st.subheader("Validation checks")
        for issue in result.validation_issues:
            (st.error if issue.severity == "error" else st.warning)(issue.message)

    if result.model_used:
        st.caption(f"Extracted via {result.model_used}")

with col_form:
    st.subheader("Extracted data (editable)")

    with st.form(key=f"form_{json_path.stem}"):
        c1, c2 = st.columns(2)
        vendor_name = c1.text_input("Vendor", invoice.vendor_name or "")
        invoice_date = c2.text_input("Date", invoice.invoice_date or "")

        c3, c4, c5 = st.columns(3)
        invoice_number = c3.text_input("Invoice #", invoice.invoice_number or "")
        currency = c4.text_input("Currency", invoice.currency or "")
        document_type = c5.text_input("Document type", invoice.document_type or "")

        g1, g2 = st.columns(2)
        vendor_gstin = g1.text_input("Vendor GSTIN", invoice.vendor_gstin or "")
        customer_gstin = g2.text_input("Customer GSTIN", invoice.customer_gstin or "")

        st.markdown("**Line items**")
        line_item_rows = [
            {
                "description": li.description,
                "quantity": li.quantity,
                "unit_price": li.unit_price,
                "total": li.total,
                "grouped_with": li.grouped_with or "",
            }
            for li in invoice.line_items
        ]
        edited_line_items = st.data_editor(
            line_item_rows, num_rows="dynamic", use_container_width=True,
            key=f"items_{json_path.stem}",
        )

        c6, c7, c_cgst, c_sgst, c_igst = st.columns(5)
        subtotal = c6.number_input("Subtotal", value=invoice.subtotal or 0.0)
        tax = c7.number_input("Tax", value=invoice.tax or 0.0)
        cgst = c_cgst.number_input("CGST", value=invoice.cgst or 0.0)
        sgst = c_sgst.number_input("SGST", value=invoice.sgst or 0.0)
        igst = c_igst.number_input("IGST", value=invoice.igst or 0.0)

        st.markdown("**Additional charges** (service charge, discount as negative, etc.)")
        charge_rows = [{"label": c.label, "amount": c.amount} for c in invoice.additional_charges]
        edited_charges = st.data_editor(
            charge_rows, num_rows="dynamic", use_container_width=True,
            key=f"charges_{json_path.stem}",
        )

        total = st.number_input("Total", value=invoice.total or 0.0)

        st.markdown("**Payment**")
        p = invoice.payment or Payment()
        c8, c9, c10, c11 = st.columns(4)
        pay_method = c8.text_input("Method", p.method or "")
        pay_status = c9.text_input("Status", p.status or "")
        amount_paid = c10.number_input("Amount paid", value=p.amount_paid or 0.0)
        change_given = c11.number_input("Change given", value=p.change_given or 0.0)

        submitted = st.form_submit_button("Save correction", type="primary")

        if submitted:
            corrected_invoice = Invoice(
                vendor_name=vendor_name or None,
                vendor_gstin=vendor_gstin or None,
                customer_gstin=customer_gstin or None,
                invoice_date=invoice_date or None,
                invoice_number=invoice_number or None,
                currency=currency or None,
                document_type=document_type or None,
                pricing_structure=invoice.pricing_structure,
                line_items=[
                    LineItem(
                        description=row["description"],
                        quantity=row["quantity"],
                        unit_price=row["unit_price"],
                        total=row["total"],
                        grouped_with=row["grouped_with"] or None,
                    )
                    for row in edited_line_items if row.get("description")
                ],
                subtotal=subtotal,
                tax=tax,
                cgst=cgst or None,
                sgst=sgst or None,
                igst=igst or None,
                additional_charges=[
                    AdditionalCharge(label=row["label"], amount=row["amount"])
                    for row in edited_charges if row.get("label")
                ],
                total=total,
                payment=Payment(
                    method=pay_method or None,
                    status=pay_status or None,
                    amount_paid=amount_paid or None,
                    change_given=change_given or None,
                ),
            )
            result.invoice = corrected_invoice
            saved = save_correction(json_path, result)

            if saved.needs_review:
                st.error("Saved, but a validation error remains — check the arithmetic above.")
            else:
                st.success("Saved and marked reviewed.")
            st.rerun()