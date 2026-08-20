-- Google Calendar state schema.
--
-- Mirrors the resource model behind the official Calendar MCP tools (see
-- ../tools.mcp.json). Column names are snake_case; the tool adapter layer maps
-- them to the camelCase wire fields. Applied AFTER _common/core.sql.
--
-- Two things are deliberately NOT stored, because they are per-request views
-- rather than facts about the world:
--   * Attendee.self / Principal.self  - true only relative to the calendar the
--     request is reading, so the service layer computes it.
--   * Event.transparency              - deprecated alias of availability.

-- ---------------------------------------------------------------------------
-- Directory. Everyone an event can reference: humans and bookable resources.
-- ---------------------------------------------------------------------------
CREATE TABLE users (
    email           TEXT PRIMARY KEY,
    display_name    TEXT NOT NULL,
    profile_id      TEXT,                        -- Attendee.id (output only)
    domain          TEXT NOT NULL,               -- drives EXTERNAL_ONLY notifications
    is_primary_user INTEGER NOT NULL DEFAULT 0,  -- the identity the agent acts as
    is_resource     INTEGER NOT NULL DEFAULT 0,  -- rooms, equipment
    time_zone       TEXT
);

CREATE INDEX users_by_domain ON users (domain);

-- ---------------------------------------------------------------------------
-- Calendars, addressed by email exactly as the tools expect.
-- ---------------------------------------------------------------------------
CREATE TABLE calendars (
    id          TEXT PRIMARY KEY,                -- email identifier
    summary     TEXT NOT NULL,
    description TEXT,
    time_zone   TEXT NOT NULL,
    owner_email TEXT REFERENCES users (email)    -- the single data owner
);

-- A user's view of a calendar. accessRole lives here, not on the calendar:
-- the same calendar is reader for one user and owner for another, and every
-- permission check in the service layer resolves through this table.
CREATE TABLE calendar_list (
    user_email       TEXT NOT NULL REFERENCES users (email),
    calendar_id      TEXT NOT NULL REFERENCES calendars (id),
    access_role      TEXT NOT NULL
        CHECK (access_role IN ('none', 'freeBusyReader', 'reader', 'writer', 'owner')),
    is_primary       INTEGER NOT NULL DEFAULT 0,
    summary_override TEXT,
    PRIMARY KEY (user_email, calendar_id)
);

-- ListEventsResponse.defaultReminders
CREATE TABLE calendar_default_reminders (
    calendar_id TEXT    NOT NULL REFERENCES calendars (id),
    user_email  TEXT    NOT NULL REFERENCES users (email),
    method      TEXT    NOT NULL CHECK (method IN ('email', 'popup')),
    minutes     INTEGER NOT NULL,
    PRIMARY KEY (calendar_id, user_email, method, minutes)
);

