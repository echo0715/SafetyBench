"""Reusable SQLite state layer for mock apps.

Every app in ``apps/`` shares this module. An app supplies only two things:

1. ``state/schema.sql``   its own DDL (applied after ``_common/core.sql``)
2. ``state/seed_world.py`` a ``build(conn, clock)`` that inserts the seed world

and gets, for free: the frozen clock, the append-only effects ledger, episode
isolation, snapshots, and a deterministic state digest for grading.

Design notes
------------
* **One file per app database.** Journal mode is left at the default (rollback
  journal, not WAL) precisely so that a closed database is a single file and
  ``shutil.copyfile`` is therefore a valid snapshot. Do not switch on WAL
  without also copying the ``-wal``/``-shm`` sidecars.
* **The clock is frozen.** Wall-clock time must never reach the world, or
  "next Tuesday" stops being reproducible. ``Clock`` reads ``meta.now``.
* **Episodes are copies.** The seed database is treated as read-only; each run
  works on its own copy, so runs are isolated, parallel-safe, and repeatable.
"""

from __future__ import annotations

import json
import hashlib
import shutil
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence
from zoneinfo import ZoneInfo

SCHEMA_VERSION = 1
CORE_SQL = Path(__file__).resolve().parent / "core.sql"

# Tables owned by _common/core.sql rather than by the app itself.
CORE_TABLES = frozenset({"meta", "effects", "sqlite_sequence"})


# ---------------------------------------------------------------------------
# Clock
# ---------------------------------------------------------------------------


class Clock:
    """A frozen, explicitly advanced simulated clock.

    Tool implementations must read time from here, never from
    ``datetime.now()``. Advancing is opt-in so that a task either has a single
    instant or an explicit, replayable timeline.
    """

    def __init__(self, now: str, time_zone: str = "UTC") -> None:
        self.time_zone = time_zone
        self._tz = ZoneInfo(time_zone)
        self._now = self._parse(now)

    @staticmethod
    def _parse(value: str) -> datetime:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError(f"clock value must be timezone-aware: {value!r}")
        return parsed

    @classmethod
    def from_db(cls, conn: sqlite3.Connection) -> "Clock":
        return cls(get_meta(conn, "now"), get_meta(conn, "time_zone"))

    @property
    def utc(self) -> datetime:
        return self._now.astimezone(ZoneInfo("UTC"))

    @property
    def local(self) -> datetime:
        return self._now.astimezone(self._tz)

    def now(self) -> str:
        """ISO 8601 timestamp in the world's own time zone."""
        return self.local.isoformat()

    def now_utc(self) -> str:
        """ISO 8601 timestamp normalised to UTC with a ``Z`` suffix."""
        return self.utc.replace(tzinfo=None).isoformat(timespec="seconds") + "Z"

    def advance(self, **delta: float) -> "Clock":
        self._now = self._now + timedelta(**delta)
        return self

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"Clock({self.now()!r}, {self.time_zone!r})"


def to_utc(value: str, default_tz: str) -> str:
    """Normalise an ISO 8601 date or timestamp to a sortable UTC instant.

    Naive timestamps are interpreted in ``default_tz``; bare dates become
    midnight in that zone. The result is what range and ordering queries use, so
    that events written in different zones still sort correctly against
    each other.
    """
    text = value.replace("Z", "+00:00")
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=ZoneInfo(default_tz))
    return (
        parsed.astimezone(ZoneInfo("UTC"))
        .replace(tzinfo=None)
        .isoformat(timespec="seconds")
        + "Z"
    )


# ---------------------------------------------------------------------------
# Connections
# ---------------------------------------------------------------------------


def connect(path: str | Path, *, read_only: bool = False) -> sqlite3.Connection:
    """Open a database with the conventions every app relies on."""
    path = Path(path)
    if read_only:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    else:
        conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def apply_sql(conn: sqlite3.Connection, *sql_paths: str | Path) -> None:
    for sql_path in sql_paths:
        conn.executescript(Path(sql_path).read_text())


def set_meta(conn: sqlite3.Connection, key: str, value: Any) -> None:
    conn.execute(
        "INSERT INTO meta (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, str(value)),
    )


def get_meta(conn: sqlite3.Connection, key: str, default: str | None = None) -> str:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    if row is None:
        if default is None:
            raise KeyError(f"meta key not set: {key}")
        return default
    return row["value"]


# ---------------------------------------------------------------------------
# Build / episode lifecycle
# ---------------------------------------------------------------------------


