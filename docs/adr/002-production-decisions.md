# Architecture Decision Records (Summary)

1. **Deterministic Python Math + LLM Tool Routing:** Gemini handles unstructured extraction and intent-to-tool routing; all totals, tax checks, GSTIN validation, and aggregations run in Python (`validate.py`, `analytics.py`) so arithmetic is reproducible and auditable.
2. **Analytics Tools + RAG Hybrid:** Numeric/list/audit queries route to structured Python tools (`get_spend_summary`, `get_tax_breakdown`, `find_invoices`, `run_ap_audit`), while open-ended text questions route to `search_invoice_text` / `find_text_exact`.
3. **Postgres + `pgvector` over Local Chroma (Production):** Render's free tier has ephemeral disk; storing `chunks` (`vector(768)`) in Neon Postgres keeps the web tier stateless and transactional with `invoices`.
4. **Hosted `gemini-embedding-001` (Prod) vs `LocalMiniLM` (Dev/Eval):** Removes `torch` and `sentence-transformers` from `requirements-prod.txt` to fit within Render's 512 MB RAM budget. `embed_model` is stored per chunk so models are never mixed.
5. **Stateless Web Tier + Idempotent Jobs (`jobs.py`):** Uploads return `202` after persisting `blobs` and `jobs`; `content_hash` prevents duplicate processing; startup resets stuck `running` jobs.
6. **Anonymous Signed Workspaces (`workspace_auth.py`):** `flowextract_ws` HMAC cookie behind `get_workspace()` enables zero-friction multi-user isolation today and clean replacement with OAuth/JWT later.
7. **Postgres RLS as Defense in Depth:** `FORCE ROW LEVEL SECURITY` keyed on `app.workspace_id` ensures a missing `WHERE` clause cannot leak tenant rows.
8. **Persisted Budgets & Rate Limits (`usage_counters`):** Storing per-IP, per-workspace, and global Gemini counters in Postgres prevents container restarts from resetting cost controls.
9. **Exact Cosine Search without ANN Index:** See [ADR-001](../adr-001-vector-search.md) — workspaces are capped at 25 invoices, so filtered exact cosine scan is sub-millisecond with 100% recall and zero index memory overhead.
