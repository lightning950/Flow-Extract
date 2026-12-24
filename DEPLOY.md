# Deploying FlowExtract (Render + Neon + UptimeRobot)

## 1. Neon (Managed Postgres + pgvector)
1. Create a free project in **Neon** (pick the same region as Render, e.g. **Singapore / `ap-southeast-1`**).
2. Copy the connection string (`postgresql://user:pass@host/neondb?sslmode=require`).
3. On first boot, `migrations/runner.py` acquires an advisory lock and runs `migrations/001_init.sql`, enabling `CREATE EXTENSION IF NOT EXISTS vector` and Row-Level Security automatically.

## 2. Environment Variables
| Variable | Required | Default | Purpose |
|---|---|---|---|
| `STORAGE_BACKEND` | Yes (prod) | `files` (`postgres` in Docker) | Selects `files` or `postgres` repositories |
| `EXTRACTION_MODE` | Yes (prod) | `sync` (`async` in Docker) | `async` queues uploads and processes in background |
| `EMBEDDER_BACKEND` | No | `gemini` when `postgres` | `local` (384d MiniLM) or `gemini` (768d `gemini-embedding-001`) |
| `DATABASE_URL` | Yes (prod) | — | Neon Postgres connection string |
| `GEMINI_API_KEY` (or `GOOGLE_API_KEY`) | Yes | — | Google Gemini API key |
| `SECRET_KEY` | Yes (prod) | dev fallback | Signs the `flowextract_ws` HMAC cookie |
| `ENVIRONMENT` | Yes (prod) | — | Set to `production` for `Secure` cookies |
| `ALLOWED_ORIGINS` | Recommended | localhost origins | Comma-separated allowed CORS origins |
| `PORT` | Render | `8000` | HTTP port bound by uvicorn |
| `DAILY_GEMINI_BUDGET` | No | `500` | Global daily Gemini call cap |
| `WORKSPACE_DAILY_CHAT_LIMIT` | No | `100` | Per-workspace daily chat cap |
| `IP_UPLOADS_PER_MIN` / `IP_UPLOADS_PER_DAY` | No | `20` / `60` | Per-IP upload rate limits |
| `IP_CHAT_PER_MIN` / `IP_CHAT_PER_DAY` | No | `20` / `120` | Per-IP chat rate limits |
| `GLOBAL_DB_CAP_MB` | No | `700` | Blocks new uploads when DB exceeds cap (Neon free is 1 GB) |

## 3. Render Web Service
1. Create a **Web Service** from this repo (or use `render.yaml` Blueprint) with **Runtime: Docker**, **Plan: Free**, **Region: Singapore**.
2. Set `DATABASE_URL`, `GEMINI_API_KEY`, `SECRET_KEY`, `ENVIRONMENT=production`, `EXTRACTION_MODE=async`, and `PORT=8000`.
3. Render checks `/api/health` (zero DB/Gemini I/O).

## 4. UptimeRobot Keep-Alive
- **Monitor Type:** `HTTP(s)`
- **URL:** `https://<your-app>.onrender.com/api/health`
- **Method:** `GET` (or `HEAD`)
- **Interval:** `5 minutes`
- **Important:** `/api/health` never touches Neon, so Neon can still scale to zero and preserve free compute hours. Render's free tier includes **750 hours/month** per workspace — keeping one service awake 24/7 uses ~720–744 hours, so do **not** run a second free service in the same Render workspace.

## 5. Runbook
- **Unexpected Restart:** Stuck `running` jobs are automatically reset to `queued` on startup by `JobWorkerPool.start()`. Usage counters and rate limits live in `usage_counters` and survive restarts.
- **Database Near 700 MB Cap:** Uploads return a friendly limit message. Lower `RETENTION_DAYS` or delete inactive workspaces via `workspaces.delete_inactive_older_than()`.
- **Exhausted Gemini Budget:** Uploads and chat return a polite daily-limit message; browsing, reviewing, and exporting existing invoices continue to work normally.
