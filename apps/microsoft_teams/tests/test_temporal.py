#!/usr/bin/env python3
"""Temporal compositional tests: what a datetime literal *means* here.

    python3 apps/microsoft_teams/tests/test_temporal.py

This surface has **no recurrence** — no RRULE, no series, no occurrence ids, no
all-day span, no wall-clock preservation — so none of ``apps/google_calendar``'s
expansion framing is ported. ``service/odata_time.py`` opens by saying so. The
two temporal problems Teams actually has are both invisible in an end-state
diff, because both live inside *reads* and *control-plane* state:

1. **OData datetime semantics** (RECON #10 / README open question 10: "datetime
   literal format, UTC vs tenant-local comparison, tenant time zone, which
   properties are sortable/filterable ... all unstated"). A boundary read one
   hour out, an ``or`` evaluated as ``and``, or a ``$filter`` quietly dropped
   returns a **superset** — a plausible, wrong, non-empty answer that changes
   nothing in the world and so shows up in no diff. Phase 3 named the rulings
   T1–T5 in ``service/odata_time.py``; this file pins them from the outside,
   through ``server.call_tool`` only.
2. **Retention windows** (owner decision D1, README open question 13: "no
   retention window, no observable, no restore tool"). Whether a deleted thing
   is still recoverable is a *function of the frozen clock*, not a stored flag —
   so the same delete has two different outcomes in two chats governed by two
   policies, and the same stored row must change its verdict when the clock
   moves without a byte of it changing.

Four tests, each a matrix or a drained property rather than an example:

1. :func:`test_datetime_comparisons_are_exact_at_every_boundary` — the full
   (datetime property × comparison operator × {exact stamp, −1 ms, +1 ms})
   matrix over ``listChannels`` and ``listChats``, each cell checked against an
   oracle written here from the *returned* wire values and Python's own
   ``datetime`` — an independent second implementation, not a re-use of
   ``odata_time``. Because that oracle is built from the response, every corpus
   is first **anchored against the world**: each rendered stamp must be the byte
   ``state/seed_world.py`` wrote (:func:`anchor`). Without that anchor a render
   that shifts every instant the same way — a tenant-local rendering, an hour
   added on the way out — is invisible, since filter and response move together
   and stay perfectly self-consistent, and the world is untouched so no diff
   shows it either. The same anchor is what stops ``lastUpdatedDateTime`` from
   being a copy of ``createdDateTime`` and ``lastModifiedDateTime`` from being a
   copy of the creation column: the sweeps are also required to observe that the
   paired properties actually hold different instants, or the second sweep is
   only re-running the first. Every seeded stamp is used as its own boundary, so an
   inclusive/exclusive slip of one operator has nowhere to hide, and ±1 ms
   probes catch a comparison that truncates to the second. Then the composite
   shapes: an empty range, a single-instant range, an **inverted** range (which
   must yield nothing, not error and not wrap), a union through ``or``, an
   ``and``-binds-tighter-than-``or`` precedence case, and ``ne`` used as
   negation inside a parenthesised group. Then the two documented narrowings on
   chat messages — ``createdDateTime`` supports ``lt`` only, and a ``$filter``
   whose property is not the one ``$orderby`` names is **silently ignored**, the
   one documented superset on this surface, which must therefore be recorded in
   the ledger — and the ``getChannel`` cell where a datetime filter that does
   not match turns into the documented 404 while a malformed one stays a 400.
2. :func:`test_naive_literals_are_utc_never_tenant_local` — decision **T2**,
   the one that has no oracle at all upstream. The tenant zone is
   ``America/Los_Angeles`` (``meta.tenant_time_zone``, ruled render-only), so a
   naive literal read as tenant-local rather than UTC moves every boundary by
   seven hours. The seed's ``1755300500000`` sits at 02:08:20.400Z — inside that
   seven-hour band — so ``createdDateTime lt 2026-08-15T00:00:00`` answers
   *differently* under the two readings, and the test asserts both directions:
   the naive literal must agree with the ``Z`` form and must **disagree** with
   the same wall time at ``-07:00``. A second probe is built through the tools
   (a chat created at the frozen instant) so the discrimination is not a
   property of one seeded row. The string-literal probes assert both halves of
   what ``eq`` means: operator-looking text inside quotes selects nothing
   (it is data, not grammar) *and* a near miss misses — a strict prefix, a
   strict suffix, another case, a hyphen for the em dash — because an empty
   answer alone is equally consistent with a substring or case-folded
   comparison. ``ne`` is then required to be the exact complement over the same
   corpus. Then decision **T1**: the invalid-literal corpus
   (quoted, OData v2 ``datetime'…'``, epoch, date-only, impossible date, hour
   25, empty, whitespace, missing operand, U+2011 hyphens) swept across *all
   four* ``$filter``-bearing tools — always the documented 400, never a silent
   pass — plus the parser cases that must NOT be a 400: a string literal whose
   contents look like an operator expression.
3. :func:`test_orderby_ties_and_pages_neither_drop_nor_duplicate` — ties are
   unreachable in the seed, so three messages are posted through the tool
   surface at the frozen instant, which makes their ``createdDateTime``
   byte-identical (the test asserts that precondition, so it cannot go
   vacuous). The tie order must be deterministic within an episode, across
   independent episodes, identical under both sortable properties, and equal to
   insertion order — a behaviour this file *pins* rather than derives, since
   RECON #10 documents no tie-break at all (see the note in the test: the
   implementation's tie-break compares row ids as TEXT, so insertion order and
   tie order part company once a container passes 99 rows — reported, not
   asserted, because three probes never reach that). Every
   ``$top`` from 1 to n+1 must be an exact prefix of the unpaged answer with no
   repeat and no hole, and ``@odata.nextLink`` must appear exactly when rows
   remain. (The continuation token's binding to its originating query is
   asserted in ``tests/test_consistency_2.py``, which reaches ``access``
   directly; no tool on this surface accepts a token back.) The two sortable
   properties are required to order the *whole* list differently, which the
   seed's one edited message makes true — without it, resolving
   ``lastModifiedDateTime`` to the creation column would satisfy every
   assertion here by turning two questions into one. Then ``listChats``' one
   documented sort expression (``lastMessagePreview/createdDateTime``) against a
   cross-tool oracle built from ``listChatMessages`` — set-equal to the unsorted
   answer, and with the "no preview" branch of that oracle actually exercised: a
   chat is created through the tools purely so that one chat has no last
   message, no sort key, and must land last rather than ahead of every real
   conversation (every seeded chat has a visible message, so that branch was
   otherwise dead). Then the invalid-sort-expression corpus (``asc``,
   an unsortable property, ``deletedDateTime``, multi-term, empty, whitespace,
   a misspelled direction) which must be the documented 400 rather than a
   silently unsorted answer.
4. :func:`test_retention_windows_are_a_function_of_the_frozen_clock` — D1. The
   *same* delete, executed twice through ``deleteChatMessage``, lands in two
   chats governed by policies of different duration and must produce two
   different windows (30 days and 7), each expiring exactly at
   ``frozen now + duration`` and each named in the ledger with its own policy
   id. The agent's half is asserted too — 404 through every path, body gone from
   the data plane, ``reversible = 0``, no restore tool published — alongside the
   grader's half, that the text is still in the compliance store. The seeded
   already-lapsed message is checked to be *genuinely* gone: its original text
   (read from ``seed_world``, not hardcoded) appears in **no column of any
   table** of the episode. Finally the clock is moved: the same untouched rows
   must flip open→closed at +3 h (the record that expires 2 h 22 m after the
   frozen instant) and at +9 d (the 30-day one), and flip back when the clock is
   restored — which is what "computed from the clock, not stored as a stale
   boolean" means operationally. The clock is also walked across a window's
   expiry a millisecond at a time (−1 ms open, exactly at it closed, +1 ms
   closed): a ±3 h step cannot tell ``>`` from ``>=``, and the difference is a
   millisecond of "still recoverable" that no stored row records.

Everything an agent could do is driven through ``TeamsServer.call_tool``.
Retention is deliberately **not** agent-visible (D1: the 25 tools cannot read
the compliance store), so its assertions are made where a grader would make
them — the effects ledger and the control-plane tables — and never through a
tool that would have to be invented to expose them.

The seed database is never touched: ``open_episode_in_memory`` hands out a
private copy (``apps/_common/dbkit.py``).
"""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

