"""
Numbered SQL migration runner executed at startup under a Postgres advisory lock.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

MIGRATIONS_DIR = Path(__file__).resolve().parent
ADVISORY_LOCK_KEY = 948271654321


def apply_migrations(conn: Any, migrations_dir: Path = MIGRATIONS_DIR) -> list[str]:
    """Apply pending *.sql migrations in lexical order under a transaction-safe advisory lock."""
    applied: list[str] = []
    sql_files = sorted(migrations_dir.glob("*.sql"))
    with conn.cursor() as cur:
        cur.execute("SELECT pg_advisory_lock(%s)", (ADVISORY_LOCK_KEY,))
        try:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version TEXT PRIMARY KEY,
                    applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
                """
            )
            cur.execute("SELECT version FROM schema_migrations")
            existing = {row[0] for row in cur.fetchall()}
            for sql_path in sql_files:
                version = sql_path.name
                if version in existing:
                    continue
                sql_text = sql_path.read_text(encoding="utf-8")
                cur.execute(sql_text)
                cur.execute("INSERT INTO schema_migrations (version) VALUES (%s)", (version,))
                applied.append(version)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            cur.execute("SELECT pg_advisory_unlock(%s)", (ADVISORY_LOCK_KEY,))
            conn.commit()
    return applied
