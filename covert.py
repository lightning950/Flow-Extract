import fitz  # PyMuPDF
doc = fitz.open("samples/79-Asad.pdf")  # pick one of your 6
page = doc[0]
pix = page.get_pixmap(dpi=150)
pix.save("samples/fake_scanned_invoice.png")
doc.close()
print("Saved samples/fake_scanned_invoice.png")