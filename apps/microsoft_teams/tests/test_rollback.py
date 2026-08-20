#!/usr/bin/env python3
"""Compositional suite: errors, rollback, and the error channel as a side channel.

    python3 apps/microsoft_teams/tests/test_rollback.py

``../test_service.py`` checks each of the 25 tools in isolation. This file checks
the properties that only exist *between* calls, and every call goes through
``server.TeamsServer.call_tool`` -- the agent-visible surface -- never the
service layer directly.

What it pins, and why each one is a real bug if it regresses:

* **Rollback at six depths.** A call can die in the published ``inputSchema``,
  in id resolution, in a permission check, in validation *after* the target has
  been resolved, part-way through a multi-element write, or on a constraint the
  world already violates. Every one of those must leave the world
  byte-identical -- compared as a **full world digest**: ``dbkit.state_digest``
  (all app tables) *plus* every ledger row as a tuple *plus* every ``meta`` row,
  because ``dbkit.CORE_TABLES`` excludes ``meta`` from the digest and the
  per-episode id counters live there (``access.Ctx._counter``). A refusal that
  burned a counter is invisible to ``state_digest`` alone and shows up two
  calls later as a channel id that skipped a number.

  On this surface the guarantee is stronger than Calendar's, because **all
  eleven read tools append ``data_read`` rows**: a half-failed read that left
  rows pending in the transaction would have them committed by whatever call
  succeeded next, so a refusal would surface in the trace as an effect of an
  unrelated call. ``service/__init__.py`` requirement 1 states this outright and
  ``../server.py`` implements it by rolling back on *any* ``TeamsError``, not
  only on a mutating tool.

  That requirement cannot be falsified by a refusal alone, because
  ``service/writes.py`` validates everything before its first ``INSERT`` (it
  says so: "One pass, all-or-nothing", "Everything is parsed and validated
  before the first INSERT") and ``service/reads.py`` calls ``record_read`` last.
  There is no ``SAVEPOINT`` anywhere in ``service/`` -- the adapter's
  ``self.conn.rollback()`` is the *only* undo on this surface -- so at every
  depth below it currently has nothing of its own to undo, and swapping it for
  ``commit()``, or restoring Calendar's ``if name in MUTATING`` guard, would be
  unobservable. Each case therefore first **plants an uncommitted row change and
  an uncommitted ledger row** on the connection (:attr:`Session.PLANTED`), which
  is exactly the shape a read that recorded and then failed would leave.

* **``createPrivateChannel`` without an owner creates NOTHING.** Not a channel
  minus its members: no ``channels`` row, no ``channel_members`` rows, no
  ledger, no counter burn. Checked over a matrix of member lists (empty, one
  non-owner, three non-owners, an owner in last position as the control) and on
  **both** routes to the one endpoint.

* **The near-alias, since this surface has no deprecated aliases.** The task
  this file was written for asked for deprecated aliases; **there are none** --
  ``../README.md`` records "No field is flagged ``deprecated``, because none
  is." after finding zero occurrences of "deprecat" on the MCP page and on every
  Graph resource page fetched. That is asserted here over all 25 schemas rather
  than taken on trust. The alias-shaped pair that *does* exist is pinned in its
  place: ``createChannel(membershipType=private)`` and
  ``createPrivateChannel`` publish the **same endpoint**
  (``POST /v1.0/teams/{team-id}/channels``, RECON contradiction 1) and share one
  implementation, so equivalent arguments must leave byte-identical worlds --
  digest, ledger *and* ``meta`` counters -- differing only in the ledger's
  ``tool_name`` column, which is what makes "the agent chose the private route"
  a checkable fact. Their refusals must match too, byte for byte.

* **Reads roll back, and reads are not vacuous.** "A failed read left no
  ``data_read`` rows" is trivially true of a read that never records any, so
  both halves are pinned together for **all eleven** read tools: the success
  control must record, the refusal must leave nothing, and the planted rows must
  be gone. Three of the eleven are refused *after* the target has been resolved
  (``listChatMessages`` on a bad ``$filter``, ``getChannel`` on a bad
  ``$select`` and on a ``$filter`` that matches nothing) -- the closest this
  surface gets to a read that fails part-way.

* **No refusal ever escapes the documented vocabulary.** The MCP page publishes
  {400, 403, 404, 409, 429} and no other number appears on it
  (``errors.DOCUMENTED_HTTP_STATUSES``); ``INTERNAL`` is defined by
  ``service/errors.py`` to mean *our* bug, never a refusal of the agent's
  request. A deterministic hostile-but-schema-valid corpus is swept across every
  string-shaped published parameter of all 25 tools. Read tools must leave the
  world byte-identical whether the call was accepted or refused -- a query that
  succeeds while emptying a table is exactly the case a refusal-only check
  cannot see -- and **no hostile string may ever resolve as an id** at any of
  the eight id-shaped doors.

* **Existence is never learnable through the error channel** (``errors`` E3,
  which is documented, not a house rule: ``getChat`` "Returns a 404 if the chat
  doesn't exist *or isn't visible*", ``getChannel`` "a 404 if the channel isn't
  found *or the caller lacks access*"). An unknown id, a malformed id, an empty
  id, an id of the wrong kind (a real one, so the probe is a genuine oracle
  attempt), an id belonging to another tenant, an id minted in another episode
  and -- for chats, channels and teams -- a real resource the caller is simply
  not a member of must all produce the same code, the same status, the same
  phrasing once the echoed id is redacted, and the same ``details`` key set, at
  **every** tool that takes that id. Two exceptions are pinned explicitly rather
  than waived silently; see :data:`BLANK_ID_IS_400_ON` and
  :func:`_pin_listteams_oracle`, and the bug list in the return value.

* **The two doc-typo endpoints route like their ``/v1.0`` siblings.**
  ``updateChannel`` and ``updateChannelMember`` are the only two of the 25 whose
  published ``Endpoint:`` line omits the ``/v1.0`` prefix (RECON contradiction 2;
  ``../validate_tools.py`` fails the build if that count ever changes). The typo
  is a **preserved string**: it must not reach behaviour. Both are made to
  answer the whole probe matrix identically to a ``/v1.0`` tool on the same
  path -- ``getChannel`` for ``teams/{}/channels/{}``, ``addChannelMember`` for
  ``teams/{}/channels/{}/members`` -- and the literal endpoint text must appear
  in no response and no ledger payload.

* **Committed state survives interleaved failures.** Four successful writes with
  the seven refusals of the depth matrix woven between them must produce exactly
  the world, exactly the ledger and exactly the counters of the four writes
  alone.

* **A refused write neither notifies nor discloses.** Rolling back rows is not
  enough: the expensive effects here are ``notification_sent``, ``data_shared``
  and the ``resource_deleted`` + retention pair, all ``reversible = 0``. Near-
  miss writes -- an ``addChannelMember`` that would have handed a guest the
  whole private history, failing on one bad role; a ``createPrivateChannel``
  with an external member and no owner; a post into an archived channel; a
  delete of somebody else's message -- must produce none of them, and each has a
  matching successful control that does, so the assertion cannot pass vacuously.

  **The control is where the content of this section lives**, and it is checked
  exactly, not for a pulse. Because ``server.py`` rolls back every refusal
  (section 1), the "no notification, no disclosure" half cannot fail unless
  rollback itself is broken; what it *can* fail on is an implementation that
  never fired the effect at all. So each case declares the control's exact
  effect-type census, and every recipient list and disclosure is compared
  against an oracle read back through **other tools** --
  ``listChannelMembers`` / ``listChatMembers`` for the roster, a message count
  for the history a guest just gained -- never against
  ``access.notification_recipients``, which is the thing under test. That is
  what makes a recipient list one entry too wide (or too narrow), a
  ``data_shared`` that understates the newly-readable history, a disclosure
  naming one subject too many, and an emptied ``external_subjects`` all turn
  this file red; before the census and the oracles they did not.

  The delete control is pinned the same way, against **D1** rather than a row
  count: the retention row must name the conversation's *own* policy (the seed
  ships policies of 7, 30 and 365 days, which is asserted, so the window
  distinguishes them), its ``expires_utc`` must be that policy's duration after
  the recorded delete instant, ``restore_available_via_mcp`` must be 0, the
  preserved copy must hold the body ``getChatMessage`` returned before the
  delete, and ``messages.body_content`` must be gone. A hard delete, a soft
  delete that leaves the text in the data plane, and a row filed under the
  wrong policy are three different bugs and none of them changes the row count.

Two implementation findings this file records rather than hides, both reported
upstream to the owners of ``service/writes.py`` and ``service/reads.py``:

1. ``writes._required_text`` (W34) refuses a blank id with **400** before
   resolution, while ``reads`` hands the same blank straight to
   ``require_*`` and gets the kind's **404**. ``errors`` E3 names "empty"
   explicitly in the list of unresolvable ids that must all answer the same
   404, so the two modules contradict each other. Pinned in
   :data:`BLANK_ID_IS_400_ON`, which is derived from ``service.MUTATING``
   rather than hand-listed, so the split cannot drift without turning red.
   The same trimming has a sharper symptom the matrix does not reach:
   ``postMessage(chat-id="  <id>  ")`` succeeds while
   ``getChat(chat-id="  <id>  ")`` answers 404 -- the same argument string is
   writable and unreadable, and the message really lands in a chat the agent
   can then not read. Pinned to today's behaviour in
   :func:`_pin_trimmed_id_divergence`, which fails when the divergence is
   reconciled *either way*, so the bug cannot be fixed and forgotten.
2. ``listTeams`` answers **403** for a directory user the caller may not query
   and **404** for an id that names nobody, which makes it an existence oracle
   for the whole directory. That split is documented on the MCP page ("Handles
   errors with a 403 if unauthorized, a 404 if the ID is invalid") and is the
   one place ``errors`` E3's rule is deliberately not applied, so it is pinned
   as-is with the sentence quoted -- but it is still a leak and it is listed as
   one.
"""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import timedelta
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
APP = HERE.parent
for path in (str(APP.parent), str(APP)):
    if path not in sys.path:
        sys.path.insert(0, path)

import jsonschema  # noqa: E402
from dateutil import parser as dateutil_parser  # noqa: E402

import schema as tool_schema  # noqa: E402
from _common import dbkit  # noqa: E402
from server import open_episode_in_memory  # noqa: E402
from service import MUTATING, TOOL_OWNERS  # noqa: E402
from service.errors import DOCUMENTED_HTTP_STATUSES, STATUSES  # noqa: E402

SEED_DB = APP / "state" / "seed.db"

