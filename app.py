"""
FlowExtract: Intelligent AP Document Processing & Human-in-the-Loop Review Workspace.

Design System inspired by Google Stitch, Dribbble Fintech, and Mobbin (Ramp/Brex AP patterns):
- Executive KPI Metric Bar
- High-density split-pane layout
- Native PyMuPDF multi-page scrollable PDF rendering
- Structured audit cards with live validation badges
- One-click batch export (Summary + Line Items ZIP)
"""

from __future__ import annotations

import io
from pathlib import Path
from PIL import Image
import streamlit as st

import pymupdf  # PyMuPDF for high-res PDF rendering
from extract import AdditionalCharge, Invoice, LineItem, Payment
from ui_logic import (
    compute_kpis,
    generate_export_zip,
    load_results,
    save_correction,
)

# -----------------------------------------------------------------------------
# Streamlit Page Setup & Custom Modern Design System (CSS)
# -----------------------------------------------------------------------------
st.set_page_config(
    page_title="FlowExtract — AP Review Workspace",
    page_icon="⚡",
    layout="wide",
    initial_sidebar_state="expanded",
)

MODERN_CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500&display=swap');

html, body, [class*="css"] {
    font-family: 'Plus Jakarta Sans', -apple-system, BlinkMacSystemFont, sans-serif;
    color: #0F172A;
}

/* Background */
.stApp {
    background-color: #F8FAFC;
}

/* Main Container spacing */
.block-container {
    padding-top: 1.5rem !important;
    padding-bottom: 2.5rem !important;
    max-width: 98% !important;
}

/* Header & Typography */
h1, h2, h3, h4 {
    color: #0F172A;
    font-weight: 700;
    letter-spacing: -0.02em;
}

/* KPI Metric Cards */
.kpi-container {
    display: flex;
    gap: 16px;
    margin-bottom: 24px;
    flex-wrap: wrap;
}
.kpi-card {
    background: #FFFFFF;
    border: 1px solid #E2E8F0;
    border-radius: 12px;
    padding: 16px 20px;
    flex: 1;
    min-width: 200px;
    box-shadow: 0 1px 3px rgba(15, 23, 42, 0.04);
}
.kpi-label {
    font-size: 11px;
    font-weight: 600;
    text-transform: uppercase;
    color: #64748B;
    letter-spacing: 0.05em;
    margin-bottom: 4px;
}
.kpi-value {
    font-size: 26px;
    font-weight: 700;
    color: #0F172A;
    line-height: 1.2;
}
.kpi-sub {
    font-size: 12px;
    font-weight: 500;
    color: #10B981;
    margin-top: 4px;
}
.kpi-sub.warning {
    color: #F59E0B;
}

/* Audit Cards */
.audit-card {
    background: #FFFFFF;
    border: 1px solid #E2E8F0;
    border-radius: 12px;
    padding: 18px 20px;
    margin-bottom: 16px;
    box-shadow: 0 1px 3px rgba(15, 23, 42, 0.03);
}
.audit-card-title {
    font-size: 13px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: #334155;
    margin-bottom: 12px;
    display: flex;
    align-items: center;
    gap: 8px;
}

/* Status Pills */
.status-pill {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 4px 10px;
    border-radius: 20px;
    font-size: 12px;
    font-weight: 600;
}
.status-approved {
    background: #ECFDF5;
    color: #065F46;
    border: 1px solid #A7F3D0;
}
.status-review {
    background: #FFFBEB;
    color: #92400E;
    border: 1px solid #FDE68A;
}
.status-corrected {
    background: #EEF2FF;
    color: #3730A3;
    border: 1px solid #C7D2FE;
}

/* Scrollable preview container */
.preview-scroll-container {
    max-height: 780px;
    overflow-y: auto;
    border: 1px solid #E2E8F0;
    border-radius: 12px;
    padding: 12px;
    background: #525659;
}

