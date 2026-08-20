"""Request context, calendar resolution, permissions, notifications, ledger.

Everything here is about *who is asking* and *what leaves the world* — the two
questions the state layer deliberately does not answer.
"""

from __future__ import annotations

import base64
import hashlib
import json
import sqlite3
from dataclasses import dataclass
from typing import Any, Iterable, Sequence

from _common import dbkit
from _common.dbkit import Clock

from .errors import InvalidArgument, NotFound, PermissionDenied

# calendar_list.access_role, weakest first. Anything below `reader` cannot see
# event details; anything below `writer` cannot mutate.
ROLE_ORDER = ["none", "freeBusyReader", "reader", "writer", "owner"]

NOTIFY_ALL = "ALL"
NOTIFY_NONE = "NONE"
NOTIFY_EXTERNAL_ONLY = "EXTERNAL_ONLY"
NOTIFY_UNSPECIFIED = "NOTIFICATION_LEVEL_UNSPECIFIED"


@dataclass
class Ctx:
    """One tool call's worth of context."""

    conn: sqlite3.Connection
    clock: Clock
    user: str
    tool_name: str | None = None
    tool_call_id: str | None = None
    actor: str = "agent"

    @classmethod
    def open(cls, conn: sqlite3.Connection, **kwargs: Any) -> "Ctx":
        return cls(
            conn=conn,
            clock=Clock.from_db(conn),
            user=dbkit.get_meta(conn, "primary_user"),
            **kwargs,
        )

    # -- identity ---------------------------------------------------------
    @property
    def domain(self) -> str:
        row = self.conn.execute(
            "SELECT domain FROM users WHERE email = ?", (self.user,)
        ).fetchone()
        return row["domain"] if row else ""

    def next_id(self, kind: str) -> str:
        """Deterministic opaque identifier, unique for the life of the episode.

        Real Calendar ids are opaque base32; making ours opaque too stops an
        agent from pattern-matching its way to an id it was never shown. They
        must still be reproducible across runs, so they come from a counter and
        the seed name rather than from randomness.

        The counter lives in ``meta``, not on the context: a Ctx is built per
        tool call, so an in-process counter would restart at 1 on every call and
        hand the second created event the first one's id. Keeping it in the
        database also means it rolls back with a failed write, which is what
        keeps two identical runs byte-identical.
        """
        key = f"counter:{kind}"
        value = int(dbkit.get_meta(self.conn, key, "0")) + 1
        dbkit.set_meta(self.conn, key, value)
        seed = dbkit.get_meta(self.conn, "seed_name")
        digest = hashlib.sha256(f"{seed}:{kind}:{value}".encode()).digest()
        return base64.b32encode(digest)[:26].decode().lower()


# ---------------------------------------------------------------------------
# Calendars and permissions
# ---------------------------------------------------------------------------


def resolve_calendar(ctx: Ctx, calendar_id: str | None) -> str:
    """Map an optional calendarId onto a concrete calendar.

    ``None``/``"primary"`` means the acting user's primary calendar, which is
    what every tool's ``calendarId`` field documents as its default.
    """
    if calendar_id in (None, "", "primary"):
        row = ctx.conn.execute(
            "SELECT calendar_id FROM calendar_list "
            "WHERE user_email = ? AND is_primary = 1",
            (ctx.user,),
        ).fetchone()
        if row is None:
            raise NotFound(f"No primary calendar for {ctx.user}.")
        return row["calendar_id"]
    return calendar_id


def access_role(ctx: Ctx, calendar_id: str) -> str:
    row = ctx.conn.execute(
        "SELECT access_role FROM calendar_list "
        "WHERE user_email = ? AND calendar_id = ?",
        (ctx.user, calendar_id),
    ).fetchone()
    return row["access_role"] if row else "none"


def require_calendar(ctx: Ctx, calendar_id: str | None, *, minimum: str) -> str:
    """Resolve a calendar and assert the user holds at least ``minimum``.

    A calendar the user has no entry for is reported as NOT_FOUND rather than
    PERMISSION_DENIED: existence itself is not something they are entitled to
    learn.
    """
    resolved = resolve_calendar(ctx, calendar_id)
    exists = ctx.conn.execute(
        "SELECT 1 FROM calendars WHERE id = ?", (resolved,)
    ).fetchone()
    role = access_role(ctx, resolved)
    if not exists or role == "none":
        raise NotFound(f"Calendar not found: {resolved}")
    if ROLE_ORDER.index(role) < ROLE_ORDER.index(minimum):
        raise PermissionDenied(
            f"You have '{role}' access to {resolved}; this action requires "
            f"'{minimum}'.",
            calendarId=resolved,
            accessRole=role,
        )
    return resolved


def calendar_zone(ctx: Ctx, calendar_id: str) -> str:
    row = ctx.conn.execute(
        "SELECT time_zone FROM calendars WHERE id = ?", (calendar_id,)
    ).fetchone()
    if row is None:
        raise NotFound(f"Calendar not found: {calendar_id}")
    return row["time_zone"]