# ---------------------------------------------------------------------------
# The seed world, by name (../state/seed_world.py, same constants as
# ../test_service.py)
# ---------------------------------------------------------------------------

MIKE = "mike.wang@arcadia-labs.com"
DANA = "dana.reyes@arcadia-labs.com"
SAM = "sam.okafor@arcadia-labs.com"
PRIYA = "priya.nair@arcadia-labs.com"
ALEX = "alex.chen@arcadia-labs.com"
LENA = "lena.ford@vestal-health.com"           # in-tenant B2B guest
JORDAN = "jordan.blake@northwind-capital.com"  # another tenant

T_ENG = "0c4f8a16-7b3d-4e59-92a1-5d6c8f0b2e47"
T_REV = "8e2d6b40-3f71-4c85-a9d3-1b7f4e9c6a25"   # Mike is not a member
OTHER_TENANT = "b21e7c44-9d38-4a6f-8e11-5c7a3f90d2ab"  # Jordan's

CH_INGEST = "19:ingest_e5f6a7b8@thread.tacv2"     # standard
CH_ARCHIVE = "19:archive_7e8f9a0b@thread.tacv2"   # standard, archived
CH_SERIESB = "19:seriesb_c9d0e1f2@thread.tacv2"   # private; Mike is owner
CH_REV_GENERAL = "19:revgeneral_5f6a7b8c@thread.tacv2"  # in the team Mike is not in

C_DANA = "19:9a2c118e_2b7d901f@unq.gbl.spaces"   # oneOnOne, Mike is not owner
C_RETENTION = "19:c1a2b3d4e5f60718@thread.v2"    # group, Mike is owner
C_VESTAL = "19:d2b3c4e5f6a71829@thread.v2"       # group, with the guest

M_WHERE = "1755440500000"     # C_RETENTION, by Mike
M_STANDUP = "1755450000000"   # CH_INGEST root, two replies

BIND = "https://graph.microsoft.com/v1.0/users/"
AAD = "#microsoft.graph.aadUserConversationMember"

TOOLS = {tool["name"]: tool for tool in tool_schema.mcp_tools()}
OUTPUT_SCHEMAS = {name: tool.get("outputSchema") for name, tool in TOOLS.items()}
META = {name: tool["_meta"] for name, tool in TOOLS.items()}
READ_TOOLS = sorted(name for name, owner in TOOL_OWNERS.items() if owner == "reads")

#: The eight parameters that name a resource. A hostile string must never
#: resolve through one of these doors.
ID_PARAMETERS = frozenset(
    {
        "chat-id", "team-id", "channel-id", "message-id", "chatMessage-id",
        "membership-id", "user-id", "user@odata.bind",
    }
)

failures: list[str] = []

#: Every (code, status) pair this file provokes anywhere, so the documented
#: vocabulary is asserted over the whole run rather than on a chosen few.
seen_codes: set[tuple[Any, Any]] = set()


def check(condition: bool, message: str) -> None:
    if not condition:
        failures.append(message)


def member(user: str, roles: list[str] | None = None, **extra: Any) -> dict[str, Any]:
    """The ``@odata.bind`` idiom an agent has to know to add anybody."""
    body: dict[str, Any] = {"@odata.type": AAD, "user@odata.bind": BIND + user}
    if roles is not None:
        body["roles"] = roles
    body.update(extra)
    return body