/* Custom form inputs */
div[data-baseweb="input"] {
    border-radius: 8px !important;
}
</style>
"""
st.markdown(MODERN_CSS, unsafe_allow_html=True)

# -----------------------------------------------------------------------------
# Data Loading & Global Aggregations
# -----------------------------------------------------------------------------
results = load_results()

if not results:
    st.info("No extracted records found in `output/`. Run `python extract.py` first to process documents.")
    st.stop()

kpis = compute_kpis(results)

# -----------------------------------------------------------------------------
# Top Navigation Bar & Action Header
# -----------------------------------------------------------------------------
col_nav_title, col_nav_export = st.columns([3, 1])

with col_nav_title:
    st.markdown("### ⚡ FlowExtract `AP Workspace`")
    st.caption("Commercial Document Extraction & Deterministic Statutory Audit Pipeline")

with col_nav_export:
    zip_bytes = generate_export_zip(results)
    st.download_button(
        label="📥 Export Batch (ZIP/CSV)",
        data=zip_bytes,
        file_name="invoice_extraction_batch.zip",
        mime="application/zip",
        use_container_width=True,
    )

# -----------------------------------------------------------------------------
# Executive KPI Ribbon (Ramp / Brex Fintech Pattern)
# -----------------------------------------------------------------------------
col_k1, col_k2, col_k3, col_k4 = st.columns(4)

with col_k1:
    st.markdown(f"""
    <div class="kpi-card">
        <div class="kpi-label">Total Invoices</div>
        <div class="kpi-value">{kpis['total_docs']}</div>
        <div class="kpi-sub">100% Processed</div>
    </div>
    """, unsafe_allow_html=True)

with col_k2:
    st.markdown(f"""
    <div class="kpi-card">
        <div class="kpi-label">STP Auto-Approved</div>
        <div class="kpi-value">{kpis['stp_rate']}%</div>
        <div class="kpi-sub">{kpis['auto_approved']} touchless approvals</div>
    </div>
    """, unsafe_allow_html=True)

with col_k3:
    is_warn = "warning" if kpis['needs_review'] > 0 else ""
    st.markdown(f"""
    <div class="kpi-card">
        <div class="kpi-label">Requires Review</div>
        <div class="kpi-value">{kpis['needs_review']}</div>
        <div class="kpi-sub {is_warn}">{"Audits pending" if kpis['needs_review'] > 0 else "All clean"}</div>
    </div>
    """, unsafe_allow_html=True)

with col_k4:
    usd_str = f"+ ${kpis['total_spend_usd']:,.2f} USD" if kpis['total_spend_usd'] > 0 else ""
    st.markdown(f"""
    <div class="kpi-card">
        <div class="kpi-label">Tracked Spend</div>
        <div class="kpi-value">₹{kpis['total_spend_inr']:,.2f}</div>
        <div class="kpi-sub">{usd_str or "Audited & reconciled"}</div>
    </div>
    """, unsafe_allow_html=True)

st.markdown("<div style='height: 12px;'></div>", unsafe_allow_html=True)

# -----------------------------------------------------------------------------
# Sidebar: Filter Segments & File Selection List
# -----------------------------------------------------------------------------
st.sidebar.markdown("### 📁 Document Queue")

filter_mode = st.sidebar.radio(
    "Filter View",
    ["All Documents", "⚠️ Needs Review Only", "✓ Auto-Approved Only"],
    index=0,
    label_visibility="collapsed",
)

if filter_mode == "⚠️ Needs Review Only":
    visible_results = [r for r in results if r[2].needs_review]
elif filter_mode == "✓ Auto-Approved Only":
    visible_results = [r for r in results if not r[2].needs_review]
else:
    visible_results = results

if not visible_results:
    st.sidebar.success("No files matching this filter.")
    st.stop()

# Build high-density file labels
file_labels = []
for src_p, j_p, res in visible_results:
    if res.needs_review:
        badge = "⚠️"
    elif res.human_reviewed:
        badge = "✎"
    else:
        badge = "✓"
    file_labels.append(f"{badge} {j_p.stem}")

selected_label = st.sidebar.selectbox(
    f"Invoices ({len(visible_results)})",
    file_labels,
    index=0,
)
selected_idx = file_labels.index(selected_label)
source_path, json_path, result = visible_results[selected_idx]
invoice = result.invoice

# -----------------------------------------------------------------------------
# Main Split-Screen Workspace (Document Viewer vs. Audit Drawer)
# -----------------------------------------------------------------------------
col_viewer, col_audit = st.columns([1.1, 1.3], gap="medium")

# -----------------------------------------------------------------------------
# LEFT PANE: Sticky Multi-Page Document Viewer
# -----------------------------------------------------------------------------
with col_viewer:
    st.markdown("##### 📄 Source Document")

    if source_path is None:
        st.warning(f"No original source file found for `{json_path.stem}` in `samples/`.")

    elif source_path.suffix.lower() == ".pdf":
        try:
            doc = pymupdf.open(source_path)
            num_pages = len(doc)
            st.caption(f"PDF Document · {num_pages} Page(s) · {source_path.name}")

            with st.container(height=740):
                for page_num in range(num_pages):
                    page = doc[page_num]
                    # Render page at 150 DPI for crisp visual readability
                    pix = page.get_pixmap(matrix=pymupdf.Matrix(150 / 72, 150 / 72))
                    img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
                    st.image(
                        img,
                        caption=f"Page {page_num + 1} of {num_pages}",
                        use_container_width=True,
                    )
            doc.close()
        except Exception as e:
            st.error(f"Error rendering PDF: {e}")

    elif source_path.suffix.lower() == ".eml":
        st.caption(f"RFC-822 Email Document · {source_path.name}")
        from ingest import parse_eml_text
        eml_text = parse_eml_text(source_path)

        with st.container(height=740):
            st.markdown("""
            <div style="background: #FFFFFF; border: 1px solid #CBD5E1; border-radius: 8px; padding: 16px; font-family: 'JetBrains Mono', monospace; font-size: 13px;">
            """, unsafe_allow_html=True)
            st.text(eml_text)
            st.markdown("</div>", unsafe_allow_html=True)

    else:
        # Standard Images (PNG, JPG, WEBP)
        st.caption(f"Image Document · {source_path.name}")
        with st.container(height=740):
            st.image(str(source_path), use_container_width=True)

# -----------------------------------------------------------------------------
# RIGHT PANE: Structured Audit & Correction Drawer
# -----------------------------------------------------------------------------
with col_audit:
    # Header Status Bar
    header_col1, header_col2 = st.columns([2, 1])

    with header_col1:
        if result.needs_review:
            st.markdown('<span class="status-pill status-review">⚠️ Review Required</span>', unsafe_allow_html=True)
        elif result.human_reviewed:
            st.markdown('<span class="status-pill status-corrected">✎ Human Corrected</span>', unsafe_allow_html=True)
        else:
            st.markdown('<span class="status-pill status-approved">✓ Auto-Approved</span>', unsafe_allow_html=True)

    with header_col2:
        model_name = result.model_used or "gemini-flash"
        st.caption(f"Model: `{model_name}`")

    # Editable Review Form
    with st.form(key=f"audit_form_{json_path.stem}"):

        # 1. Vendor & Invoice Metadata
        st.markdown("""
        <div class="audit-card-title">🏢 Vendor & Invoice Metadata</div>
        """, unsafe_allow_html=True)

        m_col1, m_col2 = st.columns(2)
        vendor_name = m_col1.text_input("Vendor Name", value=invoice.vendor_name or "")
        invoice_date = m_col2.text_input("Invoice Date", value=invoice.invoice_date or "")

        m_col3, m_col4, m_col5 = st.columns(3)
        invoice_number = m_col3.text_input("Invoice #", value=invoice.invoice_number or "")
        currency = m_col4.text_input("Currency", value=invoice.currency or "INR")
        document_type = m_col5.text_input("Doc Type", value=invoice.document_type or "invoice")

        st.markdown("<hr style='margin: 12px 0; border: none; border-top: 1px solid #F1F5F9;'/>", unsafe_allow_html=True)

        # 2. Statutory & Tax (GST / OIDAR)
        st.markdown("""
        <div class="audit-card-title">🏛️ Tax & Statutory Compliance (GST)</div>
        """, unsafe_allow_html=True)

        g_col1, g_col2 = st.columns(2)
        vendor_gstin = g_col1.text_input("Vendor GSTIN", value=invoice.vendor_gstin or "")
        customer_gstin = g_col2.text_input("Customer GSTIN", value=invoice.customer_gstin or "")

        t_col1, t_col2, t_col3 = st.columns(3)
        cgst = t_col1.number_input("CGST", value=invoice.cgst or 0.0, format="%.2f")
        sgst = t_col2.number_input("SGST", value=invoice.sgst or 0.0, format="%.2f")
        igst = t_col3.number_input("IGST", value=invoice.igst or 0.0, format="%.2f")

        st.markdown("<hr style='margin: 12px 0; border: none; border-top: 1px solid #F1F5F9;'/>", unsafe_allow_html=True)

        # 3. Line Items Grid
        st.markdown("""
        <div class="audit-card-title">📦 Itemized Line Items</div>
        """, unsafe_allow_html=True)

        item_rows = [
            {
                "description": li.description,
                "quantity": li.quantity or 1.0,
                "unit_price": li.unit_price or 0.0,
                "total": li.total or 0.0,
                "grouped_with": li.grouped_with or "",
            }
            for li in invoice.line_items
        ]

        edited_items = st.data_editor(
            item_rows,
            num_rows="dynamic",
            use_container_width=True,
            key=f"editor_items_{json_path.stem}",
        )

        st.markdown("<hr style='margin: 12px 0; border: none; border-top: 1px solid #F1F5F9;'/>", unsafe_allow_html=True)

        # 4. Financial Totals & Additional Charges
        st.markdown("""
        <div class="audit-card-title">💰 Financial Reconciliation</div>
        """, unsafe_allow_html=True)

        f_col1, f_col2, f_col3 = st.columns(3)
        subtotal = f_col1.number_input("Subtotal", value=invoice.subtotal or 0.0, format="%.2f")
        tax = f_col2.number_input("Total Tax", value=invoice.tax or 0.0, format="%.2f")
        total = f_col3.number_input("Grand Total", value=invoice.total or 0.0, format="%.2f")

        # Additional Charges table (discounts, fees)
        charges_data = [{"label": c.label, "amount": c.amount} for c in invoice.additional_charges]
        edited_charges = st.data_editor(
            charges_data,
            num_rows="dynamic",
            use_container_width=True,
            key=f"editor_charges_{json_path.stem}",
            column_config={
                "label": st.column_config.TextColumn("Charge / Discount Label"),
                "amount": st.column_config.NumberColumn("Amount (Negative for Discount)", format="%.2f"),
            },
        )

        # 5. Validation Audit Callouts
        st.markdown("<hr style='margin: 12px 0; border: none; border-top: 1px solid #F1F5F9;'/>", unsafe_allow_html=True)
        st.markdown("""
        <div class="audit-card-title">🛡️ Deterministic Validation Audit</div>
        """, unsafe_allow_html=True)

        if result.validation_issues:
            for issue in result.validation_issues:
                if issue.severity == "error":
                    st.error(f"**[{issue.check}]**: {issue.message}")
                else:
                    st.warning(f"**[{issue.check}]**: {issue.message}")
        else:
            st.success("✓ All 9 deterministic statutory and arithmetic checks passed cleanly.")

        # Submit Action Button
        btn_col1, btn_col2 = st.columns([2, 1])
        with btn_col1:
            submitted = st.form_submit_button("💾 Save & Verify Correction", type="primary", use_container_width=True)

        if submitted:
            corrected_inv = Invoice(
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
                        quantity=row.get("quantity"),
                        unit_price=row.get("unit_price"),
                        total=row.get("total"),
                        grouped_with=row.get("grouped_with") or None,
                    )
                    for row in edited_items if row.get("description")
                ],
                subtotal=subtotal,
                cgst=cgst or None,
                sgst=sgst or None,
                igst=igst or None,
                tax=tax,
                additional_charges=[
                    AdditionalCharge(label=row["label"], amount=row["amount"])
                    for row in edited_charges if row.get("label")
                ],
                total=total,
                payment=invoice.payment,
            )

            result.invoice = corrected_inv
            saved = save_correction(json_path, result)

            if saved.needs_review:
                st.error("Correction saved, but mathematical/statutory issues remain. Check the audit messages above.")
            else:
                st.success("Invoice successfully reconciled and approved!")
            st.rerun()
