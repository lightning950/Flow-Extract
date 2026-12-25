-- 002_conversations_and_cache.sql: Saved conversations, message threading, and persistent answer cache with RLS

CREATE TABLE IF NOT EXISTS conversations (
    id TEXT NOT NULL,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    title TEXT NOT NULL DEFAULT 'New chat',
    title_source TEXT NOT NULL DEFAULT 'auto' CHECK (title_source IN ('auto', 'user')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    deleted_at TIMESTAMPTZ,
    PRIMARY KEY (workspace_id, id)
);
CREATE INDEX IF NOT EXISTS idx_conv_ws_updated ON conversations(workspace_id, updated_at DESC) WHERE deleted_at IS NULL;

ALTER TABLE chat_messages ADD COLUMN IF NOT EXISTS conversation_id TEXT;

-- Backfill any existing workspace chat_messages into one "Earlier chat" conversation
INSERT INTO conversations (id, workspace_id, title, title_source, created_at, updated_at)
SELECT
    'conv_earlier_' || substr(md5(workspace_id), 1, 12),
    workspace_id,
    'Earlier chat',
    'auto',
    MIN(created_at),
    MAX(created_at)
FROM chat_messages
WHERE conversation_id IS NULL
GROUP BY workspace_id
ON CONFLICT (workspace_id, id) DO NOTHING;

UPDATE chat_messages cm
SET conversation_id = 'conv_earlier_' || substr(md5(cm.workspace_id), 1, 12)
WHERE cm.conversation_id IS NULL;

CREATE INDEX IF NOT EXISTS idx_chat_msg_conv ON chat_messages(workspace_id, conversation_id, created_at ASC);

CREATE TABLE IF NOT EXISTS answer_cache (
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    key_hash TEXT NOT NULL,
    data_version TEXT NOT NULL,
    response JSONB NOT NULL,
    hits INTEGER NOT NULL DEFAULT 1,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_hit_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (workspace_id, key_hash)
);
CREATE INDEX IF NOT EXISTS idx_answer_cache_ws_hit ON answer_cache(workspace_id, last_hit_at ASC);

-- Row-Level Security (tenant isolation layer 2)
ALTER TABLE conversations ENABLE ROW LEVEL SECURITY;
ALTER TABLE conversations FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS p_conversations_ws ON conversations;
CREATE POLICY p_conversations_ws ON conversations
    USING (workspace_id = current_setting('app.workspace_id', true))
    WITH CHECK (workspace_id = current_setting('app.workspace_id', true));

ALTER TABLE answer_cache ENABLE ROW LEVEL SECURITY;
ALTER TABLE answer_cache FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS p_answer_cache_ws ON answer_cache;
CREATE POLICY p_answer_cache_ws ON answer_cache
    USING (workspace_id = current_setting('app.workspace_id', true))
    WITH CHECK (workspace_id = current_setting('app.workspace_id', true));