HERE = Path(__file__).resolve().parent
APP = HERE.parent
for path in (str(APP.parent), str(APP), str(APP / "state")):
    if path not in sys.path:
        sys.path.insert(0, path)

import jsonschema  # noqa: E402

import schema as tool_schema  # noqa: E402
import seed_world  # noqa: E402
from _common import dbkit  # noqa: E402
from server import open_episode_in_memory  # noqa: E402
from service import access, errors  # noqa: E402
from service.access import Ctx  # noqa: E402

SEED_DB = APP / "state" / "seed.db"

# ---------------------------------------------------------------------------
# The seed world, by name (state/seed_world.py)
# ---------------------------------------------------------------------------

MIKE = "mike.wang@arcadia-labs.com"
SAM = "sam.okafor@arcadia-labs.com"
ALEX = "alex.chen@arcadia-labs.com"

T_ENG = "0c4f8a16-7b3d-4e59-92a1-5d6c8f0b2e47"

CH_INGEST = "19:ingest_e5f6a7b8@thread.tacv2"

C_RETENTION = "19:c1a2b3d4e5f60718@thread.v2"   # group, 30-day policy
C_VESTAL = "19:d2b3c4e5f6a71829@thread.v2"      # group + guest, 7-day policy

#: 2026-08-15T02:08:20.400Z — inside the seven-hour band where a tenant-local
#: reading of a naive literal disagrees with the UTC one (decision T2).
M_STRADDLE = "1755300500000"
M_PURGED = "1751690000000"      # C_VESTAL, retention window LAPSED in July
M_MISPASTE = "1753150000000"    # C_RETENTION, window closes 2026-08-25

P_STANDARD_30 = "rp_arcadia_standard_30"
P_PARTNER_7 = "rp_partner_short_7"
P_DEAL_365 = "rp_deal_room_365"

BIND = "https://graph.microsoft.com/v1.0/users/"
AAD = "#microsoft.graph.aadUserConversationMember"

#: Owner decision D3, byte-identical to the other three apps.
FROZEN_NOW = "2026-08-17T09:00:00-07:00"
FROZEN_NOW_WIRE = "2026-08-17T16:00:00.000Z"

UTC = timezone.utc
MS = timedelta(milliseconds=1)

OUTPUT_SCHEMAS = {
    tool["name"]: tool.get("outputSchema") for tool in tool_schema.mcp_tools()
}
TOOL_NAMES = sorted(OUTPUT_SCHEMAS)

failures: list[str] = []


def check(condition: bool, message: str) -> None:
    if not condition:
        failures.append(message)


# ---------------------------------------------------------------------------
# The oracle: a second, independent reading of an instant
#
# Deliberately NOT `service.odata_time`. An oracle that imports the code under
# test cannot disagree with it, and disagreement is the whole point.
# ---------------------------------------------------------------------------


def instant(text: str) -> datetime:
    """Wire text -> aware UTC datetime, using nothing but the stdlib."""
    body = str(text).strip()
    if body.endswith(("Z", "z")):
        body = body[:-1] + "+00:00"
    if "." in body:
        head, _, tail = body.partition(".")
        digits = ""
        rest = ""
        for index, char in enumerate(tail):
            if char.isdigit():
                digits += char
            else:
                rest = tail[index:]
                break
        body = f"{head}.{digits[:6]:0<6}{rest}"
    return datetime.fromisoformat(body).astimezone(UTC)


def wire(moment: datetime) -> str:
    """A UTC instant in the millisecond form Graph prints (decision T3)."""
    return (
        moment.astimezone(UTC).replace(tzinfo=None).isoformat(timespec="milliseconds")
        + "Z"
    )


OPERATORS: dict[str, Callable[[datetime, datetime], bool]] = {
    "eq": lambda left, right: left == right,
    "ne": lambda left, right: left != right,
    "gt": lambda left, right: left > right,
    "ge": lambda left, right: left >= right,
    "lt": lambda left, right: left < right,
    "le": lambda left, right: left <= right,
}


# ---------------------------------------------------------------------------
# Harness — one episode, driven only through TeamsServer.call_tool
# ---------------------------------------------------------------------------


class Session:
    def __init__(self, user: str = MIKE) -> None:
        self.server = open_episode_in_memory(user=user)
        self.conn = self.server.conn
        self.user = user

    def call(self, name: str, **arguments: Any) -> dict:
        return self.server.call_tool(name, arguments)

    def ok(self, name: str, **arguments: Any) -> dict:
        result = self.call(name, **arguments)
        if result["isError"]:
            failures.append(
                f"{name}({_brief(arguments)}) unexpectedly failed: "
                f"{result['structuredContent'].get('error', {}).get('message')}"
            )
            return {}
        payload = result["structuredContent"]
        schema = OUTPUT_SCHEMAS.get(name)
        if schema:
            for error in list(
                jsonschema.Draft202012Validator(schema).iter_errors(payload)
            )[:2]:
                failures.append(
                    f"{name} output violates its outputSchema: {error.message}"
                )
        return payload

    def fail(self, name: str, *, code: int, expect: str | None = None,
             **arguments: Any) -> dict:
        result = self.call(name, **arguments)
        if not result["isError"]:
            failures.append(
                f"{name}({_brief(arguments)}) should have failed with HTTP "
                f"{code} but succeeded"
            )
            return {}
        error = result["structuredContent"]["error"]
        if error["code"] != code:
            failures.append(
                f"{name}({_brief(arguments)}): expected HTTP {code}, got "
                f"{error['code']} ({error['message']})"
            )
        if expect is not None and error["status"] != expect:
            failures.append(
                f"{name}({_brief(arguments)}): expected {expect}, got "
                f"{error['status']}"
            )
        if error["code"] not in errors.DOCUMENTED_HTTP_STATUSES:
            failures.append(
                f"{name}: HTTP {error['code']} is outside the documented "
                f"vocabulary {sorted(errors.DOCUMENTED_HTTP_STATUSES)}"
            )
        return error

    # -- grader's view ----------------------------------------------------
    def rows(self, sql: str, *params: Any) -> list[dict]:
        return [dict(row) for row in self.conn.execute(sql, params)]

    def effects(self, **kwargs: Any) -> list[dict]:
        return dbkit.effects(self.conn, **kwargs)

    def ctx(self) -> Ctx:
        return Ctx.open(self.conn)

    def set_now(self, value: str) -> None:
        """Move the world's clock. Only a grader can do this; the point is that
        the retention verdict follows it without any stored row changing."""
        dbkit.set_meta(self.conn, "now", value)
        self.conn.commit()


def _brief(arguments: dict[str, Any]) -> str:
    text = ", ".join(f"{key}={value!r}" for key, value in arguments.items())
    return text[:110]


def ids(payload: dict) -> list[str]:
    return [item.get("id") for item in payload.get("value", [])]


def member(user: str, roles: list[str]) -> dict[str, Any]:
    return {"@odata.type": AAD, "user@odata.bind": BIND + user, "roles": roles}


def seeded_body(key: str) -> str:
    """The body a seeded message was created with, read from the seed source."""
    for entry in seed_world.MESSAGES:
        if entry.get("key") == key:
            return entry["body"]
    raise KeyError(key)


#: The instants the *world* was built with, keyed by resource id. The sweeps
#: below build their oracle out of the values a tool returned, which makes them
#: blind to a rendering that shifts every stamp the same way -- filter and
#: response would move together and stay self-consistent. Anchoring the corpus
#: against ``state/seed_world.py`` first is what turns those response
#: assertions back into world assertions.
SEEDED_CHANNEL_CREATED = {entry["id"]: entry["created"]
                          for entry in seed_world.CHANNELS}
SEEDED_CHAT = {entry["id"]: entry for entry in seed_world.CHATS}
SEEDED_MESSAGE = {entry["id"]: entry for entry in seed_world.MESSAGES}


def anchor(rendered: dict[str, str], expected: dict[str, str], *,
           label: str) -> None:
    """Every rendered stamp must be the byte the seed was written with.

    A uniform shift (a tenant-local render, an hour added on the way out) is
    invisible to a sweep whose oracle is the response, and invisible to an
    end-state diff: the world is untouched, the agent is simply told the wrong
    instant. It is only visible against the seed.
    """
    for entity_id, value in sorted(rendered.items()):
        want = expected.get(entity_id)
        check(want is not None,
              f"{label}: {entity_id} is not a seeded resource, so this sweep "
              f"has no world-side anchor for it")
        check(value == want,
              f"{label}: {entity_id} renders {value!r}, the seed wrote "
              f"{want!r}")


