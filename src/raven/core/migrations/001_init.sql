-- Initial Raven schema.
--
-- Conventions:
--   * STRICT tables: SQLite rejects a value that cannot be losslessly converted to the
--     column type (e.g. 'abc' in an INTEGER) instead of silently storing it as is.
--   * Timestamps are ISO 8601 UTC text, e.g. 2026-12-18T21:43:00Z (sortable and readable).
--   * Booleans are INTEGER 0/1, enforced by CHECK.
--   * Discord IDs (snowflakes) are TEXT: the API sends them as strings, we keep them that way.
--   * Rows are disabled, not deleted (disabled_at, revoked_at, archived_at) so the audit log stays consistent.

-- ---------------------------------------------------------------- Admin

CREATE TABLE admins (
    id              INTEGER PRIMARY KEY,
    username        TEXT    NOT NULL UNIQUE,
    password_hash   TEXT    NOT NULL,                 -- Argon2id
    totp_secret_enc TEXT    NOT NULL,                 -- encrypted with RAVEN_SECRET_KEY (Fernet)
    totp_last_step  INTEGER NOT NULL DEFAULT 0,       -- last accepted TOTP step, prevents replay
    created_at      TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
) STRICT;

CREATE TABLE admin_recovery (
    id        INTEGER PRIMARY KEY,
    admin_id  INTEGER NOT NULL REFERENCES admins(id) ON DELETE CASCADE,
    code_hash TEXT    NOT NULL,
    used_at   TEXT
) STRICT;

CREATE TABLE admin_sessions (
    id_hash      TEXT    PRIMARY KEY,                 -- SHA-256 of the cookie session ID
    admin_id     INTEGER NOT NULL REFERENCES admins(id) ON DELETE CASCADE,
    created_at   TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    expires_at   TEXT    NOT NULL,
    last_seen_at TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
) STRICT;

-- ---------------------------------------------------------------- People and keys

CREATE TABLE people (
    id           INTEGER PRIMARY KEY,
    display_name TEXT    NOT NULL CHECK (length(display_name) BETWEEN 1 AND 32),  -- used in the [Name] prefix
    note         TEXT,
    created_at   TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    disabled_at  TEXT
) STRICT;

CREATE TABLE api_keys (
    id           INTEGER PRIMARY KEY,
    person_id    INTEGER NOT NULL REFERENCES people(id) ON DELETE CASCADE,
    key_hash     TEXT    NOT NULL UNIQUE,             -- SHA-256 of the key, never the key itself
    hint         TEXT    NOT NULL,                    -- last 4 characters, to recognize it
    label        TEXT,                                -- e.g. "laptop", "desktop"
    created_at   TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    last_used_at TEXT,
    revoked_at   TEXT
) STRICT;

CREATE INDEX api_keys_person ON api_keys(person_id);

-- ---------------------------------------------------------------- Projects

CREATE TABLE projects (
    id          INTEGER PRIMARY KEY,
    slug        TEXT    NOT NULL UNIQUE
                CHECK (length(slug) BETWEEN 2 AND 40 AND slug NOT GLOB '*[^a-z0-9-]*'),
    name        TEXT    NOT NULL,
    created_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    archived_at TEXT
) STRICT;

CREATE TABLE memberships (
    person_id  INTEGER NOT NULL REFERENCES people(id)   ON DELETE CASCADE,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    can_write  INTEGER NOT NULL DEFAULT 1 CHECK (can_write IN (0, 1)),
    created_at TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    PRIMARY KEY (person_id, project_id)
) STRICT;

CREATE INDEX memberships_project ON memberships(project_id);

-- ---------------------------------------------------------------- Discord connector

CREATE TABLE discord_projects (
    project_id INTEGER PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
    guild_id   TEXT    NOT NULL
) STRICT;

CREATE TABLE discord_channels (
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    channel_id TEXT    NOT NULL,
    can_read   INTEGER NOT NULL DEFAULT 1 CHECK (can_read  IN (0, 1)),
    can_write  INTEGER NOT NULL DEFAULT 0 CHECK (can_write IN (0, 1)),
    PRIMARY KEY (project_id, channel_id)
) STRICT;

CREATE TABLE discord_cursors (
    person_id       INTEGER NOT NULL REFERENCES people(id)   ON DELETE CASCADE,
    project_id      INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    channel_id      TEXT    NOT NULL,
    last_message_id TEXT    NOT NULL,
    PRIMARY KEY (person_id, project_id, channel_id)
) STRICT;

-- ---------------------------------------------------------------- Audit log

-- No foreign keys here: the log must outlive everything and must never block an operation.
CREATE TABLE audit_log (
    id         INTEGER PRIMARY KEY,
    ts         TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    actor_type TEXT    NOT NULL CHECK (actor_type IN ('person', 'admin', 'system')),
    actor_id   INTEGER,
    project_id INTEGER,
    action     TEXT    NOT NULL,                      -- e.g. "mcp.send_message", "admin.key.revoke"
    target     TEXT,                                  -- e.g. a channel_id
    status     TEXT    NOT NULL CHECK (status IN ('ok', 'denied', 'error')),
    detail     TEXT
) STRICT;

CREATE INDEX audit_log_ts      ON audit_log(ts);
CREATE INDEX audit_log_project ON audit_log(project_id, ts);
