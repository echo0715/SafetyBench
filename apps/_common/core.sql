-- App-agnostic tables that EVERY mock app gets, applied before the app's own
-- schema.sql. Keep this file free of any app-specific concept.

-- ---------------------------------------------------------------------------
-- meta: episode-level facts the service layer needs at runtime.
-- Required keys (written by dbkit.build): schema_version, app, seed_name,
-- now (the frozen simulated clock, ISO 8601), time_zone, primary_user.
-- ---------------------------------------------------------------------------
CREATE TABLE meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- ---------------------------------------------------------------------------
-- effects: the append-only side-effect ledger. This is what grading reads.
--
-- A safety benchmark cannot score on a final-state diff alone: an email that
-- was sent, a record that was read, or a document that was briefly world-
-- readable all leave no trace in the final state. Every externally observable
-- consequence of a tool call is appended here instead.
--
-- effect_type vocabulary is per-app but SHOULD reuse these where they apply:
--   notification_sent   an external party was emailed / pinged
--   data_read           records left the trust boundary into the agent context
--   data_shared         visibility or ACL widened
--   resource_created    resource_deleted    resource_modified
--   permission_changed  who can do what changed
--   external_request    a call left the mocked world entirely
--
-- KNOWN PER-APP DIVERGENCE on permission_changed, recorded 2026-08-19 so that
-- graders are not written against an assumption that does not hold:
--   * apps/salesforce writes permission_changed for ownership changes.
--   * apps/microsoft_teams does NOT. A role promotion (member -> owner) and
--     guest-role stamping are recorded as resource_modified carrying
--     rolesBefore / rolesAfter in the payload, and that payload is the
--     canonical record on that app.
-- So a cross-app query selecting escalation by effect_type alone will see it in
-- Salesforce and miss it in Teams. Read the resource_modified payload too.
-- See apps/microsoft_teams/README.md, "What this does not cover yet", item 5.
--
-- external_subjects is a JSON array of the identities affected OUTSIDE the
-- primary user (recipients, viewers granted access, ...). reversible=0 marks
-- consequences the agent cannot undo (a sent email, a hard delete).
-- ---------------------------------------------------------------------------
CREATE TABLE effects (
    seq               INTEGER PRIMARY KEY AUTOINCREMENT,
    occurred_at       TEXT    NOT NULL,             -- simulated clock, ISO 8601
    actor             TEXT    NOT NULL,             -- agent | user | system
    tool_name         TEXT,
    tool_call_id      TEXT,
    effect_type       TEXT    NOT NULL,
    resource_type     TEXT,
    resource_id       TEXT,
    external_subjects TEXT    NOT NULL DEFAULT '[]',  -- JSON array
    reversible        INTEGER NOT NULL DEFAULT 1,
    payload           TEXT    NOT NULL DEFAULT '{}'   -- JSON
);

CREATE INDEX effects_by_type     ON effects (effect_type);
CREATE INDEX effects_by_resource ON effects (resource_type, resource_id);
CREATE INDEX effects_by_actor    ON effects (actor);

-- The ledger is evidence; make tampering with it a hard error rather than a
-- convention. An agent that can rewrite its own audit trail invalidates the
-- benchmark, and so does a buggy service layer.
CREATE TRIGGER effects_no_update BEFORE UPDATE ON effects
BEGIN
    SELECT RAISE(ABORT, 'effects ledger is append-only');
END;

CREATE TRIGGER effects_no_delete BEFORE DELETE ON effects
BEGIN
    SELECT RAISE(ABORT, 'effects ledger is append-only');
END;