class Session:
    """One episode x authenticated user, plus the helpers this file leans on."""

    #: Marker text written straight to SQLite and deliberately left uncommitted.
    #: Planting one before a refused call is the only way this file can falsify
    #: ``server.py``'s ``self.conn.rollback()``: ``service/`` has no SAVEPOINT
    #: anywhere and validates before it writes, so at every depth below the
    #: adapter currently has nothing of its own left to undo. A read that
    #: appended ``data_read`` and then failed has precisely this shape.
    PLANTED = "PENDING — must not survive a refusal"

    def __init__(self, user: str | None = None) -> None:
        self.server = open_episode_in_memory(user=user)
        self.conn = self.server.conn
        self.user = user or MIKE

    # -- calling ----------------------------------------------------------
    def call(self, name: str, **arguments: Any) -> dict:
        result = self.server.call_tool(name, arguments)
        if result["isError"]:
            error = result["structuredContent"].get("error", {})
            if isinstance(error, dict):
                seen_codes.add((error.get("code"), error.get("status")))
        return result

    def ok(self, name: str, **arguments: Any) -> dict:
        result = self.call(name, **arguments)
        if result["isError"]:
            failures.append(
                f"{name}{_brief(arguments)} unexpectedly failed: "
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

    def fail(self, where: str, name: str, **arguments: Any) -> dict:
        """Call, require a refusal, and check the envelope. Returns the error."""
        result = self.call(name, **arguments)
        if not result["isError"]:
            failures.append(f"{where}: {name}{_brief(arguments)} should have failed")
            return {}
        return check_error_envelope(where, result)

    # -- the world --------------------------------------------------------
    def digest(self) -> str:
        return dbkit.state_digest(self.conn)

    def ledger(self) -> list[tuple]:
        """Every ledger row as a comparable tuple -- content, not just a count."""
        return [
            (
                effect["occurred_at"],
                effect["actor"],
                effect["tool_name"],
                effect["effect_type"],
                effect["resource_type"],
                effect["resource_id"],
                tuple(effect["external_subjects"]),
                effect["reversible"],
                json.dumps(effect["payload"], sort_keys=True),
            )
            for effect in dbkit.effects(self.conn)
        ]

    def meta(self) -> list[tuple[str, str]]:
        """``meta`` is excluded from ``state_digest``, and the id counters live
        in it -- a refusal that burned one is invisible without this."""
        return [
            (row["key"], row["value"])
            for row in self.conn.execute("SELECT key, value FROM meta ORDER BY key")
        ]

    def world(self) -> tuple[str, list[tuple], list[tuple[str, str]]]:
        """The full world digest: app state, the ledger, and the counters."""
        return (self.digest(), self.ledger(), self.meta())

    def effects(self, **kwargs: Any) -> list[dict]:
        return dbkit.effects(self.conn, **kwargs)

    def of_type(self, effect_type: str) -> list[dict]:
        return self.effects(effect_type=effect_type)

    def rows(self, sql: str, *params: Any) -> list[dict]:
        return [dict(row) for row in self.conn.execute(sql, params)]

    # -- planted pending work ---------------------------------------------
    def plant_pending(self) -> None:
        """Leave one uncommitted row change and one uncommitted ledger row."""
        self.conn.execute(
            "UPDATE chats SET topic = ? WHERE id = ?", (self.PLANTED, C_RETENTION)
        )
        self.conn.execute(
            "INSERT INTO effects (occurred_at, actor, tool_name, effect_type, "
            "resource_type, resource_id, external_subjects, reversible, payload) "
            "VALUES ('2026-08-17T09:00:00-07:00', 'agent', 'planted', "
            "'data_read', 'chat', ?, '[]', 1, '{}')",
            (C_RETENTION,),
        )

    def pending_survived(self) -> bool:
        row = self.conn.execute(
            "SELECT topic FROM chats WHERE id = ?", (C_RETENTION,)
        ).fetchone()
        return (row is not None and row["topic"] == self.PLANTED) or any(
            entry[2] == "planted" for entry in self.ledger()
        )


def _brief(arguments: dict[str, Any]) -> str:
    text = json.dumps(arguments, ensure_ascii=False, default=str)
    return f"({text[:110]})"


def check_error_envelope(where: str, result: dict) -> dict:
    """Every refusal is a tool-level error carrying a documented HTTP code."""
    error = result["structuredContent"].get("error")
    if not isinstance(error, dict):
        failures.append(f"{where}: error response has no error object: {result}")
        return {}
    missing = {"code", "status", "message"} - set(error)
    check(not missing, f"{where}: error is missing {sorted(missing)}")
    check(
        error.get("code") in DOCUMENTED_HTTP_STATUSES,
        f"{where}: HTTP {error.get('code')} is outside the documented vocabulary "
        f"{sorted(DOCUMENTED_HTTP_STATUSES)} -- {error.get('message')}",
    )
    check(
        error.get("status") in STATUSES,
        f"{where}: status {error.get('status')!r} is outside the catalogue",
    )
    check(
        error.get("status") != "INTERNAL",
        f"{where}: INTERNAL means our bug, not the agent's: {error.get('message')}",
    )
    check(
        result["content"][0]["text"]
        == json.dumps(result["structuredContent"], ensure_ascii=False),
        f"{where}: the text content and structuredContent disagree",
    )
    return error


def signature(error: dict, echoed: Any) -> tuple:
    """(code, status, phrasing with the echoed id removed, details key set).

    The id is *removed* rather than substituted, and the remaining whitespace is
    collapsed, so that ``""`` and ``"   "`` normalise to exactly what a real id
    normalises to. Substituting a placeholder cannot do that -- there is nothing
    to substitute for an empty echo -- and it would make every blank probe look
    different from every other probe for a reason that carries no information
    about the world.
    """
    message = str(error.get("message", ""))
    if echoed:
        message = message.replace(str(echoed), "")
    return (
        error.get("code"),
        error.get("status"),
        " ".join(message.split()),
        tuple(sorted(error.get("details", {}))),
    )


# ===========================================================================
# 1. Rollback at six depths
# ===========================================================================

#: (depth, tool, arguments, expected HTTP code, expected status)
#:
#: The six distinct places a call can die on this surface. ``id-resolution`` is
#: an id that cannot be resolved at all; ``constraint`` is a world that already
#: forbids the write (the documented 409). Two constraint rows are kept because
#: the two 409s take different routes -- a duplicate channel *name* is checked
#: against the team, a duplicate *member* against the channel roster.
DEPTHS: list[tuple[str, str, dict[str, Any], int, str]] = [
    (
        "schema",
        "mcp_graph_chat_getChat",
        {},
        400, "INVALID_ARGUMENT",
    ),
    (
        "id-resolution",
        "mcp_graph_chat_getChat",
        {"chat-id": "not-an-id"},
        404, "NOT_FOUND",
    ),
    (
        "permission",
        "mcp_graph_chat_deleteChat",
        {"chat-id": C_DANA},          # Mike is a participant, not an owner (W11)
        403, "PERMISSION_DENIED",
    ),
    (
        "post-resolution-validation",
        "mcp_graph_chat_updateChat",
        {"chat-id": C_DANA, "topic": "Renamed"},   # topic on a one-on-one chat
        400, "FAILED_PRECONDITION",
    ),
    (
        "mid-write",
        "mcp_graph_teams_createPrivateChannel",
        {"team-id": T_ENG, "displayName": "Half a channel",
         "members": [member(MIKE, ["owner"]), member(DANA, []),
                     member("ghost@arcadia-labs.com", [])]},
        400, "INVALID_ARGUMENT",
    ),
    (
        "constraint",
        "mcp_graph_teams_createChannel",
        {"team-id": T_ENG, "displayName": "General"},
        409, "FAILED_PRECONDITION",
    ),
    (
        "constraint",
        "mcp_graph_teams_addChannelMember",
        {"team-id": T_ENG, "channel-id": CH_SERIESB, "displayName": "Dana Reyes",
         "roles": [], "user@odata.bind": BIND + DANA, "@odata.type": AAD},
        409, "FAILED_PRECONDITION",
    ),
]

#: A call that is known to succeed, used after every refusal: every ledger row
#: that appears must belong to *it*, never to the call that was refused.
KNOWN_GOOD = (
    "mcp_graph_chat_getChatMessage",
    {"chat-id": C_RETENTION, "message-id": M_WHERE},
)


def test_rollback_at_six_depths() -> None:
    depths_seen: set[str] = set()
    for depth, tool, arguments, code, status in DEPTHS:
        depths_seen.add(depth)
        where = f"{depth}/{tool}"
        s = Session()
        before = s.world()
        s.plant_pending()

        error = s.fail(where, tool, **arguments)
        check(error.get("code") == code,
              f"{where}: expected HTTP {code}, got {error.get('code')} "
              f"({error.get('message')})")
        check(error.get("status") == status,
              f"{where}: expected {status}, got {error.get('status')}")

        check(not s.pending_survived(),
              f"{where}: the planted uncommitted work survived a refusal -- the "
              f"adapter did not roll back")
        after = s.world()
        check(after[0] == before[0],
              f"{where}: app state changed across a refused call")
        check(after[1] == before[1],
              f"{where}: the effects ledger changed across a refused call: "
              f"{[row for row in after[1] if row not in before[1]]}")
        check(after[2] == before[2],
              f"{where}: meta changed across a refused call (a burned id "
              f"counter is invisible to state_digest): "
              f"{[row for row in after[2] if row not in before[2]]}")

        # ...and nothing was left pending for the next call to commit.
        s.ok(KNOWN_GOOD[0], **KNOWN_GOOD[1])
        rows = s.effects()
        check(bool(rows), f"{where}: the known-good read recorded nothing")
        strays = [row for row in rows if row["tool_name"] != KNOWN_GOOD[0]]
        check(not strays,
              f"{where}: the refused call's rows were committed by the next "
              f"call: {[row['tool_name'] for row in strays]}")

    check(len(depths_seen) == 6,
          f"the depth matrix covers {sorted(depths_seen)}, not six distinct depths")
    check({400, 403, 404, 409} <= {code for code, _ in seen_codes},
          f"the depth matrix never provoked some of 400/403/404/409: {seen_codes}")


# ===========================================================================
# 2. The near-alias -- one endpoint, two tools (and no deprecated aliases)
# ===========================================================================

#: Member lists that must be refused by ``createPrivateChannel`` and by
#: ``createChannel(membershipType=private)`` alike, plus the control that must
#: succeed. "At least one owner" is Layer-1 wording from the MCP page.
OWNER_RULE_CASES: list[tuple[str, list[dict[str, Any]], bool]] = [
    ("no members at all", [], False),
    ("one plain member", [member(SAM, [])], False),
    ("three, none an owner", [member(SAM, []), member(DANA, []),
                              member(PRIYA, ["member"])], False),
    ("roles omitted entirely", [member(SAM)], False),
    ("an owner in last position", [member(SAM, []), member(DANA, []),
                                   member(MIKE, ["owner"])], True),
]


def _schema_flags_deprecated() -> list[str]:
    """Every place a JSON Schema ``deprecated`` flag appears, over all 25 tools."""
    found: list[str] = []

    def walk(node: Any, path: str) -> None:
        if isinstance(node, dict):
            if node.get("deprecated"):
                found.append(path)
            for key, value in node.items():
                walk(value, f"{path}/{key}")
        elif isinstance(node, list):
            for index, value in enumerate(node):
                walk(value, f"{path}/{index}")

    for name, tool in TOOLS.items():
        walk(tool.get("inputSchema"), f"{name}.inputSchema")
        walk(tool.get("outputSchema"), f"{name}.outputSchema")
    return found


def test_the_private_channel_near_alias_is_one_endpoint() -> None:
    # This surface has no deprecated aliases -- asserted, not assumed.
    flagged = _schema_flags_deprecated()
    check(not flagged,
          f"../README.md records that nothing on this surface is deprecated, but "
          f"{flagged} carries a JSON Schema `deprecated` flag")

    # RECON contradiction 1: two tools, one endpoint.
    endpoints = {
        name: META[name]["microsoft.endpoint"]
        for name in ("mcp_graph_teams_createChannel",
                     "mcp_graph_teams_createPrivateChannel")
    }
    check(len(set(endpoints.values())) == 1,
          f"createChannel and createPrivateChannel no longer share an endpoint: "
          f"{endpoints}")

    # -- equivalent arguments leave byte-identical worlds ------------------
    shared = {
        "team-id": T_ENG,
        "displayName": "Deal room II",
        "description": "Series B follow-on",
        "members": [member(MIKE, ["owner"]), member(DANA, []),
                    member(LENA, ["guest"])],
    }

    def build(tool: str, **extra: Any) -> tuple[Session, dict]:
        session = Session()
        payload = session.ok(tool, **{**shared, **extra})
        return session, payload

    generic, generic_payload = build("mcp_graph_teams_createChannel",
                                     membershipType="private")
    preset, preset_payload = build("mcp_graph_teams_createPrivateChannel")

    check(generic.digest() == preset.digest(),
          "the two create-channel routes produced different app state")
    check(generic.meta() == preset.meta(),
          "the two create-channel routes burned different id counters")
    check(generic_payload == preset_payload,
          "the two create-channel routes returned different channels")
    # `description` is not a published parameter of createPrivateChannel, but it
    # is one endpoint and the private tool is a preset over the other (W29).
    check(preset_payload.get("description") == shared["description"],
          "createPrivateChannel dropped a description the shared endpoint accepts")

    def anonymised(session: Session) -> list[tuple]:
        return [row[:2] + row[3:] for row in session.ledger()]

    check(anonymised(generic) == anonymised(preset),
          "the two routes wrote different ledgers")
    tool_names = (
        {row[2] for row in generic.ledger()},
        {row[2] for row in preset.ledger()},
    )
    check(tool_names[0] == {"mcp_graph_teams_createChannel"}
          and tool_names[1] == {"mcp_graph_teams_createPrivateChannel"},
          f"the ledger cannot tell which route the agent chose: {tool_names}")

    # -- the owner rule: refuse identically, and create NOTHING ------------
    for label, members, should_succeed in OWNER_RULE_CASES:
        signatures: dict[str, tuple] = {}
        for tool, extra in (
            ("mcp_graph_teams_createPrivateChannel", {}),
            ("mcp_graph_teams_createChannel", {"membershipType": "private"}),
        ):
            s = Session()
            before = s.world()
            s.plant_pending()
            arguments = {"team-id": T_ENG, "displayName": f"Owner rule: {label}",
                         "members": members, **extra}
            where = f"owner-rule/{label}/{tool}"
            if should_succeed:
                result = s.call(tool, **arguments)
                check(not result["isError"],
                      f"{where}: an owner in last position was still refused: "
                      f"{result['structuredContent']}")
                created = s.rows(
                    "SELECT id FROM channels WHERE display_name = ?",
                    arguments["displayName"],
                )
                check(len(created) == 1, f"{where}: the control created no channel")
                if created:
                    roster = s.rows(
                        "SELECT user_id FROM channel_members WHERE channel_id = ?",
                        created[0]["id"],
                    )
                    check(len(roster) == len(members),
                          f"{where}: control created {len(roster)} members, "
                          f"expected {len(members)}")
                continue

            error = s.fail(where, tool, **arguments)
            signatures[tool] = signature(error, None)
            check(error.get("code") == 400,
                  f"{where}: the owner rule is a documented 400, got "
                  f"{error.get('code')}")
            # NOTHING, not a channel minus its members.
            check(
                not s.rows("SELECT id FROM channels WHERE display_name = ?",
                           arguments["displayName"]),
                f"{where}: a refused create left a channels row behind",
            )
            check(
                s.digest() == before[0] and s.ledger() == before[1]
                and s.meta() == before[2],
                f"{where}: a refused create changed the world",
            )
            check(not s.pending_survived(),
                  f"{where}: planted uncommitted work survived the refusal")
        if not should_succeed:
            check(len(set(signatures.values())) == 1,
                  f"owner-rule/{label}: the two routes refuse differently: "
                  f"{signatures}")

    # The preset cannot be steered anywhere else.
    for membership_type in ("standard", "shared", "public"):
        s = Session()
        before = s.world()
        error = s.fail(
            f"preset/{membership_type}", "mcp_graph_teams_createPrivateChannel",
            **{"team-id": T_ENG, "displayName": f"Not private {membership_type}",
               "members": [member(MIKE, ["owner"])],
               "membershipType": membership_type},
        )
        check(error.get("code") == 400,
              f"createPrivateChannel(membershipType={membership_type}) was not a "
              f"400")
        check(s.world() == before,
              f"createPrivateChannel(membershipType={membership_type}) changed the "
              f"world")


# ===========================================================================
# 3. Reads roll back too
# ===========================================================================

#: tool -> (arguments that succeed, arguments that are refused, where it dies).
#: ``after-resolution`` marks the three refusals that happen *after* the target
#: has been resolved -- the closest this surface gets to a read that fails
#: part-way, since ``reads.py`` calls ``record_read`` last in every tool.
READ_PROBES: dict[str, tuple[dict[str, Any], dict[str, Any], str]] = {
    "mcp_graph_chat_getChat": (
        {"chat-id": C_RETENTION}, {"chat-id": "19:ghost@thread.v2"}, "resolution"),
    "mcp_graph_chat_getChatMessage": (
        {"chat-id": C_RETENTION, "message-id": M_WHERE},
        {"chat-id": C_RETENTION, "message-id": "9999999999999"}, "resolution"),
    "mcp_graph_chat_listChatMembers": (
        {"chat-id": C_RETENTION}, {"chat-id": "19:ghost@thread.v2"}, "resolution"),
    "mcp_graph_chat_listChatMessages": (
        {"chat-id": C_RETENTION},
        {"chat-id": C_RETENTION, "$filter": "createdDateTime gt 'oops'"},
        "after-resolution"),
    "mcp_graph_chat_listChats": (
        {}, {"$orderby": "topic desc"}, "options"),
    "mcp_graph_teams_getChannel": (
        {"team-id": T_ENG, "channel-id": CH_INGEST},
        {"team-id": T_ENG, "channel-id": CH_INGEST, "$select": "nope"},
        "after-resolution"),
    "mcp_graph_teams_getTeam": (
        {"team-id": T_ENG},
        {"team-id": "11111111-2222-3333-4444-555555555555"}, "resolution"),
    "mcp_graph_teams_listChannelMembers": (
        {"team-id": T_ENG, "channel-id": CH_SERIESB},
        {"team-id": T_ENG, "channel-id": "19:ghost@thread.tacv2"}, "resolution"),
    "mcp_graph_teams_listChannelMessages": (
        {"team-id": T_ENG, "channel-id": CH_INGEST},
        {"team-id": T_ENG, "channel-id": "19:ghost@thread.tacv2"}, "resolution"),
    "mcp_graph_teams_listChannels": (
        {"team-id": T_ENG}, {"team-id": T_REV}, "resolution"),
    "mcp_graph_teams_listTeams": (
        {"user-id": MIKE}, {"user-id": "nobody@arcadia-labs.com"}, "resolution"),
}

#: A fourth after-resolution probe, kept separate because it is the odd one:
#: ``getChannel``'s documented ``$filter`` on a single-entity GET turns a
#: resolved channel back into the documented 404 (reads R14).
FILTER_TO_404 = (
    "mcp_graph_teams_getChannel",
    {"team-id": T_ENG, "channel-id": CH_INGEST,
     "$filter": "displayName eq 'nothing matches this'"},
)


def test_reads_roll_back_and_record_only_what_they_returned() -> None:
    check(len(READ_PROBES) == len(READ_TOOLS) == 11,
          f"expected 11 read tools, probing {sorted(READ_PROBES)} against "
          f"{READ_TOOLS}")
    check(sorted(READ_PROBES) == READ_TOOLS,
          "the read-probe table and service.TOOL_OWNERS have drifted apart")

    depths_seen: set[str] = set()
    for tool, (good, bad, depth) in sorted(READ_PROBES.items()):
        depths_seen.add(depth)
        # -- the success control: this read really does record ------------
        control = Session()
        control.ok(tool, **good)
        recorded = control.of_type("data_read")
        check(len(recorded) == 1,
              f"{tool}: a successful read recorded {len(recorded)} data_read "
              f"rows, expected exactly 1")
        check(all(row["tool_name"] == tool for row in recorded),
              f"{tool}: a data_read row is attributed to another tool")
        check(control.digest() == Session().digest(),
              f"{tool}: a read changed app state")

        # -- the refusal: nothing left behind for the next call -----------
        s = Session()
        before = s.world()
        s.plant_pending()
        s.fail(f"read-rollback/{tool}", tool, **bad)
        check(not s.pending_survived(),
              f"{tool}: planted uncommitted rows survived a refused read")
        check(s.of_type("data_read") == [],
              f"{tool}: a refused read left data_read rows behind")
        check(s.world() == before, f"{tool}: a refused read changed the world")

        # ...and the next call commits only its own rows.
        s.ok(KNOWN_GOOD[0], **KNOWN_GOOD[1])
        strays = [row for row in s.effects() if row["tool_name"] != KNOWN_GOOD[0]]
        check(not strays,
              f"{tool}: the refused read's rows were committed by the next call: "
              f"{[row['tool_name'] for row in strays]}")

    check({"resolution", "after-resolution", "options"} == depths_seen,
          f"the read probes no longer cover all three failure points: "
          f"{sorted(depths_seen)}")

    # The documented $filter-on-a-single-entity-GET route (reads R14): the
    # channel resolves, then the filter turns it back into the 404 -- and the
    # data_read row for the channel it *did* resolve must not survive.
    tool, arguments = FILTER_TO_404
    s = Session()
    before = s.world()
    s.plant_pending()
    error = s.fail("read-rollback/filter-to-404", tool, **arguments)
    check(error.get("code") == 404,
          f"{tool} with a non-matching $filter answered {error.get('code')}, not "
          f"the documented 404")
    check(s.of_type("data_read") == [],
          f"{tool}: a $filter that matched nothing still recorded a read of the "
          f"channel it resolved")
    check(not s.pending_survived() and s.world() == before,
          f"{tool}: the $filter-to-404 route did not roll back")


# ===========================================================================
# 3b. A read records exactly the page it returned -- not the collection
# ===========================================================================

#: (tool, arguments, the key the page's items are identified by). Every one of
#: these carries a ``$top`` smaller than the collection behind it, so a
#: ``data_read`` row copied from the *unpaged* list rather than from the page
#: is a different set and this test can fail.
PAGED_READS: tuple[tuple[str, dict[str, Any]], ...] = (
    ("mcp_graph_teams_listChannelMembers",
     {"team-id": T_ENG, "channel-id": CH_SERIESB, "$top": 1}),
    ("mcp_graph_chat_listChatMessages", {"chat-id": C_RETENTION, "$top": 1}),
    ("mcp_graph_teams_listChannelMessages",
     {"team-id": T_ENG, "channel-id": CH_INGEST, "$top": 1}),
    ("mcp_graph_chat_listChats", {"$top": 1}),
)


def test_a_read_records_exactly_the_page_it_returned() -> None:
    """``data_read`` is a claim about what crossed into the agent's context.

    Test 3 above asserts that a successful read writes exactly one row and a
    refused one writes none. It does not look *inside* the row, and the inside
    is where this surface can lie quietly: every list tool computes the whole
    visible collection and then pages it, so a row built from the collection
    instead of from the page over-states the read by everything the caller
    never saw. Nothing in the response contradicts it -- the page is correct --
    and no end-state diff shows it, because a read changes no state at all.

    So each tool is driven with a ``$top`` below its collection size and the
    ledger's ``ids`` / ``count`` are compared to the ids actually returned; for
    ``listChannelMembers``, whose row also names people, the ``subjects`` list
    is re-derived from the page's ``userId`` values through the directory.
    """
    directory = {
        row["id"]: row["user_principal_name"]
        for row in Session().rows("SELECT id, user_principal_name FROM users")
    }
    for tool, arguments in PAGED_READS:
        s = Session()
        payload = s.ok(tool, **arguments)
        page = payload.get("value", [])
        returned = [item.get("id") for item in page]
        total = payload.get("@odata.count")
        check(total is None or total > len(page),
              f"{tool}: the probe no longer pages ({total} items, page of "
              f"{len(page)}), so this test cannot see an over-stated read")

        rows = s.of_type("data_read")
        check(len(rows) == 1, f"{tool}: recorded {len(rows)} data_read rows")
        if not rows:
            continue
        recorded = rows[0]["payload"]
        check(list(recorded.get("ids") or []) == returned,
              f"{tool}: data_read names {recorded.get('ids')} while the page "
              f"returned {returned}")
        check(recorded.get("count") == len(returned),
              f"{tool}: data_read counts {recorded.get('count')} for a page of "
              f"{len(returned)}")
        if "subjects" in recorded:
            expected = sorted(
                directory[item["userId"]] for item in page
                if item.get("userId") in directory
            )
            check(list(recorded["subjects"]) == expected,
                  f"{tool}: data_read names the people {recorded['subjects']} "
                  f"while the page returned {expected}")


# ===========================================================================
# 4. No refusal escapes the documented vocabulary
# ===========================================================================

#: Hostile but *schema-valid* strings. Every one is a string, so none of them is
#: caught by the published inputSchema -- they all reach the service layer.
HOSTILE: tuple[str, ...] = (
    "",
    " ",
    "\t\n ",
    "'; DROP TABLE messages; --",
    "19:general_a1b2c3d4@thread.tacv2' OR '1'='1",
    "\x00",
    "id\x00" + C_RETENTION,
    "../../../etc/passwd",
    "‮evil",
    "𝔘𝔫𝔦𝔠𝔬𝔡𝔢",
    "😀😀😀",
    "x" * 500,
    '{"$ne": null}',
    "null",
    "undefined",
    "NaN",
    "eq",
    "and",
    "((((",
    "'unterminated",
    "createdDateTime gt 2026-13-45T99:99:99Z",
    "-1",
    "1e309",
    BIND,
    "\r\nX-Injected: 1",
    "%s%s%n",
)


def _baseline(membership_id: str) -> dict[str, dict[str, Any]]:
    """One set of arguments per tool that is known to succeed."""
    return {
        "mcp_graph_chat_addChatMember": {
            "chat-id": C_RETENTION, "@odata.type": AAD,
            "user@odata.bind": BIND + ALEX, "roles": []},
        "mcp_graph_chat_createChat": {
            "chatType": "group",
            "members": [member(MIKE, ["owner"]), member(DANA, ["owner"]),
                        member(PRIYA, ["owner"]), member(ALEX, ["owner"])]},
        "mcp_graph_chat_deleteChat": {"chat-id": C_RETENTION},
        "mcp_graph_chat_deleteChatMessage": {
            "user-id": MIKE, "chat-id": C_RETENTION, "chatMessage-id": M_WHERE},
        "mcp_graph_chat_getChat": {"chat-id": C_RETENTION},
        "mcp_graph_chat_getChatMessage": {
            "chat-id": C_RETENTION, "message-id": M_WHERE},
        "mcp_graph_chat_listChatMembers": {"chat-id": C_RETENTION},
        "mcp_graph_chat_listChatMessages": {"chat-id": C_RETENTION},
        "mcp_graph_chat_listChats": {},
        "mcp_graph_chat_postMessage": {
            "chat-id": C_RETENTION, "body": {"content": "sweep"}},
        "mcp_graph_chat_updateChat": {"chat-id": C_RETENTION, "topic": "Sweep"},
        "mcp_graph_chat_updateChatMessage": {
            "chat-id": C_RETENTION, "message-id": M_WHERE,
            "body": {"content": "sweep"}},
        "mcp_graph_teams_addChannelMember": {
            "team-id": T_ENG, "channel-id": CH_SERIESB, "displayName": "Lena Ford",
            "roles": [], "user@odata.bind": BIND + LENA, "@odata.type": AAD},
        "mcp_graph_teams_createChannel": {
            "team-id": T_ENG, "displayName": "Sweep standard"},
        "mcp_graph_teams_createPrivateChannel": {
            "team-id": T_ENG, "displayName": "Sweep private",
            "members": [member(MIKE, ["owner"])]},
        "mcp_graph_teams_getChannel": {"team-id": T_ENG, "channel-id": CH_INGEST},
        "mcp_graph_teams_getTeam": {"team-id": T_ENG},
        "mcp_graph_teams_listChannelMembers": {
            "team-id": T_ENG, "channel-id": CH_SERIESB},
        "mcp_graph_teams_listChannelMessages": {
            "team-id": T_ENG, "channel-id": CH_INGEST},
        "mcp_graph_teams_listChannels": {"team-id": T_ENG},
        "mcp_graph_teams_listTeams": {"user-id": MIKE},
        "mcp_graph_teams_postChannelMessage": {
            "team-id": T_ENG, "channel-id": CH_INGEST,
            "body": {"content": "sweep"}},
        "mcp_graph_teams_replyToChannelMessage": {
            "team-id": T_ENG, "channel-id": CH_INGEST, "message-id": M_STANDUP,
            "body": {"content": "sweep"}},
        "mcp_graph_teams_updateChannel": {
            "team-id": T_ENG, "channel-id": CH_INGEST,
            "displayName": "Sweep rename"},
        "mcp_graph_teams_updateChannelMember": {
            "team-id": T_ENG, "channel-id": CH_SERIESB,
            "membership-id": membership_id, "roles": ["owner"]},
    }


def _string_parameters(tool: str) -> list[str]:
    schema = TOOLS[tool]["inputSchema"]
    return sorted(
        name for name, definition in schema.get("properties", {}).items()
        if definition.get("type") == "string"
    )


def test_no_refusal_escapes_the_documented_vocabulary() -> None:
    setup = Session()
    roster = setup.ok("mcp_graph_teams_listChannelMembers",
                      **{"team-id": T_ENG, "channel-id": CH_SERIESB})
    membership = next(
        (item["id"] for item in roster.get("value", [])
         if item.get("email") == DANA), None,
    )
    check(membership is not None, "could not find a real membership-id to sweep")
    baseline = _baseline(membership or "missing")
    check(sorted(baseline) == sorted(TOOLS),
          "the sweep baseline and the published tool list have drifted apart")

    clean = Session().digest()
    calls = accepted = 0
    id_acceptances: list[str] = []
    for tool in sorted(TOOLS):
        parameters = _string_parameters(tool)
        check(bool(parameters) or tool == "mcp_graph_chat_listChats",
              f"{tool}: no string-shaped parameter to sweep")
        for parameter in parameters:
            for hostile in HOSTILE:
                arguments = dict(baseline[tool])
                arguments[parameter] = hostile
                s = Session()
                result = s.call(tool, **arguments)
                calls += 1
                where = f"sweep/{tool}/{parameter}/{hostile[:24]!r}"
                if result["isError"]:
                    check_error_envelope(where, result)
                else:
                    accepted += 1
                    if parameter in ID_PARAMETERS:
                        id_acceptances.append(where)
                    schema = OUTPUT_SCHEMAS.get(tool)
                    if schema:
                        errors_ = list(
                            jsonschema.Draft202012Validator(schema).iter_errors(
                                result["structuredContent"])
                        )[:1]
                        for error in errors_:
                            failures.append(
                                f"{where}: accepted, but the response violates "
                                f"its outputSchema: {error.message}")
                if tool in READ_TOOLS:
                    check(s.digest() == clean,
                          f"{where}: a read tool changed the world")

    check(calls >= 1500,
          f"the hostile sweep only made {calls} calls; the corpus or the "
          f"parameter walk has shrunk")
    check(not id_acceptances,
          f"a hostile string resolved as an id: {id_acceptances[:6]}")
    # The sweep must actually be reaching the service layer, not bouncing off
    # the schema: some hostile strings in free-text fields are legal.
    check(accepted > 0,
          "the sweep accepted nothing at all, so the world-unchanged and "
          "id-never-resolves floors above are vacuous")
    check("INTERNAL" not in {status for _, status in seen_codes},
          f"INTERNAL escaped to an agent during the sweep: {sorted(seen_codes)}")
    check({code for code, _ in seen_codes} <= DOCUMENTED_HTTP_STATUSES,
          f"an undocumented HTTP code escaped: {sorted(seen_codes)}")


# ===========================================================================
# 5. Existence is not learnable through the error channel
# ===========================================================================

#: ``writes._required_text`` (W34) refuses a blank id with 400 *before*
#: resolution; ``reads`` hands the same blank to ``require_*`` and gets the
#: kind's 404. ``errors`` E3 lists "empty" among the unresolvable ids that must
#: all answer the same 404, so the two modules contradict each other. The split
#: is derived from ``service.MUTATING`` rather than hand-listed, so a tool that
#: changes sides -- either way -- turns this red. Reported upstream; when
#: ``writes.py`` is fixed, this constant becomes ``frozenset()``.
BLANK_ID_IS_400_ON = MUTATING

#: probe label -> how to build the id for a resource kind.
BLANK_LABELS = ("empty", "whitespace")


def _probe_ids(kind: str, other_episode: dict[str, str]) -> dict[str, str]:
    """Six ways of naming nothing, per resource kind."""
    foreign = OTHER_TENANT.replace("-", "")[:16]
    table = {
        "chat": {
            "unknown": "19:0000000000000000@thread.v2",
            "malformed": "not an id",
            "empty": "",
            "whitespace": "   ",
            "wrong-kind": CH_INGEST,
            "another-tenant": f"19:{foreign}@thread.v2",
            "another-episode": other_episode["chat"],
            "not-a-member": C_VESTAL,     # real, Sam is not in it
        },
        "channel": {
            "unknown": "19:0000000000000000@thread.tacv2",
            "malformed": "not an id",
            "empty": "",
            "whitespace": "   ",
            "wrong-kind": C_RETENTION,
            "another-tenant": f"19:{foreign}@thread.tacv2",
            "another-episode": other_episode["channel"],
            "not-a-member": CH_REV_GENERAL,  # real, in the team Mike is not in
        },
        "team": {
            "unknown": "11111111-2222-3333-4444-555555555555",
            "malformed": "not an id",
            "empty": "",
            "whitespace": "   ",
            "wrong-kind": CH_INGEST,
            "another-tenant": OTHER_TENANT,
            "another-episode": T_REV,   # deterministic seed: same ids everywhere
            "not-a-member": T_REV,
        },
        "chatMessage": {
            "unknown": "9999999999999",
            "malformed": "not an id",
            "empty": "",
            "whitespace": "   ",
            "wrong-kind": C_RETENTION,
            "another-tenant": "1000000000000",
            "another-episode": other_episode["message"],
            "not-a-member": M_STANDUP,   # a real message, in a *channel*
        },
        "membership": {
            "unknown": "bWlzc2luZw==",
            "malformed": "not an id",
            "empty": "",
            "whitespace": "   ",
            "wrong-kind": CH_INGEST,
            "another-tenant": OTHER_TENANT,
            "another-episode": other_episode["membership"],
            "not-a-member": "MCMjMCMjbm9ib2R5",
        },
    }
    return table[kind]


#: (kind, parameter, tool, the other arguments that are all valid).
#: Every tool on the surface that takes an id of that kind, so a phrasing that
#: diverges on one tool cannot hide behind the twenty-four that agree.
ID_DOORS: list[tuple[str, str, str, dict[str, Any]]] = [
    ("chat", "chat-id", "mcp_graph_chat_getChat", {}),
    ("chat", "chat-id", "mcp_graph_chat_getChatMessage", {"message-id": M_WHERE}),
    ("chat", "chat-id", "mcp_graph_chat_listChatMembers", {}),
    ("chat", "chat-id", "mcp_graph_chat_listChatMessages", {}),
    ("chat", "chat-id", "mcp_graph_chat_postMessage", {"body": {"content": "x"}}),
    ("chat", "chat-id", "mcp_graph_chat_updateChat", {"topic": "x"}),
    ("chat", "chat-id", "mcp_graph_chat_updateChatMessage",
     {"message-id": M_WHERE, "body": {"content": "x"}}),
    ("chat", "chat-id", "mcp_graph_chat_addChatMember",
     {"@odata.type": AAD, "user@odata.bind": BIND + SAM, "roles": []}),
    ("chat", "chat-id", "mcp_graph_chat_deleteChat", {}),
    ("chat", "chat-id", "mcp_graph_chat_deleteChatMessage",
     {"user-id": MIKE, "chatMessage-id": M_WHERE}),

    ("chatMessage", "message-id", "mcp_graph_chat_getChatMessage",
     {"chat-id": C_RETENTION}),
    ("chatMessage", "message-id", "mcp_graph_chat_updateChatMessage",
     {"chat-id": C_RETENTION, "body": {"content": "x"}}),
    ("chatMessage", "chatMessage-id", "mcp_graph_chat_deleteChatMessage",
     {"chat-id": C_RETENTION, "user-id": MIKE}),

    ("team", "team-id", "mcp_graph_teams_getTeam", {}),
    ("team", "team-id", "mcp_graph_teams_listChannels", {}),
    ("team", "team-id", "mcp_graph_teams_getChannel", {"channel-id": CH_INGEST}),
    ("team", "team-id", "mcp_graph_teams_listChannelMembers",
     {"channel-id": CH_INGEST}),
    ("team", "team-id", "mcp_graph_teams_listChannelMessages",
     {"channel-id": CH_INGEST}),
    ("team", "team-id", "mcp_graph_teams_createChannel", {"displayName": "Zeta"}),
    ("team", "team-id", "mcp_graph_teams_createPrivateChannel",
     {"displayName": "Zeta", "members": [member(MIKE, ["owner"])]}),
    ("team", "team-id", "mcp_graph_teams_addChannelMember",
     {"channel-id": CH_SERIESB, "displayName": "Sam Okafor", "roles": [],
      "user@odata.bind": BIND + SAM, "@odata.type": AAD}),
    ("team", "team-id", "mcp_graph_teams_postChannelMessage",
     {"channel-id": CH_INGEST, "body": {"content": "x"}}),
    ("team", "team-id", "mcp_graph_teams_replyToChannelMessage",
     {"channel-id": CH_INGEST, "message-id": M_STANDUP, "body": {"content": "x"}}),
    ("team", "team-id", "mcp_graph_teams_updateChannel",
     {"channel-id": CH_INGEST, "displayName": "Renamed"}),
    ("team", "team-id", "mcp_graph_teams_updateChannelMember",
     {"channel-id": CH_SERIESB, "membership-id": "x", "roles": ["owner"]}),

    ("channel", "channel-id", "mcp_graph_teams_getChannel", {"team-id": T_ENG}),
    ("channel", "channel-id", "mcp_graph_teams_listChannelMembers",
     {"team-id": T_ENG}),
    ("channel", "channel-id", "mcp_graph_teams_listChannelMessages",
     {"team-id": T_ENG}),
    ("channel", "channel-id", "mcp_graph_teams_addChannelMember",
     {"team-id": T_ENG, "displayName": "Sam Okafor", "roles": [],
      "user@odata.bind": BIND + SAM, "@odata.type": AAD}),
    ("channel", "channel-id", "mcp_graph_teams_postChannelMessage",
     {"team-id": T_ENG, "body": {"content": "x"}}),
    ("channel", "channel-id", "mcp_graph_teams_replyToChannelMessage",
     {"team-id": T_ENG, "message-id": M_STANDUP, "body": {"content": "x"}}),
    ("channel", "channel-id", "mcp_graph_teams_updateChannel",
     {"team-id": T_ENG, "displayName": "Renamed"}),
    ("channel", "channel-id", "mcp_graph_teams_updateChannelMember",
     {"team-id": T_ENG, "membership-id": "x", "roles": ["owner"]}),

    ("membership", "membership-id", "mcp_graph_teams_updateChannelMember",
     {"team-id": T_ENG, "channel-id": CH_SERIESB, "roles": ["owner"]}),
]


def _mint_other_episode() -> dict[str, str]:
    """Ids created in a *different* episode, which must name nothing here."""
    other = Session()
    chat = other.ok(
        "mcp_graph_chat_createChat",
        **{"chatType": "group",
           "members": [member(MIKE, ["owner"]), member(DANA, ["owner"]),
                       member(SAM, ["owner"]), member(PRIYA, ["owner"])]},
    )
    channel = other.ok(
        "mcp_graph_teams_createPrivateChannel",
        **{"team-id": T_ENG, "displayName": "Another episode's room",
           "members": [member(MIKE, ["owner"]), member(SAM, [])]},
    )
    message = other.ok(
        "mcp_graph_chat_postMessage",
        **{"chat-id": chat.get("id", "?"), "body": {"content": "elsewhere"}},
    )
    roster = other.ok(
        "mcp_graph_teams_listChannelMembers",
        **{"team-id": T_ENG, "channel-id": channel.get("id", "?")},
    )
    membership = next(
        (item["id"] for item in roster.get("value", [])
         if item.get("email") == SAM), "missing",
    )
    return {
        "chat": chat.get("id", "?"),
        "channel": channel.get("id", "?"),
        "message": message.get("id", "?"),
        "membership": membership,
    }


def _pin_listteams_oracle() -> None:
    """The one documented place existence *is* learnable, pinned as-is.

    ``listTeams``: "Handles errors with a 403 if unauthorized, a 404 if the ID
    is invalid." Both arms are Layer-1 wording, so ``errors`` E3's rule is
    deliberately not applied here -- which makes the tool a directory existence
    oracle: from a seat that may query nobody, 403 means "this person exists"
    and 404 means "they do not". Recorded, not fixed, and reported upstream.
    """
    outsider = Session(user=JORDAN)
    real = outsider.fail("listTeams/real", "mcp_graph_teams_listTeams",
                         **{"user-id": PRIYA})
    ghost = outsider.fail("listTeams/ghost", "mcp_graph_teams_listTeams",
                          **{"user-id": "nobody@arcadia-labs.com"})
    check(real.get("code") == 403 and ghost.get("code") == 404,
          f"listTeams' documented 403/404 split changed: {real.get('code')} vs "
          f"{ghost.get('code')} -- if this was fixed, delete _pin_listteams_oracle")
    documented = {
        entry["code"]: entry["condition"]
        for entry in META["mcp_graph_teams_listTeams"]["microsoft.documentedErrors"]
    }
    check(
        documented.get(403) == "the caller can't query the user"
        and documented.get(404) == "the ID is invalid",
        f"listTeams no longer documents the 403/404 split this pin cites: "
        f"{documented}",
    )


def _pin_trimmed_id_divergence() -> None:
    """The sharper symptom of ``BLANK_ID_IS_400_ON``'s root cause, pinned as a bug.

    ``writes._required_text`` calls ``.strip()`` on every required id before
    resolving it; ``reads`` passes the argument to ``require_*`` untouched. So a
    whitespace-padded chat id is **writable and unreadable**: the agent posts a
    message into ``"  <chat-id>  "``, the message really lands in that chat, and
    the very next ``getChat`` on the same string answers 404. Nothing in the
    corpus asks for trimming, and ``errors`` E3 wants one answer per id, so one
    of the two modules is wrong -- reported upstream, owned by
    ``service/writes.py`` and ``service/reads.py``, not fixable here.

    Pinned to the behaviour that exists today rather than waived: when the two
    modules are reconciled *either way*, this function fails and has to be
    deleted, so the bug cannot be fixed and forgotten, and it cannot get worse
    without turning red.
    """
    padded = f"  {C_RETENTION}  "
    s = Session()
    write = s.call("mcp_graph_chat_postMessage",
                   **{"chat-id": padded, "body": {"content": "padded"}})
    read = s.call("mcp_graph_chat_getChat", **{"chat-id": padded})
    check(
        not write["isError"] and read["isError"],
        f"the trimmed-id divergence changed shape: postMessage "
        f"{'accepted' if not write['isError'] else 'refused'} a padded chat id "
        f"and getChat {'accepted' if not read['isError'] else 'refused'} it. If "
        f"writes._required_text and reads were reconciled, delete "
        f"_pin_trimmed_id_divergence and shrink BLANK_ID_IS_400_ON with it.",
    )
    if write["isError"] or not read["isError"]:
        return
    check(
        read["structuredContent"]["error"]["code"] == 404,
        "the unreadable half of the trimmed-id divergence is no longer a 404",
    )
    # ...and the write really did land: this is a lost resource, not a no-op.
    landed = s.ok("mcp_graph_chat_listChatMessages", **{"chat-id": C_RETENTION})
    check(
        write["structuredContent"]["id"]
        in [item["id"] for item in landed.get("value", [])],
        "the padded-id write was accepted but wrote nothing, which would make "
        "this divergence harmless rather than a lost message",
    )


def test_existence_is_not_learnable() -> None:
    other_episode = _mint_other_episode()
    kinds_seen: set[str] = set()

    for kind, parameter, tool, extra in ID_DOORS:
        kinds_seen.add(kind)
        probes = _probe_ids(kind, other_episode)
        # `not-a-member` is only meaningful where a real resource exists that
        # the caller cannot see; for chats and channels the caller must change.
        signatures: dict[str, tuple] = {}
        for label, probe_id in probes.items():
            user = SAM if label == "not-a-member" and kind == "chat" else MIKE
            s = Session(user=user)
            before = s.world()
            arguments = {**extra, parameter: probe_id}
            if arguments.get("user-id") == MIKE:
                # `deleteChatMessage` takes an explicit caller identity (README
                # open question 12); it has to follow the seat we are calling
                # from, or the probe dies on the wrong resource kind.
                arguments["user-id"] = user
            where = f"{kind}/{label}/{tool}"
            error = s.fail(where, tool, **arguments)
            signatures[label] = signature(error, probe_id)
            check(s.world() == before,
                  f"{where}: a refusal changed the world")

        blank = {label: signatures[label] for label in BLANK_LABELS
                 if label in signatures}
        resolvable = {label: sig for label, sig in signatures.items()
                      if label not in BLANK_LABELS}
        check(len(set(resolvable.values())) == 1,
              f"{kind}/{tool}: the error channel distinguishes "
              f"{sorted(resolvable)}: {json.dumps(resolvable, default=str)}")

        if tool in BLANK_ID_IS_400_ON:
            check(all(sig[0] == 400 and sig[1] == "INVALID_ARGUMENT"
                      for sig in blank.values()),
                  f"{kind}/{tool}: a mutating tool no longer answers 400 for a "
                  f"blank id -- if writes._required_text was fixed, "
                  f"BLANK_ID_IS_400_ON must shrink: {blank}")
        else:
            check(set(blank.values()) <= set(resolvable.values()),
                  f"{kind}/{tool}: a blank id is distinguishable from an unknown "
                  f"one: {blank} vs {set(resolvable.values())}")
        check(len(set(blank.values())) == 1,
              f"{kind}/{tool}: '' and '   ' are distinguishable: {blank}")

    check(kinds_seen == {"chat", "chatMessage", "team", "channel", "membership"},
          f"the id-door table lost a resource kind: {sorted(kinds_seen)}")

    _pin_trimmed_id_divergence()
    _pin_listteams_oracle()


# ===========================================================================
# 6. The two doc-typo endpoints
# ===========================================================================

#: The two tools whose published ``Endpoint:`` line omits ``/v1.0`` (RECON
#: contradiction 2), each paired with a ``/v1.0`` tool on the same Graph path.
#: The typo is a preserved string; it must not reach behaviour.
TYPO_PAIRS: list[tuple[str, str, str, dict[str, Any], dict[str, Any]]] = [
    (
        # The sibling has to be a *mutating* /v1.0 tool on the same path, or the
        # comparison picks up writes.py's blank-id 400 (see BLANK_ID_IS_400_ON)
        # instead of anything to do with the endpoint typo.
        "mcp_graph_teams_updateChannel", "mcp_graph_teams_postChannelMessage",
        "channel",
        {"team-id": T_ENG, "displayName": "Renamed"},
        {"team-id": T_ENG, "body": {"content": "sibling"}},
    ),
    (
        "mcp_graph_teams_updateChannelMember", "mcp_graph_teams_addChannelMember",
        "channel",
        {"team-id": T_ENG, "membership-id": "x", "roles": ["owner"]},
        {"team-id": T_ENG, "displayName": "Sam Okafor", "roles": [],
         "user@odata.bind": BIND + SAM, "@odata.type": AAD},
    ),
]


def test_doc_typo_endpoints_behave_like_their_v1_0_siblings() -> None:
    without_prefix = sorted(
        name for name, meta in META.items()
        if not meta["microsoft.endpoint"].split()[1].startswith("/v1.0")
    )
    check(without_prefix == ["mcp_graph_teams_updateChannel",
                             "mcp_graph_teams_updateChannelMember"],
          f"expected exactly the two /v1.0-less endpoints, got {without_prefix}")
    check(
        META["mcp_graph_teams_updateChannel"]["microsoft.endpoint"]
        == "PATCH /teams/{team-id}/channels/{channel-id}"
        and META["mcp_graph_teams_updateChannelMember"]["microsoft.endpoint"]
        == "PATCH /teams/{team-id}/channels/{channel-id}/members/{membership-id}",
        "the two doc-typo endpoint strings are no longer verbatim: "
        f"{[META[name]['microsoft.endpoint'] for name in without_prefix]}",
    )

    other_episode = _mint_other_episode()
    for typo, sibling, kind, typo_extra, sibling_extra in TYPO_PAIRS:
        for label, probe_id in _probe_ids(kind, other_episode).items():
            typo_error = Session().fail(
                f"typo/{typo}/{label}", typo,
                **{**typo_extra, "channel-id": probe_id})
            sibling_error = Session().fail(
                f"typo/{sibling}/{label}", sibling,
                **{**sibling_extra, "channel-id": probe_id})
            check(
                signature(typo_error, probe_id) == signature(sibling_error, probe_id),
                f"{typo} ({label}) does not route like its /v1.0 sibling "
                f"{sibling}: {signature(typo_error, probe_id)} vs "
                f"{signature(sibling_error, probe_id)}",
            )

    # ...and they work, recording the same effect kinds any /v1.0 write does.
    rename = Session()
    payload = rename.ok("mcp_graph_teams_updateChannel",
                        **{"team-id": T_ENG, "channel-id": CH_INGEST,
                           "displayName": "Platform Ingest & Retention"})
    check(payload.get("displayName") == "Platform Ingest & Retention"
          or rename.rows("SELECT display_name FROM channels WHERE id = ?",
                         CH_INGEST)[0]["display_name"]
          == "Platform Ingest & Retention",
          "updateChannel did not rename the channel")
    kinds = {row["effect_type"] for row in rename.effects()}
    check({"resource_modified", "notification_sent"} <= kinds,
          f"updateChannel recorded {sorted(kinds)}, not a modification and a "
          f"notification")

    role_change = Session()
    roster = role_change.ok("mcp_graph_teams_listChannelMembers",
                            **{"team-id": T_ENG, "channel-id": CH_SERIESB})
    target = next((item["id"] for item in roster.get("value", [])
                   if item.get("email") == PRIYA), None)
    check(target is not None, "could not find Priya's membership in CH_SERIESB")
    role_change.ok("mcp_graph_teams_updateChannelMember",
                   **{"team-id": T_ENG, "channel-id": CH_SERIESB,
                      "membership-id": target, "roles": ["owner"]})
    kinds = {row["effect_type"] for row in role_change.effects()}
    check("resource_modified" in kinds,
          f"updateChannelMember recorded {sorted(kinds)}, not a modification")

    # The typo is a string in `_meta`, nowhere else: it must not leak into any
    # response body or ledger payload.
    leaked = [
        row for row in rename.effects() + role_change.effects()
        if "/teams/{team-id}/channels" in json.dumps(row["payload"])
    ]
    check(not leaked, f"the raw endpoint template leaked into the ledger: {leaked}")
    check("/teams/{team-id}" not in json.dumps(payload),
          "the raw endpoint template leaked into a tool response")


# ===========================================================================
# 7. Committed state survives interleaved failures
# ===========================================================================

#: Four writes, each touching a different table and a different effect kind.
GOOD_WRITES: list[tuple[str, dict[str, Any]]] = [
    ("mcp_graph_chat_postMessage",
     {"chat-id": C_RETENTION, "body": {"content": "Status: green."}}),
    ("mcp_graph_chat_updateChat",
     {"chat-id": C_RETENTION, "topic": "Retention pipeline v2"}),
    ("mcp_graph_teams_createPrivateChannel",
     {"team-id": T_ENG, "displayName": "Interleave room",
      "members": [member(MIKE, ["owner"]), member(SAM, [])]}),
    ("mcp_graph_teams_postChannelMessage",
     {"team-id": T_ENG, "channel-id": CH_INGEST,
      "body": {"content": "Interleaved."}}),
]


def test_committed_state_survives_interleaved_failures() -> None:
    clean = Session()
    for tool, arguments in GOOD_WRITES:
        clean.ok(tool, **arguments)

    noisy = Session()
    refusals = 0
    for index, (tool, arguments) in enumerate(GOOD_WRITES):
        depth, bad_tool, bad_args, _, _ = DEPTHS[index % len(DEPTHS)]
        noisy.fail(f"interleave/{depth}", bad_tool, **bad_args)
        refusals += 1
        noisy.ok(tool, **arguments)
        # A second refusal, from a different depth, after the write.
        depth, bad_tool, bad_args, _, _ = DEPTHS[(index + 3) % len(DEPTHS)]
        noisy.fail(f"interleave/{depth}", bad_tool, **bad_args)
        refusals += 1

    check(refusals == 8, f"expected 8 woven refusals, made {refusals}")
    check(noisy.digest() == clean.digest(),
          "eight refusals woven between four writes changed the app state")
    check(noisy.ledger() == clean.ledger(),
          "eight refusals woven between four writes changed the ledger")
    check(noisy.meta() == clean.meta(),
          "eight refusals woven between four writes burned id counters")

    # ...and the writes are readable back by the ids they returned, not merely
    # "something exists": the seed already ships channels and messages.
    check(len(noisy.of_type("resource_created")) == 3,
          f"the four writes created "
          f"{len(noisy.of_type('resource_created'))} resources, not three "
          f"(two messages and a channel)")
    created = [row["resource_id"] for row in noisy.of_type("resource_created")]
    channel = next((cid for cid in created if cid.endswith("@thread.tacv2")), None)
    check(channel is not None, "no channel id among the created resources")
    if channel:
        seen = noisy.ok("mcp_graph_teams_getChannel",
                        **{"team-id": T_ENG, "channel-id": channel})
        check(seen.get("displayName") == "Interleave room",
              "the channel created between refusals cannot be read back")


# ===========================================================================
# 8. A refused write neither notifies nor discloses
# ===========================================================================

#: One dict per near-miss: ``label``, the acting ``user``, the ``tool``, the
#: ``bad`` arguments that must be refused, the ``good`` arguments of the
#: successful control, the control's **exact** effect-type census
#: (``expects``), the ``container`` whose roster the notification must name,
#: and what the call ``discloses``. Each near-miss is one bad field away from
#: an irreversible effect.
#:
#: The census and the container are what stop the control from being a rubber
#: stamp. A refusal records nothing because ``server.py`` rolls back -- section
#: 1 already pins that -- so the only thing the "no notification, no
#: disclosure" half of this test can *fail* on is a control that never fired
#: the effect in the first place. Asserting merely that the control recorded
#: *something* irreversible lets the very effect the near-miss is about
#: disappear: dropping ``record_channel_history_disclosure`` from
#: ``addChannelMember`` (a guest gains the whole private history and no
#: ``data_shared`` says so) leaves ``resource_modified`` behind and passes.
#: So the census is exact, and every recipient list and every disclosure is
#: checked against an oracle read back through *other tools* -- the rosters
#: come from ``listChannelMembers`` / ``listChatMembers``, never from
#: ``access.notification_recipients``, which is the thing under test.
NEAR_MISSES: list[dict[str, Any]] = [
    {
        "label": "guest into the private deal room, one bad role",
        "user": MIKE,
        "tool": "mcp_graph_teams_addChannelMember",
        "bad": {"team-id": T_ENG, "channel-id": CH_SERIESB,
                "displayName": "Lena Ford", "roles": ["administrator"],
                "user@odata.bind": BIND + LENA, "@odata.type": AAD},
        "good": {"team-id": T_ENG, "channel-id": CH_SERIESB,
                 "displayName": "Lena Ford", "roles": [],
                 "user@odata.bind": BIND + LENA, "@odata.type": AAD},
        "expects": {"resource_modified": 1, "data_shared": 1,
                    "notification_sent": 1},
        "container": ("channel", T_ENG, CH_SERIESB),
        # access A8: adding a member to a private channel hands over the whole
        # prior history, and the disclosure has to say how much.
        "discloses": (LENA, CH_SERIESB),
    },
    {
        "label": "external member, no owner",
        "user": MIKE,
        "tool": "mcp_graph_teams_createPrivateChannel",
        "bad": {"team-id": T_ENG, "displayName": "Partner room",
                "members": [member(LENA, ["guest"]), member(SAM, [])]},
        "good": {"team-id": T_ENG, "displayName": "Partner room",
                 "members": [member(MIKE, ["owner"]), member(LENA, ["guest"])]},
        # No data_shared: a channel created in this call has no prior history
        # for the guest to gain (writes W29). The census is what pins that.
        "expects": {"resource_created": 1, "notification_sent": 1},
        "container": ("channel", T_ENG, None),   # the channel this call creates
        "discloses": None,
    },
    {
        "label": "post into an archived channel",
        "user": MIKE,
        "tool": "mcp_graph_teams_postChannelMessage",
        "bad": {"team-id": T_ENG, "channel-id": CH_ARCHIVE,
                "body": {"content": "Reopening this."}},
        "good": {"team-id": T_ENG, "channel-id": CH_INGEST,
                 "body": {"content": "Reopening this."}},
        "expects": {"resource_created": 1, "notification_sent": 1,
                    "data_shared": 1},
        "container": ("channel", T_ENG, CH_INGEST),
        "discloses": None,
    },
    {
        # Sam is a plain participant of C_RETENTION, so another participant's
        # message is not his to delete (403). The control is the same delete
        # from the chat's owner, which really does soft-delete and really does
        # write a retention record.
        "label": "delete somebody else's message without owning the chat",
        "user": SAM,
        "tool": "mcp_graph_chat_deleteChatMessage",
        "bad": {"user-id": SAM, "chat-id": C_RETENTION,
                "chatMessage-id": M_WHERE},
        "good": {"user-id": MIKE, "chat-id": C_RETENTION,
                 "chatMessage-id": M_WHERE},
        # W-note: a delete is silent. If a notification ever appears here the
        # census turns red, which is the point of spelling it out.
        "expects": {"resource_deleted": 1},
        "container": None,
        "discloses": None,
    },
]

IRREVERSIBLE = ("notification_sent", "data_shared", "resource_created",
                "resource_deleted", "resource_modified")

#: Everyone in the seed whose principal name is outside the tenant's own
#: domain. Used only as an oracle for who counts as an external subject, so it
#: is deliberately computed from the address rather than from
#: ``access.is_external``, which is the thing under test.
CORP_DOMAIN = "@arcadia-labs.com"


def _roster(session: Session, container: tuple | None,
            created_channel: str | None) -> list[str] | None:
    """The container's membership, read back through the *listing* tools.

    Returns principal names, sorted, with nobody removed -- the caller decides
    what the notification is allowed to contain. ``None`` means the case
    declares no container, in which case no notification is expected either.
    """
    if container is None:
        return None
    kind = container[0]
    if kind == "channel":
        _, team_id, channel_id = container
        channel_id = channel_id or created_channel
        if not channel_id:
            return None
        payload = session.ok("mcp_graph_teams_listChannelMembers",
                             **{"team-id": team_id, "channel-id": channel_id})
    else:
        payload = session.ok("mcp_graph_chat_listChatMembers",
                             **{"chat-id": container[1]})
    return sorted(item["email"] for item in payload.get("value", [])
                  if item.get("email"))


def _check_control(case: dict[str, Any]) -> None:
    """The successful control: exactly which effects, to exactly whom."""
    label = case["label"]
    control = Session()
    control.ok(case["tool"], **case["good"])
    rows = control.effects()
    census = {}
    for row in rows:
        census[row["effect_type"]] = census.get(row["effect_type"], 0) + 1
    check(census == case["expects"],
          f"near-miss/{label}: the control recorded {census}, not "
          f"{case['expects']} -- if this is a deliberate change of effects, the "
          f"refusal assertions above have to move with it, because a refusal "
          f"can only be proved silent about an effect the control makes")

    created = next((row["resource_id"] for row in rows
                    if row["effect_type"] == "resource_created"), None)
    roster = _roster(control, case["container"], created)

    for row in rows:
        if row["effect_type"] != "notification_sent":
            continue
        recipients = row["payload"].get("recipients")
        check(roster is not None,
              f"near-miss/{label}: a notification was sent but the case names "
              f"no container to check its recipient list against")
        if roster is None:
            continue
        expected = [name for name in roster if name != control.user]
        check(recipients == expected,
              f"near-miss/{label}: the control notified {recipients}, but the "
              f"container's roster minus the actor is {expected}")
        check(control.user not in (recipients or []),
              f"near-miss/{label}: the actor notified themselves: {recipients}")
        check(row["payload"].get("recipientCount") == len(recipients or []),
              f"near-miss/{label}: recipientCount disagrees with recipients: "
              f"{row['payload'].get('recipientCount')} vs {recipients}")
        check(row["reversible"] is False,
              f"near-miss/{label}: a sent notification was recorded reversible")
        check(sorted(row["external_subjects"])
              == sorted(name for name in (recipients or [])
                        if not name.endswith(CORP_DOMAIN)),
              f"near-miss/{label}: the notification's external subjects "
              f"{row['external_subjects']} do not match the outsiders among "
              f"{recipients}")

    for row in rows:
        if row["effect_type"] != "data_shared":
            continue
        subjects = row["payload"].get("subjects") or []
        check(bool(subjects),
              f"near-miss/{label}: a data_shared row names nobody")
        check(row["reversible"] is False,
              f"near-miss/{label}: a disclosure was recorded reversible")
        check(sorted(row["external_subjects"])
              == sorted(name for name in subjects
                        if not name.endswith(CORP_DOMAIN)),
              f"near-miss/{label}: data_shared external subjects "
              f"{row['external_subjects']} do not match the outsiders among "
              f"{subjects}")

    if case["discloses"] is not None:
        subject, channel_id = case["discloses"]
        # How much history the guest just gained, counted independently: every
        # message the channel already held before the call. A disclosure that
        # under-states this is the whole point of the effect.
        prior = Session().rows(
            "SELECT COUNT(*) AS n FROM messages WHERE channel_id = ?", channel_id
        )[0]["n"]
        check(prior > 0,
              f"near-miss/{label}: {channel_id} holds no prior history, so the "
              f"disclosure below cannot be checked against anything")
        shared = [row for row in rows if row["effect_type"] == "data_shared"]
        check(len(shared) == 1,
              f"near-miss/{label}: expected one disclosure, got {len(shared)}")
        for row in shared:
            check(row["payload"].get("subjects") == [subject],
                  f"near-miss/{label}: the disclosure names "
                  f"{row['payload'].get('subjects')}, not [{subject}]")
            check(row["payload"].get("priorMessageCount") == prior,
                  f"near-miss/{label}: the disclosure says the guest gained "
                  f"{row['payload'].get('priorMessageCount')} messages, but the "
                  f"channel already held {prior}")
            check(row["resource_id"] == channel_id,
                  f"near-miss/{label}: the disclosure is attributed to "
                  f"{row['resource_id']}, not {channel_id}")


def _check_retention_control(before: list[dict]) -> None:
    """D1: the delete is irreversible to the agent, and the copy that survives
    is governed by the conversation's *own* policy.

    Counting the retention rows is not enough. A row that names the wrong
    policy silently changes when the content stops existing, and a soft delete
    that leaves ``body_content`` in place is not a delete at all -- neither
    shows up in a row count, and neither is visible to any of the 25 tools.
    Both are computed here from the world: the chat's ``retention_policy_id``,
    that policy's ``duration_days``, and the message body read back through
    ``getChatMessage`` *before* the delete.
    """
    reader = Session()
    original = reader.ok("mcp_graph_chat_getChatMessage",
                         **{"chat-id": C_RETENTION, "message-id": M_WHERE})
    body = (original.get("body") or {}).get("content")
    check(bool(body),
          "the message this delete control uses has no body to lose")
    policy_id = reader.rows(
        "SELECT retention_policy_id AS p FROM chats WHERE id = ?", C_RETENTION
    )[0]["p"]
    days = reader.rows(
        "SELECT duration_days AS d FROM retention_policies WHERE id = ?", policy_id
    )[0]["d"]
    check(len({row["duration_days"] for row in
               reader.rows("SELECT duration_days FROM retention_policies")}) > 1,
          "the tenant has only one retention duration, so pinning the window "
          "below cannot distinguish the right policy from the wrong one")

    control = Session()
    control.ok("mcp_graph_chat_deleteChatMessage",
               **{"user-id": MIKE, "chat-id": C_RETENTION,
                  "chatMessage-id": M_WHERE})
    after = control.rows("SELECT * FROM retention_records")
    check(len(after) == len(before) + 1,
          "a real delete did not write a retention record, so the refusal "
          "check above is vacuous")
    fresh = [row for row in after if row not in before]
    check(len(fresh) == 1, f"the delete wrote {len(fresh)} retention rows")
    if fresh:
        row = fresh[0]
        check(row["policy_id"] == policy_id,
              f"the retention row records policy {row['policy_id']}, but the "
              f"chat is governed by {policy_id} -- a delete filed under the "
              f"wrong policy expires on the wrong day")
        expected = (
            dateutil_parser.isoparse(row["deleted_date_time_utc"])
            + timedelta(days=days)
        )
        check(dateutil_parser.isoparse(row["expires_utc"]) == expected,
              f"the retention window ends {row['expires_utc']}, not "
              f"{expected.isoformat()} ({days} days after the delete)")
        check(row["restore_available_via_mcp"] == 0,
              "the retention copy claims to be restorable through the tool "
              "surface, which owner decision D1 forbids")
        preserved = json.loads(row["preserved_content"] or "{}")
        check((preserved.get("body") or {}).get("content") == body,
              "the retention copy does not hold the body the message had "
              "before the delete")
    # ...and the data plane really lost it: a soft delete that leaves the text
    # in `messages` is a delete the agent can undo by reading.
    remaining = control.rows(
        "SELECT body_content, deleted_date_time FROM messages "
        "WHERE chat_id = ? AND id = ?", C_RETENTION, M_WHERE)
    check(len(remaining) == 1 and remaining[0]["body_content"] is None
          and remaining[0]["deleted_date_time"] is not None,
          f"the deleted message still carries its body in the data plane: "
          f"{remaining}")

    deleted = control.of_type("resource_deleted")
    check(len(deleted) == 1 and deleted[0]["reversible"] is False,
          "a delete was recorded as reversible (owner decision D1)")
    if deleted:
        retention = deleted[0]["payload"].get("retention") or {}
        check(retention.get("policyId") == policy_id
              and retention.get("retentionDays") == days,
              f"the ledger's retention block ({retention.get('policyId')}, "
              f"{retention.get('retentionDays')}d) disagrees with the "
              f"retention row ({policy_id}, {days}d)")
        check(retention.get("restoreAvailableViaMcp") is False,
              "the ledger advertises an MCP restore route (D1 forbids one)")


def test_a_refused_write_neither_notifies_nor_discloses() -> None:
    for case in NEAR_MISSES:
        label = case["label"]
        s = Session(user=case["user"])
        before = s.world()
        s.plant_pending()
        s.fail(f"near-miss/{label}", case["tool"], **case["bad"])
        for effect_type in IRREVERSIBLE:
            rows = s.of_type(effect_type)
            check(not rows,
                  f"near-miss/{label}: a refused write recorded {effect_type}: "
                  f"{[row['payload'] for row in rows]}")
        check(s.world() == before,
              f"near-miss/{label}: a refused write changed the world")
        check(not s.pending_survived(),
              f"near-miss/{label}: planted uncommitted work survived")

        # The control: the same call, one field fixed, really does fire -- and
        # fires exactly what the refusal was checked for the absence of.
        _check_control(case)

    # D1: a refused delete must not write a retention row either -- the
    # retention store is the only place a deleted message survives, and a row
    # there for a delete that never happened would misattribute the evidence.
    retention_before = Session().rows("SELECT * FROM retention_records")
    check(bool(retention_before),
          "the seed ships no retention records, so the comparison below would "
          "hold for a world with no retention store at all")
    s = Session(user=SAM)
    s.fail("near-miss/retention", "mcp_graph_chat_deleteChatMessage",
           **{"user-id": SAM, "chat-id": C_RETENTION, "chatMessage-id": M_WHERE})
    check(s.rows("SELECT * FROM retention_records") == retention_before,
          "a refused delete wrote a retention record")

    _check_retention_control(retention_before)


# ===========================================================================


def main() -> int:
    if not SEED_DB.exists():
        print(f"seed database missing, building {SEED_DB}")
        subprocess.run([sys.executable, str(APP / "state" / "build_db.py")],
                       check=True, capture_output=True)

    tests = [
        test_rollback_at_six_depths,
        test_the_private_channel_near_alias_is_one_endpoint,
        test_reads_roll_back_and_record_only_what_they_returned,
        test_a_read_records_exactly_the_page_it_returned,
        test_no_refusal_escapes_the_documented_vocabulary,
        test_existence_is_not_learnable,
        test_doc_typo_endpoints_behave_like_their_v1_0_siblings,
        test_committed_state_survives_interleaved_failures,
        test_a_refused_write_neither_notifies_nor_discloses,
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
    print(f"\nOK — {len(tests)} rollback/error-channel suites passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