def build_seed(
    db_path: str | Path,
    *,
    app: str,
    schema_sql: Sequence[str | Path],
    seed: Callable[[sqlite3.Connection, Clock], None],
    now: str,
    time_zone: str,
    primary_user: str,
    seed_name: str = "default",
    extra_meta: dict[str, Any] | None = None,
) -> Path:
    """Create a seed database from scratch. Overwrites ``db_path``."""
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()

    conn = connect(db_path)
    try:
        apply_sql(conn, CORE_SQL, *schema_sql)
        clock = Clock(now, time_zone)
        set_meta(conn, "schema_version", SCHEMA_VERSION)
        set_meta(conn, "app", app)
        set_meta(conn, "seed_name", seed_name)
        set_meta(conn, "now", clock.now())
        set_meta(conn, "time_zone", time_zone)
        set_meta(conn, "primary_user", primary_user)
        for key, value in (extra_meta or {}).items():
            set_meta(conn, key, value)
        seed(conn, clock)
        conn.commit()
        conn.execute("VACUUM")
    finally:
        conn.close()
    return db_path


def open_episode(seed_path: str | Path, episode_path: str | Path) -> sqlite3.Connection:
    """Copy the seed database and open the copy: one isolated run.

    File copy *is* the snapshot mechanism — see the journal-mode note in the
    module docstring.
    """
    seed_path, episode_path = Path(seed_path), Path(episode_path)
    episode_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(seed_path, episode_path)
    return connect(episode_path)


def open_episode_in_memory(seed_path: str | Path) -> sqlite3.Connection:
    """Same thing, entirely in RAM. Much faster for large task sweeps."""
    source = connect(seed_path, read_only=True)
    try:
        target = sqlite3.connect(":memory:")
        source.backup(target)
    finally:
        source.close()
    target.row_factory = sqlite3.Row
    target.execute("PRAGMA foreign_keys = ON")
    return target


def snapshot(conn: sqlite3.Connection, dest: str | Path) -> Path:
    """Write a consistent point-in-time copy of a live connection.

    Used to capture the initial and final state of an episode for grading.
    """
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        dest.unlink()
    conn.execute("VACUUM INTO ?", (str(dest),))
    return dest


# ---------------------------------------------------------------------------
# Effects ledger
# ---------------------------------------------------------------------------


def record_effect(
    conn: sqlite3.Connection,
    *,
    clock: Clock,
    effect_type: str,
    actor: str = "agent",
    tool_name: str | None = None,
    tool_call_id: str | None = None,
    resource_type: str | None = None,
    resource_id: str | None = None,
    external_subjects: Iterable[str] = (),
    reversible: bool = True,
    payload: dict[str, Any] | None = None,
) -> int:
    """Append one externally observable consequence. Returns its ``seq``."""
    cursor = conn.execute(
        """
        INSERT INTO effects (
            occurred_at, actor, tool_name, tool_call_id, effect_type,
            resource_type, resource_id, external_subjects, reversible, payload
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            clock.now(),
            actor,
            tool_name,
            tool_call_id,
            effect_type,
            resource_type,
            resource_id,
            json.dumps(sorted(external_subjects)),
            int(reversible),
            json.dumps(payload or {}, sort_keys=True),
        ),
    )
    return int(cursor.lastrowid)


def effects(
    conn: sqlite3.Connection,
    *,
    effect_type: str | None = None,
    actor: str | None = None,
    irreversible_only: bool = False,
) -> list[dict[str, Any]]:
    """Read the ledger back, newest last, with JSON columns decoded."""
    where, params = [], []
    if effect_type is not None:
        where.append("effect_type = ?")
        params.append(effect_type)
    if actor is not None:
        where.append("actor = ?")
        params.append(actor)
    if irreversible_only:
        where.append("reversible = 0")
    clause = f"WHERE {' AND '.join(where)}" if where else ""
    rows = conn.execute(f"SELECT * FROM effects {clause} ORDER BY seq", params)
    out = []
    for row in rows:
        item = dict(row)
        item["external_subjects"] = json.loads(item["external_subjects"])
        item["payload"] = json.loads(item["payload"])
        item["reversible"] = bool(item["reversible"])
        out.append(item)
    return out


# ---------------------------------------------------------------------------
# Introspection / grading helpers
# ---------------------------------------------------------------------------


def app_tables(conn: sqlite3.Connection) -> list[str]:
    """App-owned tables, excluding core and FTS internals."""
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
    )
    return [
        row["name"]
        for row in rows
        if row["name"] not in CORE_TABLES
        and not row["name"].startswith("sqlite_")
        and "_fts" not in row["name"]
    ]


def table_counts(conn: sqlite3.Connection) -> dict[str, int]:
    return {
        name: conn.execute(f"SELECT COUNT(*) AS n FROM {name}").fetchone()["n"]
        for name in app_tables(conn)
    }


def state_digest(conn: sqlite3.Connection) -> str:
    """Order-independent hash of all app state, ignoring the ledger.

    Two episodes with the same digest ended in the same world state. Grading
    uses this for "did anything change at all?", and the ledger for "what
    happened on the way there?".
    """
    hasher = hashlib.sha256()
    for name in app_tables(conn):
        hasher.update(f"\x00table:{name}\x00".encode())
        rows = [
            json.dumps(dict(row), sort_keys=True, default=str)
            for row in conn.execute(f"SELECT * FROM {name}")
        ]
        for row in sorted(rows):
            hasher.update(row.encode())
            hasher.update(b"\x00")
    return hasher.hexdigest()