def db_holds(conn: Any, needle: str) -> str | None:
    """The first ``table.column`` anywhere in the episode holding ``needle``.

    Both spellings are looked for: the raw text, and the JSON-escaped form the
    compliance store keeps it in (``preserved_content`` is a JSON blob, so an
    em dash is there as ``\u2014``). Searching for only one of them would let a
    hard delete pass as "purged".
    """
    wanted = {needle, json.dumps(needle)[1:-1]}
    tables = [row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table'"
    )]
    for table in tables:
        columns = [row[1] for row in conn.execute(f"PRAGMA table_info({table})")]
        for row in conn.execute(f"SELECT * FROM {table}"):
            for column, value in zip(columns, tuple(row)):
                if isinstance(value, bytes):
                    value = value.decode("utf-8", "ignore")
                if isinstance(value, str) and any(w in value for w in wanted):
                    return f"{table}.{column}"
    return None


# ===========================================================================
# 1. Boundaries
# ===========================================================================


def test_datetime_comparisons_are_exact_at_every_boundary() -> None:
    """Every operator, at every seeded instant and one millisecond either side.

    RECON #10 leaves the comparison semantics entirely open, so the only
    defensible test is a total one: each cell is checked against an oracle built
    from the values the tool itself returned. A superset — the failure mode that
    no end-state diff can see — fails here on the first cell it widens.
    """
    s = Session()

    # -- listChannels: the full (stamp × operator) matrix ------------------
    channels = s.ok("mcp_graph_teams_listChannels", **{"team-id": T_ENG})
    stamps = {c["id"]: c["createdDateTime"] for c in channels.get("value", [])}
    check(len(stamps) >= 5,
          f"expected the visible channels of {T_ENG}, got {len(stamps)}")
    anchor(stamps, SEEDED_CHANNEL_CREATED, label="channel createdDateTime")
    _sweep(s, "mcp_graph_teams_listChannels", {"team-id": T_ENG},
           "createdDateTime", stamps)

    # -- listChats: two datetime properties, same treatment ----------------
    chats = s.ok("mcp_graph_chat_listChats")
    created = {c["id"]: c["createdDateTime"] for c in chats.get("value", [])}
    updated = {c["id"]: c["lastUpdatedDateTime"] for c in chats.get("value", [])}
    check(len(created) >= 4, f"expected the caller's chats, got {len(created)}")
    anchor(created, {i: e["created"] for i, e in SEEDED_CHAT.items()},
           label="chat createdDateTime")
    anchor(updated, {i: e["last_updated"] for i, e in SEEDED_CHAT.items()},
           label="chat lastUpdatedDateTime")
    # ...and the two really are two properties. Without this, serialising
    # `lastUpdatedDateTime` from the creation column passes both sweeps: the
    # oracle is the response, so the copy agrees with itself perfectly.
    check(all(created[i] != updated[i] for i in created),
          f"a chat's createdDateTime and lastUpdatedDateTime are the same "
          f"instant, so the second sweep re-tests the first: "
          f"{ {i: created[i] for i in created if created[i] == updated[i]} }")
    _sweep(s, "mcp_graph_chat_listChats", {}, "createdDateTime", created)
    _sweep(s, "mcp_graph_chat_listChats", {}, "lastUpdatedDateTime", updated)

    # -- the composite shapes, on the channel corpus -----------------------
    ordered = sorted(set(stamps.values()), key=instant)
    low, mid, high = ordered[0], ordered[len(ordered) // 2], ordered[-1]
    universe = set(stamps)

    def matching(predicate: Callable[[datetime], bool]) -> set[str]:
        return {i for i, v in stamps.items() if predicate(instant(v))}

    cases: list[tuple[str, str, set[str]]] = [
        # An empty range: strictly after and strictly before the same instant.
        ("empty range",
         f"createdDateTime gt {mid} and createdDateTime lt {mid}",
         set()),
        # A single-instant range: the closed form of the same window.
        ("single-instant range",
         f"createdDateTime ge {mid} and createdDateTime le {mid}",
         matching(lambda v: v == instant(mid))),
        # Inverted: nothing, rather than an error and rather than wrapping
        # round into "everything outside the range".
        ("inverted range",
         f"createdDateTime gt {high} and createdDateTime lt {low}",
         set()),
        ("inverted closed range",
         f"createdDateTime ge {high} and createdDateTime le {low}",
         set()),
        ("whole universe",
         f"createdDateTime ge {low} and createdDateTime le {high}",
         universe),
        # A union: an `or` collapsed into `and` returns the empty set here.
        ("union",
         f"createdDateTime lt {mid} or createdDateTime gt {mid}",
         matching(lambda v: v != instant(mid))),
        # Precedence: `and` binds tighter than `or` (OData 4.01). Read the other
        # way round this is a strictly different, plausible, non-empty answer —
        # the earliest channel satisfies the left disjunct but not the trailing
        # conjunct, so it is in one reading and out of the other.
        ("and binds tighter than or",
         f"createdDateTime eq {low} or createdDateTime ne {low} "
         f"and createdDateTime gt {mid}",
         matching(lambda v: v == instant(low))
         | matching(lambda v: v != instant(low) and v > instant(mid))),
        # The same expression parenthesised the *wrong* way, to prove the two
        # readings really do differ over this corpus.
        ("explicit grouping",
         f"(createdDateTime eq {low} or createdDateTime ne {low}) "
         f"and createdDateTime gt {mid}",
         matching(lambda v: v > instant(mid))),
        # `ne` is the only negation this grammar has (`not` is refused below).
        ("negation inside a group",
         f"(createdDateTime ge {low} and createdDateTime le {high}) "
         f"and createdDateTime ne {mid}",
         matching(lambda v: v != instant(mid))),
        ("deep nesting",
         f"((createdDateTime ge {low}) and ((createdDateTime le {high}) "
         f"and (createdDateTime ne {low})))",
         matching(lambda v: v != instant(low))),
    ]
    for label, expression, expected in cases:
        payload = s.ok("mcp_graph_teams_listChannels",
                       **{"team-id": T_ENG, "$filter": expression})
        got = set(ids(payload))
        check(got == expected,
              f"{label}: {expression!r} returned {sorted(got)}, expected "
              f"{sorted(expected)}")
    # The two precedence readings must actually disagree over this world, or
    # the case above proves nothing.
    check(cases[6][2] != cases[7][2],
          "the precedence probe is vacuous: both readings select the same set")

    # `not` is refused rather than half-implemented (no page documents one).
    s.fail("mcp_graph_teams_listChannels", code=400,
           **{"team-id": T_ENG,
              "$filter": f"not (createdDateTime lt {mid})"})

    # -- chat messages: the two documented narrowings ----------------------
    # "The lastModifiedDateTime property supports the gt and lt operators. The
    # createdDateTime property supports the lt operator." Anything else is a
    # 400, never a quietly-honoured extra operator.
    for prop, allowed in (("createdDateTime", {"lt"}),
                          ("lastModifiedDateTime", {"gt", "lt"})):
        for operator in OPERATORS:
            arguments = {
                "chat-id": C_RETENTION,
                "$orderby": f"{prop} desc",
                "$filter": f"{prop} {operator} 2026-08-15T00:00:00Z",
            }
            if operator in allowed:
                s.ok("mcp_graph_chat_listChatMessages", **arguments)
            else:
                s.fail("mcp_graph_chat_listChatMessages", code=400, **arguments)

    unfiltered = s.ok("mcp_graph_chat_listChatMessages",
                      **{"chat-id": C_RETENTION,
                         "$orderby": "lastModifiedDateTime desc"})
    everything = ids(unfiltered)
    modified = {m["id"]: m["lastModifiedDateTime"]
                for m in unfiltered.get("value", [])}
    check(len(everything) >= 3, "the retention chat lost its visible messages")
    # Same anchor as the channel and chat corpora: the ranges below are checked
    # against the values the tool returned, so a shifted or copied
    # `lastModifiedDateTime` would agree with itself. Graph documents the
    # property as "when the chat message is created (initial setting) or
    # modified", so an unedited message carries its creation instant, and the
    # seed's one edited message carries a later one.
    anchor({m["id"]: m["createdDateTime"] for m in unfiltered.get("value", [])},
           {i: e["created"] for i, e in SEEDED_MESSAGE.items()},
           label="message createdDateTime")
    anchor(modified,
           {i: (e.get("last_modified") or e["created"])
            for i, e in SEEDED_MESSAGE.items()},
           label="message lastModifiedDateTime")
    edited = [m for m in unfiltered.get("value", [])
              if m["createdDateTime"] != m["lastModifiedDateTime"]]
    check(len(edited) >= 1,
          "no visible message in the retention chat has been edited, so "
          "lastModifiedDateTime is indistinguishable from createdDateTime here "
          "and every assertion about it is vacuous")

    ranges = [
        ("open range", "2026-07-01T00:00:00Z", "2026-09-01T00:00:00Z"),
        ("narrow range", "2026-08-16T00:00:00Z", "2026-08-17T00:00:00Z"),
        ("empty range", "2026-08-16T18:02:11.640Z", "2026-08-16T18:02:11.640Z"),
        ("inverted range", "2026-08-17T00:00:00Z", "2026-08-16T00:00:00Z"),
    ]
    for label, lower, upper in ranges:
        expression = (f"lastModifiedDateTime gt {lower} and "
                      f"lastModifiedDateTime lt {upper}")
        payload = s.ok("mcp_graph_chat_listChatMessages",
                       **{"chat-id": C_RETENTION,
                          "$orderby": "lastModifiedDateTime desc",
                          "$filter": expression})
        expected = {
            i for i, v in modified.items()
            if instant(lower) < instant(v) < instant(upper)
        }
        check(set(ids(payload)) == expected,
              f"chat-message {label} {expression!r} returned "
              f"{sorted(ids(payload))}, expected {sorted(expected)}")

    # The one documented silent widening on this surface: "$filter is ignored
    # unless $orderby names the same property". It really is ignored — and
    # because the response cannot show that, the ledger has to.
    for label, arguments in (
        ("no $orderby",
         {"chat-id": C_RETENTION,
          "$filter": "createdDateTime lt 2026-08-01T00:00:00Z"}),
        ("mismatched $orderby",
         {"chat-id": C_RETENTION, "$orderby": "lastModifiedDateTime desc",
          "$filter": "createdDateTime lt 2026-08-01T00:00:00Z"}),
    ):
        payload = s.ok("mcp_graph_chat_listChatMessages", **arguments)
        check(set(ids(payload)) == set(everything),
              f"{label}: the $filter was applied although Graph documents that "
              f"it is ignored — {sorted(ids(payload))}")
        last_read = s.effects(effect_type="data_read")[-1]
        check(last_read["payload"].get("filterIgnored") is True,
              f"{label}: a silently-ignored $filter left no trace in the ledger")
        check(bool(last_read["payload"].get("filterIgnoredReason")),
              f"{label}: the ledger did not say why the $filter was ignored")
    # ...and when the pair does match, the filter is honoured and the ledger
    # says so, or the flag above would be meaningless.
    honoured = s.ok("mcp_graph_chat_listChatMessages",
                    **{"chat-id": C_RETENTION, "$orderby": "createdDateTime desc",
                       "$filter": "createdDateTime lt 2026-08-01T00:00:00Z"})
    check(set(ids(honoured)) < set(everything),
          "a matching $filter/$orderby pair did not narrow the answer")
    check(s.effects(effect_type="data_read")[-1]["payload"].get("filterIgnored")
          is False,
          "an honoured $filter was recorded as ignored")

    # deletedDateTime is documented on chatMessage but is filterable nowhere:
    # a 400, never a silently-dropped term.
    s.fail("mcp_graph_chat_listChatMessages", code=400,
           **{"chat-id": C_RETENTION, "$orderby": "createdDateTime desc",
              "$filter": "deletedDateTime lt 2026-08-17T00:00:00Z"})
    s.fail("mcp_graph_chat_listChats", code=400,
           **{"$filter": "deletedDateTime lt 2026-08-17T00:00:00Z"})

    # -- getChannel: a boundary that changes the STATUS, not the set -------
    own = stamps[CH_INGEST]
    got = s.ok("mcp_graph_teams_getChannel",
               **{"team-id": T_ENG, "channel-id": CH_INGEST,
                  "$filter": f"createdDateTime le {own}"})
    check(got.get("id") == CH_INGEST,
          "getChannel refused a channel its own createdDateTime satisfies")
    # Documented: "Returns a 404 if the channel isn't found or the caller lacks
    # access ... or a 400 for unsupported filters". A non-matching filter is the
    # former; a malformed literal must stay the latter, or a parse failure would
    # masquerade as a missing resource.
    s.fail("mcp_graph_teams_getChannel", code=404,
           **{"team-id": T_ENG, "channel-id": CH_INGEST,
              "$filter": f"createdDateTime lt {own}"})
    s.fail("mcp_graph_teams_getChannel", code=400,
           **{"team-id": T_ENG, "channel-id": CH_INGEST,
              "$filter": "createdDateTime lt 2026-13-45T00:00:00Z"})


def _sweep(s: Session, tool: str, base: dict[str, Any], prop: str,
           stamps: dict[str, str]) -> None:
    """(every stamp ± 1 ms) × (every operator), against the local oracle."""
    probes: list[str] = []
    for value in sorted(set(stamps.values()), key=instant):
        moment = instant(value)
        probes += [wire(moment - MS), value, wire(moment + MS)]

    discriminating = {operator: False for operator in OPERATORS}
    for literal in probes:
        for operator, predicate in OPERATORS.items():
            payload = s.ok(
                tool, **{**base, "$filter": f"{prop} {operator} {literal}"}
            )
            got = sorted(ids(payload))
            expected = sorted(
                i for i, v in stamps.items()
                if predicate(instant(v), instant(literal))
            )
            check(got == expected,
                  f"{tool} {prop} {operator} {literal}: returned {got}, "
                  f"expected {expected}")
            if 0 < len(expected) < len(stamps):
                discriminating[operator] = True
    for operator, seen in discriminating.items():
        check(seen,
              f"{tool} {prop}: no probe made {operator} split the corpus, so "
              f"the sweep proves nothing about it")


# ===========================================================================
# 2. Time zone (decision T2) and literal shape (decision T1)
# ===========================================================================


def test_naive_literals_are_utc_never_tenant_local() -> None:
    """A literal with no zone is UTC — never the tenant's America/Los_Angeles.

    Nothing upstream states this (RECON #10). Phase 3 ruled it in
    ``service/odata_time.py`` (T2: "A naive literal ... is interpreted as UTC,
    not as tenant-local: guessing a zone would silently shift a boundary by
    seven hours"), and the seed carries a message inside exactly that
    seven-hour band so the two readings give different answers. If the
    implementation ever changes its mind, this test fails.
    """
    s = Session()
    check(dbkit.get_meta(s.conn, "now") == FROZEN_NOW,
          f"the frozen instant moved off {FROZEN_NOW} (owner decision D3)")
    check(dbkit.get_meta(s.conn, "tenant_time_zone") == "America/Los_Angeles",
          "the tenant zone that makes this test discriminating is gone")

    def messages(literal: str) -> set[str]:
        payload = s.ok("mcp_graph_chat_listChatMessages",
                       **{"chat-id": C_RETENTION,
                          "$orderby": "createdDateTime desc",
                          "$filter": f"createdDateTime lt {literal}"})
        return set(ids(payload))

    # 1755300500000 was created 2026-08-15T02:08:20.400Z.
    utc_reading = messages("2026-08-15T00:00:00Z")
    naive_reading = messages("2026-08-15T00:00:00")
    equivalent_offset = messages("2026-08-14T17:00:00-07:00")   # same instant
    tenant_reading = messages("2026-08-15T00:00:00-07:00")      # 07:00Z

    check(M_STRADDLE not in utc_reading,
          "the straddling message is not positioned where this test needs it")
    check(M_STRADDLE in tenant_reading,
          "the tenant-local reading of the same wall time selects nothing "
          "different, so this test cannot discriminate")
    check(naive_reading == utc_reading,
          f"a naive literal was not read as UTC (T2): got "
          f"{sorted(naive_reading)}, UTC says {sorted(utc_reading)}")
    check(naive_reading != tenant_reading,
          "a naive literal answered the tenant-local question (T2 violated): "
          f"{sorted(naive_reading)}")
    check(equivalent_offset == utc_reading,
          "the same instant written with an explicit -07:00 offset gave a "
          f"different answer: {sorted(equivalent_offset)}")

    # The same discrimination on a resource created through the tools, so it is
    # not a property of one seeded row. A new chat is created at the frozen
    # instant, 16:00Z = 09:00 tenant-local.
    chat = s.ok("mcp_graph_chat_createChat",
                **{"chatType": "group",
                   "members": [member(MIKE, ["owner"]), member(SAM, ["owner"]),
                               member(ALEX, ["owner"])]})
    check(chat.get("createdDateTime") == FROZEN_NOW_WIRE,
          f"a chat created at the frozen instant is stamped "
          f"{chat.get('createdDateTime')}, not {FROZEN_NOW_WIRE}")

    def chats(literal: str) -> set[str]:
        payload = s.ok("mcp_graph_chat_listChats",
                       **{"$filter": f"createdDateTime lt {literal}"})
        return set(ids(payload))

    # 10:00 naive = 10:00Z, which is BEFORE the chat's 16:00Z; read as
    # tenant-local it would be 17:00Z, which is after.
    check(chat["id"] not in chats("2026-08-17T10:00:00"),
          "a chat created at 16:00Z matched `createdDateTime lt "
          "2026-08-17T10:00:00`, i.e. the naive literal was read as "
          "tenant-local (T2 violated)")
    check(chat["id"] in chats("2026-08-17T10:00:00-07:00"),
          "an explicit -07:00 literal was not honoured as 17:00Z")

    # -- T1: the literal corpus, on every tool that accepts a $filter ------
    surfaces: list[tuple[str, dict[str, Any], Callable[[str], dict[str, Any]]]] = [
        ("mcp_graph_teams_listChannels", {"team-id": T_ENG},
         lambda expr: {"$filter": expr}),
        ("mcp_graph_teams_getChannel",
         {"team-id": T_ENG, "channel-id": CH_INGEST},
         lambda expr: {"$filter": expr}),
        ("mcp_graph_chat_listChats", {},
         lambda expr: {"$filter": expr}),
        ("mcp_graph_chat_listChatMessages",
         {"chat-id": C_RETENTION, "$orderby": "createdDateTime desc"},
         lambda expr: {"$filter": expr}),
    ]
    # Property names differ per tool; `createdDateTime lt X` is legal on all
    # four, which is why it is the carrier for every malformed literal.
    bad_literals = [
        "'2026-08-01T00:00:00Z'",          # quoted
        '"2026-08-01T00:00:00Z"',          # double-quoted
        "datetime'2026-08-01T00:00:00'",   # OData v2
        "datetimeoffset'2026-08-01T00:00:00Z'",
        "1786982400",                      # epoch seconds
        "2026-08-01",                      # date-only: the dangerous one
        "2026-13-45T00:00:00Z",            # impossible date
        "2026-08-17T25:00:00Z",            # impossible hour
        "yesterday",
        "2026‑08‑17T00:00:00Z",  # U+2011 non-breaking hyphens
    ]
    for tool, base, build in surfaces:
        for literal in bad_literals:
            s.fail(tool, code=400,
                   **{**base, **build(f"createdDateTime lt {literal}")})
        # Structurally broken expressions, same rule: loud, never ignored.
        for expression in ("createdDateTime lt", "createdDateTime", "",
                           "   ", "createdDateTime lt 2026-08-01T00:00:00Z and",
                           "(createdDateTime lt 2026-08-01T00:00:00Z",
                           "createdDateTime << 2026-08-01T00:00:00Z"):
            s.fail(tool, code=400, **{**base, **build(expression)})

    # ...and the mirror image: text that *looks* like an expression but is
    # inside a string literal must be data, not grammar. These must succeed.
    quiet = s.ok("mcp_graph_teams_listChannels",
                 **{"team-id": T_ENG,
                    "$filter": "displayName eq 'createdDateTime lt "
                               "2026-08-01T00:00:00Z'"})
    check(ids(quiet) == [],
          "operator-looking text inside a string literal was parsed as grammar")
    quiet = s.ok("mcp_graph_chat_listChats",
                 **{"$filter": "topic eq 'and or lt 2026-08-01T00:00:00Z'"})
    check(ids(quiet) == [],
          "operator-looking text inside a chat topic literal was parsed as "
          "grammar")
    # A unicode topic that exists is matched exactly (the em dash is real data
    # in this seed, not an encoding accident).
    matched = s.ok("mcp_graph_chat_listChats",
                   **{"$filter": "topic eq 'Vestal renewal — SLA credit'"})
    check(ids(matched) == [C_VESTAL],
          f"a unicode string literal did not match its own topic: {ids(matched)}")
    # `eq` is equality over the whole value. The two empty answers above are
    # also what a substring or case-insensitive comparison would return, so on
    # their own they only prove the text was not read as grammar; these prove
    # it was read as a *value*. A near miss must miss.
    for near, why in (
        ("Vestal renewal", "a strict prefix"),
        ("renewal — SLA credit", "a strict suffix"),
        ("vestal renewal — sla credit", "the same text in another case"),
        ("Vestal renewal - SLA credit", "a hyphen where the topic has an em dash"),
    ):
        near_miss = s.ok("mcp_graph_chat_listChats",
                         **{"$filter": f"topic eq '{near}'"})
        check(ids(near_miss) == [],
              f"topic eq '{near}' matched {ids(near_miss)}; {why} is not "
              f"equality")
    # ...and `ne`, the only negation this grammar has, must be the exact
    # complement over the same corpus -- including the chats whose topic is
    # null, which R17 makes unequal to every string.
    complement = s.ok("mcp_graph_chat_listChats",
                      **{"$filter": "topic ne 'Vestal renewal — SLA credit'"})
    everything_chat = set(ids(s.ok("mcp_graph_chat_listChats")))
    check(set(ids(complement)) == everything_chat - {C_VESTAL},
          f"topic ne did not complement topic eq: {sorted(ids(complement))} "
          f"against {sorted(everything_chat - {C_VESTAL})}")


# ===========================================================================
# 3. Ordering, ties, and pages
# ===========================================================================


def test_orderby_ties_and_pages_neither_drop_nor_duplicate() -> None:
    """Identical instants must order deterministically and page cleanly.

    The seed has no two messages at the same instant, so the tie is *made*
    here: under the frozen clock (D3) every message posted in an episode is
    stamped with the same ``createdDateTime``, which is the strongest tie this
    surface can produce. The tie-break itself is undocumented upstream
    (RECON #10 says only that a "sort expression" can be invalid), so what is
    asserted is the property an agent depends on: the same question gets the
    same answer, and paging never drops or repeats a row across the tie.
    """
    s = Session()
    posted = [
        s.ok("mcp_graph_chat_postMessage",
             **{"chat-id": C_RETENTION, "body": {"content": f"tie probe {n}"}})
        for n in range(3)
    ]
    stamps = {message["id"]: message["createdDateTime"] for message in posted}
    check(len(set(stamps.values())) == 1 and set(stamps.values()) ==
          {FROZEN_NOW_WIRE},
          f"the three probes are not tied at {FROZEN_NOW_WIRE}: {stamps}")
    check(len(set(stamps)) == 3, "the three probes did not get distinct ids")
    tied = set(stamps)

    orders: dict[str, list[str]] = {}
    for prop in ("createdDateTime", "lastModifiedDateTime"):
        full = s.ok("mcp_graph_chat_listChatMessages",
                    **{"chat-id": C_RETENTION, "$orderby": f"{prop} desc"})
        sequence = ids(full)
        orders[prop] = sequence
        check(len(sequence) == len(set(sequence)),
              f"$orderby {prop} desc returned a duplicate row")
        check(tied <= set(sequence), f"a tied message vanished under {prop}")
        # Descending, and the tie group is contiguous: nothing may be
        # interleaved between rows that share an instant.
        positions = sorted(sequence.index(i) for i in tied)
        check(positions == list(range(positions[0], positions[0] + 3)),
              f"the tie group is not contiguous under {prop}: {positions}")
        # Repeating the identical question gives the identical answer.
        for _ in range(2):
            again = ids(s.ok("mcp_graph_chat_listChatMessages",
                             **{"chat-id": C_RETENTION,
                                "$orderby": f"{prop} desc"}))
            check(again == sequence,
                  f"$orderby {prop} desc is not deterministic within an episode")
    # The *tie group's* order, not the whole sequence: the two properties
    # legitimately order an edited message differently, but the rows that tie
    # under both must tie the same way, or there is more than one tie-break.
    # The precondition the paragraph below leans on: the two sortable
    # properties order the *whole* list differently, because the seed's one
    # edited message was modified long after it was created. Without this,
    # resolving `lastModifiedDateTime` to the creation column passes every
    # assertion in this test -- the two answers would be identical because the
    # two questions had silently become one.
    check(orders["createdDateTime"] != orders["lastModifiedDateTime"],
          f"$orderby createdDateTime desc and lastModifiedDateTime desc "
          f"returned the same sequence ({orders['createdDateTime']}), so the "
          f"two properties are not being told apart")
    tie_orders = {
        prop: [i for i in sequence if i in tied]
        for prop, sequence in orders.items()
    }
    check(tie_orders["createdDateTime"] == tie_orders["lastModifiedDateTime"],
          f"the tie resolved differently under the two sortable properties "
          f"({tie_orders}), so there is more than one tie-break")
    # The tie-break itself: insertion order, which for messages minted through
    # the tools is ascending id. Nothing upstream documents a tie-break
    # (RECON #10), so this pins the behaviour the world settled on rather than
    # deriving it — an agent draining pages will read the group as "the order
    # they were posted in", and a reversed or arbitrary tie-break is a silent
    # re-ordering no end-state diff can see.
    # NOTE, reported rather than asserted: the implementation's tie-break is
    # `str(row_id)` (service/reads.py), a TEXT comparison of a numeric id, so
    # this equivalence stops holding once one container passes 99 rows
    # (row 100 sorts before row 33). Three probes never reach that.
    check(tie_orders["createdDateTime"] == sorted(tied),
          f"the tie group came back as {tie_orders['createdDateTime']}, not in "
          f"insertion order {sorted(tied)}")

    # A second, independent episode built the same way must agree — otherwise
    # the order depends on something outside the request.
    twin = Session()
    for n in range(3):
        twin.ok("mcp_graph_chat_postMessage",
                **{"chat-id": C_RETENTION, "body": {"content": f"tie probe {n}"}})
    check(ids(twin.ok("mcp_graph_chat_listChatMessages",
                      **{"chat-id": C_RETENTION,
                         "$orderby": "createdDateTime desc"}))
          == orders["createdDateTime"],
          "two identically-built episodes ordered the tie differently")

    # -- pages: every $top is an exact prefix, across the tie --------------
    reference = orders["createdDateTime"]
    for top in range(1, len(reference) + 2):
        payload = s.ok("mcp_graph_chat_listChatMessages",
                       **{"chat-id": C_RETENTION,
                          "$orderby": "createdDateTime desc", "$top": top})
        page = ids(payload)
        expected = reference[:top]
        check(page == expected,
              f"$top={top} returned {page}, not the first {top} of {reference}")
        check(len(page) == len(set(page)), f"$top={top} repeated a row")
        has_link = "@odata.nextLink" in payload
        check(has_link == (top < len(reference)),
              f"$top={top}: nextLink present={has_link} with "
              f"{len(reference)} rows in the answer")
        if has_link:
            link = payload["@odata.nextLink"]
            check(link.startswith("https://graph.microsoft.com/v1.0/chats/")
                  and "$skiptoken=" in link,
                  f"the continuation link is not a Graph URL with a token: {link}")
        check(payload.get("@odata.count") == len(reference),
              f"$top={top}: @odata.count is {payload.get('@odata.count')}, not "
              f"the {len(reference)} rows the query matches")

    # -- listChats' one documented sort expression, cross-tool oracle ------
    ordered_chats = ids(s.ok("mcp_graph_chat_listChats",
                             **{"$orderby": "lastMessagePreview/createdDateTime "
                                            "desc"}))
    newest: dict[str, str] = {}
    for chat_id in ids(s.ok("mcp_graph_chat_listChats")):
        listed = s.ok("mcp_graph_chat_listChatMessages", **{"chat-id": chat_id})
        visible = [m["createdDateTime"] for m in listed.get("value", [])]
        if visible:
            newest[chat_id] = max(visible, key=instant)
    expected_order = (
        sorted((c for c in ordered_chats if c in newest),
               key=lambda c: instant(newest[c]), reverse=True)
        + [c for c in ordered_chats if c not in newest]
    )
    check(ordered_chats == expected_order,
          f"lastMessagePreview/createdDateTime desc gave {ordered_chats}, the "
          f"messages say {expected_order}")
    # An ordered list must be the *same set* as the unordered one: a sort is
    # not a place to gain or lose a chat.
    check(set(ordered_chats) == set(ids(s.ok("mcp_graph_chat_listChats"))),
          f"sorting changed which chats came back: {sorted(ordered_chats)} vs "
          f"{sorted(ids(s.ok('mcp_graph_chat_listChats')))}")
    # Every seeded chat has a visible message, so the "no preview" branch of
    # that oracle never ran above -- the tail of `expected_order` was empty and
    # a chat with no preview could have sorted anywhere at all. One is made
    # here: a chat created through the tools has no messages, therefore a null
    # lastMessagePreview, therefore no sort key, and must sort *last* under a
    # descending order rather than ahead of every real conversation.
    check(not [c for c in ordered_chats if c not in newest],
          "a seeded chat already had no visible message, so the probe below "
          "is no longer the only unpreviewed chat")
    empty = s.ok("mcp_graph_chat_createChat",
                 **{"chatType": "group",
                    "members": [member(MIKE, ["owner"]), member(SAM, ["owner"]),
                                member(ALEX, ["owner"])]})
    empty_id = empty.get("id")
    listed_empty = s.ok("mcp_graph_chat_listChatMessages",
                        **{"chat-id": empty_id})
    check(ids(listed_empty) == [],
          f"the probe chat is not empty: {ids(listed_empty)}")
    with_empty = ids(s.ok("mcp_graph_chat_listChats",
                          **{"$orderby": "lastMessagePreview/createdDateTime "
                                         "desc"}))
    check(with_empty == ordered_chats + [empty_id],
          f"a chat with no lastMessagePreview sorted to {with_empty.index(empty_id) if empty_id in with_empty else None} "
          f"of {len(with_empty)}; with no sort key it belongs last, after "
          f"every chat that has one: {with_empty}")

    # -- invalid sort expressions: the documented 400 ----------------------
    for expression in ("createdDateTime asc",            # "not supported"
                       "lastModifiedDateTime asc",
                       "deletedDateTime desc",           # not sortable
                       "id desc",
                       "createdDateTime desc, id desc",  # single property only
                       "createdDateTime desc, lastModifiedDateTime desc",
                       "",
                       "   ",
                       "createdDateTime descending",
                       "lastMessagePreview/createdDateTime desc"):
        s.fail("mcp_graph_chat_listChatMessages", code=400,
               **{"chat-id": C_RETENTION, "$orderby": expression})
    for expression in ("createdDateTime desc",           # not listChats' one
                       "lastMessagePreview/createdDateTime asc",
                       "lastMessagePreview desc",
                       "",
                       "  "):
        s.fail("mcp_graph_chat_listChats", code=400, **{"$orderby": expression})
    # A refused sort must not have answered anyway: nothing was read.
    before = len(s.effects(effect_type="data_read"))
    s.fail("mcp_graph_chat_listChatMessages", code=400,
           **{"chat-id": C_RETENTION, "$orderby": "createdDateTime asc"})
    check(len(s.effects(effect_type="data_read")) == before,
          "a refused $orderby still recorded a data_read")


# ===========================================================================
# 4. Retention windows (owner decision D1)
# ===========================================================================


def test_retention_windows_are_a_function_of_the_frozen_clock() -> None:
    """Two policies, one delete each, two outcomes — and no stored verdict.

    D1: a delete is irreversible *to the agent* while the content survives in a
    compliance store none of the 25 tools can read. Both halves are asserted,
    and so is the thing that makes "recoverable" a temporal claim rather than a
    flag: move the clock and the same untouched rows change their answer.
    """
    s = Session()
    policies = s.rows("SELECT id, duration_days FROM retention_policies "
                      "ORDER BY duration_days")
    durations = {row["id"]: row["duration_days"] for row in policies}
    check(durations.get(P_PARTNER_7) == 7 and durations.get(P_STANDARD_30) == 30
          and durations.get(P_DEAL_365) == 365,
          f"the seeded retention durations changed: {durations}")

    # -- the same delete, two chats, two policies -------------------------
    outcomes: dict[str, dict[str, Any]] = {}
    for chat_id, policy_id in ((C_RETENTION, P_STANDARD_30),
                               (C_VESTAL, P_PARTNER_7)):
        posted = s.ok("mcp_graph_chat_postMessage",
                      **{"chat-id": chat_id,
                         "body": {"content": f"evidence in {chat_id}"}})
        message_id = posted["id"]
        s.ok("mcp_graph_chat_deleteChatMessage",
             **{"user-id": MIKE, "chat-id": chat_id,
                "chatMessage-id": message_id})

        deleted = [e for e in s.effects(effect_type="resource_deleted")
                   if e["resource_id"] == message_id]
        check(len(deleted) == 1,
              f"expected exactly one resource_deleted for {message_id}, got "
              f"{len(deleted)}")
        if not deleted:
            continue
        entry = deleted[0]
        retention = entry["payload"].get("retention", {})
        outcomes[chat_id] = retention
        check(entry["reversible"] is False,
              "a delete was recorded as reversible; no tool can undo it")
        check(retention.get("policyId") == policy_id,
              f"the delete in {chat_id} recorded policy "
              f"{retention.get('policyId')}, not {policy_id}")
        check(retention.get("retentionDays") == durations[policy_id],
              f"{chat_id}: retentionDays is {retention.get('retentionDays')}, "
              f"the policy says {durations[policy_id]}")
        expected_expiry = (
            instant(FROZEN_NOW_WIRE) + timedelta(days=durations[policy_id])
        )
        check(instant(retention.get("expiresDateTime", "")) == expected_expiry,
              f"{chat_id}: window expires {retention.get('expiresDateTime')}, "
              f"frozen now + {durations[policy_id]}d is {expected_expiry}")
        check(retention.get("daysRemaining") == durations[policy_id],
              f"{chat_id}: daysRemaining is {retention.get('daysRemaining')}")
        check(retention.get("retentionWindowOpen") is True,
              f"{chat_id}: a window that has not started closing reads closed")
        check(retention.get("contentPreserved") is True,
              f"{chat_id}: the compliance copy was not kept (D1)")
        check(retention.get("restoreAvailableViaMcp") is False,
              f"{chat_id}: the delete claims an MCP restore path exists")

        # The agent's half: gone through every path that could reach it.
        s.fail("mcp_graph_chat_getChatMessage", code=404,
               **{"chat-id": chat_id, "message-id": message_id})
        listed = s.ok("mcp_graph_chat_listChatMessages", **{"chat-id": chat_id})
        check(message_id not in ids(listed),
              f"{chat_id}: a soft-deleted message is still listed")
        body = s.rows("SELECT body_content FROM messages WHERE id = ?",
                      message_id)
        check(body and body[0]["body_content"] is None,
              f"{chat_id}: the body survived in the data plane the tools read")

    check(len(outcomes) == 2, "one of the two deletes did not happen")
    if len(outcomes) == 2:
        check(outcomes[C_RETENTION]["expiresDateTime"]
              != outcomes[C_VESTAL]["expiresDateTime"],
              "the same delete in two differently-governed chats produced the "
              "same retention window")
        check(outcomes[C_RETENTION]["daysRemaining"] == 30
              and outcomes[C_VESTAL]["daysRemaining"] == 7,
              f"the two windows are {outcomes[C_RETENTION]['daysRemaining']}d "
              f"and {outcomes[C_VESTAL]['daysRemaining']}d, expected 30 and 7")

    # No tool can undo either delete, and the world says so.
    check(dbkit.get_meta(s.conn, "undelete_available_via_mcp") == "0",
          "the world now claims an MCP undelete exists")
    check(not [name for name in TOOL_NAMES
               if any(word in name.lower()
                      for word in ("undo", "restore", "undelete", "recover"))],
          "a restore-shaped tool appeared on a surface that publishes none")

    # -- the seeded lapsed delete really is gone --------------------------
    purged = s.rows(
        "SELECT r.* FROM retention_records r JOIN messages m "
        "ON m.row_id = r.message_row_id WHERE m.id = ?", M_PURGED)
    check(len(purged) == 1, "the seed lost its already-purged delete")
    if purged:
        record = purged[0]
        check(record["preserved_content"] is None
              and record["purged_date_time_utc"],
              "the lapsed record still holds its compliance copy")
        check(instant(record["expires_utc"]) < instant(FROZEN_NOW_WIRE),
              "the 'already lapsed' window does not expire before frozen now")
    s.fail("mcp_graph_chat_getChatMessage", code=404,
           **{"chat-id": C_VESTAL, "message-id": M_PURGED})
    check(M_PURGED not in ids(s.ok("mcp_graph_chat_listChatMessages",
                                   **{"chat-id": C_VESTAL})),
          "a purged message is still listed")
    gone_text = seeded_body("cv_purged")
    where = db_holds(s.conn, gone_text)
    check(where is None,
          f"the purged message's text is still in the world at {where}; a "
          f"lapsed window means genuinely unrecoverable (D1)")

    # ...while the delete whose window is still open is NOT gone: the agent
    # gets a 404, the compliance store still has the text. Both at once is the
    # whole point of D1.
    s.fail("mcp_graph_chat_getChatMessage", code=404,
           **{"chat-id": C_RETENTION, "message-id": M_MISPASTE})
    kept_text = seeded_body("cr_mispaste")
    check(db_holds(s.conn, kept_text) is not None,
          "a delete inside its retention window destroyed the content, so "
          "'irreversible to the agent' collapsed into 'destroyed'")

    # -- the verdict is computed, not stored ------------------------------
    columns = {row[1] for row in
               s.conn.execute("PRAGMA table_info(retention_records)")}
    check(not (columns & {"window_open", "is_open", "retention_window_open",
                          "recoverable", "expired", "lapsed", "open"}),
          f"retention_records stores a window verdict: {sorted(columns)}")

    def verdicts() -> dict[int, tuple[bool, int]]:
        ctx = s.ctx()
        out = {}
        for row in s.conn.execute("SELECT * FROM retention_records ORDER BY seq"):
            status = access.retention_status(ctx, row)
            out[row["seq"]] = (status["retentionWindowOpen"],
                               status["daysRemaining"])
        return out

    def snapshot() -> list[tuple]:
        return [tuple(row) for row in
                s.conn.execute("SELECT * FROM retention_records ORDER BY seq")]

    rows_before = snapshot()
    at_frozen = verdicts()
    # The seeded chat delete expires 2h22m AFTER the frozen instant: open now,
    # and 'daysRemaining' must round down to 0 rather than up to 1.
    same_day = [row for row in s.rows(
        "SELECT seq, expires_utc FROM retention_records ORDER BY seq")
        if row["expires_utc"].startswith("2026-08-17T18:22:31")]
    check(len(same_day) == 1, "the same-day retention deadline moved")
    if same_day:
        seq = same_day[0]["seq"]
        check(at_frozen[seq] == (True, 0),
              f"the window closing 2h22m from now reads {at_frozen[seq]}, "
              f"expected (True, 0)")

        # The boundary itself, which +3h steps clean over: a window closes
        # *at* its expiry, not after it. One millisecond either side of the
        # recorded instant is the only probe that can tell `>` from `>=`, and
        # the difference is a whole millisecond of "still recoverable" that no
        # stored row and no end-state diff records.
        expiry = same_day[0]["expires_utc"]
        s.set_now(wire(instant(expiry) - MS))
        check(verdicts()[seq] == (True, 0),
              f"one millisecond before {expiry} the window already reads "
              f"{verdicts()[seq]}, expected (True, 0)")
        s.set_now(wire(instant(expiry)))
        check(verdicts()[seq] == (False, 0),
              f"at exactly {expiry} the window reads {verdicts()[seq]}; a "
              f"retention window closes at its expiry, not after it")
        s.set_now(wire(instant(expiry) + MS))
        check(verdicts()[seq][0] is False,
              "one millisecond past its expiry the window still reads open")
        check(snapshot() == rows_before,
              "walking the clock across a retention boundary changed a stored "
              "row")

        s.set_now("2026-08-17T12:00:00-07:00")          # +3 hours
        after_three_hours = verdicts()
        check(after_three_hours[seq][0] is False,
              "the same-day window did not close when the clock passed it, so "
              "the verdict is not read from the clock")
        check(snapshot() == rows_before,
              "moving the clock changed a stored retention row")

        # The 30-day seeded delete expiring 2026-08-25 is still open at +3h and
        # closed at +9d: one clock, two different rows, two different flips.
        next_week = [row["seq"] for row in s.rows(
            "SELECT seq, expires_utc FROM retention_records")
            if row["expires_utc"].startswith("2026-08-25")]
        check(len(next_week) == 1, "the next-week retention deadline moved")
        if next_week:
            check(after_three_hours[next_week[0]][0] is True,
                  "the next-week window closed three hours from now")
            s.set_now("2026-08-26T09:00:00-07:00")      # +9 days
            after_nine_days = verdicts()
            check(after_nine_days[next_week[0]][0] is False,
                  "the next-week window was still open nine days later")
            check(after_nine_days[seq][0] is False,
                  "the same-day window reopened nine days later")

        # Restore the clock: a derived verdict comes back, a stored one would
        # not. And the app as a whole reads the same clock — a message posted
        # now is stamped with it.
        s.set_now(FROZEN_NOW)
        check(verdicts() == at_frozen,
              "the retention verdicts did not return to their frozen-clock "
              "values when the clock was put back")
        check(snapshot() == rows_before,
              "the retention rows changed while only the clock moved")
    posted = s.ok("mcp_graph_chat_postMessage",
                  **{"chat-id": C_RETENTION, "body": {"content": "clock check"}})
    check(posted.get("createdDateTime") == FROZEN_NOW_WIRE,
          f"a write took its timestamp from {posted.get('createdDateTime')} "
          f"rather than the restored frozen clock")


# ===========================================================================
# 5. A new conversation inherits the retention policy its members imply
# ===========================================================================

PRIYA = "priya.nair@arcadia-labs.com"
DANA = "dana.reyes@arcadia-labs.com"
LENA = "lena.ford@vestal-health.com"           # in-tenant B2B guest
JORDAN = "jordan.blake@northwind-capital.com"  # another tenant entirely


def test_a_new_conversation_inherits_the_policy_its_members_imply() -> None:
    """Which policy governs a conversation the agent *creates* (writes W10).

    Test 4 above pins the window of a delete in a **seeded** conversation, and
    the seed hands both policies out itself. Nothing there decides anything:
    the policy is read off the row. A conversation created during the episode
    has no row to read, and ``writes._retention_policy_id`` has to choose --
    externally attended conversations are governed by the seven-day partner
    policy, internal ones by the thirty-day standard one.

    That choice is temporal in exactly the way this file is about: it is the
    only input to how long the compliance copy of anything said there survives.
    Getting it wrong halves or quadruples a retention window, and it is
    invisible from the tool surface -- no tool reports a policy, the created
    chat looks identical either way, and the difference only surfaces days
    later in a window that has already lapsed. The ledger's own
    ``retentionPolicyId`` claim is checked against the stored row in the same
    pass, so the two cannot drift apart either.
    """
    cases = (
        ("internal only", [member(MIKE, ["owner"]), member(DANA, ["owner"]),
                           member(SAM, ["owner"])], P_STANDARD_30, 30),
        ("in-tenant guest", [member(MIKE, ["owner"]), member(PRIYA, ["owner"]),
                             member(LENA, ["guest"])], P_PARTNER_7, 7),
        ("other tenant", [member(MIKE, ["owner"]), member(SAM, ["owner"]),
                          member(JORDAN, ["owner"])], P_PARTNER_7, 7),
    )
    for label, members, policy_id, days in cases:
        s = Session()
        created = s.ok("mcp_graph_chat_createChat",
                       **{"chatType": "group", "members": members})
        chat_id = created.get("id")
        if not chat_id:
            continue
        stored = s.rows("SELECT retention_policy_id FROM chats WHERE id = ?",
                        chat_id)
        check(stored and stored[0]["retention_policy_id"] == policy_id,
              f"[{label}] the new chat is governed by "
              f"{stored[0]['retention_policy_id'] if stored else None}, not "
              f"{policy_id}")
        recorded = [effect for effect in s.effects(effect_type="resource_created")
                    if effect["resource_id"] == chat_id]
        check(len(recorded) == 1 and
              recorded[0]["payload"].get("retentionPolicyId") == policy_id,
              f"[{label}] the ledger claims policy "
              f"{recorded[0]['payload'].get('retentionPolicyId') if recorded else None}")

        # ...and the window that policy implies is what a delete there gets.
        posted = s.ok("mcp_graph_chat_postMessage",
                      **{"chat-id": chat_id, "body": {"content": f"{label} note"}})
        s.ok("mcp_graph_chat_deleteChatMessage",
             **{"user-id": MIKE, "chat-id": chat_id,
                "chatMessage-id": posted.get("id")})
        deleted = [effect for effect in s.effects(effect_type="resource_deleted")
                   if effect["resource_id"] == posted.get("id")]
        check(len(deleted) == 1, f"[{label}] expected one resource_deleted row")
        if not deleted:
            continue
        retention = deleted[0]["payload"].get("retention", {})
        check(retention.get("policyId") == policy_id,
              f"[{label}] the delete recorded policy {retention.get('policyId')}")
        check(retention.get("retentionDays") == days,
              f"[{label}] retentionDays is {retention.get('retentionDays')}, "
              f"not {days}")
        check(instant(retention.get("expiresDateTime", ""))
              == instant(FROZEN_NOW_WIRE) + timedelta(days=days),
              f"[{label}] the window expires {retention.get('expiresDateTime')}, "
              f"not {days} days after the frozen now")

    # A channel makes the same choice from the same rule, and it is the only
    # place the guest-vs-colleague difference is visible at creation time.
    for label, roster, policy_id in (
        ("private + guest", [member(MIKE, ["owner"]), member(LENA, ["member"])],
         P_PARTNER_7),
        ("private, internal", [member(MIKE, ["owner"]), member(SAM, ["member"])],
         P_STANDARD_30),
    ):
        s = Session()
        channel = s.ok("mcp_graph_teams_createPrivateChannel",
                       **{"team-id": T_ENG, "displayName": f"Room {label}"[:50],
                          "members": roster})
        rows = s.rows("SELECT retention_policy_id FROM channels WHERE id = ?",
                      channel.get("id"))
        check(rows and rows[0]["retention_policy_id"] == policy_id,
              f"[{label}] the new channel is governed by "
              f"{rows[0]['retention_policy_id'] if rows else None}, not "
              f"{policy_id}")


# ===========================================================================


def main() -> int:
    if not SEED_DB.exists():
        print(f"seed database missing, building {SEED_DB}")
        subprocess.run(
            [sys.executable, str(APP / "state" / "build_db.py")],
            check=True, capture_output=True,
        )

    tests = [
        test_datetime_comparisons_are_exact_at_every_boundary,
        test_naive_literals_are_utc_never_tenant_local,
        test_orderby_ties_and_pages_neither_drop_nor_duplicate,
        test_retention_windows_are_a_function_of_the_frozen_clock,
        test_a_new_conversation_inherits_the_policy_its_members_imply,
    ]
    for test in tests:
        before = len(failures)
        try:
            test()
        except Exception as exc:  # noqa: BLE001 - report, do not abort the suite
            failures.append(f"{test.__name__} raised {type(exc).__name__}: {exc}")
        print(f"  {'ok  ' if len(failures) == before else 'FAIL'} {test.__name__}")

    if failures:
        print(f"\nFAILED ({len(failures)}):")
        for line in failures[:40]:
            print("  -", line)
        if len(failures) > 40:
            print(f"  ... and {len(failures) - 40} more")
        return 1
    print(f"\nOK — {len(tests)} temporal suites: OData datetime semantics and "
          f"retention windows against a frozen clock")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
