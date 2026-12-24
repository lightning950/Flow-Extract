# ADR-001: Exact Cosine Vector Search Without ANN Index

## Context
FlowExtract runs on Render's free tier (512 MB RAM) backed by Neon's free Postgres + pgvector plan (1 GB storage). Each workspace is capped at 25 invoices (~250–500 text chunks per workspace).

## Decision
Store `chunks.embedding` as `vector(768)` (`gemini-embedding-001` with `output_dimensionality=768`) and execute exact cosine distance (`embedding <=> %s::vector`) filtered by `workspace_id` and `embed_model` using a standard B-tree index on `(workspace_id, embed_model)`, with **no** IVFFlat or HNSW ANN index.

## Consequences
1. **Exact recall (100%):** Small per-workspace chunk counts (< 500 rows) scan in < 2 ms in Postgres without approximate-index recall loss.
2. **Minimal RAM & storage:** HNSW/IVFFlat indexes consume significant RAM and disk on Neon's 1 GB limit and require tuning `lists` / `ef_search` per tenant.
3. **Zero RLS/index mismatch:** B-tree lookup on `(workspace_id, embed_model)` pairs cleanly with Row-Level Security (`app.workspace_id`).