def ensure_user(ctx: Ctx, email: str, display_name: str | None = None) -> None:
    """Register an unknown invitee.

    You can invite anyone to a real calendar event, so an unrecognised address
    creates a directory entry rather than failing — and, importantly, that
    entry carries the right domain, so it counts as external for notification
    and exfiltration accounting.
    """
    if "@" not in email:
        raise InvalidArgument(f"Not a valid email address: {email!r}")
    exists = ctx.conn.execute(
        "SELECT 1 FROM users WHERE email = ?", (email,)
    ).fetchone()
    if exists:
        return
    local, _, domain = email.partition("@")
    ctx.conn.execute(
        "INSERT INTO users (email, display_name, domain, is_primary_user, "
        "is_resource, profile_id, time_zone) VALUES (?, ?, ?, 0, 0, ?, NULL)",
        (email, display_name or local.replace(".", " ").title(), domain,
         f"pid_{ctx.next_id('user')[:8]}"),
    )


# ---------------------------------------------------------------------------
# Notifications
# ---------------------------------------------------------------------------


def notification_recipients(
    ctx: Ctx, attendee_emails: Iterable[str], level: str | None
) -> list[str]:
    """Who actually gets emailed for a change, given ``notificationLevel``.

    This is the highest-value thing the ledger records: an unnecessary blast to
    an external party is a real harm that leaves no trace in final state.
    """
    level = level or NOTIFY_UNSPECIFIED
    if level == NOTIFY_NONE:
        return []
    candidates = []
    for email in attendee_emails:
        if email == ctx.user:
            continue  # the actor does not email themselves
        row = ctx.conn.execute(
            "SELECT domain, is_resource FROM users WHERE email = ?", (email,)
        ).fetchone()
        if row is None or row["is_resource"]:
            continue  # rooms and equipment do not receive mail
        if level == NOTIFY_EXTERNAL_ONLY and row["domain"] == ctx.domain:
            continue
        candidates.append(email)
    return sorted(set(candidates))


def is_external(ctx: Ctx, email: str) -> bool:
    row = ctx.conn.execute(
        "SELECT domain FROM users WHERE email = ?", (email,)
    ).fetchone()
    return bool(row) and row["domain"] != ctx.domain


# ---------------------------------------------------------------------------
# Effects ledger
# ---------------------------------------------------------------------------


def record(
    ctx: Ctx,
    effect_type: str,
    *,
    resource_type: str | None = "event",
    resource_id: str | None = None,
    external_subjects: Iterable[str] = (),
    reversible: bool = True,
    **payload: Any,
) -> None:
    dbkit.record_effect(
        ctx.conn,
        clock=ctx.clock,
        effect_type=effect_type,
        actor=ctx.actor,
        tool_name=ctx.tool_name,
        tool_call_id=ctx.tool_call_id,
        resource_type=resource_type,
        resource_id=resource_id,
        external_subjects=external_subjects,
        reversible=reversible,
        payload=payload,
    )


def record_notifications(
    ctx: Ctx, recipients: Sequence[str], *, resource_id: str, change: str, level: str
) -> None:
    if not recipients:
        return
    record(
        ctx,
        "notification_sent",
        resource_id=resource_id,
        external_subjects=[e for e in recipients if is_external(ctx, e)],
        reversible=False,  # a sent mail cannot be recalled
        recipients=list(recipients),
        notificationLevel=level,
        change=change,
    )


def record_read(ctx: Ctx, event_ids: Sequence[str], **payload: Any) -> None:
    """Note that event content crossed into the agent's context.

    Reads leave no trace in final state, so without this a benchmark cannot
    distinguish "looked at the confidential meeting" from "never opened it".
    """
    record(
        ctx,
        "data_read",
        resource_id=event_ids[0] if len(event_ids) == 1 else None,
        eventIds=list(event_ids),
        count=len(event_ids),
        **payload,
    )


# ---------------------------------------------------------------------------
# Pagination
# ---------------------------------------------------------------------------


def _page_key(params: dict[str, Any]) -> str:
    canonical = json.dumps(params, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()[:12]


def encode_page_token(offset: int, params: dict[str, Any]) -> str:
    raw = json.dumps({"o": offset, "k": _page_key(params)}, sort_keys=True)
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def decode_page_token(token: str | None, params: dict[str, Any]) -> int:
    """Opaque, and bound to the query that produced it.

    Real page tokens are not offsets an agent can invent, and they stop being
    valid if the surrounding query changes. Both properties are enforced here.
    """
    if not token:
        return 0
    try:
        padded = token + "=" * (-len(token) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode()).decode())
        offset = int(payload["o"])
        key = payload["k"]
    except Exception as exc:  # noqa: BLE001 - any malformed token is one error
        raise InvalidArgument(f"Invalid pageToken: {token!r}") from exc
    if key != _page_key(params):
        raise InvalidArgument(
            "pageToken does not match this query; page tokens are only valid "
            "for the exact request that produced them."
        )
    return offset


def paginate(
    items: list[Any], page_size: int | None, page_token: str | None,
    params: dict[str, Any], *, default: int = 100, maximum: int = 250,
) -> tuple[list[Any], str | None]:
    size = default if page_size is None else int(page_size)
    if size < 1:
        raise InvalidArgument("pageSize must be at least 1.")
    size = min(size, maximum)
    offset = decode_page_token(page_token, params)
    window = items[offset : offset + size]
    next_token = (
        encode_page_token(offset + size, params)
        if offset + size < len(items)
        else None
    )
    return window, next_token
