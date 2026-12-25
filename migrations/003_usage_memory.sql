-- 003_usage_memory.sql: Deterministic usage memory (ask_events, visit_snapshots) & personalization pref with RLS

ALTER TABLE workspaces ADD COLUMN IF NOT EXISTS personalization_enabled BOOLEAN NOT NULL DEFAULT TRUE;

CREATE TABLE IF NOT EXISTS ask_events (
    id TEXT NOT NULL,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    conversation_id TEXT,
    intent_key TEXT NOT NULL,
    params JSONB NOT NULL DEFAULT '{}'::jsonb,
    data_version TEXT NOT NULL DEFAULT '',
    asked_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (workspace_id, id)
);
CREATE INDEX IF NOT EXISTS idx_ask_events_ws_asked ON ask_events(workspace_id, asked_at DESC);

CREATE TABLE IF NOT EXISTS visit_snapshots (
    id TEXT NOT NULL,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    taken_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    data_version TEXT NOT NULL DEFAULT '',
    invoice_count INTEGER NOT NULL DEFAULT 0,
    needs_review_count INTEGER NOT NULL DEFAULT 0,
    mismatch_count INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (workspace_id, id)
);
CREATE INDEX IF NOT EXISTS idx_visit_snapshots_ws_taken ON visit_snapshots(workspace_id, taken_at DESC);

-- Row-Level Security (tenant isolation layer 2)
ALTER TABLE ask_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE ask_events FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS p_ask_events_ws ON ask_events;
CREATE POLICY p_ask_events_ws ON ask_events
    USING (workspace_id = current_setting('app.workspace_id', true))
    WITH CHECK (workspace_id = current_setting('app.workspace_id', true));

ALTER TABLE visit_snapshots ENABLE ROW LEVEL SECURITY;
ALTER TABLE visit_snapshots FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS p_visit_snapshots_ws ON visit_snapshots;
CREATE POLICY p_visit_snapshots_ws ON visit_snapshots
    USING (workspace_id = current_setting('app.workspace_id', true))
    WITH CHECK (workspace_id = current_setting('app.workspace_id', true));
