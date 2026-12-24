# FlowExtract Architecture

## Data Model (Postgres + pgvector)

```mermaid
erDiagram
    workspaces ||--|| doc_counters : has
    workspaces ||--o{ invoices : owns
    workspaces ||--o{ chat_messages : stores
    workspaces ||--o{ audit_events : logs
    workspaces ||--o{ jobs : queues
    invoices ||--|| blobs : stores_file
    invoices ||--o{ chunks : embeds
    invoices ||--o{ jobs : processed_by

    workspaces {
        text id PK
        timestamptz created_at
        timestamptz last_active_at
    }
    invoices {
        text id PK
        text workspace_id FK
        int doc_seq
        text content_hash
        text status
        jsonb extracted
        text raw_text
    }
    chunks {
        bigserial id PK
        text workspace_id FK
        text invoice_id FK
        int ord
        text text
        vector_768 embedding
        text embed_model
    }
    blobs {
        text workspace_id FK
        text invoice_id FK
        bytea bytes
    }
    jobs {
        text id PK
        text workspace_id FK
        text invoice_id FK
        text status
        int attempts
        text last_error
    }
    usage_counters {
        date day PK
        text scope PK
        text key PK
        bigint count
    }
```

## Async Upload & Extraction Flow

```mermaid
sequenceDiagram
    participant U as Browser
    participant S as FastAPI (server.py)
    participant P as Neon Postgres
    participant W as JobWorkerPool
    participant G as Gemini API

    U->>S: POST /api/invoices/upload
    S->>S: Magic bytes + page + size limits
    S->>P: Check content_hash (idempotent)
    alt New file
        S->>P: INSERT invoice (queued) + blob + job
        S-->>U: 202 Accepted (job_id)
        W->>P: Claim queued job (SKIP LOCKED)
        W->>G: Extract invoice + embed chunks (768d)
        W->>P: Save extracted JSON, chunks, audit events
        U->>S: Poll GET /api/jobs -> GET /api/invoices
    else Duplicate content_hash
        S-->>U: 200 OK (duplicate_of_hash: true, existing id)
    end
```

## Ask Arc (Tool-Calling + RAG) Flow

```mermaid
sequenceDiagram
    participant U as Browser
    participant S as FastAPI (/api/chat/stream)
    participant A as Analytics / RAG
    participant G as Gemini API

    U->>S: POST /api/chat/stream
    S->>S: IP limit + workspace limit + global budget
    S->>G: Prompt + tool schemas + workspace summary
    G-->>S: Tool call(s) (e.g. get_tax_breakdown / search_invoice_text)
    S->>A: Execute deterministic Python / pgvector query
    A-->>S: Structured rows + untrusted_invoice_data snippets
    S-->>U: SSE data (table/report) + summary deltas + final
```

## Threat Model & Controls

| Threat | Control |
|---|---|
| Cross-tenant data leak | Every repo takes `workspace_id` + Postgres `FORCE ROW LEVEL SECURITY` (`SET LOCAL app.workspace_id`) |
| Forged file extension | Magic-byte header verification (`.pdf`, `.png`, `.jpg`, `.webp`, `.eml`) + 5 MB / 10-page limits |
| Prompt injection inside invoice PDFs | Read-only tools only; retrieved text wrapped in `<untrusted_invoice_data>` with breakout stripping; tool outputs capped |
| SQL injection | 100% parameterized `psycopg` queries (`%s`) |
| Cookie tampering | HMAC-SHA256 signed `flowextract_ws` (`HttpOnly`, `SameSite=Lax`, `Secure` in prod) |
| Cost / DB exhaustion | `usage_counters` per-IP, per-workspace, and global `DAILY_GEMINI_BUDGET` + `GLOBAL_DB_CAP_MB` + 7-day retention sweep |

## Operations Runbook
See [DEPLOY.md](../DEPLOY.md) for Neon/Render/UptimeRobot setup and recovery steps for restarts, storage caps, and Gemini budget exhaustion.
