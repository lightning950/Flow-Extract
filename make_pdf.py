from fpdf import FPDF
pdf = FPDF()
pdf.add_page()
pdf.set_font("Helvetica", size=12)
lines = [
    "ACME ELECTRONICS PVT LTD",
    "TAX INVOICE",
    "",
    "Invoice No: INV-2026-0042",
    "Date: 15-09-2026",
    "",
    "Item                  Qty   Unit Price   Total",
    "USB-C Cable           3     150.00       450.00",
    "Wireless Mouse        1     899.00       899.00",
    "",
    "Subtotal:                           1349.00",
    "GST (18%):                           242.82",
    "Total:                               1591.82",
    "",
    "Payment Method: Cash",
    "Amount Paid: 1600.00",
    "Change: 8.18",
]

for line in lines:
    pdf.cell(0, 8, text=line, new_x="LMARGIN", new_y="NEXT")

pdf.output("samples/synthetic_invoice.pdf")
print("Saved samples/synthetic_invoice.pdf")