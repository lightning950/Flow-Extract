# FlowExtract — AP Studio

> **Extract with an LLM. Verify with deterministic accounting rules. Export reconciliation-ready Excel.**

**Live App:** [invoice-extractor-jbcq.onrender.com](https://invoice-extractor-jbcq.onrender.com/) *(each visitor gets an isolated, cookie-backed workspace on Render + Neon Postgres; if idle, the free-tier instance takes ~30–50s to wake on first load)*

Most invoice OCR demos stop at *"look, the model returned JSON."* In real Accounts Payable (AP), that's where the actual problems start: a model can be 99% confident on a receipt whose subtotal + tax doesn't equal the total, miss a 10% service charge, charge IGST on an intra-state vendor, or silently pass a duplicate bill into payment.

**FlowExtract** is a full-stack AP invoice processing and review studio built around a simple rule: **LLMs extract, Python verifies, and humans only touch the exceptions.**

![FlowExtract AP Studio Workspace](docs/screenshots/review-workspace.jpg)
*The 3-pane AP Studio: month-grouped document queue on the left, live PDF/image/email preview in the center, and inline audit & validation controls on the right. (Personal names, phone numbers, and addresses in the screenshots are blurred for privacy.)*

---

## How It Works

Every uploaded PDF, image, or `.eml` email receipt moves through a deterministic pipeline before it can ever be auto-approved or exported:

```mermaid
flowchart LR
    A["Input Document<br/>PDF, Image, EML"] --> B["ingest.py<br/>Text or Base64 Pages"]
    B --> C["extract.py<br/>Gemini Fallback Chain<br/>+ Pydantic v2 Schema"]
    C --> D["validate.py & review_policy.py<br/>Arithmetic, GSTIN Checksum,<br/>GST Split, Duplicates"]
    D --> E["output/*.json<br/>+ audit/*.jsonl"]
    E --> F["FastAPI + React Studio<br/>Queue, Viewer, Inline Edit"]
    F --> G["Excel Export<br/>5 Sheets with Live Formulas"]
```

### The Deterministic Review Gate

Instead of trusting a model's self-reported confidence alone, `review_policy.py` enforces a single source of truth for whether a document needs human review:

```mermaid
flowchart TD
    Start["Extracted or Edited Invoice"] --> Checks["Run Deterministic Checks<br/>Totals, Line Items, GSTIN Mod-36,<br/>CGST/SGST vs IGST, Dates, Duplicates"]
    Checks --> Err{"Any severity = error?"}
    Err -- Yes --> Review["Needs Review"]
    Err -- No --> Diff{"abs(Difference) > 0.01<br/>and not human_reviewed?"}
    Diff -- Yes --> Review
    Diff -- No --> Conf{"Low confidence on<br/>gating field and not<br/>human_reviewed?"}
    Conf -- Yes --> Review
    Conf -- No --> Approved["Auto-Approved / Human Corrected"]
```

---

## Walkthrough & Features

### 1. Multi-Format Ingestion & Resilient Extraction
- **Ingestion (`ingest.py`):** Normalizes native text PDFs (`pdfplumber`), scanned PDFs (rendered to images via PyMuPDF), PNG/JPG/WebP receipts, and `.eml` email receipts (like Epic Games or SaaS billing emails).
- **Gemini Fallback Chain (`extract.py`):** Calls `gemini-3.5-flash-lite` → `gemini-3.1-flash-lite` → `gemini-3.5-flash` with retry backoff on transient errors (`429`, `5xx`, timeouts) and strict Pydantic v2 validation.
- **Financial & Tax Normalization:** Automatically separates discounts, service charges, and rounding adjustments into `discount` and `rounding_or_fees`, infers `GL Category` (`IT Hardware`, `Software & SaaS`, `Telecom & Internet`, `Travel & Lodging`, `Food & Dining`, `Insurance & Finance`, `Utilities`, `Other`), and normalizes ambiguous `DD/MM/YYYY` vs. ISO dates.

### 2. Deterministic Validation & Indian GST Checks (`validate.py`)
- **Reconciliation Math:** Verifies `Subtotal - Discount + Tax + Rounding/Fees - Total Amount` within a `±0.01` tolerance, checks line-item sums against subtotal/total, and validates `qty × unit_price` (accounting for tax-inclusive retail pricing and promotional discounts).
- **GSTIN & Place of Supply:** Validates 15-character domestic GSTINs with Mod-36 checksums, recognizes foreign OIDAR suppliers (state code `99`), and flags `Tax Type Mismatch` if `IGST` is billed intra-state or `CGST + SGST` is billed inter-state.
- **Duplicate Detection:** Matches normalized vendor names (stripping `Pvt Ltd`, `Inc`, etc.) + normalized invoice numbers, keeping the earliest original clean and routing subsequent copies for review or rejection.

### 3. Search, Multi-Facet Filtering & Filtered Export
Analysts can slice the queue by status tab (`Review`, `Passed`, `Rejected`, `All`), search across vendor, invoice number, GSTIN, normalized amount, or date, and combine filters across date basis (`Invoice date` vs. `Date imported`), date range, multi-select vendors, and currency.

![Filter Queue Popover](docs/screenshots/filter-queue.jpg)
*Multi-facet filter popover with date basis toggle, searchable vendor multi-select, and currency filter.*

When the queue is narrowed down (including switching to a single tab like `Rejected`), the top-bar **Export Excel** button turns into a split button showing the exact document count (`Export Excel 2`) so you can export either the filtered slice in its current order or the full dataset.

![Filtered Queue and Split Export](docs/screenshots/filtered-export.jpg)
*Active filter chip showing `2 of 50` matching documents and the split `Export Excel 2` action.*

### 4. Immutable Audit Trail & Activity Timeline (`audit_log.py`)
Every lifecycle event (`received`, `extracted`, `validated`, `confidence_cleared`, `approved`, `rejected`, `restored`, `note_added`, `exported`) is written to a thread-safe, append-only `audit/{invoice_id}.jsonl` log.

In the **Activity** tab, reviewers see the clean chain of custody—system ingestion/extraction/validation steps labeled `system`, human approvals/overrides with the reviewer's identity, exact `before -> after` field corrections, and internal audit notes.

![Activity Timeline and Audit Notes](docs/screenshots/activity-timeline.jpg)
*Per-invoice Activity timeline showing system ingestion, Gemini model provenance, human approval, and audit note input.*

### 5. 5-Sheet Accounting Excel Export (`ui_logic.py`)
`POST /api/export/excel` generates a formatted `.xlsx` workbook built for accounting reconciliation rather than raw data dumping:

![5-Sheet Excel Workbook Export](docs/screenshots/excel-export.jpg)
*Exported `invoices_export.xlsx` with frozen headers, autofilters, `DD-MMM-YYYY` Excel dates, `Document ID` keys, and 5 structured sheets.*

| Sheet | What's Inside |
| :--- | :--- |
| **`Invoices_Summary`** | 1 row per invoice keyed by `Document ID`, real Excel dates (`DD-MMM-YYYY`), live `=N(Sub)-N(Disc)+N(Tax)+N(Round)-N(Tot)` `Difference` formula with red conditional formatting when `abs > 0.01`, `Duplicate Of` referencing `Document ID`, and automatic omission of all-empty optional columns. |
| **`Spend_by_Category`** | Dynamic `COUNTIFS` and `SUMIFS` grouped by `GL Category` and `Currency`, automatically excluding `Rejected` and duplicate rows. |
| **`Totals_by_Currency`** | Currency-wise document count, pre-tax subtotal, tax total, and total amount via formulas (no invalid cross-currency grand total). |
| **`Itemized_Lines`** | Line-item breakdown linked back to `Invoices_Summary` via `Document ID`. |
| **`Export_Info`** | UTC & local timestamps, filtered state, active search/filters, STP rate (`Auto-Approved ÷ non-rejected`), duplicates flagged, and anomaly count. |

---

## Ask your invoices

A slide-over analysis assistant (`ChatDrawer.tsx`, `chat.py`, `analytics.py`, `rag.py`) that answers questions over your processed invoices without letting an LLM guess numbers.

```mermaid
flowchart LR
    Q["User Question"] --> G["Gemini Tool Router<br/>chat.py"]
    G -- "Totals, counts, taxes, exceptions" --> A["Deterministic Analytics<br/>analytics.py<br/>(excludes rejected & duplicates)"]
    G -- "Wording, line items, HSN, terms" --> R["Vector Retrieval<br/>rag.py + Chroma<br/>(all-MiniLM-L6-v2)"]
    A --> Ans["Grounded Answer + DOC-XXXX Links<br/>+ Collapsible Tool Trace"]
    R --> Ans
```

### Design Decisions
- **Tools vs. retrieval:** Numbers, sums, tax totals, and review/GST exceptions are always computed in Python (`get_spend_summary`, `get_tax_summary`, `list_exceptions`, `find_invoices`) reusing `filter_valid_results()` so results match `Totals_by_Currency`. Vector search (`search_invoice_text`) is reserved for document wording and line-item content.
- **Local embedding model (`sentence-transformers/all-MiniLM-L6-v2`):** Runs locally with zero per-query API cost or latency spikes and is pre-downloaded in the Docker image so runtime works offline for embeddings.
- **Chunking (`CHUNK_SIZE = 500`, `CHUNK_OVERLAP = 50`):** Tested on multi-section tax invoices where 500-character chunks keep product descriptions, HSN codes, and billing blocks together without diluting cosine similarity across a full-page dump; 50-character overlap prevents line-item splits at boundaries.
- **Why Chroma:** Lightweight embedded vector store (`rag_index/`) with metadata filtering (`doc_id`, `invoice_id`), no external database server to run, and straightforward volume persistence in Docker.

### Evaluation Results (`benchmark.py` & `eval_rag.py`)

| Check | Result | Scope |
| :--- | :--- | :--- |
| **Extraction field completeness** (`benchmark.py`) | **11/11 (100.0%)** | `vendor_name`, `invoice_date`, `invoice_number`, `subtotal`, `tax`, `total`, `vendor_gstin`, `line_items` |
| **Arithmetic reconciliation** (`abs(Diff) <= 0.01`) | **11/11 (100.0%)** | 11 extracted invoices in `output/` |
| **RAG retrieval `hit@1`** (`eval_rag.py`) | **11/16 (68.8%)** | 16 queries built from real `samples/` |
| **RAG retrieval `hit@3`** (`eval_rag.py`) | **16/16 (100.0%)** | 0 misses across top-3 chunks |
| **Numeric tool routing** (`eval_rag.py`) | **5/5 (100.0%)** | All 5 numeric questions routed to analytics tools only |

**Known failure cases:**
- Semantic retrieval at `k=1` (`hit@1 = 68.8%`) can rank a similar-format Amazon tax invoice first when multiple invoices share identical boilerplate headers/addresses; `hit@3` recovers `100.0%`.
- Scanned images/PDFs without an embedded text layer fall back to indexing extracted structured fields (`vendor`, `invoice_number`, `line_items`), so unextracted footer notes on image-only scans aren't searchable.
- Ground-truth field accuracy (`--ground-truth`) is not measured here because no labeled ground-truth directory is included in the repository.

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
├── analytics.py           # Deterministic AP analytics & RAG tools for Ask Arc
├── chat.py                # Gemini tool-calling & SSE orchestration
├── embedder.py            # LocalMiniLM (384d) & GeminiEmbedder (768d)
├── jobs.py                # Durable async job worker, rate limits & magic-byte checks
├── rag.py                 # Chunking, Chroma (dev) & pgvector (prod) search
├── storage/               # Storage ports + files & Postgres/RLS backends
├── migrations/            # Numbered SQL schema migrations (pgvector + RLS)
├── workspace_auth.py      # Signed HMAC workspace cookie & 7-day retention
├── server.py              # FastAPI REST API + SPA serving
├── api/                   # Plain-English validation & confidence explainers
├── frontend/              # React + TypeScript + Vite review UI
├── docs/                  # Architecture, ADRs, and screenshots
└── test_*.py              # Backend unit, contract, and hardening tests
```

---

## Local Setup

### Prerequisites
- **Python 3.11+**
- **Node.js 22+**
- A **`GOOGLE_API_KEY`** for Gemini extraction *(optional if you only want to browse the existing `output/` records, run tests, or test exports)*

### 1. Backend

```bash
python -m venv venv
# Windows PowerShell:
.\venv\Scripts\Activate.ps1
# macOS/Linux:
# source venv/bin/activate

pip install -r requirements-dev.txt
```

Create a `.env` file from `.env.example`:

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

For production builds (`server.py` automatically serves `frontend/dist/` when present):

```bash
cd frontend
npm run build
```

### 3. Batch CLI Extraction (Optional)

Run extraction across all documents in `samples/`:

```bash
python extract.py
```

### 4. Docker (Optional)

```bash
GEMINI_API_KEY=your_api_key_here docker compose up --build
```

Mounts `./samples`, `./output`, `./audit`, and `./rag_index` as persistent volumes and pre-downloads `all-MiniLM-L6-v2` at build time.

---

## Running Tests

**Backend:**

```bash
python -m unittest test_storage_contracts.py test_production_hardening.py test_analytics.py test_upload_concurrency.py test_review_policy.py test_audit_log.py
python test_validate.py
```

**Frontend:**

```bash
cd frontend
node --experimental-strip-types --test src/utils/*.test.ts src/components/*.test.ts
npm run build
```

---

## Production Deployment & Architecture

FlowExtract runs statelessly on Render's free tier (`STORAGE_BACKEND=postgres`, `EXTRACTION_MODE=async`, `EMBEDDER_BACKEND=gemini`) backed by managed **Neon Postgres + `pgvector`**:

- See [docs/architecture.md](docs/architecture.md) for the Postgres ER diagram, async upload & chat sequence flows, and threat model.
- See [docs/adr/002-production-decisions.md](docs/adr/002-production-decisions.md) and [docs/adr-001-vector-search.md](docs/adr-001-vector-search.md) for design decisions.
- See [DEPLOY.md](DEPLOY.md) and [render.yaml](render.yaml) for Neon, Render, and UptimeRobot setup.

### Retrieval Evaluation (`eval_rag.py`, 106 chunks across 11 invoices)

| Embedder | Dimensions | hit@1 | hit@3 |
|---|---|---|---|
| `sentence-transformers/all-MiniLM-L6-v2` (local dev) | 384 | 11/16 (68.8%) | 16/16 (100.0%) |
| `gemini-embedding-001` (production) | 768 | 16/16 (100.0%) | 16/16 (100.0%) |

### Known Limitations
- **Free-tier bounds:** Workspaces are capped at 25 invoices / 30 MB (5 MB per file, 10 PDF pages) and retained for 7 days of inactivity to stay within Neon's 1 GB free plan.
- **Cold starts:** Without an external UptimeRobot ping on `/api/health`, Render's free tier sleeps after ~15 minutes of inactivity (~30–50s wake-up, handled by the UI's "Waking up server" retry flow).
- **Single-worker process:** `JobWorkerPool` runs in-process (`--workers 1`) to fit inside 512 MB RAM; horizontal scaling would require moving workers to a separate queue/process.