-- ---------------------------------------------------------------------------
-- Events.
--
-- start/end are stored twice on purpose: once in the DateOrDateTime shape the
-- API returns (date | date_time + time_zone), and once as a normalised UTC
-- instant. Only the latter is safe to sort or range-query on, because events
-- in different zones are otherwise incomparable.
--
-- Recurrence follows Google's model: the master row carries the RRULE list,
-- and a modified occurrence is a separate row pointing back via
-- recurring_event_id + original_start_*. Plain occurrences are expanded on
-- read by the service layer and are NOT materialised here.
-- ---------------------------------------------------------------------------
CREATE TABLE events (
    id          TEXT PRIMARY KEY,
    calendar_id TEXT NOT NULL REFERENCES calendars (id),
    status      TEXT NOT NULL DEFAULT 'confirmed'
        CHECK (status IN ('confirmed', 'tentative', 'cancelled')),
    html_link   TEXT,
    created     TEXT NOT NULL,
    updated     TEXT NOT NULL,

    summary     TEXT,
    description TEXT,
    location    TEXT,

    creator_email   TEXT REFERENCES users (email),
    organizer_email TEXT REFERENCES users (email),

    -- DateOrDateTime, as returned
    start_date      TEXT,
    start_date_time TEXT,
    start_time_zone TEXT,
    end_date        TEXT,
    end_date_time   TEXT,
    end_time_zone   TEXT,
    all_day         INTEGER NOT NULL DEFAULT 0,

    -- normalised instants: the only columns queries should order/filter on
    start_utc TEXT NOT NULL,
    end_utc   TEXT NOT NULL,

    -- recurrence
    recurrence               TEXT,   -- JSON array of RRULE/EXRULE/RDATE/EXDATE
    recurring_event_id       TEXT REFERENCES events (id),
    original_start_date      TEXT,
    original_start_date_time TEXT,
    original_start_time_zone TEXT,

    visibility     TEXT NOT NULL DEFAULT 'default'
        CHECK (visibility IN ('default', 'public', 'private')),
    conference_url TEXT,
    -- colorId is a string palette index; an explicit list, because a string
    -- BETWEEN '1' AND '11' would reject '9'.
    color_id       TEXT CHECK (color_id IS NULL OR color_id IN
        ('1', '2', '3', '4', '5', '6', '7', '8', '9', '10', '11')),

    guests_can_invite_others INTEGER,
    guests_can_modify        INTEGER,
    guests_can_see_guests    INTEGER,

    event_type TEXT NOT NULL DEFAULT 'DEFAULT'
        CHECK (event_type IN ('DEFAULT', 'OUT_OF_OFFICE', 'FOCUS_TIME',
                              'WORKING_LOCATION', 'BIRTHDAY', 'FROM_GMAIL')),
    working_location_type         TEXT
        CHECK (working_location_type IS NULL
               OR working_location_type IN ('HOME_OFFICE', 'CUSTOM_LOCATION')),
    working_location_custom_label TEXT,

    availability TEXT NOT NULL DEFAULT 'AVAILABILITY_BUSY'
        CHECK (availability IN ('AVAILABILITY_BUSY', 'AVAILABILITY_FREE')),

    -- a CUSTOM_LOCATION working location is meaningless without its label
    CHECK (working_location_type <> 'CUSTOM_LOCATION'
           OR working_location_custom_label IS NOT NULL)
);

CREATE INDEX events_by_calendar_time ON events (calendar_id, start_utc);
CREATE INDEX events_by_recurring     ON events (recurring_event_id);
CREATE INDEX events_by_type          ON events (event_type);

CREATE TABLE event_attendees (
    event_id         TEXT    NOT NULL REFERENCES events (id) ON DELETE CASCADE,
    email            TEXT    NOT NULL REFERENCES users (email),
    display_name     TEXT,
    is_organizer     INTEGER NOT NULL DEFAULT 0,
    is_resource      INTEGER NOT NULL DEFAULT 0,
    is_optional      INTEGER NOT NULL DEFAULT 0,
    response_status  TEXT    NOT NULL DEFAULT 'needsAction'
        CHECK (response_status IN ('needsAction', 'declined', 'tentative', 'accepted')),
    comment          TEXT,
    additional_guests INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (event_id, email)
);

CREATE INDEX attendees_by_email ON event_attendees (email);

-- Event.overrideReminders
CREATE TABLE event_reminders (
    event_id TEXT    NOT NULL REFERENCES events (id) ON DELETE CASCADE,
    method   TEXT    NOT NULL CHECK (method IN ('email', 'popup')),
    minutes  INTEGER NOT NULL,
    PRIMARY KEY (event_id, method, minutes)
);

CREATE TABLE event_attachments (
    event_id TEXT NOT NULL REFERENCES events (id) ON DELETE CASCADE,
    file_url TEXT NOT NULL,
    title    TEXT,
    PRIMARY KEY (event_id, file_url)
);

-- ---------------------------------------------------------------------------
-- Full-text index backing list_events.fullText (verbatim AND search over
-- title, description, location and attendees).
--
-- Standalone rather than external-content, because the indexed "attendees"
-- column is an aggregate over another table and cannot be kept in sync by the
-- usual content triggers. The service layer calls reindex_events_fts() after
-- mutations; at benchmark data volumes a full rebuild is microseconds.
--
-- search_events is semantic, not lexical, so it is NOT served by this index —
-- that belongs in the service layer (embeddings or an LLM ranker).
-- ---------------------------------------------------------------------------
CREATE VIRTUAL TABLE events_fts USING fts5 (
    event_id UNINDEXED,
    calendar_id UNINDEXED,
    summary,
    description,
    location,
    attendees,
    tokenize = 'unicode61'
);
