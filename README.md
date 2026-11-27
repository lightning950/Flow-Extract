# FlowExtract

An Accounts Payable (AP) invoice extraction, deterministic validation, and human-in-the-loop review system.

FlowExtract ingests PDFs, scanned images, and `.eml` email receipts, extracts structured line-item and tax data with Gemini, runs pure-Python accounting and Indian GST checks, routes exceptions to a review queue, and exports reconciliation-ready Excel workbooks.

---

## Architecture & Data Flow

```mermaid
flowchart LR
    A["Input Files<br/>PDF, Image, EML"] --> B["ingest.py<br/>Text or Base64 Pages"]
    B --> C["extract.py<br/>Gemini Fallback Chain + Pydantic"]
    C --> D["validate.py & review_policy.py<br/>Arithmetic, GSTIN, Duplicates"]
    D --> E["output/*.json & audit/*.jsonl<br/>Extracted Records + Audit Log"]
    E --> F["server.py + React UI<br/>Queue, Viewer, Inline Review"]
    F --> G["Excel Workbook Export<br/>5 Sheets with Live Formulas"]
```

### Review Routing Logic

An LLM's confidence score can be wrong on arithmetic or statutory rules, so auto-approval is gated deterministically:

```mermaid
flowchart TD
    Start["Extracted or Edited Invoice"] --> Checks["Run Deterministic Checks<br/>Totals, Line Items, GSTIN, GST Split, Dates, Currency, Duplicates"]
    Checks --> Err{"Any severity = error?"}
    Err -- Yes --> Review["Needs Review"]
    Err -- No --> Diff{"abs(Difference) > 0.01<br/>and not human_reviewed?"}
    Diff -- Yes --> Review
    Diff -- No --> Conf{"Low confidence on<br/>gating field and not<br/>human_reviewed?"}
    Conf -- Yes --> Review
    Conf -- No --> Approved["Auto-Approved / Human Corrected"]
```

---

## Features

- **Multi-Format Ingestion (`ingest.py`)**
  - Handles native text PDFs, scanned PDFs (rendered via PyMuPDF), PNG/JPG/WebP images, and `.eml` email receipts.
- **Structured LLM Extraction (`extract.py`)**
  - Uses a model fallback chain (`gemini-3.5-flash-lite` → `gemini-3.1-flash-lite` → `gemini-3.5-flash`) with retry handling on transient errors and strict Pydantic v2 schema validation.
  - Captures header totals, discounts, rounding/fees, CGST/SGST/IGST splits, GL expense categories, line items, and per-field confidence ratings.
- **Deterministic Validation & GST Compliance (`validate.py`, `review_policy.py`)**
  - **Reconciliation:** Verifies `Subtotal - Discount + Tax + Rounding/Fees - Total Amount` within `±0.01`, plus line-item sum and `qty × unit_price` checks.
  - **Indian GSTIN & Tax Rules:** Validates 15-character domestic GSTIN Mod-36 checksums, OIDAR foreign supplier IDs (state `99`), and intra-state (`CGST + SGST`) vs. inter-state (`IGST`) consistency against Place of Supply.
  - **Duplicate Detection:** Flags matching normalized vendor name + invoice number while keeping the earliest copy clean and excluding rejected bills.
- **Review Workspace (`server.py`, `frontend/`)**
  - Master-detail queue with search (vendor, invoice number, GSTIN, amount, date) and multi-facet filtering (`Needs Review`, `Approved`, `Rejected`, vendor, currency, date range).
  - Side-by-side document preview (PDF page rendering, image, or parsed email) and inline editor with low-confidence field confirmation, reject/restore actions, and light/dark themes.
- **Append-Only Audit Trail (`audit_log.py`)**
  - Stores immutable per-invoice JSONL event logs (`received`, `extracted`, `validated`, `confidence_cleared`, `approved`, `rejected`, `restored`, `note_added`, `exported`), with a filtered Activity timeline and reviewer notes in the UI.
- **Excel & CSV Export (`ui_logic.py`)**
  - Supports full or filtered/client-ordered Excel export (`POST /api/export/excel`) with 5 sheets:
    1. `Invoices_Summary` — live `Difference` formula, conditional highlighting, real Excel dates (`DD-MMM-YYYY`), duplicate references by `Document ID`, and automatic omission of all-empty columns.
    2. `Spend_by_Category` — `COUNTIFS` / `SUMIFS` by `GL Category` and `Currency` (excluding rejected and duplicate records).
    3. `Totals_by_Currency` — currency-wise counts, pre-tax subtotals, tax totals, and total amounts via formulas.
    4. `Itemized_Lines` — line-level breakdown linked by `Document ID`.
    5. `Export_Info` — export timestamps, active search/filters, STP rate, duplicate count, and anomaly count.

---

## Project Structure

```text
invoice_extractor/
├── ingest.py              # PDF, image, and EML normalization
├── extract.py             # Gemini extraction, Pydantic schemas, GL inference
├── validate.py            # Arithmetic, GSTIN checksum, GST consistency, duplicates
├── review_policy.py       # Single source of truth for needs_review gating
├── audit_log.py           # Thread-safe append-only JSONL audit log
├── ui_logic.py            # Result loading, KPIs, Excel/ZIP export builders
├── server.py              # FastAPI REST API + static frontend serving
├── api/                   # Plain-English validation & confidence explainers
├── frontend/              # React + TypeScript + Vite review UI
├── samples/               # Input invoices (PDF, images, EML)
├── output/                # Extracted JSON records
├── audit/                 # Per-invoice *.jsonl audit logs
└── test_*.py              # Backend unit and integration tests
```

---

## Local Setup

### Prerequisites
- Python 3.11+
- Node.js 22+
- A `GOOGLE_API_KEY` for Gemini extraction (not required to browse existing `output/` records or run tests)

### 1. Backend

```bash
python -m venv venv
# Windows PowerShell:
.\venv\Scripts\Activate.ps1
# macOS/Linux:
# source venv/bin/activate

pip install -r requirements.txt
```

Create a `.env` file from `.env.example` and add your `GOOGLE_API_KEY`:

```env
GOOGLE_API_KEY=your_api_key_here
```

Start the FastAPI server:

```bash
uvicorn server:app --reload --port 8000
```

### 2. Frontend

```bash
cd frontend
npm install
npm run dev
```

For production builds (`frontend/dist/` is automatically served by `server.py` when present):

```bash
cd frontend
npm run build
```

### 3. Batch CLI Extraction (Optional)

To run extraction across everything in `samples/`:

```bash
python extract.py
```

---

## Running Tests

**Backend:**

```bash
python -m unittest test_review_policy.py test_audit_log.py test_validate.py test_export.py
```

**Frontend:**

```bash
cd frontend
node --experimental-strip-types --test src/utils/filterEngine.test.ts src/utils/exportState.test.ts src/utils/activityTimeline.test.ts
npm run build
```
