// Sample queue. All people, phone numbers and IDs are fictional.
// status: "review" | "verified" | "approved"
window.INVOICES = [
  {
    id: "1790203565047",
    vendor: "Harbour Stays",
    vendorGstin: "27AAHFH4120K1ZQ",
    buyerGstin: "",
    date: "2026-09-23",
    received: "2026-09-23T22:46:00",
    file: "payment_receipt.pdf",
    pages: 2,
    kind: "Rent receipt",
    status: "review",
    payee: { name: "Rohan Naik", phone: "98XXXXXX21", email: "rohan.naik@example.com" },
    unit: { name: "CB2-AC Bed B", rent: 11500, address: "Plot 14, Lake View Road, Dharamveer Nagar, Maharashtra 400604" },
    lines: [
      { desc: "Security deposit", qty: 1, rate: 19000, conf: 0.99 },
      { desc: "Maintenance charges", qty: 1, rate: 3900, conf: 0.91 }
    ],
    tax: 0, adjustments: 0, printedTotal: 21600,
    // Printed on the document but missed by extraction — the cause of the mismatch.
    docAdjust: { label: "Less: advance paid on 02 Sep", amount: -1300 },
    fields: { vendor: 0.99, number: 0.98, date: 0.97, vendorGstin: 0.72, buyerGstin: null },
    issues: [{
      kind: "math",
      title: "Total doesn't match line items",
      body: "The printed total is ₹1,300 less than the line items add up to. Check the document for a discount, account credit or earlier payment the extraction missed."
    }],
    model: "gemini-3.5-flash-lite"
  },
  {
    id: "HF27301000063471", vendor: "Bharti Airtel Limited", vendorGstin: "27AAACB2894G1ZP", buyerGstin: "30AAKCS9921M1Z4",
    date: "2026-08-06", file: "airtel_aug.pdf", pages: 1, kind: "Telecom bill", status: "review",
    lines: [{ desc: "Postpaid plan 599", qty: 1, rate: 599, conf: .99 }, { desc: "Add-on data pack", qty: 1, rate: 186, conf: .64 }],
    tax: 141.37, adjustments: 0, printedTotal: 926.37,
    fields: { vendor: .99, number: .97, date: .95, vendorGstin: .99, buyerGstin: .93 },
    issues: [{ kind: "low", title: "Low confidence on one line item", body: "“Add-on data pack” was read at 64% confidence. Compare the amount with the document before approving." }]
  },
  {
    id: "HF27301000032683", vendor: "Bharti Airtel Limited", vendorGstin: "27AAACB2894G1ZP", buyerGstin: "30AAKCS9921M1Z4",
    date: "2026-06-06", file: "airtel_jun.pdf", pages: 1, kind: "Telecom bill", status: "review",
    lines: [{ desc: "Postpaid plan 599", qty: 1, rate: 599, conf: .99 }, { desc: "International roaming", qty: 1, rate: 125, conf: .9 }],
    tax: 130.32, adjustments: 0, printedTotal: 854.32,
    fields: { vendor: .99, number: .99, date: .98, vendorGstin: .99, buyerGstin: .95 },
    issues: [{ kind: "dup", title: "Possible duplicate", body: "Same amount as HF27301000017908 from 06 May 2026. Confirm this is a separate billing period." }]
  },
  {
    id: "HF27301000079467", vendor: "Bharti Airtel Limited", vendorGstin: "27AAACB2894G1ZP", buyerGstin: "",
    date: "2026-09-06", file: "airtel_sep.pdf", pages: 1, kind: "Telecom bill", status: "review",
    lines: [{ desc: "Postpaid plan 799", qty: 1, rate: 792.59, conf: .97 }],
    tax: 142.67, adjustments: 0, printedTotal: 935.26,
    fields: { vendor: .99, number: .99, date: .98, vendorGstin: .99, buyerGstin: null },
    issues: [{ kind: "gst", title: "Buyer GSTIN missing", body: "Input tax credit can't be claimed without the buyer's GSTIN. Add it, or mark the bill as non-claimable." }]
  },
  {
    id: "HF26301000121159", vendor: "Bharti Airtel Limited", vendorGstin: "27AAACB2894G1ZP", buyerGstin: "30AAKCS9921M1Z4",
    date: "2026-03-06", file: "airtel_mar.pdf", pages: 1, kind: "Telecom bill", status: "verified",
    lines: [{ desc: "Postpaid plan 399", qty: 1, rate: 413.99, conf: .99 }], tax: 74.53, adjustments: 0, printedTotal: 488.52,
    fields: { vendor: .99, number: .99, date: .99, vendorGstin: .99, buyerGstin: .97 }, issues: []
  },
  {
    id: "HF27301000017908", vendor: "Bharti Airtel Limited", vendorGstin: "27AAACB2894G1ZP", buyerGstin: "30AAKCS9921M1Z4",
    date: "2026-05-06", file: "airtel_may.pdf", pages: 1, kind: "Telecom bill", status: "verified",
    lines: [{ desc: "Postpaid plan 599", qty: 1, rate: 599, conf: .99 }, { desc: "International roaming", qty: 1, rate: 125, conf: .96 }],
    tax: 130.32, adjustments: 0, printedTotal: 854.32,
    fields: { vendor: .99, number: .99, date: .99, vendorGstin: .99, buyerGstin: .98 }, issues: []
  },
  {
    id: "0605103101800040", vendor: "Wow! Momo Foods", vendorGstin: "19AABCW1785E1ZK", buyerGstin: "",
    date: "2026-10-18", file: "wowmomo_1018.pdf", pages: 1, kind: "Food receipt", status: "verified",
    lines: [{ desc: "Steam chicken momo", qty: 1, rate: 109.52, conf: .98 }], tax: 5.48, adjustments: 0, printedTotal: 115,
    fields: { vendor: .97, number: .96, date: .99, vendorGstin: .94, buyerGstin: null }, issues: []
  },
  {
    id: "SSI-2026-0412", vendor: "Saathire Social Impact Solutions Pvt Ltd", vendorGstin: "29AAPCS5512R1ZW", buyerGstin: "30AAKCS9921M1Z4",
    date: "2026-10-12", file: "saathire_0412.pdf", pages: 1, kind: "Service invoice", status: "verified",
    lines: [{ desc: "Platform fee", qty: 1, rate: 8.47, conf: .99 }], tax: 1.53, adjustments: 0, printedTotal: 10,
    fields: { vendor: .99, number: .99, date: .99, vendorGstin: .99, buyerGstin: .99 }, issues: []
  },
  {
    id: "INV/26-27/0981", vendor: "Konkan Office Supplies", vendorGstin: "30AAGFK7720B1Z1", buyerGstin: "30AAKCS9921M1Z4",
    date: "2026-10-09", file: "konkan_0981.pdf", pages: 1, kind: "Tax invoice", status: "approved",
    lines: [{ desc: "A4 copier paper, 75 gsm", qty: 10, rate: 265, conf: .99 }, { desc: "Whiteboard markers, box", qty: 4, rate: 180, conf: .98 }],
    tax: 607.6, adjustments: 0, printedTotal: 3977.6,
    fields: { vendor: .99, number: .99, date: .99, vendorGstin: .99, buyerGstin: .99 }, issues: []
  },
  {
    id: "GA-4471902", vendor: "Goa Electricity Department", vendorGstin: "", buyerGstin: "",
    date: "2026-10-02", file: "electricity_oct.pdf", pages: 2, kind: "Utility bill", status: "approved",
    lines: [{ desc: "Energy charges, 412 units", qty: 1, rate: 2348.4, conf: .97 }, { desc: "Fixed charges", qty: 1, rate: 150, conf: .99 }],
    tax: 0, adjustments: -48.4, printedTotal: 2450,
    fields: { vendor: .99, number: .98, date: .99, vendorGstin: null, buyerGstin: null }, issues: []
  }
];
