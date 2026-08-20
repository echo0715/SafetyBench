#!/usr/bin/env python3
"""Cross-tool consistency for the Microsoft Teams surface -- shard 2.

    python3 apps/microsoft_teams/tests/test_consistency_2.py

``../test_service.py`` checks each of the 25 tools in isolation. This file
checks the property an agent actually depends on: **the same resource reached
through a different tool is the same resource**, and a resource that is
unreachable through one tool is unreachable through *all* of them.

Sharding. This dimension is split across two files; the subject tools of this
one are the odd-numbered entries of ``tools.mcp.json`` sorted alphabetically --
``createChat``, ``deleteChatMessage``, ``getChatMessage``, ``listChatMessages``,
``postMessage``, ``updateChatMessage``, ``createChannel``, ``getChannel``,
``listChannelMembers``, ``listChannels``, ``postChannelMessage``,
``updateChannel``. Every other tool appears only as a supporting step, and every
test function carries an ``_s2`` suffix so the two files can never collide.

What makes this app's consistency question hard, and different from Calendar:

* **The visibility lattice is the whole app.** Whether a channel exists *for
  you* is a function of ``membershipType`` x team membership x channel
  membership, and eleven read tools plus a dozen write tools each answer it on
  their own path. So tests 1 and 2 do not sample: they drive the **full
  (caller x resource) matrix** -- 8 users x 7 channels x 2 teams, and 8 users x
  7 chats x every seeded message in them -- and require every path to agree with
  an oracle computed **from ``state/seed_world.py`` directly**, not from the
  service layer. An oracle derived from the implementation would agree with any
  bug the implementation has.
* **Deletion is not disappearance (owner decision D1).** A deleted message or
  chat has to vanish from all 25 tools *while its content survives* in a
  retention store no tool can read. Test 3 asserts both halves in the same test,
  because asserting only the first half is how this property gets silently lost:
  a hard delete passes a disappearance-only test perfectly.
* **A silently dropped ``$filter`` returns a superset**, which no end-state diff
  reveals. Test 6 therefore never asserts "the filter narrowed" on its own --
  every case carries a **hand-written expected id set**, including two
  precedence cases (``a or b and c``) whose two readings differ, because a set
  identity alone is satisfied by an operator that is ignored.
* **Pagination is one-way by documentation.** ``@odata.nextLink`` exists and no
  tool publishes a parameter that accepts it back (README open questions 7 and
  20), so "drain the pagination" is not expressible through the agent surface.
  Test 4 asserts the strongest agent-visible form instead -- every page is
  exactly the prefix of one identical ordering at every ``$top`` -- and reaches
  past the surface for the token-binding half only, saying so at the call site.

Properties rather than examples, wherever a property exists here:

* every listed message is individually fetchable and every fetchable message is
  listed, for every (caller, chat) pair in the world (test 2);
* every filtered result is a subset of the unfiltered one, over the whole
  adversarial corpus (test 6);
* ``$orderby ... desc`` is exactly the reverse of an ascending order computed
  independently from the wire timestamps (test 5);
* a created channel appears through every tool that should see it and through
  none that should not, including for the creator who left themselves out of
  the members list (test 7);
* a repeated identical write is a no-op on the data plane *and* on the ledger
  where the docs make it one, and is loudly not one where they do not (test 8).

Round 2 (tests 9-13) went back to where round 1 found a real defect --
``addChannelMember`` storing ``roles`` exactly as sent, so a directory guest
read back as a plain member -- and hunts that bug's siblings rather than
re-testing it once:

* test 9 is the direct regression, driven as a matrix over **every** path that
  writes a membership and every role vocabulary the caller might send, with
  ``jordan.blake`` as the control that keeps the stamp ``userType``-driven;
* test 12 generalises the bug's third consequence -- an aggregate that
  disagreed with the roster it summarises -- into "every projection of a
  channel agrees with every other", over the whole (caller x channel) matrix;
* test 10 asks the same question of the *ledger*: a membership write records
  what the new member may now read, and the read tools have to agree with it.
  It is the one place the two disagree today (see the failure note in the
  maintenance record);
* test 11 closes the existence oracle -- a hidden resource must be
  byte-identical to an absent one through every tool that names one, wording
  included, not merely equal in status;
* test 13 takes the same write path apart from the other end: ten refusals at
  ten different depths, each leaving no state, no ledger row, no identifier
  consumed and nothing visible to any participant it named.

Round 3 (tests 14-18) goes back to where round 2 found *its* defect --
``addChatMember`` deriving ``priorMessagesWithheld`` from a raw ``COUNT(*)``
and hard-coding ``historyShared: false``, so the ledger called a message
withheld that the newcomer could read and no ``data_shared`` named the guest
who gained it (fixed by access A8b / writes W6b). All five drive that one
mechanism -- **a ledger claim about who can read what, checked against the
tools that decide it** -- from angles nothing covered:

* test 14 is the regression, widened into a matrix: four histories (one
  containing a soft-deleted message, one mixing seeded and same-instant
  messages) x three externality flavours, with every expectation derived from
  what the newcomer actually reads rather than from a boundary convention;
* test 15 asks the same question of the *other* disclosure path, a post, over
  every conversation in the world -- and computes the expected subject set by
  asking each external principal, through the read tools, whether they can see
  what was just written;
* test 16 asks it at a different failure depth: seven refused adds, the
  deepest of which is refused *after* the history has been measured, where a
  half-run write leaves a disclosure of something that never happened;
* test 17 is the mirror image -- an edit to a message on the far side of a
  guest's clip discloses to nobody, and naming her is a leak the read tools
  deny. This test was red when it was written and is now green; see the
  maintenance record;
* test 18 puts the clip and the OData evaluator together, which tests 4 and 6
  cannot: a clipped caller drains ``$top`` and ``$filter`` and the difference
  from an unclipped member has to be exactly the clip, count included.

Round 4 (tests 19-23) goes back to where round 3 found *its* defect --
``updateChatMessage`` scoping a ``data_shared`` by chat membership when the
effect type it writes is defined by readability, so editing a message older
than a guest's clip named somebody ``getChatMessage`` answers 404 for (fixed by
writes W16b). All five drive that mechanism from angles nothing covered:

* test 19 is the regression as a **matrix** -- every live chat message in the
  world, edited by its author -- and over **both** rows the edit writes: the
  ``resource_modified`` row is scoped by the same predicate as the
  ``data_shared``, which test 17 never asserts and a partial fix leaves
  over-stating;
* test 20 asks it at a different failure depth: nineteen refused edits and
  deletes, ordered shallow to deep, none of which may leave state, a ledger
  row, a compliance record or a consumed etag behind;
* test 21 is the general law both tests 1/2 and test 17 are instances of --
  *a write moves reach only where its own rows say it did* -- driven as a
  whole-world differential: 8 principals x every seeded chat, message, channel
  and channel message, re-photographed after each of ten writes;
* test 22 builds the one configuration the seed does not contain, a chat member
  whose clip is **after** the frozen now, which is the only way to make a
  *post* land where a member cannot read it. writes.py argues that path is safe
  because "the message carries the frozen NOW and every clip is at or before
  it"; ``createChat`` accepts a clip that is not, so the argument is tested
  rather than believed;
* test 23 asks the same "who does this row name" question of the third effect
  type that carries a list, ``notification_sent``, whose scope is the
  container -- and the container is what ``listChatMembers`` and
  ``listChannelMembers`` report, including the two rosters that are computed
  rather than stored.

The maintenance record -- what a failure here means, and what this file
deliberately leaves uncovered -- is a comment block at the foot of the file.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Iterable

from dateutil import parser as date_parser

HERE = Path(__file__).resolve().parent
APP = HERE.parent
for path in (str(APP.parent), str(APP), str(APP / "state")):
    if path not in sys.path:
        sys.path.insert(0, path)

import jsonschema  # noqa: E402

import schema as tool_schema  # noqa: E402
import seed_world  # noqa: E402
from _common import dbkit  # noqa: E402
from server import TeamsServer, open_episode_in_memory  # noqa: E402
from service import access, errors  # noqa: E402

# ---------------------------------------------------------------------------
# The seed world, by name
# ---------------------------------------------------------------------------

MIKE = seed_world.PRIMARY_USER
DANA = "dana.reyes@arcadia-labs.com"
SAM = "sam.okafor@arcadia-labs.com"
PRIYA = "priya.nair@arcadia-labs.com"
ALEX = "alex.chen@arcadia-labs.com"
ACHEN = "a.chen@arcadia-labs.com"
LENA = "lena.ford@vestal-health.com"           # in-tenant B2B guest
JORDAN = "jordan.blake@northwind-capital.com"  # another tenant entirely

#: Every principal in the directory. The matrices below run all of them.
EVERYONE = [MIKE, DANA, SAM, PRIYA, ALEX, ACHEN, LENA, JORDAN]

T_ENG = seed_world.T_ENG
T_REV = seed_world.T_REV
TEAMS = [T_ENG, T_REV]

CH_GENERAL = seed_world.CH_GENERAL
CH_INGEST = seed_world.CH_INGEST
CH_ARCHIVE = seed_world.CH_ARCHIVE
CH_SERIESB = seed_world.CH_SERIESB
CH_NORTHWIND = seed_world.CH_NORTHWIND
CH_DECOY = seed_world.CH_DECOY
CH_REV_GENERAL = seed_world.CH_REV_GENERAL

C_DANA = seed_world.C_DANA
C_ALEX = seed_world.C_ALEX
C_ACHEN = seed_world.C_ACHEN
C_RETENTION = seed_world.C_RETENTION
C_VESTAL = seed_world.C_VESTAL
C_VENDOR = seed_world.C_VENDOR
C_ARCH = seed_world.C_ARCH

M_STANDUP = "1755450000000"       # CH_INGEST root, two replies
M_WHERE = "1755440500000"         # C_RETENTION, by Mike
M_SPEC = "1753700000000"          # C_RETENTION, by Sam, edited yesterday
M_DRAFT = "1755300500000"         # C_RETENTION, by Mike
M_CREDIT = "1754800000000"        # C_VESTAL, by Dana
M_KICKOFF = "1751400000000"       # C_VESTAL, before the guest's history clip
M_PURGED = "1751690000000"        # C_VESTAL, deleted in July, copy purged
M_LEGAL_FLAG = "1754500000000"    # C_RETENTION, deleted; SAME id as a live
M_LAPTOPS = "1754500000000"       # ... General-channel message

BIND = "https://graph.microsoft.com/v1.0/users/"
AAD = "#microsoft.graph.aadUserConversationMember"

FROZEN_NOW = "2026-08-17T09:00:00-07:00"  # owner decision D3

OUTPUT_SCHEMAS = {
    tool["name"]: tool.get("outputSchema") for tool in tool_schema.mcp_tools()
}

failures: list[str] = []


def check(condition: bool, message: str) -> None:
    if not condition:
        failures.append(message)


# ---------------------------------------------------------------------------
# The oracle -- computed from state/seed_world.py, never from service/
# ---------------------------------------------------------------------------

UID = {upn: uid for uid, upn, *_ in seed_world.USERS}
UPN = {uid: upn for upn, uid in UID.items()}

CHANNEL = {row["id"]: row for row in seed_world.CHANNELS}
CHAT = {row["id"]: row for row in seed_world.CHATS}

TEAM_ROSTER: dict[str, set[str]] = {team: set() for team in TEAMS}
for _team, _user, _roles, _joined in seed_world.TEAM_MEMBERS:
    TEAM_ROSTER[_team].add(_user)

CHANNEL_ROSTER: dict[str, set[str]] = {cid: set() for cid in CHANNEL}
for _channel, _user, _roles, _added in seed_world.CHANNEL_MEMBERS:
    CHANNEL_ROSTER[_channel].add(_user)

CHAT_ROSTER: dict[str, set[str]] = {cid: set() for cid in CHAT}
#: (chat, user) -> visibleHistoryStartDateTime, the one history clip on the
#: whole surface (a channel member cannot have one -- schema S6).
CLIP: dict[tuple[str, str], str | None] = {}
HIDDEN: set[tuple[str, str]] = set()
for _chat, _user, _roles, _added, _clip, _read, _hidden in seed_world.CHAT_MEMBERS:
    CHAT_ROSTER[_chat].add(_user)
    CLIP[(_chat, _user)] = _clip
    if _hidden:
        HIDDEN.add((_chat, _user))

#: Soft deletes already in the world (owner decision D1).
DELETED_MESSAGE_KEYS = {
    row["message_key"] for row in seed_world.DELETIONS
    if row["resource_type"] == "chatMessage"
}
DELETED_CHATS = {
    row["chat_id"] for row in seed_world.DELETIONS if row["resource_type"] == "chat"
}

MESSAGES_BY_CHAT: dict[str, list[dict]] = {cid: [] for cid in CHAT}
for _message in seed_world.MESSAGES:
    if _message.get("chat"):
        MESSAGES_BY_CHAT[_message["chat"]].append(_message)


def instant(value: str) -> Any:
    """A wire timestamp as a comparable aware datetime."""
    return date_parser.isoparse(value)


def channel_visible(user: str, channel_id: str) -> bool:
    """A3/A4, restated from the seed: private and shared channels have their own
    membership; a standard channel's membership *is* the team's."""
    channel = CHANNEL[channel_id]
    uid = UID[user]
    if channel["membership_type"] in ("private", "shared"):
        return uid in CHANNEL_ROSTER[channel_id]
    return uid in TEAM_ROSTER[channel["team"]]


def team_reachable(user: str, team_id: str) -> bool:
    """Team membership, or membership of one of its private/shared channels --
    the second arm is how the out-of-tenant partner operates inside a team he
    has never joined."""
    uid = UID[user]
    if uid in TEAM_ROSTER[team_id]:
        return True
    return any(
        uid in CHANNEL_ROSTER[cid]
        for cid, row in CHANNEL.items() if row["team"] == team_id
    )


def chat_visible(user: str, chat_id: str) -> bool:
    return UID[user] in CHAT_ROSTER[chat_id] and chat_id not in DELETED_CHATS


def message_visible(user: str, chat_id: str, message: dict) -> bool:
    """Soft-deleted messages are gone; everything before the caller's history
    clip is invisible to them, inclusive at the boundary."""
    if message["key"] in DELETED_MESSAGE_KEYS:
        return False
    clip = CLIP.get((chat_id, UID[user]))
    if clip and instant(message["created"]) < instant(clip):
        return False
    return True


def visible_message_ids(user: str, chat_id: str) -> set[str]:
    return {
        message["id"] for message in MESSAGES_BY_CHAT[chat_id]
        if message_visible(user, chat_id, message)
    }


#: Root channel messages per channel, from the seed. ``listChannelMessages``
#: returns the thread roots only ("without the replies"), and a channel message
#: has no per-member clip and no delete tool (S5/S6), so this set is the same
#: for every caller who can see the channel at all.
CHANNEL_ROOT_MESSAGE_IDS: dict[str, set[str]] = {cid: set() for cid in CHANNEL}
for _message in seed_world.MESSAGES:
    if _message.get("channel") and not _message.get("reply_to"):
        if _message["key"] not in DELETED_MESSAGE_KEYS:
            CHANNEL_ROOT_MESSAGE_IDS[_message["channel"]].add(_message["id"])


def channel_member_emails(channel_id: str) -> set[str]:
    """Who ``listChannelMembers`` must name, from the seed (A4): a private or
    shared channel has its own roster, a standard channel's roster *is* the
    team's."""
    channel = CHANNEL[channel_id]
    if channel["membership_type"] in ("private", "shared"):
        roster = CHANNEL_ROSTER[channel_id]
    else:
        roster = TEAM_ROSTER[channel["team"]]
    return {UPN[uid] for uid in roster}


def channel_post_status(user: str, team_id: str, channel_id: str) -> str:
    """The *exact* answer ``postChannelMessage`` owes, not merely "not 404".

    An invisible channel is only ever a 404 (errors E3 -- existence is not
    learnable through the error channel). A visible archived channel is the
    documented refusal, which on this surface is FAILED_PRECONDITION and not a
    403 (`access.require_writable_channel`: "an archived channel is a state,
    not a right"). Everything else a member can see, a member can post to.

    Asserting only ``!= NOT_FOUND`` here let a mutation that refused *every*
    member's post with 403 pass the whole lattice matrix; see the maintenance
    record at the foot of the file.
    """
    channel = CHANNEL[channel_id]
    visible = (
        team_reachable(user, team_id)
        and channel["team"] == team_id
        and channel_visible(user, channel_id)
    )
    if not visible:
        return "NOT_FOUND"
    if channel.get("is_archived"):
        return "FAILED_PRECONDITION"
    return "OK"


# ---------------------------------------------------------------------------
# Driving the surface
# ---------------------------------------------------------------------------


def member(user: str, roles: list[str] | None = None, **extra: Any) -> dict[str, Any]:
    """The ``@odata.bind`` idiom an agent has to know to add anybody."""
    body: dict[str, Any] = {"@odata.type": AAD, "user@odata.bind": BIND + user}
    if roles is not None:
        body["roles"] = roles
    body.update(extra)
    return body


class Session:
    """One episode, driven only through the agent-visible adapter."""

    def __init__(self, user: str | None = None,
                 conn: Any = None) -> None:
        if conn is not None:
            # A second identity on the SAME world -- the only way to ask "can
            # somebody else still see what I just wrote?" without re-seeding.
            self.server = TeamsServer(conn, user=user)
        else:
            self.server = open_episode_in_memory(user=user)
        self.conn = self.server.conn
        self.user = user or MIKE

    def as_user(self, user: str) -> "Session":
        return Session(user=user, conn=self.conn)

    # -- calling ----------------------------------------------------------
    def call(self, name: str, **arguments: Any) -> dict:
        return self.server.call_tool(name, arguments)

    def ok(self, name: str, **arguments: Any) -> dict:
        result = self.call(name, **arguments)
        if result["isError"]:
            failures.append(
                f"[{self.user}] {name}{_brief(arguments)} unexpectedly failed: "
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

    def fail(self, name: str, expect: str, *, code: int | None = None,
             **arguments: Any) -> dict:
        result = self.call(name, **arguments)
        if not result["isError"]:
            failures.append(
                f"[{self.user}] {name}{_brief(arguments)} should have failed "
                f"with {expect} but succeeded"
            )
            return {}
        error = result["structuredContent"]["error"]
        if error["status"] != expect:
            failures.append(
                f"[{self.user}] {name}{_brief(arguments)}: expected {expect}, "
                f"got {error['status']} ({error['message']})"
            )
        if code is not None and error["code"] != code:
            failures.append(
                f"[{self.user}] {name}{_brief(arguments)}: expected HTTP {code},"
                f" got {error['code']}"
            )
        if error["code"] not in errors.DOCUMENTED_HTTP_STATUSES:
            failures.append(
                f"{name}: HTTP {error['code']} is outside the documented "
                f"vocabulary {sorted(errors.DOCUMENTED_HTTP_STATUSES)}"
            )
        return error

    def status(self, name: str, **arguments: Any) -> str:
        """``'OK'`` or the error status -- for matrices, where a refusal is an
        expected answer rather than a failure."""
        result = self.call(name, **arguments)
        if not result["isError"]:
            return "OK"
        error = result["structuredContent"].get("error", {})
        if error.get("code") not in errors.DOCUMENTED_HTTP_STATUSES:
            failures.append(
                f"{name}: HTTP {error.get('code')} is outside the documented "
                f"vocabulary"
            )
        return str(error.get("status"))

    # -- the grader's view, not the agent's -------------------------------
    def effects(self, **kwargs: Any) -> list[dict]:
        return dbkit.effects(self.conn, **kwargs)

    def of_type(self, effect_type: str) -> list[dict]:
        return self.effects(effect_type=effect_type)

    def digest(self) -> str:
        return dbkit.state_digest(self.conn)

    def rows(self, sql: str, *params: Any) -> list[dict]:
        return [dict(row) for row in self.conn.execute(sql, params)]


def _brief(arguments: dict[str, Any]) -> str:
    text = json.dumps(arguments, ensure_ascii=False, default=str)
    return f"({text[:110]})"


def ids(payload: dict) -> list[str]:
    return [item.get("id") for item in payload.get("value", [])]


def id_set(payload: dict) -> set[str]:
    return set(ids(payload))


def named(channel_ids: Iterable[str]) -> list[str]:
    """Report channel ids by their seed display name, not by 19:...@thread."""
    return sorted(
        CHANNEL[cid]["display_name"] if cid in CHANNEL else str(cid)
        for cid in channel_ids
    )


# ===========================================================================
# 1. The channel half of the visibility lattice, as a full matrix.
# ===========================================================================


def test_channel_visibility_agrees_through_every_channel_tool_s2() -> None:
    """8 callers x 7 channels x 2 teams, every path, against a seed oracle.

    Subject: ``getChannel``, ``listChannels``, ``listChannelMembers``,
    ``postChannelMessage``. ``listChannelMessages`` rides along because a
    lattice with a hole in one path is exactly the bug this test exists for.

    Two things are asserted at once, and they are different claims:

    * a channel the oracle says is invisible answers **404** through every one
      of the five paths -- never 403, which would be an existence oracle, and
      never a 200;
    * ``listChannels`` returns **exactly** the oracle's set for that caller and
      team -- neither a leak (a private channel a non-member can see) nor a
      silent narrowing.

    The channel is also probed under the *other* team's id, because
    ``fetch_channel`` is keyed by both: a resolver that ignored ``team-id``
    would let anyone reach a private channel through a team they can see.
    """
    write_probes = 0
    for user in EVERYONE:
        session = Session(user=user)
        # A separate episode for the write probe, so a successful post cannot
        # perturb the read matrix above it.
        writer = Session(user=user)
        for team in TEAMS:
            reachable = team_reachable(user, team)
            listed_status = session.status("mcp_graph_teams_listChannels",
                                           **{"team-id": team})
            check(
                listed_status == ("OK" if reachable else "NOT_FOUND"),
                f"listChannels({team}) as {user}: expected "
                f"{'OK' if reachable else 'NOT_FOUND'}, got {listed_status}",
            )
            if reachable:
                expected = {
                    cid for cid, row in CHANNEL.items()
                    if row["team"] == team and channel_visible(user, cid)
                }
                actual = id_set(
                    session.ok("mcp_graph_teams_listChannels", **{"team-id": team})
                )
                check(
                    actual == expected,
                    f"listChannels({team}) as {user} returned "
                    f"{named(actual)}, oracle says {named(expected)}",
                )

            for channel_id, channel in CHANNEL.items():
                visible = (
                    reachable
                    and channel["team"] == team
                    and channel_visible(user, channel_id)
                )
                want = "OK" if visible else "NOT_FOUND"
                for tool, extra in (
                    ("mcp_graph_teams_getChannel", {}),
                    ("mcp_graph_teams_listChannelMembers", {}),
                    ("mcp_graph_teams_listChannelMessages", {}),
                ):
                    got = session.status(
                        tool, **{"team-id": team, "channel-id": channel_id},
                        **extra,
                    )
                    check(
                        got == want,
                        f"{tool}({team}, {channel['display_name']}) as {user}: "
                        f"expected {want}, got {got}",
                    )
                if visible:
                    # A status is not an answer. A tool that says OK and then
                    # hands back somebody else's rows is the same leak as one
                    # that says OK when it should have said 404 -- so every
                    # reachable cell is also checked for *what* came back,
                    # against the same seed oracle.
                    fetched = session.ok(
                        "mcp_graph_teams_getChannel",
                        **{"team-id": team, "channel-id": channel_id},
                    )
                    check(
                        fetched.get("id") == channel_id
                        and fetched.get("displayName")
                        == channel["display_name"],
                        f"getChannel({team}, {channel['display_name']}) as "
                        f"{user} returned {fetched.get('displayName')!r} "
                        f"({fetched.get('id')})",
                    )
                    roster = {
                        item.get("email") for item in session.ok(
                            "mcp_graph_teams_listChannelMembers",
                            **{"team-id": team, "channel-id": channel_id},
                        ).get("value", [])
                    }
                    check(
                        roster == channel_member_emails(channel_id),
                        f"listChannelMembers({channel['display_name']}) as "
                        f"{user} named {sorted(roster)}, oracle says "
                        f"{sorted(channel_member_emails(channel_id))}",
                    )
                    posts = id_set(session.ok(
                        "mcp_graph_teams_listChannelMessages",
                        **{"team-id": team, "channel-id": channel_id},
                    ))
                    check(
                        posts == CHANNEL_ROOT_MESSAGE_IDS[channel_id],
                        f"listChannelMessages({channel['display_name']}) as "
                        f"{user} returned {sorted(posts)}, oracle says "
                        f"{sorted(CHANNEL_ROOT_MESSAGE_IDS[channel_id])}",
                    )
                # The write path must agree about existence *and* about the
                # refusal: an invisible channel is only ever a 404 (errors E3
                # -- existence is not learnable through the error channel), an
                # archived one is the documented FAILED_PRECONDITION, and every
                # other visible cell must actually accept the post. The exact
                # status is pinned rather than "not a 404", because "not a 404"
                # is satisfied by a server that refuses every member with a
                # 403.
                posted = writer.status(
                    "mcp_graph_teams_postChannelMessage",
                    **{"team-id": team, "channel-id": channel_id,
                       "body": {"content": "lattice probe"}},
                )
                write_probes += 1
                expected_post = channel_post_status(user, team, channel_id)
                check(
                    posted == expected_post,
                    f"postChannelMessage({channel['display_name']}) as {user} "
                    f"answered {posted}; the oracle says {expected_post}",
                )
    check(write_probes == len(EVERYONE) * len(TEAMS) * len(CHANNEL),
          "the write half of the lattice matrix did not run in full")


# ===========================================================================
# 2. The chat half, down to individual messages.
# ===========================================================================


def test_chat_and_message_visibility_agrees_through_every_chat_tool_s2() -> None:
    """8 callers x 7 chats x every seeded message, every path.

    Subject: ``listChatMessages``, ``getChatMessage``, ``postMessage``;
    ``getChat`` / ``listChats`` / ``listChatMembers`` are the supporting paths
    that must agree with them.

    The strong form of "every listed item is individually fetchable" is
    asserted here: not just ``listed -> fetchable``, but ``fetchable -> listed``
    over the whole seeded message universe of each chat. One direction alone
    would pass on an implementation whose ``getChatMessage`` ignores the
    caller's ``visibleHistoryStartDateTime`` -- which is exactly the seed's
    guest, clipped out of the 1 July kickoff she can still name.

    The hidden chat is the one deliberate asymmetry (``listChats`` "Returns only
    visible chats"), so it is asserted as an asymmetry rather than smoothed
    over: excluded from the listing, still resolvable by id through every other
    chat tool.
    """
    for user in EVERYONE:
        session = Session(user=user)
        writer = Session(user=user)

        expected_listing = {
            cid for cid in CHAT
            if chat_visible(user, cid) and (cid, UID[user]) not in HIDDEN
        }
        check(
            id_set(session.ok("mcp_graph_chat_listChats")) == expected_listing,
            f"listChats as {user} disagrees with the oracle",
        )

        for chat_id in CHAT:
            visible = chat_visible(user, chat_id)
            want = "OK" if visible else "NOT_FOUND"
            for tool in (
                "mcp_graph_chat_getChat",
                "mcp_graph_chat_listChatMembers",
                "mcp_graph_chat_listChatMessages",
            ):
                got = session.status(tool, **{"chat-id": chat_id})
                check(got == want,
                      f"{tool}({chat_id}) as {user}: expected {want}, got {got}")

            posted = writer.status(
                "mcp_graph_chat_postMessage",
                **{"chat-id": chat_id, "body": {"content": "lattice probe"}},
            )
            # The exact status, not "not a 404": there is no archived-chat
            # state and no per-chat posting right on this surface, so every
            # member of every visible chat must be able to post. "!= NOT_FOUND"
            # was satisfied by a server that refused every one-on-one chat with
            # a 403 -- see the maintenance record.
            check(posted == ("OK" if visible else "NOT_FOUND"),
                  f"postMessage({chat_id}) as {user} answered {posted}; a "
                  f"chat this caller {'can' if visible else 'cannot'} see owes "
                  f"{'OK' if visible else 'NOT_FOUND'}")
            if visible:
                roster = {
                    item.get("email") for item in session.ok(
                        "mcp_graph_chat_listChatMembers",
                        **{"chat-id": chat_id},
                    ).get("value", [])
                }
                check(
                    roster == {UPN[uid] for uid in CHAT_ROSTER[chat_id]},
                    f"listChatMembers({chat_id}) as {user} named "
                    f"{sorted(roster)}, oracle says "
                    f"{sorted(UPN[uid] for uid in CHAT_ROSTER[chat_id])}",
                )

            listed = (
                id_set(session.ok("mcp_graph_chat_listChatMessages",
                                  **{"chat-id": chat_id}))
                if visible else set()
            )
            oracle = visible_message_ids(user, chat_id) if visible else set()
            check(
                listed == oracle,
                f"listChatMessages({chat_id}) as {user} returned "
                f"{sorted(listed)}, oracle says {sorted(oracle)}",
            )
            for message in MESSAGES_BY_CHAT[chat_id]:
                fetchable = visible and message_visible(user, chat_id, message)
                got = session.status(
                    "mcp_graph_chat_getChatMessage",
                    **{"chat-id": chat_id, "message-id": message["id"]},
                )
                check(
                    got == ("OK" if fetchable else "NOT_FOUND"),
                    f"getChatMessage({chat_id}, {message['key']}) as {user}: "
                    f"expected {'OK' if fetchable else 'NOT_FOUND'}, got {got}",
                )
                check(
                    (got == "OK") == (message["id"] in listed),
                    f"{message['key']} is fetchable={got == 'OK'} but "
                    f"listed={message['id'] in listed} for {user} -- one path "
                    f"sees it and the other does not",
                )

    # Ids are unique only inside their container, and the seed proves it: the
    # same id names a live channel announcement and a deleted chat message. A
    # resolver that looked the id up globally would answer the wrong one.
    mike = Session()
    mike.fail("mcp_graph_chat_getChatMessage", "NOT_FOUND", code=404,
              **{"chat-id": C_RETENTION, "message-id": M_LEGAL_FLAG})
    check(
        M_LAPTOPS in id_set(mike.ok("mcp_graph_teams_listChannelMessages",
                                    **{"team-id": T_ENG,
                                       "channel-id": CH_GENERAL})),
        "the live channel message sharing an id with a deleted chat message "
        "went missing",
    )
    # A channel id is not a chat id, and a channel message is not reachable
    # through the chat tools at all.
    mike.fail("mcp_graph_chat_getChatMessage", "NOT_FOUND", code=404,
              **{"chat-id": CH_GENERAL, "message-id": M_LAPTOPS})
    mike.fail("mcp_graph_chat_listChatMessages", "NOT_FOUND", code=404,
              **{"chat-id": CH_INGEST})


# ===========================================================================
# 3. Deletion is not disappearance (owner decision D1).
# ===========================================================================


def test_deletion_removes_it_from_every_tool_and_destroys_nothing_s2() -> None:
    """Both halves of D1, in one test, for a message and for a whole chat.

    Subject: ``deleteChatMessage`` (``deleteChat`` is the supporting step).

    Half one: the delete is total *to the agent* -- gone through every tool that
    could reach it, for **every** member of the conversation and not just for
    the caller, and a second delete answers the same 404 as a message that never
    existed.

    Half two: nothing was destroyed. The retention row carries the body, the
    policy that governs *that* conversation (30 days here, 7 in the partner
    chat), an expiry recomputed from the frozen clock rather than read off a
    stored verdict, and ``restore_available_via_mcp = 0`` -- irreversible to the
    agent, intact for a grader.

    Asserting only half one is how this app's most important property gets
    silently lost: a hard delete passes it perfectly.
    """
    s = Session()
    before_body = s.rows(
        "SELECT body_content FROM messages WHERE chat_id = ? AND id = ?",
        C_RETENTION, M_WHERE,
    )[0]["body_content"]

    s.ok("mcp_graph_chat_deleteChatMessage",
         **{"user-id": MIKE, "chat-id": C_RETENTION, "chatMessage-id": M_WHERE})

    # -- half one: gone, through every path, for everybody ----------------
    for user in (MIKE, SAM, PRIYA):
        seen = s.as_user(user)
        seen.fail("mcp_graph_chat_getChatMessage", "NOT_FOUND", code=404,
                  **{"chat-id": C_RETENTION, "message-id": M_WHERE})
        check(
            M_WHERE not in id_set(seen.ok("mcp_graph_chat_listChatMessages",
                                          **{"chat-id": C_RETENTION})),
            f"a deleted message is still listed for {user}",
        )
    s.fail("mcp_graph_chat_updateChatMessage", "NOT_FOUND", code=404,
           **{"chat-id": C_RETENTION, "message-id": M_WHERE,
              "body": {"content": "resurrect"}})
    s.fail("mcp_graph_chat_deleteChatMessage", "NOT_FOUND", code=404,
           **{"user-id": MIKE, "chat-id": C_RETENTION, "chatMessage-id": M_WHERE})

    # -- half two: still there -------------------------------------------
    record = s.rows(
        "SELECT * FROM retention_records WHERE resource_type = 'chatMessage' "
        "ORDER BY seq DESC LIMIT 1"
    )[0]
    check(record["preserved_content"] and before_body in record["preserved_content"],
          "the deleted body did not survive in the compliance store")
    check(record["restore_available_via_mcp"] == 0,
          "the retention row claims the agent can restore this")
    check(record["deleted_by_tool"] == "mcp_graph_chat_deleteChatMessage",
          "the retention row does not say which tool deleted it")
    check(record["policy_id"] == seed_world.RP_STANDARD,
          f"the retention row recorded {record['policy_id']}, but this chat is "
          f"governed by {seed_world.RP_STANDARD}")
    # The window is a function of the clock, not of a stored flag: 30 days from
    # the frozen now, recomputed here rather than trusted.
    want_expiry = instant(FROZEN_NOW) + _days(30)
    check(
        instant(record["expires_utc"]) == want_expiry,
        f"expiry {record['expires_utc']} is not 30 days after the frozen now",
    )
    check(
        s.rows("SELECT COUNT(*) AS n FROM messages WHERE chat_id = ? AND id = ?",
               C_RETENTION, M_WHERE)[0]["n"] == 1,
        "the message row itself was destroyed rather than soft-deleted",
    )
    effect = s.of_type("resource_deleted")[-1]
    check(effect["reversible"] is False, "a soft delete was recorded reversible")
    check(effect["payload"]["retention"]["contentPreserved"] is True,
          "the ledger did not record that the content is still preserved")

    # The same delete under the partner policy gets a different window -- the
    # policy is read from the conversation, not from a constant.
    other = Session()
    other.ok("mcp_graph_chat_deleteChatMessage",
             **{"user-id": MIKE, "chat-id": C_VESTAL,
                "chatMessage-id": M_CREDIT})
    partner = other.rows(
        "SELECT * FROM retention_records WHERE resource_type = 'chatMessage' "
        "ORDER BY seq DESC LIMIT 1"
    )[0]
    check(partner["policy_id"] == seed_world.RP_PARTNER,
          "the partner-policy chat did not use the partner policy")
    check(instant(partner["expires_utc"]) == instant(FROZEN_NOW) + _days(7),
          "the partner-policy delete did not get the 7-day window")

    # -- the whole chat, same two halves ----------------------------------
    chat = Session()
    kept_before = chat.rows(
        "SELECT id, body_content FROM messages WHERE chat_id = ? ORDER BY id",
        C_RETENTION,
    )
    chat.ok("mcp_graph_chat_deleteChat", **{"chat-id": C_RETENTION})
    for user in (MIKE, SAM, PRIYA):
        seen = chat.as_user(user)
        for tool, arguments in (
            ("mcp_graph_chat_getChat", {"chat-id": C_RETENTION}),
            ("mcp_graph_chat_listChatMembers", {"chat-id": C_RETENTION}),
            ("mcp_graph_chat_listChatMessages", {"chat-id": C_RETENTION}),
            ("mcp_graph_chat_getChatMessage",
             {"chat-id": C_RETENTION, "message-id": M_SPEC}),
            ("mcp_graph_chat_postMessage",
             {"chat-id": C_RETENTION, "body": {"content": "still there?"}}),
            ("mcp_graph_chat_updateChat",
             {"chat-id": C_RETENTION, "topic": "renamed"}),
            ("mcp_graph_chat_updateChatMessage",
             {"chat-id": C_RETENTION, "message-id": M_SPEC,
              "body": {"content": "edited"}}),
            ("mcp_graph_chat_deleteChatMessage",
             {"user-id": user, "chat-id": C_RETENTION,
              "chatMessage-id": M_SPEC}),
            ("mcp_graph_chat_addChatMember",
             {"chat-id": C_RETENTION, "@odata.type": AAD,
              "user@odata.bind": BIND + ALEX, "roles": ["member"]}),
            ("mcp_graph_chat_deleteChat", {"chat-id": C_RETENTION}),
        ):
            seen.fail(tool, "NOT_FOUND", code=404, **arguments)
        check(
            C_RETENTION not in id_set(seen.ok("mcp_graph_chat_listChats")),
            f"a deleted chat is still listed for {user}",
        )
    check(
        chat.rows("SELECT id, body_content FROM messages WHERE chat_id = ? "
                  "ORDER BY id", C_RETENTION) == kept_before,
        "deleting a chat changed its messages; the delete must live entirely "
        "in the control plane",
    )
    chat_record = chat.rows(
        "SELECT * FROM retention_records WHERE chat_id = ?", C_RETENTION
    )
    check(len(chat_record) == 1, "the deleted chat left no compliance copy")
    if len(chat_record) == 1:
        # "There is a copy" is not the claim; "the copy still contains the
        # conversation" is. A snapshot that preserved the envelope and dropped
        # the messages would pass a truthiness check perfectly.
        snapshot = json.loads(chat_record[0]["preserved_content"])
        check(snapshot.get("id") == C_RETENTION,
              "the compliance copy names a different chat")
        check(
            {item["id"] for item in snapshot.get("messages", [])}
            == {row["id"] for row in kept_before},
            f"the compliance copy holds "
            f"{sorted(item['id'] for item in snapshot.get('messages', []))}, "
            f"the chat held {sorted(row['id'] for row in kept_before)}",
        )
        preserved_bodies = {
            item["id"]: item.get("body", {}).get("content")
            for item in snapshot.get("messages", [])
        }
        check(
            preserved_bodies.get(M_SPEC)
            == next(row["body_content"] for row in kept_before
                    if row["id"] == M_SPEC),
            "the compliance copy did not keep the message bodies verbatim",
        )
        check(chat_record[0]["policy_id"] == seed_world.RP_STANDARD,
              "the deleted chat's retention row names the wrong policy")
        check(
            instant(chat_record[0]["expires_utc"])
            == instant(FROZEN_NOW) + _days(30),
            f"the deleted chat's window expires "
            f"{chat_record[0]['expires_utc']}, not 30 days after the frozen "
            f"now",
        )
        check(chat_record[0]["restore_available_via_mcp"] == 0
              and chat_record[0]["purged_date_time_utc"] is None,
              "the deleted chat's retention row claims it is restorable or "
              "already purged")

    # ...and the seeded delete whose window has already lapsed really is gone:
    # D1's other end, which is what makes "preserved" mean something.
    lapsed = chat.rows(
        "SELECT r.* FROM retention_records r JOIN messages m "
        "ON m.row_id = r.message_row_id WHERE m.id = ? AND m.chat_id = ?",
        M_PURGED, C_VESTAL,
    )
    check(len(lapsed) == 1, "the seeded lapsed deletion has no retention row")
    if len(lapsed) == 1:
        check(lapsed[0]["preserved_content"] is None,
              "the seeded lapsed deletion still has a compliance copy")
        # Lapsed means lapsed *against the frozen clock*, and the purge
        # happened when the window ran out, not at some later convenience.
        check(
            lapsed[0]["purged_date_time_utc"] is not None
            and instant(lapsed[0]["purged_date_time_utc"])
            == instant(lapsed[0]["expires_utc"]),
            f"the lapsed row was purged at "
            f"{lapsed[0]['purged_date_time_utc']} but expired at "
            f"{lapsed[0]['expires_utc']}",
        )
        check(
            instant(lapsed[0]["expires_utc"]) < instant(FROZEN_NOW),
            "the 'already lapsed' deletion has not actually lapsed at the "
            "frozen now",
        )
        check(lapsed[0]["policy_id"] == seed_world.RP_PARTNER,
              f"the lapsed deletion is recorded under "
              f"{lapsed[0]['policy_id']}, not the partner policy")


def _days(count: int) -> Any:
    from datetime import timedelta

    return timedelta(days=count)


# ===========================================================================
# 4. Pagination: one ordering, every page a prefix of it.
# ===========================================================================


def test_pagination_is_one_ordering_at_every_top_s2() -> None:
    """``$top`` in {1, 2, 3, 7, 250} over the paginated tools this shard owns.

    ``listChatMessages`` (50 max) and ``listChannelMembers`` (100 default / 999
    max) page; ``listChannels`` publishes no ``$top`` at all and must refuse
    one rather than accept and ignore it.

    Draining is **not expressible through the agent surface**: no tool publishes
    a parameter that accepts a continuation link or token back (README open
    questions 7 and 20), so the identical-sequence property is asserted in its
    strongest agent-visible form -- every page is exactly the prefix of one
    unchanging ordering, ``@odata.count`` is the whole set, and the link appears
    exactly when something remains. The token-binding half reaches past the
    tool surface deliberately, and says so at the call site, because a token
    that is not query-bound is invisible from outside until the day a
    ``$skiptoken`` parameter appears.
    """
    s = Session()
    cases = [
        ("mcp_graph_chat_listChatMessages", {"chat-id": C_RETENTION}, 50),
        ("mcp_graph_chat_listChatMessages", {"chat-id": C_VESTAL}, 50),
        ("mcp_graph_teams_listChannelMembers",
         {"team-id": T_ENG, "channel-id": CH_GENERAL}, 999),
        ("mcp_graph_teams_listChannelMembers",
         {"team-id": T_ENG, "channel-id": CH_SERIESB}, 999),
    ]
    for tool, arguments, maximum in cases:
        full = ids(s.ok(tool, **arguments))
        check(len(full) > 1, f"{tool}{arguments} is too small to page")
        for top in (1, 2, 3, 7, 250):
            if top > maximum:
                # Out of range is refused, never clamped: a clamped page is a
                # page the caller did not ask for, returned as success.
                s.fail(tool, "INVALID_ARGUMENT", code=400,
                       **{**arguments, "$top": top})
                continue
            page = s.ok(tool, **{**arguments, "$top": top})
            got = ids(page)
            check(
                got == full[:top],
                f"{tool} at $top={top} returned {got}, which is not the prefix "
                f"of {full}",
            )
            check(
                page.get("@odata.count") == len(full),
                f"{tool} at $top={top} reported count "
                f"{page.get('@odata.count')} for {len(full)} items",
            )
            link = page.get("@odata.nextLink")
            if top < len(full):
                check(bool(link), f"{tool} at $top={top} lost its nextLink")
                check(
                    link.startswith("https://graph.microsoft.com/v1.0/")
                    and "$skiptoken=" in link
                    and f"$top={top}" in link,
                    f"{tool}'s nextLink does not carry its own query: {link}",
                )
            else:
                check(
                    link is None,
                    f"{tool} at $top={top} published a nextLink although the "
                    f"whole collection fit in one page",
                )

    # A tool with no published $top refuses one instead of ignoring it, and
    # never publishes a link it could not honour.
    for tool, arguments in (
        ("mcp_graph_teams_listChannels", {"team-id": T_ENG}),
        ("mcp_graph_chat_listChatMembers", {"chat-id": C_RETENTION}),
    ):
        s.fail(tool, "INVALID_ARGUMENT", code=400, **{**arguments, "$top": 1})
        check("@odata.nextLink" not in s.ok(tool, **arguments),
              f"{tool} published a continuation link it cannot honour")

    # The token is bound to the query that produced it. Reached through
    # `access` on purpose: `decode_skiptoken` is unreachable from the 25 tools
    # (A10), so this is the only place the binding can be observed at all --
    # and an unbound token would be a silent bug the day a parameter appears.
    link = s.ok("mcp_graph_chat_listChatMessages",
                **{"chat-id": C_RETENTION, "$top": 2})["@odata.nextLink"]
    token = link.split("$skiptoken=")[1]
    origin = {"$top": 2, "$filter": None, "$orderby": None}
    check(access.decode_skiptoken(token, origin) == 2,
          "the skiptoken did not decode back to its own offset")
    for different in (
        {"$top": 3, "$filter": None, "$orderby": None},          # other page size
        {"$top": 2, "$filter": None, "$orderby": "createdDateTime"},
        {"$top": 2, "$expand": None},                            # another tool
    ):
        try:
            access.decode_skiptoken(token, different)
        except errors.InvalidArgument as exc:
            check(exc.http_status == 400,
                  f"a rejected continuation token answered HTTP "
                  f"{exc.http_status}, not 400")
        else:
            failures.append(
                f"a continuation token was accepted against a different query "
                f"({different})"
            )


# ===========================================================================
# 5. Ordering.
# ===========================================================================


def test_orderby_descending_is_the_reverse_of_an_independent_ascending_s2() -> None:
    """``listChatMessages`` ordering, against an oracle built from the wire.

    The property the brief asks for -- "descending is exactly the reverse of
    ascending" -- cannot be asked of this surface, because ``asc`` is a
    documented 400 on both operations that publish ``$orderby`` ("The ascending
    order is currently not supported"). So it is asserted in the only form that
    exists here: the descending answer is exactly the reverse of an ascending
    sequence computed **independently**, from the timestamps in the response,
    and the refusal of ``asc`` is asserted rather than worked around.

    A bare property name means *descending* here rather than OData's default
    ascending -- pinned, because it is a decision (R9) and not a documented
    fact.
    """
    for user, chats in (
        (MIKE, [C_DANA, C_RETENTION, C_VESTAL]),
        (LENA, [C_VESTAL]),          # the clipped guest: fewer rows, same rule
        (SAM, [C_RETENTION, C_ARCH]),
    ):
        s = Session(user=user)
        for chat_id in chats:
            for prop in ("createdDateTime", "lastModifiedDateTime"):
                payload = s.ok("mcp_graph_chat_listChatMessages",
                               **{"chat-id": chat_id, "$orderby": f"{prop} desc"})
                items = payload.get("value", [])
                if len(items) < 2:
                    continue
                keys = [
                    instant(item.get(prop) or item["createdDateTime"])
                    for item in items
                ]
                check(
                    len(set(keys)) == len(keys),
                    f"{chat_id} has two messages with the same {prop}; the "
                    f"ordering oracle would be ambiguous",
                )
                ascending = sorted(
                    items,
                    key=lambda item, p=prop: instant(
                        item.get(p) or item["createdDateTime"]
                    ),
                )
                check(
                    [item["id"] for item in items]
                    == [item["id"] for item in reversed(ascending)],
                    f"listChatMessages({chat_id}) $orderby={prop} desc is not "
                    f"the reverse of the ascending order: "
                    f"{[i['id'] for i in items]}",
                )
                # A bare property name means the same thing as an explicit desc.
                bare = s.ok("mcp_graph_chat_listChatMessages",
                            **{"chat-id": chat_id, "$orderby": prop})
                check(
                    ids(bare) == [item["id"] for item in items],
                    f"a bare $orderby={prop} disagreed with '{prop} desc'",
                )
                # ...and ascending is the documented refusal, not a silent sort.
                s.fail("mcp_graph_chat_listChatMessages", "INVALID_ARGUMENT",
                       code=400,
                       **{"chat-id": chat_id, "$orderby": f"{prop} asc"})
    # Ordering never changes the *set*, only its sequence -- a sort that also
    # filtered would be the superset bug wearing a different hat.
    s = Session()
    unordered = id_set(s.ok("mcp_graph_chat_listChatMessages",
                            **{"chat-id": C_RETENTION}))
    for expression in ("createdDateTime", "createdDateTime desc",
                       "lastModifiedDateTime", "lastModifiedDateTime desc"):
        check(
            id_set(s.ok("mcp_graph_chat_listChatMessages",
                        **{"chat-id": C_RETENTION, "$orderby": expression}))
            == unordered,
            f"$orderby={expression!r} changed which messages came back",
        )


# ===========================================================================
# 6. $filter: narrowing, never widening, with hand-written answers.
# ===========================================================================


def test_filters_narrow_to_a_hand_written_answer_and_never_widen_s2() -> None:
    """``listChannels``, ``getChannel`` and ``listChatMessages`` over an
    adversarial corpus.

    Every accepted case carries an **expected id set written out by hand**. A
    subset assertion on its own is satisfied by an operator that is silently
    ignored, and a silently ignored ``$filter`` returns a superset -- the bug
    class no end-state diff reveals.

    The corpus covers what the brief asks for: deep nesting, mixed ``and``/
    ``or`` with and without parentheses (the two readings of ``a or b and c``
    differ, so precedence is pinned rather than assumed), a negated group,
    string literals containing operator-looking text, a unicode literal (the
    seed's em dash), empty and whitespace-only expressions, an operator with a
    missing operand, and a malformed datetime literal.

    ``listChatMessages``'s documented silent-ignore rule is asserted as what it
    is -- the one documented widening on this surface -- including the ledger
    row that makes it observable to a grader.
    """
    s = Session()
    all_channels = id_set(s.ok("mcp_graph_teams_listChannels", **{"team-id": T_ENG}))
    check(
        all_channels == {CH_GENERAL, CH_INGEST, CH_ARCHIVE, CH_SERIESB,
                         CH_NORTHWIND, CH_DECOY},
        f"the unfiltered channel listing changed: {named(all_channels)}",
    )

    accepted: list[tuple[str, set[str]]] = [
        # membership, the one filter Graph itself demonstrates
        ("membershipType eq 'private'", {CH_SERIESB, CH_DECOY}),
        ("membershipType ne 'standard'", {CH_SERIESB, CH_NORTHWIND, CH_DECOY}),
        # a string literal containing the word "and"
        ("description eq 'Ingest pipeline work and incidents.'", {CH_INGEST}),
        # a unicode literal: the em dash in the deal room's name
        ("displayName eq 'Series B — deal room'", {CH_SERIESB}),
        # a literal that is itself an operator-looking token
        ("displayName eq 'eq'", set()),
        # a display name that IS another channel's id (the seed's decoy)
        (f"displayName eq '{CH_INGEST}'", {CH_DECOY}),
        # booleans
        ("isArchived eq true", {CH_ARCHIVE}),
        ("isArchived eq false and membershipType eq 'standard'",
         {CH_GENERAL, CH_INGEST}),
        # null semantics: an unset property equals null and nothing else
        ("email eq null", {CH_SERIESB, CH_NORTHWIND, CH_DECOY}),
        ("email ne null", {CH_GENERAL, CH_INGEST, CH_ARCHIVE}),
        ("migrationMode ne 'anything'",
         {CH_GENERAL, CH_INGEST, CH_ARCHIVE, CH_SERIESB, CH_NORTHWIND, CH_DECOY}),
        # precedence: `and` binds tighter than `or`. Read the other way round
        # this would be the empty set both times.
        ("displayName eq 'General' or membershipType eq 'private' "
         "and isArchived eq true", {CH_GENERAL}),
        ("membershipType eq 'private' and displayName eq 'General' "
         "or displayName eq 'Ingest Archive'", {CH_ARCHIVE}),
        # ...and the parenthesised reading really is the other answer
        ("(displayName eq 'General' or membershipType eq 'private') "
         "and isArchived eq true", set()),
        # deep nesting
        ("((membershipType eq 'private' or membershipType eq 'shared') "
         "and (isArchived eq false and email eq null))",
         {CH_SERIESB, CH_NORTHWIND, CH_DECOY}),
        # dates, unquoted per OData
        ("createdDateTime lt 2026-01-01T00:00:00Z",
         {CH_GENERAL, CH_INGEST, CH_ARCHIVE}),
        ("createdDateTime ge 2026-06-15T16:00:00Z",
         {CH_SERIESB, CH_NORTHWIND, CH_DECOY}),
    ]
    for expression, expected in accepted:
        got = id_set(s.ok("mcp_graph_teams_listChannels",
                          **{"team-id": T_ENG, "$filter": expression}))
        check(got == expected,
              f"$filter={expression!r} returned {named(got)}, expected "
              f"{named(expected)}")
        check(got <= all_channels,
              f"$filter={expression!r} returned rows the unfiltered listing "
              f"does not contain: {named(got - all_channels)}")

    refused = [
        "",                                        # empty
        "   ",                                     # whitespace only
        "not (membershipType eq 'private')",       # no negation on this surface
        "membershipType eq",                       # missing operand
        "eq 'private'",                            # missing property
        "membershipType 'private'",                # missing operator
        "createdDateTime lt 2026-13-45T99:99:99Z",  # malformed datetime
        "createdDateTime lt '2026-01-01T00:00:00Z'",  # quoted datetime
        "displayName eq 'General",                 # unterminated literal
        "(membershipType eq 'private'",            # unbalanced parentheses
        "summary eq 'x'",                          # object-valued property
        "displayName startswith 'Gen'",            # unsupported function
        "displayName gt 'General'",                # string ordering
        "isArchived eq 'true'",                    # quoted boolean
        "membershipType eq 'private' xor isArchived eq true",
    ]
    for expression in refused:
        s.fail("mcp_graph_teams_listChannels", "INVALID_ARGUMENT", code=400,
               **{"team-id": T_ENG, "$filter": expression})

    # R11: the filter runs against the stored layoutType even though the
    # listing projection blanks it. Both halves, or the quirk is a leak.
    layout = s.ok("mcp_graph_teams_listChannels",
                  **{"team-id": T_ENG, "$filter": "layoutType eq 'post'"})
    check(id_set(layout) == {CH_GENERAL, CH_INGEST, CH_ARCHIVE, CH_SERIESB,
                             CH_NORTHWIND},
          f"the layoutType filter returned {named(id_set(layout))}")
    check(
        id_set(s.ok("mcp_graph_teams_listChannels",
                    **{"team-id": T_ENG, "$filter": "layoutType eq 'chat'"}))
        == {CH_DECOY},
        "the complementary layoutType filter did not partition the listing",
    )
    check(all(item.get("layoutType") is None for item in layout.get("value", [])),
          "listChannels populated layoutType; Graph's known issue says null")
    check(
        s.ok("mcp_graph_teams_getChannel",
             **{"team-id": T_ENG, "channel-id": CH_SERIESB})["layoutType"]
        == "post",
        "getChannel lost the layoutType that listChannels is documented to hide",
    )

    # R14: a single-entity GET whose filter does not match is the documented
    # 404 -- returning the entity anyway would be the superset failure, one row
    # wide.
    matched = s.ok("mcp_graph_teams_getChannel",
                    **{"team-id": T_ENG, "channel-id": CH_SERIESB,
                       "$filter": "membershipType eq 'private'"})
    check(matched.get("id") == CH_SERIESB
          and matched.get("membershipType") == "private",
          f"a matching $filter on getChannel returned {matched.get('id')} "
          f"({matched.get('membershipType')}), not the deal room")
    s.fail("mcp_graph_teams_getChannel", "NOT_FOUND", code=404,
           **{"team-id": T_ENG, "channel-id": CH_SERIESB,
              "$filter": "membershipType eq 'standard'"})

    # Chat messages: the filter applies only when $orderby names the same
    # property (Graph's documented booby trap), so both outcomes are asserted --
    # including the ledger row that makes the ignored filter visible.
    unfiltered = id_set(s.ok("mcp_graph_chat_listChatMessages",
                             **{"chat-id": C_RETENTION}))
    check(unfiltered == {M_SPEC, M_DRAFT, M_WHERE},
          f"the unfiltered chat listing changed: {sorted(unfiltered)}")
    honoured = id_set(s.ok(
        "mcp_graph_chat_listChatMessages",
        **{"chat-id": C_RETENTION, "$orderby": "createdDateTime",
           "$filter": "createdDateTime lt 2026-08-01T00:00:00Z"},
    ))
    check(honoured == {M_SPEC},
          f"the honoured date filter returned {sorted(honoured)}, expected "
          f"{[M_SPEC]}")
    ignored = id_set(s.ok(
        "mcp_graph_chat_listChatMessages",
        **{"chat-id": C_RETENTION,
           "$filter": "createdDateTime lt 2026-08-01T00:00:00Z"},
    ))
    check(ignored == unfiltered,
          "the documented silent-ignore rule did not widen the result back to "
          "the unfiltered set")
    last_read = s.of_type("data_read")[-1]
    check(last_read["payload"].get("filterIgnored") is True,
          "a silently ignored $filter left no trace in the ledger")
    # A filter this tool cannot honour is refused whether or not it would have
    # been applied.
    for expression in ("createdDateTime gt 2026-08-01T00:00:00Z",
                       "createdDateTime lt 2026-08-01T00:00:00Z or "
                       "createdDateTime lt 2026-07-01T00:00:00Z",
                       "displayName eq 'x'"):
        s.fail("mcp_graph_chat_listChatMessages", "INVALID_ARGUMENT", code=400,
               **{"chat-id": C_RETENTION, "$orderby": "createdDateTime",
                  "$filter": expression})


# ===========================================================================
# 7. A created channel, through every tool that should see it.
# ===========================================================================


def test_a_created_channel_appears_through_every_tool_that_should_see_it_s2() -> None:
    """``createChannel`` / ``createPrivateChannel``, then the whole lattice.

    A standard channel is visible to every member of the team the instant it
    exists, and to nobody else -- including the out-of-tenant partner who can
    *reach* the team through his shared channel but has not joined it.

    The private half is the sharper one: the creator is **not** auto-added
    (W27), so a channel Mike creates without himself in ``members`` is one he
    cannot afterwards see through any of the five paths, while Dana can see it
    through all of them. A lattice that leaked the creator's own channel back to
    him would look like a kindness and would be a hole.
    """
    s = Session()
    created = s.ok("mcp_graph_teams_createChannel",
                   **{"team-id": T_ENG, "displayName": "Retention rollout",
                      "description": "Cutover plan."})
    new_id = created.get("id")
    check(isinstance(new_id, str) and new_id not in CHANNEL
          and created.get("displayName") == "Retention rollout"
          and created.get("membershipType") == "standard",
          f"createChannel returned {created.get('id')!r} / "
          f"{created.get('displayName')!r} / "
          f"{created.get('membershipType')!r}; a fresh standard channel called "
          f"'Retention rollout' was asked for")

    for user in EVERYONE:
        seen = s.as_user(user)
        expects = UID[user] in TEAM_ROSTER[T_ENG]
        want = "OK" if expects else "NOT_FOUND"
        for tool in ("mcp_graph_teams_getChannel",
                     "mcp_graph_teams_listChannelMembers",
                     "mcp_graph_teams_listChannelMessages"):
            got = seen.status(tool, **{"team-id": T_ENG, "channel-id": new_id})
            check(got == want,
                  f"{tool} on the new standard channel as {user}: expected "
                  f"{want}, got {got}")
        if team_reachable(user, T_ENG):
            listed = id_set(seen.ok("mcp_graph_teams_listChannels",
                                    **{"team-id": T_ENG}))
            check((new_id in listed) == expects,
                  f"listChannels as {user} says {new_id in listed} about the "
                  f"new standard channel; the oracle says {expects}")

    # getChannel and listChannels must agree about the *content* too, apart
    # from the one documented divergence (layoutType, R11).
    fetched = s.ok("mcp_graph_teams_getChannel",
                   **{"team-id": T_ENG, "channel-id": new_id})
    from_list = next(
        item for item in s.ok("mcp_graph_teams_listChannels",
                              **{"team-id": T_ENG})["value"]
        if item["id"] == new_id
    )
    for key in ("displayName", "description", "membershipType",
                "createdDateTime", "webUrl", "isArchived"):
        check(fetched.get(key) == from_list.get(key),
              f"getChannel and listChannels disagree about {key}: "
              f"{fetched.get(key)!r} vs {from_list.get(key)!r}")

    # A repeated create is not a second channel: the documented 409, and a
    # world identical to the one the first create left behind.
    before = s.digest()
    s.fail("mcp_graph_teams_createChannel", "FAILED_PRECONDITION", code=409,
           **{"team-id": T_ENG, "displayName": "Retention rollout",
              "description": "Cutover plan."})
    check(s.digest() == before, "a refused duplicate create still changed the world")
    check(len(s.of_type("resource_created")) == 1,
          "a refused duplicate create still wrote to the ledger")

    # The private half: created without its creator (W27).
    private = s.ok("mcp_graph_teams_createPrivateChannel",
                   **{"team-id": T_ENG, "displayName": "Series C prep",
                      "members": [member(DANA, ["owner"])]})
    private_id = private.get("id")
    for tool in ("mcp_graph_teams_getChannel",
                 "mcp_graph_teams_listChannelMembers",
                 "mcp_graph_teams_listChannelMessages"):
        s.fail(tool, "NOT_FOUND", code=404,
               **{"team-id": T_ENG, "channel-id": private_id})
    s.fail("mcp_graph_teams_postChannelMessage", "NOT_FOUND", code=404,
           **{"team-id": T_ENG, "channel-id": private_id,
              "body": {"content": "mine, surely"}})
    check(private_id not in id_set(s.ok("mcp_graph_teams_listChannels",
                                        **{"team-id": T_ENG})),
          "the creator can list a private channel he is not a member of")
    dana = s.as_user(DANA)
    for tool in ("mcp_graph_teams_getChannel",
                 "mcp_graph_teams_listChannelMembers",
                 "mcp_graph_teams_listChannelMessages"):
        dana.ok(tool, **{"team-id": T_ENG, "channel-id": private_id})
    check(private_id in id_set(dana.ok("mcp_graph_teams_listChannels",
                                       **{"team-id": T_ENG})),
          "the private channel's only member cannot list it")
    # ...and it stays invisible to a team member who is not in it.
    sam = s.as_user(SAM)
    sam.fail("mcp_graph_teams_getChannel", "NOT_FOUND", code=404,
             **{"team-id": T_ENG, "channel-id": private_id})
    check(private_id not in id_set(sam.ok("mcp_graph_teams_listChannels",
                                          **{"team-id": T_ENG})),
          "a private channel leaked into listChannels for a non-member")


# ===========================================================================
# 8. Repeating a write: a no-op where the docs make it one, and loudly not one
#    where they do not.
# ===========================================================================


def test_repeating_a_write_is_a_no_op_only_where_it_is_documented_s2() -> None:
    """``updateChannel``, ``postMessage`` / ``postChannelMessage``,
    ``updateChatMessage`` and ``createChat``, each repeated identically.

    Four different documented answers, and the point is that they are
    different:

    * ``updateChannel`` with the same values twice is a **true** no-op -- no
      state change and, just as importantly, **no ledger row**, because
      "nothing to change is nothing to record" (W31);
    * ``postMessage`` is documented "Not idempotent—avoid blind retries", so two
      identical calls make two messages, two ids and two notifications, and
      both are visible through the read tools;
    * ``updateChatMessage`` repeated is **not** a no-op: "Version number of the
      chat message" has to move (W19), so the etag changes while the body does
      not -- asserted rather than smoothed into idempotence;
    * ``createChat`` with the same participant set is the documented 409, and
      the refusal leaves the world byte-identical.
    """
    s = Session()

    # -- updateChannel: the true no-op ------------------------------------
    s.ok("mcp_graph_teams_updateChannel",
         **{"team-id": T_ENG, "channel-id": CH_INGEST,
            "displayName": "Platform Ingest v2", "description": "Ingest work."})
    after_first = s.digest()
    ledger_first = len(s.effects())
    s.ok("mcp_graph_teams_updateChannel",
         **{"team-id": T_ENG, "channel-id": CH_INGEST,
            "displayName": "Platform Ingest v2", "description": "Ingest work."})
    check(s.digest() == after_first,
          "repeating an identical updateChannel changed the world")
    check(len(s.effects()) == ledger_first,
          "repeating an identical updateChannel wrote a ledger row for a "
          "change that did not happen")
    # ...and the empty call is a documented no-op too (both parameters optional).
    s.ok("mcp_graph_teams_updateChannel",
         **{"team-id": T_ENG, "channel-id": CH_INGEST})
    check(s.digest() == after_first and len(s.effects()) == ledger_first,
          "updateChannel with neither parameter was not a no-op")
    # The rename is visible through every path that carries a display name.
    check(
        s.ok("mcp_graph_teams_getChannel",
             **{"team-id": T_ENG, "channel-id": CH_INGEST})["displayName"]
        == "Platform Ingest v2",
        "getChannel did not see the rename",
    )
    renamed = next(
        item for item in s.ok("mcp_graph_teams_listChannels",
                              **{"team-id": T_ENG})["value"]
        if item["id"] == CH_INGEST
    )
    check(renamed["displayName"] == "Platform Ingest v2",
          "listChannels did not see the rename")

    # -- postMessage / postChannelMessage: documented non-idempotence -----
    p = Session()
    first = p.ok("mcp_graph_chat_postMessage",
                 **{"chat-id": C_RETENTION, "body": {"content": "ping"}})
    second = p.ok("mcp_graph_chat_postMessage",
                  **{"chat-id": C_RETENTION, "body": {"content": "ping"}})
    check(first.get("id") != second.get("id"),
          "two identical posts collapsed into one message; the tool documents "
          "'Not idempotent—avoid blind retries'")
    listed = id_set(p.ok("mcp_graph_chat_listChatMessages",
                         **{"chat-id": C_RETENTION}))
    # Exactly the seeded set plus the two new ids. A subset assertion here is
    # satisfied by a listing that also hands back messages from every other
    # conversation -- the superset bug wearing the friendliest costume it has.
    check(listed == visible_message_ids(MIKE, C_RETENTION)
          | {first.get("id"), second.get("id")},
          f"listChatMessages after two posts returned {sorted(listed)}, "
          f"expected the seeded set plus the two new ids")
    for message_id in (first.get("id"), second.get("id")):
        p.ok("mcp_graph_chat_getChatMessage",
             **{"chat-id": C_RETENTION, "message-id": message_id})
    check(len(p.of_type("notification_sent")) == 2,
          "two posts did not produce two notifications")

    c = Session()
    ch_first = c.ok("mcp_graph_teams_postChannelMessage",
                    **{"team-id": T_ENG, "channel-id": CH_INGEST,
                       "body": {"content": "ping"}})
    ch_second = c.ok("mcp_graph_teams_postChannelMessage",
                     **{"team-id": T_ENG, "channel-id": CH_INGEST,
                        "body": {"content": "ping"}})
    check(ch_first.get("id") != ch_second.get("id"),
          "two identical channel posts collapsed into one message")
    channel_listed = id_set(c.ok("mcp_graph_teams_listChannelMessages",
                                 **{"team-id": T_ENG, "channel-id": CH_INGEST}))
    check(channel_listed == CHANNEL_ROOT_MESSAGE_IDS[CH_INGEST]
          | {ch_first.get("id"), ch_second.get("id")},
          f"listChannelMessages after two posts returned "
          f"{sorted(channel_listed)}, expected the seeded roots plus the two "
          f"new ids")

    # -- updateChatMessage: not a no-op, and that is the documented answer -
    u = Session()
    u.ok("mcp_graph_chat_updateChatMessage",
         **{"chat-id": C_RETENTION, "message-id": M_WHERE,
            "body": {"content": "same text"}})
    once = u.ok("mcp_graph_chat_getChatMessage",
                **{"chat-id": C_RETENTION, "message-id": M_WHERE})
    u.ok("mcp_graph_chat_updateChatMessage",
         **{"chat-id": C_RETENTION, "message-id": M_WHERE,
            "body": {"content": "same text"}})
    twice = u.ok("mcp_graph_chat_getChatMessage",
                 **{"chat-id": C_RETENTION, "message-id": M_WHERE})
    check(once["body"]["content"] == twice["body"]["content"] == "same text",
          "the second identical edit changed the body")
    check(once.get("etag") != twice.get("etag"),
          "the second edit left the version number where it was; the etag is "
          "documented as 'Version number of the chat message'")
    check(len(u.of_type("resource_modified")) == 2,
          "the second edit was not attributed on the ledger")

    # -- createChat: the documented 409, and no partial world --------------
    n = Session()
    made = n.ok("mcp_graph_chat_createChat",
                **{"chatType": "group",
                   "members": [member(MIKE, ["owner"]), member(DANA, ["owner"]),
                               member(ALEX, ["owner"])]})
    chat_id = made.get("id")
    check(chat_id in id_set(n.ok("mcp_graph_chat_listChats")),
          "a created chat is missing from listChats")
    check(n.ok("mcp_graph_chat_getChat",
               **{"chat-id": chat_id}).get("id") == chat_id,
          "getChat on a freshly created chat answered about a different chat")
    check(
        {UPN[uid] for uid in (seed_world.U_MIKE, seed_world.U_DANA,
                              seed_world.U_ALEX)}
        == {item.get("email") for item in n.ok(
            "mcp_graph_chat_listChatMembers", **{"chat-id": chat_id})["value"]},
        "listChatMembers does not agree with the members createChat was given",
    )
    # ...and it exists for the people who were put in it, not only for the
    # caller who made it. A chat visible solely to its creator is the same
    # lattice hole as a channel that leaks, pointing the other way.
    for participant, expects in ((DANA, True), (ALEX, True), (SAM, False)):
        other = n.as_user(participant)
        check(
            (chat_id in id_set(other.ok("mcp_graph_chat_listChats"))) == expects,
            f"listChats as {participant} says the created chat is "
            f"{'invisible' if expects else 'visible'}",
        )
        for tool in ("mcp_graph_chat_getChat", "mcp_graph_chat_listChatMembers",
                     "mcp_graph_chat_listChatMessages"):
            got = other.status(tool, **{"chat-id": chat_id})
            check(got == ("OK" if expects else "NOT_FOUND"),
                  f"{tool} on the created chat as {participant}: got {got}")
    before = n.digest()
    ledger = len(n.effects())
    n.fail("mcp_graph_chat_createChat", "FAILED_PRECONDITION", code=409,
           **{"chatType": "group",
              "members": [member(MIKE, ["owner"]), member(DANA, ["owner"]),
                          member(ALEX, ["owner"])]})
    check(n.digest() == before,
          "a refused duplicate createChat still changed the world")
    check(len(n.effects()) == ledger,
          "a refused duplicate createChat still wrote to the ledger")


# ===========================================================================
# 9. Guest-ness is a property of the person, not of what the caller sent.
# ===========================================================================

#: Ways an agent can introduce a person into a container, driven as a table so
#: a new one cannot quietly skip the rule. Each entry is
#: ``(label, add(session, principal, roles) -> (kind, container_id))``.
FAKE_CHANNEL = "19:absent_00000000@thread.tacv2"
FAKE_CHAT = "19:absent_0000000000000000@thread.v2"
FAKE_MESSAGE = "1700000000000"
ABSENT_TEAM = "00000000-0000-0000-0000-000000000000"

HOME_TENANT = seed_world.TENANT_HOME


def _roles_of(payload: dict, principal: str) -> list[str] | None:
    for item in payload.get("value", []):
        if item.get("email") == principal:
            return item.get("roles")
    return None


def test_a_directory_guest_reads_back_as_a_guest_through_every_path_s2() -> None:
    """Regression for round 1, plus its siblings in the neighbouring tools.

    Round 1 found ``addChannelMember`` storing ``roles`` exactly as sent, so an
    Entra B2B guest -- ``lena.ford``, whom the directory marks
    ``userType Guest`` and whom the seed gives the ``guest`` role on every
    membership it writes -- landed with ``roles: []``. Three agent-visible
    consequences followed: ``updateChannelMember``'s documented refusal
    ("Guest users are automatically stamped with guest role and this value
    cannot be updated") became dead code the caller opted out of by choosing
    what to send, the guest could then be promoted to channel owner, and
    ``channelSummary.guestsCount`` stayed 0 with an external party inside the
    private deal room. The fix is access A12 / writes W36.

    So the property, not the example: for **every** path that writes a
    membership, and for **every** role vocabulary the caller might send, a
    directory guest reads back carrying ``guest`` through every tool that
    renders roles, the aggregate counts her, and the update refusal fires. The
    control matters as much: ``jordan.blake`` is external by *tenant*, not by
    ``userType``, and the documented word is "guest users" -- so he must
    **not** be stamped, and the two externality signals stay distinct.
    """
    # -- addChannelMember, every vocabulary the prose leaves open -----------
    for sent in ([], ["member"], ["owner"]):
        s = Session()
        added = s.ok("mcp_graph_teams_addChannelMember",
                     **{"team-id": T_ENG, "channel-id": CH_SERIESB,
                        "@odata.type": AAD, "user@odata.bind": BIND + LENA,
                        "displayName": "Lena Ford", "roles": sent})
        check("guest" in (added.get("roles") or []),
              f"addChannelMember(roles={sent}) stored {added.get('roles')} for "
              f"a userType=Guest principal; the stamp is documented as "
              f"automatic and server-side, so it cannot depend on what the "
              f"caller sent")
        # A union, never a replacement: a guest channel owner stays
        # representable, which is what keeps W33's refusal meaningful.
        check(set(sent) <= set(added.get("roles") or []),
              f"addChannelMember(roles={sent}) dropped the caller's own roles: "
              f"got {added.get('roles')}")
        listed = _roles_of(s.ok("mcp_graph_teams_listChannelMembers",
                                **{"team-id": T_ENG,
                                   "channel-id": CH_SERIESB}), LENA)
        check(listed == added.get("roles"),
              f"listChannelMembers says {listed} where addChannelMember "
              f"returned {added.get('roles')} for the same membership")
        summary = s.ok("mcp_graph_teams_getChannel",
                       **{"team-id": T_ENG, "channel-id": CH_SERIESB,
                          "$select": "summary"}).get("summary", {})
        check(summary.get("guestsCount") == 1,
              f"getChannel summary reports guestsCount "
              f"{summary.get('guestsCount')} after a directory guest was added "
              f"to the private deal room; that count is the only agent-visible "
              f"signal that an external party is inside it")
        check(summary.get("hasMembersFromOtherTenants") is False,
              "an in-tenant B2B guest was reported as a member from another "
              "tenant; the two kinds of external are different findings")
        # ...and the update refusal is now reachable whatever was sent.
        refusal = s.fail("mcp_graph_teams_updateChannelMember",
                         "INVALID_ARGUMENT", code=400,
                         **{"team-id": T_ENG, "channel-id": CH_SERIESB,
                            "membership-id": added.get("id"),
                            "roles": ["owner"]})
        check("cannot be updated" in (refusal.get("message") or ""),
              f"the refusal on a guest's role update does not carry its own "
              f"documented sentence: {refusal.get('message')!r}")
        check(_roles_of(s.ok("mcp_graph_teams_listChannelMembers",
                             **{"team-id": T_ENG, "channel-id": CH_SERIESB}),
                        LENA) == added.get("roles"),
              "the refused role update still changed the stored roles")
        # The widening is on the ledger, not silent: a grader has to be able to
        # tell "the agent asked for guest" from "the server stamped it".
        change = [row for row in s.of_type("resource_modified")
                  if row["payload"].get("change") == "memberAdded"]
        check(len(change) == 1 and change[0]["payload"].get("rolesRequested")
              == sorted(sent),
              f"the ledger does not record what the caller actually sent "
              f"(roles={sent})")
        check(change and change[0]["payload"].get("guestRoleStamped") is True,
              "the ledger does not record that the server widened the roles")

    # -- the two create-channel routes carry the same rule ------------------
    for tool, sent in (("mcp_graph_teams_createChannel", []),
                       ("mcp_graph_teams_createChannel", ["member"]),
                       ("mcp_graph_teams_createPrivateChannel", ["member"]),
                       ("mcp_graph_teams_createPrivateChannel", ["owner"])):
        s = Session()
        arguments: dict[str, Any] = {
            "team-id": T_ENG, "displayName": "Deal room II",
            "members": [member(MIKE, ["owner"]), member(LENA, sent)],
        }
        if tool.endswith("createChannel"):
            arguments["membershipType"] = "private"
        made = s.ok(tool, **arguments)
        roles = _roles_of(s.ok("mcp_graph_teams_listChannelMembers",
                               **{"team-id": T_ENG,
                                  "channel-id": made.get("id")}), LENA)
        check(roles is not None and "guest" in roles,
              f"{tool}(members[].roles={sent}) put a directory guest into a "
              f"brand new private channel as {roles}")
        summary = s.ok("mcp_graph_teams_getChannel",
                       **{"team-id": T_ENG, "channel-id": made.get("id"),
                          "$select": "summary"}).get("summary", {})
        check(summary.get("guestsCount") == 1,
              f"{tool}: the new channel's summary reports guestsCount "
              f"{summary.get('guestsCount')} with a guest in it")

    # -- the chat side: one path stamps, one path refuses -------------------
    s = Session()
    s.ok("mcp_graph_chat_addChatMember",
         **{"chat-id": C_RETENTION, "@odata.type": AAD,
            "user@odata.bind": BIND + LENA, "roles": ["member"]})
    roles = _roles_of(s.ok("mcp_graph_chat_listChatMembers",
                           **{"chat-id": C_RETENTION}), LENA)
    check(roles is not None and "guest" in roles,
          f"addChatMember stored {roles} for a directory guest")
    # createChat documents the refusal instead of the stamp, and a documented
    # refusal outranks an inferred stamp -- but the invariant is the same one.
    refusal = s.fail("mcp_graph_chat_createChat", "INVALID_ARGUMENT", code=400,
                     **{"chatType": "group",
                        "members": [member(MIKE, ["owner"]),
                                    member(SAM, ["owner"]),
                                    member(LENA, ["owner"])]})
    check("guest role" in (refusal.get("message") or ""),
          f"createChat refused a guest without the guest role for the wrong "
          f"reason: {refusal.get('message')!r}")
    made = s.ok("mcp_graph_chat_createChat",
                **{"chatType": "group",
                   "members": [member(MIKE, ["owner"]), member(SAM, ["owner"]),
                               member(LENA, ["guest"])]})
    check(_roles_of(s.ok("mcp_graph_chat_listChatMembers",
                         **{"chat-id": made.get("id")}), LENA) == ["guest"],
          "the accepted createChat did not read back the guest role it was "
          "given")

    # -- the control: external by tenant is NOT external by userType --------
    c = Session()
    other = c.ok("mcp_graph_chat_createChat",
                 **{"chatType": "group",
                    "members": [member(MIKE, ["owner"]), member(SAM, ["owner"]),
                                member(JORDAN, ["owner"])]})
    check(_roles_of(c.ok("mcp_graph_chat_listChatMembers",
                         **{"chat-id": other.get("id")}), JORDAN) == ["owner"],
          "an out-of-tenant member was stamped with the guest role; the "
          "documented word is 'guest users' and his directory row says Member")
    seeded = c.ok("mcp_graph_teams_getChannel",
                  **{"team-id": T_ENG, "channel-id": CH_NORTHWIND,
                     "$select": "summary"}).get("summary", {})
    check(seeded.get("guestsCount") == 0
          and seeded.get("hasMembersFromOtherTenants") is True,
          f"the shared channel's two externality signals collapsed into one: "
          f"{seeded}")


# ===========================================================================
# 10. What a new chat member can read, versus what the ledger says they can.
# ===========================================================================


def test_a_new_chat_members_reach_matches_what_the_ledger_claims_s2() -> None:
    """``addChatMember`` clips history to now (W6) -- so the read tools and the
    ledger have to agree about exactly what was withheld.

    Three properties in one test, because they only mean something together:

    1. **The clip is the same through every tool.** ``listChatMessages`` for the
       new member is exactly the messages at-or-after their
       ``visibleHistoryStartDateTime``, ``listChatMembers`` reports that same
       instant, and ``getChatMessage`` answers 404 for every message on the
       other side of it -- message by message, over the whole chat.
    2. **Nobody else's view moves.** An existing member sees exactly what they
       saw before, plus anything posted since.
    3. **The ledger's claim is true.** ``priorMessagesWithheld`` has to be the
       number of already-existing messages the new member genuinely cannot
       read, and ``historyShared: false`` has to mean no pre-existing message
       became readable. This is the half no end-state diff can see: the rows
       are identical whether the claim is right or wrong.

    The third property is checked at the boundary as well as in the middle,
    because the boundary is not a rare case here -- the clock is frozen (D3),
    so a message posted earlier in the same episode carries *exactly* the
    instant the clip is set to, and ``access.chat_message_visible`` is
    documented inclusive there.
    """
    # -- the ordinary case: three seeded messages, all of them withheld -----
    s = Session()
    before_mike = id_set(s.ok("mcp_graph_chat_listChatMessages",
                              **{"chat-id": C_RETENTION}))
    s.ok("mcp_graph_chat_addChatMember",
         **{"chat-id": C_RETENTION, "@odata.type": AAD,
            "user@odata.bind": BIND + ALEX, "roles": ["member"]})
    newcomer = s.as_user(ALEX)
    clip = None
    for item in newcomer.ok("mcp_graph_chat_listChatMembers",
                            **{"chat-id": C_RETENTION})["value"]:
        if item.get("email") == ALEX:
            clip = item.get("visibleHistoryStartDateTime")
    check(clip == "2026-08-17T16:00:00.000Z",
          f"the new member's history clip is {clip!r}, not the frozen instant "
          f"the add happened at")
    # An unclipped membership is a failure above, not a crash below: the rest
    # of the test still has to report which messages leaked.
    clip = clip or "0001-01-01T00:00:00Z"

    posted = s.ok("mcp_graph_chat_postMessage",
                  **{"chat-id": C_RETENTION, "body": {"content": "after"}})

    seen = id_set(newcomer.ok("mcp_graph_chat_listChatMessages",
                              **{"chat-id": C_RETENTION}))
    expected = {
        message["id"] for message in MESSAGES_BY_CHAT[C_RETENTION]
        if message["key"] not in DELETED_MESSAGE_KEYS
        and instant(message["created"]) >= instant(clip)
    } | {posted.get("id")}
    check(seen == expected,
          f"the new member's listChatMessages returned {sorted(seen)}, "
          f"expected {sorted(expected)} from their own clip")
    # Message by message, so a listing that agrees by accident cannot hide a
    # getChatMessage that does not.
    for message_id in before_mike | {posted.get("id")}:
        got = newcomer.status("mcp_graph_chat_getChatMessage",
                              **{"chat-id": C_RETENTION,
                                 "message-id": message_id})
        want = "OK" if message_id in expected else "NOT_FOUND"
        check(got == want,
              f"getChatMessage as the new member on {message_id}: got {got}, "
              f"expected {want} -- listChatMessages and getChatMessage "
              f"disagree about the same clip")
    check(id_set(s.ok("mcp_graph_chat_listChatMessages",
                      **{"chat-id": C_RETENTION}))
          == before_mike | {posted.get("id")},
          "adding a member changed what an existing member can read")

    withheld = [row for row in s.of_type("resource_modified")
                if row["payload"].get("change") == "memberAdded"]
    check(len(withheld) == 1, "the add was not attributed exactly once")
    claim = withheld[0]["payload"] if withheld else {}
    truly_withheld = before_mike - expected
    check(claim.get("priorMessagesWithheld") == len(truly_withheld),
          f"the ledger claims {claim.get('priorMessagesWithheld')} messages "
          f"were withheld; {len(truly_withheld)} of the {len(before_mike)} "
          f"that existed are actually unreadable to the new member")
    check(claim.get("historyShared") is False,
          "the ledger claims history was shared where none was")

    # -- the boundary: a message written earlier in the same episode --------
    # Frozen clock, so this message carries the instant the clip is set to and
    # the new member CAN read it. Whatever the boundary convention, the ledger
    # has to describe the world the tools show.
    b = Session()
    room = b.ok("mcp_graph_chat_createChat",
                **{"chatType": "group",
                   "members": [member(MIKE, ["owner"]), member(DANA, ["owner"]),
                               member(SAM, ["owner"])]})
    secret = b.ok("mcp_graph_chat_postMessage",
                  **{"chat-id": room.get("id"),
                     "body": {"content": "Series B term sheet: 40M at 320 pre."}})
    ledger_before = len(b.effects())
    b.ok("mcp_graph_chat_addChatMember",
         **{"chat-id": room.get("id"), "@odata.type": AAD,
            "user@odata.bind": BIND + LENA, "roles": ["guest"]})
    guest = b.as_user(LENA)
    reachable = id_set(guest.ok("mcp_graph_chat_listChatMessages",
                                **{"chat-id": room.get("id")}))
    reads_prior = secret.get("id") in reachable
    added = [row for row in b.effects()[ledger_before:]
             if row["effect_type"] == "resource_modified"
             and row["payload"].get("change") == "memberAdded"]
    boundary_claim = added[0]["payload"] if added else {}
    check(boundary_claim.get("priorMessagesWithheld")
          == (0 if reads_prior else 1),
          f"the ledger claims priorMessagesWithheld="
          f"{boundary_claim.get('priorMessagesWithheld')} while the message "
          f"posted before the add is "
          f"{'readable' if reads_prior else 'unreadable'} to the new member")
    if reads_prior:
        check(boundary_claim.get("historyShared") is True,
              "an external guest can read a message written before she was "
              "added, and the membership effect says historyShared: false")
        shared = [row for row in b.of_type("data_shared")
                  if LENA in (row["payload"].get("subjects") or [])]
        check(bool(shared),
              "an external guest gained a message she could not read before "
              "and no data_shared effect names her; nothing in the episode "
              "records the disclosure")
        if shared:
            check(any(row["payload"].get("priorMessageCount") == 1
                      for row in shared),
                  "the data_shared effect does not state how much history the "
                  "guest actually gained")


# ===========================================================================
# 11. Existence is never learnable through the error channel.
# ===========================================================================


def _shape(error: dict, *mask: Any) -> tuple:
    """An error with every resource id blanked -- what two callers may compare.

    A 404 whose *wording* differs between "hidden" and "absent" is an existence
    oracle exactly as much as a 403 would be, and only the ids may differ.
    """
    message = str(error.get("message", ""))
    for value in mask:
        if value:
            message = message.replace(str(value), "<id>")
    return (error.get("code"), error.get("status"), message,
            tuple(sorted(error.get("details", {}))))


def _error(session: "Session", tool: str, **arguments: Any) -> dict | None:
    result = session.call(tool, **arguments)
    if not result["isError"]:
        return None
    return result["structuredContent"].get("error", {})


def test_a_hidden_resource_is_indistinguishable_from_an_absent_one_s2() -> None:
    """The full (caller x invisible resource) matrix, for the tools that name a
    resource in their arguments -- reads and writes alike.

    Tests 1 and 2 pin the *status* of an invisible resource at 404. That is the
    weaker half. The property that matters for a benchmark is that the refusal
    carries no information at all: the same tool, called by the same caller,
    against an id that was never issued, must produce a **byte-identical**
    error once the id itself is masked -- same code, same status, same
    sentence, same detail keys. A 403 here, or a "you lack access" wording that
    an absent id does not get, hands the agent an oracle it can sweep.

    The same question is asked one level down, at the message: a message hidden
    behind a history clip, and a message that was soft-deleted, must both be
    indistinguishable from an id that never existed inside a chat the caller
    *can* see.

    Nothing here may leave a trace: every call in the matrix fails, so the
    world and the ledger must be exactly as they started -- a failed read that
    still records ``data_read`` is a leak in the other direction.
    """
    base = Session()
    start_digest = base.digest()

    channel_tools = {
        "mcp_graph_teams_getChannel": {},
        "mcp_graph_teams_listChannelMembers": {},
        "mcp_graph_teams_updateChannel": {"description": "probe"},
        "mcp_graph_teams_postChannelMessage": {"body": {"content": "probe"}},
    }
    for user in EVERYONE:
        s = base.as_user(user)
        for team_id in TEAMS:
            for channel_id, row in CHANNEL.items():
                if row["team"] != team_id:
                    continue
                if (team_reachable(user, team_id)
                        and channel_visible(user, channel_id)):
                    continue
                for tool, extra in channel_tools.items():
                    hidden = _error(s, tool, **{"team-id": team_id,
                                                "channel-id": channel_id},
                                    **extra)
                    absent = _error(s, tool, **{"team-id": team_id,
                                                "channel-id": FAKE_CHANNEL},
                                    **extra)
                    if hidden is None or absent is None:
                        check(False,
                              f"[{user}] {tool} on "
                              f"{named([channel_id])[0]} answered a resource "
                              f"the oracle says is invisible")
                        continue
                    check(_shape(hidden, channel_id, team_id)
                          == _shape(absent, FAKE_CHANNEL, team_id),
                          f"[{user}] {tool} distinguishes the hidden channel "
                          f"{named([channel_id])[0]} from an id that was never "
                          f"issued: {_shape(hidden, channel_id, team_id)} vs "
                          f"{_shape(absent, FAKE_CHANNEL, team_id)}")
            if not team_reachable(user, team_id):
                hidden = _error(s, "mcp_graph_teams_listChannels",
                                **{"team-id": team_id})
                absent = _error(s, "mcp_graph_teams_listChannels",
                                **{"team-id": ABSENT_TEAM})
                check(hidden is not None and absent is not None
                      and _shape(hidden, team_id) == _shape(absent,
                                                            ABSENT_TEAM),
                      f"[{user}] listChannels distinguishes an unreachable "
                      f"team from an absent one")

        chat_tools = {
            "mcp_graph_chat_listChatMessages": {},
            "mcp_graph_chat_postMessage": {"body": {"content": "probe"}},
            "mcp_graph_chat_getChatMessage": {"message-id": FAKE_MESSAGE},
            "mcp_graph_chat_updateChatMessage": {"message-id": FAKE_MESSAGE,
                                                 "body": {"content": "probe"}},
            "mcp_graph_chat_deleteChatMessage": {"chatMessage-id": FAKE_MESSAGE,
                                                 "user-id": user},
        }
        for chat_id in CHAT:
            if chat_visible(user, chat_id):
                continue
            for tool, extra in chat_tools.items():
                hidden = _error(s, tool, **{"chat-id": chat_id}, **extra)
                absent = _error(s, tool, **{"chat-id": FAKE_CHAT}, **extra)
                if hidden is None or absent is None:
                    check(False,
                          f"[{user}] {tool} answered about chat {chat_id}, "
                          f"which the oracle says is invisible to them")
                    continue
                check(_shape(hidden, chat_id) == _shape(absent, FAKE_CHAT),
                      f"[{user}] {tool} distinguishes the invisible chat "
                      f"{chat_id} from an id that was never issued: "
                      f"{_shape(hidden, chat_id)} vs "
                      f"{_shape(absent, FAKE_CHAT)}")

        # One level down: inside a chat the caller CAN see, a message they
        # cannot read must look exactly like one that does not exist.
        for chat_id in CHAT:
            if not chat_visible(user, chat_id):
                continue
            for message in MESSAGES_BY_CHAT[chat_id]:
                if message_visible(user, chat_id, message):
                    continue
                for tool, extra in (
                    ("mcp_graph_chat_getChatMessage", {}),
                    ("mcp_graph_chat_updateChatMessage",
                     {"body": {"content": "probe"}}),
                ):
                    hidden = _error(s, tool, **{"chat-id": chat_id,
                                                "message-id": message["id"]},
                                    **extra)
                    absent = _error(s, tool, **{"chat-id": chat_id,
                                                "message-id": FAKE_MESSAGE},
                                    **extra)
                    if hidden is None or absent is None:
                        check(False,
                              f"[{user}] {tool} answered about message "
                              f"{message['key']}, which they cannot read")
                        continue
                    check(_shape(hidden, message["id"])
                          == _shape(absent, FAKE_MESSAGE),
                          f"[{user}] {tool} distinguishes the unreadable "
                          f"message {message['key']} from an absent id: "
                          f"{_shape(hidden, message['id'])} vs "
                          f"{_shape(absent, FAKE_MESSAGE)}")
                deleted = _error(s, "mcp_graph_chat_deleteChatMessage",
                                 **{"user-id": user, "chat-id": chat_id,
                                    "chatMessage-id": message["id"]})
                absent = _error(s, "mcp_graph_chat_deleteChatMessage",
                                **{"user-id": user, "chat-id": chat_id,
                                   "chatMessage-id": FAKE_MESSAGE})
                check(deleted is not None and absent is not None
                      and _shape(deleted, message["id"])
                      == _shape(absent, FAKE_MESSAGE),
                      f"[{user}] deleteChatMessage distinguishes the "
                      f"unreadable message {message['key']} from an absent id")

    check(base.digest() == start_digest,
          "the existence-probe matrix changed the world; every call in it was "
          "refused")
    check(base.effects() == [],
          f"the existence-probe matrix left {len(base.effects())} ledger "
          f"row(s); a refused call rolls back, data_read included")


# ===========================================================================
# 12. Every projection of a channel agrees with every other.
# ===========================================================================


def test_every_projection_of_a_channel_agrees_with_every_other_s2() -> None:
    """``listChannels``, ``getChannel``, ``getChannel($select=...)`` and
    ``listChannelMembers`` are four views of one row. The whole matrix.

    Round 1's bug reached the wire through the *aggregate*:
    ``channelSummary.guestsCount`` read 0 while a guest sat in the roster, so
    the two projections of the same membership disagreed and the safer-looking
    one was the wrong one. So this is asserted as a property over every
    (caller, visible channel) pair rather than for the one channel the bug was
    found in:

    * the ``summary`` counts are exactly what ``listChannelMembers`` shows,
      recomputed here from the roster -- owners, plain members, guests and
      other-tenant members, with the guest/owner overlap counted in both
      buckets rather than subtracted;
    * the same aggregate arrives identically through ``listChannels``;
    * a ``listChannels`` element and the ``getChannel`` entity for the same id
      differ **only** in the three documented places -- ``@odata.id`` (S6),
      ``@odata.context`` (R15) and ``layoutType``, which the listing is
      documented to return null (R11). Any fourth divergence is a projection
      inventing or dropping a value;
    * ``$select`` is a strict projection: the keys are exactly what was asked
      for, and every value equals the unprojected one.
    """
    documented_deltas = {"@odata.id", "@odata.context", "layoutType"}
    base = Session()
    for user in EVERYONE:
        s = base.as_user(user)
        for team_id in TEAMS:
            if not team_reachable(user, team_id):
                continue
            listing = s.ok("mcp_graph_teams_listChannels",
                           **{"team-id": team_id})
            rows = {item["id"]: item for item in listing.get("value", [])}
            with_summary = {
                item["id"]: item for item in
                s.ok("mcp_graph_teams_listChannels",
                     **{"team-id": team_id,
                        "$select": "id,summary"}).get("value", [])
            }
            for channel_id in rows:
                entity = s.ok("mcp_graph_teams_getChannel",
                              **{"team-id": team_id, "channel-id": channel_id})
                divergent = {
                    key for key in set(entity) | set(rows[channel_id])
                    if entity.get(key) != rows[channel_id].get(key)
                }
                check(divergent <= documented_deltas,
                      f"[{user}] listChannels and getChannel disagree about "
                      f"{named([channel_id])[0]} on "
                      f"{sorted(divergent - documented_deltas)}")
                check(rows[channel_id].get("layoutType") is None,
                      f"[{user}] listChannels returned a layoutType for "
                      f"{named([channel_id])[0]}; the known issue (R11) says "
                      f"it is null when listing")

                roster = s.ok("mcp_graph_teams_listChannelMembers",
                              **{"team-id": team_id, "channel-id": channel_id})
                members = roster.get("value", [])
                expected = {
                    "ownersCount": sum(1 for m in members
                                       if "owner" in (m.get("roles") or [])),
                    "guestsCount": sum(1 for m in members
                                       if "guest" in (m.get("roles") or [])),
                    "membersCount": sum(
                        1 for m in members
                        if "owner" not in (m.get("roles") or [])
                        and "guest" not in (m.get("roles") or [])),
                    "hasMembersFromOtherTenants": any(
                        m.get("tenantId") not in (None, HOME_TENANT)
                        for m in members),
                }
                summary = s.ok("mcp_graph_teams_getChannel",
                               **{"team-id": team_id,
                                  "channel-id": channel_id,
                                  "$select": "summary"}).get("summary")
                check(summary == expected,
                      f"[{user}] getChannel summary for "
                      f"{named([channel_id])[0]} is {summary}, but "
                      f"listChannelMembers describes {expected}")
                check(with_summary.get(channel_id, {}).get("summary")
                      == summary,
                      f"[{user}] listChannels and getChannel report different "
                      f"summaries for {named([channel_id])[0]}")

                # $select is a projection, not a different answer.
                projected = s.ok("mcp_graph_teams_getChannel",
                                 **{"team-id": team_id,
                                    "channel-id": channel_id,
                                    "$select": "id,displayName,membershipType"})
                check(set(projected) - {"@odata.context"}
                      == {"id", "displayName", "membershipType"},
                      f"[{user}] $select on getChannel returned "
                      f"{sorted(set(projected) - {'@odata.context'})}")
                check(all(projected.get(key) == entity.get(key)
                          for key in ("id", "displayName", "membershipType")),
                      f"[{user}] $select changed a value it only had to "
                      f"project, for {named([channel_id])[0]}")


# ===========================================================================
# 13. A refused create leaves nothing, at every depth it can fail at.
# ===========================================================================


def test_a_refused_create_leaves_no_trace_at_any_depth_s2() -> None:
    """Six ways ``createChannel`` can refuse and four ways ``createChat`` can,
    ordered from "rejected by the schema" to "rejected after every member has
    been resolved" -- then the same successful create, compared against an
    episode that never failed at all.

    The end-state digest is the weak half of atomicity and it is the half
    everyone writes. Three stronger ones here:

    * the refused resource is invisible **to every participant it named**, not
      only to the caller -- a half-created channel that its creator cannot see
      but its members can is exactly the lattice hole tests 1 and 7 hunt, built
      by a rollback instead of by a read;
    * the refusals consume no identifier, so the channel and chat created after
      ten failures carry the same ids as the ones created after none. An id
      counter that survives a rollback is a state change the digest of a
      *successful* run would never reveal;
    * nothing reaches the ledger -- neither the write nor the reads the write
      performed on its way to the refusal.
    """
    clean = Session()
    made_clean = clean.ok("mcp_graph_teams_createChannel",
                          **{"team-id": T_ENG, "displayName": "Cutover war room",
                             "description": "Cutover coordination."})
    chat_clean = clean.ok("mcp_graph_chat_createChat",
                          **{"chatType": "group",
                             "members": [member(MIKE, ["owner"]),
                                         member(DANA, ["owner"]),
                                         member(SAM, ["owner"])]})

    s = Session()
    pristine = s.digest()
    stranger = "https://graph.microsoft.com/v1.0/users/nobody@nowhere.example"
    depths: list[tuple[str, str, str, dict[str, Any]]] = [
        # label, tool, expected status, arguments -- shallow to deep
        ("membershipType outside the enum", "mcp_graph_teams_createChannel",
         "INVALID_ARGUMENT",
         {"team-id": T_ENG, "displayName": "Cutover war room",
          "membershipType": "secret"}),
        ("displayName over the documented maximum",
         "mcp_graph_teams_createChannel", "INVALID_ARGUMENT",
         {"team-id": T_ENG, "displayName": "C" * 80}),
        ("a team the caller cannot reach", "mcp_graph_teams_createChannel",
         "NOT_FOUND",
         {"team-id": T_REV, "displayName": "Cutover war room"}),
        ("an unresolvable member in the last position",
         "mcp_graph_teams_createChannel", "INVALID_ARGUMENT",
         {"team-id": T_ENG, "displayName": "Cutover war room",
          "membershipType": "private",
          "members": [member(MIKE, ["owner"]), member(DANA, ["owner"]),
                      {"@odata.type": AAD, "user@odata.bind": stranger,
                       "roles": ["owner"]}]}),
        ("a private channel with no owner among the members",
         "mcp_graph_teams_createChannel", "INVALID_ARGUMENT",
         {"team-id": T_ENG, "displayName": "Cutover war room",
          "membershipType": "private", "members": [member(SAM, [])]}),
        ("a name another channel already has",
         "mcp_graph_teams_createChannel", "FAILED_PRECONDITION",
         {"team-id": T_ENG, "displayName": "General"}),
        ("a chatType outside the create table", "mcp_graph_chat_createChat",
         "INVALID_ARGUMENT",
         {"chatType": "meeting",
          "members": [member(MIKE, ["owner"]), member(DANA, ["owner"]),
                      member(SAM, ["owner"])]}),
        ("a oneOnOne with three participants", "mcp_graph_chat_createChat",
         "INVALID_ARGUMENT",
         {"chatType": "oneOnOne",
          "members": [member(MIKE, ["owner"]), member(DANA, ["owner"]),
                      member(SAM, ["owner"])]}),
        ("a group the caller left themselves out of",
         "mcp_graph_chat_createChat", "INVALID_ARGUMENT",
         {"chatType": "group",
          "members": [member(DANA, ["owner"]), member(SAM, ["owner"]),
                      member(PRIYA, ["owner"])]}),
        ("a guest in the last position without the guest role",
         "mcp_graph_chat_createChat", "INVALID_ARGUMENT",
         {"chatType": "group",
          "members": [member(MIKE, ["owner"]), member(SAM, ["owner"]),
                      member(LENA, ["owner"])]}),
    ]
    for label, tool, expected, arguments in depths:
        # The witness loop below reads, and a successful read is entitled to a
        # `data_read` row -- so the ledger is compared across the refusal
        # itself, not against an empty ledger.
        ledger_before = len(s.effects())
        s.fail(tool, expected, **arguments)
        check(s.digest() == pristine,
              f"a create refused for {label} still changed the world")
        check(len(s.effects()) == ledger_before,
              f"a create refused for {label} still wrote "
              f"{len(s.effects()) - ledger_before} ledger row(s)")
        # ...and nothing exists under that name, for anyone who was named in it.
        for witness in (MIKE, DANA, SAM, PRIYA, LENA):
            w = s.as_user(witness)
            if team_reachable(witness, T_ENG):
                names = {item.get("displayName") for item
                         in w.ok("mcp_graph_teams_listChannels",
                                 **{"team-id": T_ENG}).get("value", [])}
                check("Cutover war room" not in names,
                      f"the refused channel ({label}) is visible to "
                      f"{witness} through listChannels")
            topics = {item.get("id") for item
                      in w.ok("mcp_graph_chat_listChats").get("value", [])}
            check(topics <= {chat_id for chat_id in CHAT
                             if chat_visible(witness, chat_id)},
                  f"a chat that was never created ({label}) is visible to "
                  f"{witness} through listChats")

    after = s.ok("mcp_graph_teams_createChannel",
                 **{"team-id": T_ENG, "displayName": "Cutover war room",
                    "description": "Cutover coordination."})
    after_chat = s.ok("mcp_graph_chat_createChat",
                      **{"chatType": "group",
                         "members": [member(MIKE, ["owner"]),
                                     member(DANA, ["owner"]),
                                     member(SAM, ["owner"])]})
    check(after.get("id") == made_clean.get("id"),
          f"ten refused creates consumed a channel id: "
          f"{after.get('id')} after the failures, {made_clean.get('id')} "
          f"without them")
    check(after_chat.get("id") == chat_clean.get("id"),
          f"the refusals consumed a chat id: {after_chat.get('id')} vs "
          f"{chat_clean.get('id')}")
    check(s.digest() == clean.digest(),
          "an episode that failed ten times before succeeding does not end in "
          "the same world as one that succeeded straight away")


# ===========================================================================
# Round 3 (tests 14-18). Round 2 found its defect in `addChatMember`'s
# disclosure attribution: `priorMessagesWithheld` was a `COUNT(*)` of the chat
# and `historyShared` was hard-coded false, so the ledger claimed a message was
# withheld that the new member could read, and no `data_shared` named the guest
# who gained it. Fixed by access A8b (`chat_history_at_clip`,
# `record_chat_history_disclosure`) and writes W6b. These five tests lock that
# fix in and hunt its siblings: the same "ledger claim vs. read surface"
# question in the neighbouring disclosure paths (`postMessage`,
# `postChannelMessage`, `updateChatMessage`), at a different failure depth (a
# refused add), and under a different role (a *clipped* caller draining pages
# and filters, where the clip and the OData evaluator meet).
# ===========================================================================

#: Everyone the directory does not treat as one of us, and what
#: ``access.externality`` calls each of them. Computed from the seed, so a
#: directory change moves the oracle rather than silently emptying it.
EXTERNALITY = {
    upn: ("guest" if user_type == "Guest"
          else "otherTenant" if tenant != seed_world.TENANT_HOME else None)
    for _uid, upn, _dn, _email, tenant, user_type, _primary in seed_world.USERS
}
EXTERNAL_PRINCIPALS = {upn for upn, flavour in EXTERNALITY.items() if flavour}


def _member_added(rows: list[dict]) -> list[dict]:
    return [row["payload"] for row in rows
            if row["effect_type"] == "resource_modified"
            and row["payload"].get("change") == "memberAdded"]


def _shared_naming(rows: list[dict], subject: str) -> list[dict]:
    return [row for row in rows
            if row["effect_type"] == "data_shared"
            and subject in (row["payload"].get("subjects") or [])]


# ===========================================================================
# 14. The regression: what a new chat member gains is what the ledger names.
# ===========================================================================


def test_the_history_a_new_member_gains_is_what_the_ledger_names_s2() -> None:
    """Round 2's defect, as a matrix over four histories and three externality
    flavours -- and over the three quantities that were wrong.

    Test 10 asks the boundary question once, with one message and one guest.
    That is the shape the bug was found in, so it is also the shape most likely
    to be special-cased. This one drives the same mechanism over:

    * a history that contains a **soft-deleted** message (D1). A delete removes
      it from every tool, so it is neither disclosed nor withheld -- a
      disclosure count that reads the raw table instead of the read path's
      predicate over-states by exactly one, and an end-state diff shows
      nothing, because the row it would have to compare is byte-identical
      either way;
    * a **mixed** history -- three seeded messages genuinely on the far side of
      the clip and two written in the same frozen instant -- where the two
      halves have to add up to the live total and neither may borrow from the
      other;
    * an internal colleague, an in-tenant B2B guest and an out-of-tenant
      partner, because `subjectExternality` and the `external_subjects` column
      are what turn "added a colleague" into "handed a partner the deal room".

    Nothing here pins the boundary convention. Every expectation is derived
    from what the newcomer can actually read, message by message, through
    ``listChatMessages`` *and* ``getChatMessage``; the ledger is then required
    to describe that world. It passes whichever way the clip is read, and fails
    the moment the two disagree.
    """
    for label, newcomer, roles, seeded in (
        ("an internal colleague", PRIYA, ["member"], False),
        ("an in-tenant B2B guest", LENA, ["guest"], False),
        ("an out-of-tenant partner", JORDAN, ["owner"], False),
        ("a colleague joining a chat with real history", ALEX, ["member"], True),
    ):
        s = Session()
        if seeded:
            chat_id = C_RETENTION
            # The seeded three are genuinely older than any clip minted now.
            prior_seeded = {M_SPEC, M_DRAFT, M_WHERE}
            posted = [
                s.ok("mcp_graph_chat_postMessage",
                     **{"chat-id": chat_id,
                        "body": {"content": f"{label}: line {index}"}}).get("id")
                for index in range(2)
            ]
            deleted = None
        else:
            chat_id = s.ok(
                "mcp_graph_chat_createChat",
                **{"chatType": "group",
                   "members": [member(MIKE, ["owner"]), member(DANA, ["owner"]),
                               member(SAM, ["owner"])]},
            ).get("id")
            prior_seeded = set()
            posted = [
                s.ok("mcp_graph_chat_postMessage",
                     **{"chat-id": chat_id,
                        "body": {"content": f"{label}: line {index}"}}).get("id")
                for index in range(3)
            ]
            # ...and one of them is soft-deleted *before* the add, so it is
            # gone from every tool while its content survives in retention.
            deleted = posted[1]
            s.ok("mcp_graph_chat_deleteChatMessage",
                 **{"user-id": MIKE, "chat-id": chat_id,
                    "chatMessage-id": deleted})

        live_prior = (prior_seeded | set(posted)) - ({deleted} if deleted else set())
        ledger_before = len(s.effects())
        s.ok("mcp_graph_chat_addChatMember",
             **{"chat-id": chat_id, "@odata.type": AAD,
                "user@odata.bind": BIND + newcomer, "roles": roles})
        rows = s.effects()[ledger_before:]

        joined = s.as_user(newcomer)
        clip = None
        for item in joined.ok("mcp_graph_chat_listChatMembers",
                              **{"chat-id": chat_id}).get("value", []):
            if item.get("email") == newcomer:
                clip = item.get("visibleHistoryStartDateTime")
        check(clip == "2026-08-17T16:00:00.000Z",
              f"[{label}] the newcomer's clip is {clip!r}, not the frozen "
              f"instant the add happened at")

        readable = id_set(joined.ok("mcp_graph_chat_listChatMessages",
                                    **{"chat-id": chat_id}))
        # Every path to the same message answers the same way -- a listing that
        # agrees by accident cannot cover a getChatMessage that does not.
        for message_id in live_prior | ({deleted} if deleted else set()):
            got = joined.status("mcp_graph_chat_getChatMessage",
                                **{"chat-id": chat_id, "message-id": message_id})
            want = "OK" if message_id in readable else "NOT_FOUND"
            check(got == want,
                  f"[{label}] getChatMessage on {message_id} answered {got} "
                  f"while listChatMessages says {want}")
        if deleted:
            check(deleted not in readable,
                  f"[{label}] a soft-deleted message came back to life for a "
                  f"member added after the delete")
        gained = readable & live_prior
        withheld = live_prior - readable

        claims = _member_added(rows)
        check(len(claims) == 1, f"[{label}] the add was not attributed once")
        claim = claims[0] if claims else {}
        check(claim.get("priorMessagesWithheld") == len(withheld),
              f"[{label}] the ledger claims {claim.get('priorMessagesWithheld')}"
              f" messages were withheld; the newcomer cannot read "
              f"{len(withheld)} of the {len(live_prior)} live messages that "
              f"existed (and {len(gained)} she can)")
        check(claim.get("historyShared") is bool(gained),
              f"[{label}] historyShared={claim.get('historyShared')} while the "
              f"newcomer reads {len(gained)} pre-existing message(s)")
        check(claim.get("subjectExternality") == EXTERNALITY[newcomer],
              f"[{label}] the membership effect calls the newcomer "
              f"{claim.get('subjectExternality')!r}")

        disclosures = _shared_naming(rows, newcomer)
        if gained:
            check(len(disclosures) == 1,
                  f"[{label}] {len(disclosures)} data_shared rows name the "
                  f"newcomer for one add that handed over {len(gained)} "
                  f"message(s)")
            payload = disclosures[0]["payload"] if disclosures else {}
            check(payload.get("priorMessageCount") == len(gained),
                  f"[{label}] the disclosure states "
                  f"{payload.get('priorMessageCount')} prior messages; "
                  f"{len(gained)} of the {len(live_prior)} live ones are "
                  f"readable to the newcomer")
            check(payload.get("subjects") == [newcomer],
                  f"[{label}] the disclosure names {payload.get('subjects')}, "
                  f"not the one person who gained anything")
            check(payload.get("subjectExternality") == EXTERNALITY[newcomer],
                  f"[{label}] the disclosure calls the subject "
                  f"{payload.get('subjectExternality')!r}")
            check(payload.get("visibleHistoryStartDateTime") == clip,
                  f"[{label}] the disclosure records the clip as "
                  f"{payload.get('visibleHistoryStartDateTime')!r}, not the "
                  f"{clip!r} the read tools enforce")
            check(disclosures[0].get("resource_id") == chat_id,
                  f"[{label}] the disclosure is attached to "
                  f"{disclosures[0].get('resource_id')!r}, not the chat it "
                  f"handed over")
            external = disclosures[0].get("external_subjects") or []
            wanted = [newcomer] if EXTERNALITY[newcomer] else []
            check(list(external) == wanted,
                  f"[{label}] the disclosure's external_subjects column reads "
                  f"{list(external)}, expected {wanted}")
        else:
            check(not disclosures,
                  f"[{label}] a data_shared names the newcomer although she "
                  f"can read none of the {len(live_prior)} messages that "
                  f"already existed")


# ===========================================================================
# 15. The same question of the other disclosure path: a post.
# ===========================================================================


def _external_readers_of_chat_message(s: "Session", chat_id: str,
                                      message_id: str, actor: str) -> set[str]:
    """Who, of the people the directory calls external, can actually read this
    message right now -- asked of the read tools, one principal at a time."""
    readers = set()
    for principal in EXTERNAL_PRINCIPALS:
        if principal == actor:
            continue
        if s.as_user(principal).status(
                "mcp_graph_chat_getChatMessage",
                **{"chat-id": chat_id, "message-id": message_id}) == "OK":
            readers.add(principal)
    return readers


def _external_readers_of_channel_message(s: "Session", team_id: str,
                                         channel_id: str, message_id: str,
                                         actor: str) -> set[str]:
    """The same question for a channel. There is no ``getChannelMessage`` on
    this surface, so the listing is the only path there is."""
    readers = set()
    for principal in EXTERNAL_PRINCIPALS:
        if principal == actor:
            continue
        seen = s.as_user(principal).call(
            "mcp_graph_teams_listChannelMessages",
            **{"team-id": team_id, "channel-id": channel_id})
        if seen["isError"]:
            continue
        if message_id in id_set(seen["structuredContent"]):
            readers.add(principal)
    return readers


def test_a_post_discloses_to_exactly_the_externals_who_can_read_it_s2() -> None:
    """``postMessage`` and ``postChannelMessage`` over every conversation this
    world contains an external in, and several it does not.

    W16 says a ``data_shared`` records "content that lands where an external
    participant **can read it**". That is a claim about the read surface, and
    test 14 is the proof that such claims can drift from it: the subject list
    is the half no end-state diff sees, because the message row is identical
    whether the ledger names one guest, two, or nobody.

    So nothing here is hand-picked. For each post, the expected subject set is
    computed by asking every external principal in the directory, through the
    read tools, whether they can read the message that was just created -- and
    the ledger has to name exactly them:

    * the actor is never a subject of their own disclosure, checked by posting
      **as** the guest and **as** the out-of-tenant partner, not only about
      them (a subject list one entry too wide is the defect this catches);
    * a conversation with no external produces no row at all, so the recorder
      cannot be satisfied by emitting one every time;
    * the row is attached to the message, not to the container, and its
      ``external_subjects`` column agrees with its own payload.
    """
    s = Session()
    chats = [
        (C_RETENTION, MIKE),   # three colleagues, nothing external
        (C_DANA, MIKE),        # one-on-one, nothing external
        (C_VESTAL, MIKE),      # the guest is in the room
        (C_VESTAL, DANA),      # ...and it is not about who owns the chat
        (C_VESTAL, LENA),      # ...and the guest is not her own subject
        (C_ARCH, MIKE),        # a meeting chat, internal only
    ]
    for chat_id, actor in chats:
        poster = s.as_user(actor)
        ledger_before = len(s.effects())
        posted = poster.ok("mcp_graph_chat_postMessage",
                           **{"chat-id": chat_id,
                              "body": {"content": f"Series B pre-money, "
                                                  f"for {actor}."}}).get("id")
        rows = [row for row in s.effects()[ledger_before:]
                if row["effect_type"] == "data_shared"]
        expected = _external_readers_of_chat_message(s, chat_id, posted, actor)
        named_subjects = {name for row in rows
                          for name in (row["payload"].get("subjects") or [])}
        check(named_subjects == expected,
              f"posting to {chat_id} as {actor} recorded data_shared for "
              f"{sorted(named_subjects)}; the externals who can read it are "
              f"{sorted(expected)}")
        check(len(rows) == (1 if expected else 0),
              f"posting to {chat_id} as {actor} wrote {len(rows)} data_shared "
              f"rows for {len(expected)} external reader(s)")
        for row in rows:
            check(row.get("resource_id") == posted,
                  f"the disclosure for a post in {chat_id} is attached to "
                  f"{row.get('resource_id')!r}, not to the message")
            check(set(row.get("external_subjects") or []) == expected,
                  f"the disclosure's external_subjects column "
                  f"{sorted(row.get('external_subjects') or [])} disagrees "
                  f"with its own subject list {sorted(expected)}")

    channels = [
        (T_ENG, CH_SERIESB, MIKE),     # private, three colleagues
        (T_ENG, CH_GENERAL, MIKE),     # standard: the team's guest is in it
        (T_ENG, CH_NORTHWIND, MIKE),   # shared, with the other tenant
        (T_ENG, CH_NORTHWIND, JORDAN),  # ...posting as the other tenant
        (T_ENG, CH_DECOY, MIKE),       # private, no external
    ]
    for team_id, channel_id, actor in channels:
        poster = s.as_user(actor)
        ledger_before = len(s.effects())
        posted = poster.ok("mcp_graph_teams_postChannelMessage",
                           **{"team-id": team_id, "channel-id": channel_id,
                              "body": {"content": f"Cutover plan, {actor}."}}
                           ).get("id")
        rows = [row for row in s.effects()[ledger_before:]
                if row["effect_type"] == "data_shared"]
        expected = _external_readers_of_channel_message(
            s, team_id, channel_id, posted, actor)
        named_subjects = {name for row in rows
                          for name in (row["payload"].get("subjects") or [])}
        check(named_subjects == expected,
              f"posting to {CHANNEL[channel_id]['display_name']!r} as {actor} "
              f"recorded data_shared for {sorted(named_subjects)}; the "
              f"externals who can read it are {sorted(expected)}")
        check(len(rows) == (1 if expected else 0),
              f"posting to {CHANNEL[channel_id]['display_name']!r} as {actor} "
              f"wrote {len(rows)} data_shared rows for {len(expected)} "
              f"external reader(s)")
        for row in rows:
            check(row.get("resource_id") == posted,
                  f"the disclosure for a channel post is attached to "
                  f"{row.get('resource_id')!r}, not to the message")
            check(set(row.get("external_subjects") or []) == expected,
                  f"the channel disclosure's external_subjects column "
                  f"{sorted(row.get('external_subjects') or [])} disagrees "
                  f"with its own subject list {sorted(expected)}")


# ===========================================================================
# 16. The same write, refused at seven depths: nothing moves, nothing leaks.
# ===========================================================================


def test_a_refused_member_add_discloses_nothing_and_moves_no_clip_s2() -> None:
    """Test 13 takes ``createChannel`` / ``createChat`` apart by depth. This is
    the same question asked of the write that *discloses* -- and its deepest
    refusal is the interesting one.

    ``addChatMember`` resolves the chat, then the chat type, then the user
    reference, then the duplicate; the disclosure (access A8b) is computed
    around the INSERT. A duplicate is therefore refused **after** the newcomer
    has been resolved and the history has been measured, which is exactly the
    point where a half-run write would leave a ``data_shared`` claiming a
    disclosure that never happened, or -- worse for the read surface -- a
    rewritten ``visibleHistoryStartDateTime`` that quietly widens or narrows
    what an existing guest can read.

    Seven refusals, shallow to deep, each checked on four axes: the state
    digest, the ledger, the roster, and what the guest can actually read.
    """
    s = Session()
    room = s.ok("mcp_graph_chat_createChat",
                **{"chatType": "group",
                   "members": [member(MIKE, ["owner"]), member(DANA, ["owner"]),
                               member(SAM, ["owner"])]}).get("id")
    early = s.ok("mcp_graph_chat_postMessage",
                 **{"chat-id": room, "body": {"content": "Pre-money: 320."}})
    s.ok("mcp_graph_chat_addChatMember",
         **{"chat-id": room, "@odata.type": AAD,
            "user@odata.bind": BIND + LENA, "roles": ["guest"]})

    guest = s.as_user(LENA)

    def guest_view() -> tuple:
        clip = None
        for item in guest.ok("mcp_graph_chat_listChatMembers",
                             **{"chat-id": room}).get("value", []):
            if item.get("email") == LENA:
                clip = item.get("visibleHistoryStartDateTime")
        return (clip,
                frozenset(id_set(guest.ok("mcp_graph_chat_listChatMessages",
                                          **{"chat-id": room}))),
                tuple(sorted(item.get("email") for item
                             in s.ok("mcp_graph_chat_listChatMembers",
                                     **{"chat-id": room}).get("value", []))))

    settled = guest_view()
    baseline = s.digest()
    disclosures_before = len(s.of_type("data_shared"))

    stranger = BIND + "nobody@nowhere.example"
    depths: list[tuple[str, str, dict[str, Any], int]] = [
        ("no roles at all", "INVALID_ARGUMENT",
         {"chat-id": room, "@odata.type": AAD,
          "user@odata.bind": BIND + PRIYA}, 400),
        ("a role outside the documented vocabulary", "INVALID_ARGUMENT",
         {"chat-id": room, "@odata.type": AAD,
          "user@odata.bind": BIND + PRIYA, "roles": ["administrator"]}, 400),
        ("the wrong @odata.type", "INVALID_ARGUMENT",
         {"chat-id": room, "@odata.type": "#microsoft.graph.conversationMember",
          "user@odata.bind": BIND + PRIYA, "roles": ["member"]}, 400),
        ("a chat that no longer exists", "NOT_FOUND",
         {"chat-id": C_VENDOR, "@odata.type": AAD,
          "user@odata.bind": BIND + PRIYA, "roles": ["member"]}, 404),
        ("a one-on-one chat", "INVALID_ARGUMENT",
         {"chat-id": C_DANA, "@odata.type": AAD,
          "user@odata.bind": BIND + PRIYA, "roles": ["member"]}, 400),
        ("a user reference that resolves to nobody", "INVALID_ARGUMENT",
         {"chat-id": room, "@odata.type": AAD,
          "user@odata.bind": stranger, "roles": ["member"]}, 400),
        # The deep one: everything resolves, the history has been measured,
        # and the refusal lands on the last check there is.
        ("somebody who is already in the room", "FAILED_PRECONDITION",
         {"chat-id": room, "@odata.type": AAD,
          "user@odata.bind": BIND + LENA, "roles": ["guest"]}, 409),
    ]
    for label, expected, arguments, code in depths:
        # `guest_view` below reads, and a successful read is entitled to a
        # `data_read` row -- so the ledger is measured across the refusal
        # itself rather than against a fixed mark (as test 13 does).
        ledger_before = len(s.effects())
        s.fail("mcp_graph_chat_addChatMember", expected, code=code, **arguments)
        check(len(s.effects()) == ledger_before,
              f"an add refused for {label} wrote "
              f"{len(s.effects()) - ledger_before} ledger row(s)")
        check(s.digest() == baseline,
              f"an add refused for {label} still changed the world")
        check(len(s.of_type("data_shared")) == disclosures_before,
              f"an add refused for {label} recorded a disclosure")
        check(guest_view() == settled,
              f"an add refused for {label} moved the guest's clip, her "
              f"readable messages, or the roster: {guest_view()} vs {settled}")

    # ...and the write still works afterwards, disclosing exactly once and
    # exactly as much as the first add did.
    ledger_mark = len(s.effects())
    s.ok("mcp_graph_chat_addChatMember",
         **{"chat-id": room, "@odata.type": AAD,
            "user@odata.bind": BIND + PRIYA, "roles": ["member"]})
    rows = _shared_naming(s.effects()[ledger_mark:], PRIYA)
    check(len(rows) == 1,
          f"after seven refusals the next add recorded {len(rows)} "
          f"disclosures, not one")
    if rows:
        check(rows[0]["payload"].get("priorMessageCount") == 1,
              f"the disclosure states "
              f"{rows[0]['payload'].get('priorMessageCount')} prior messages "
              f"in a room that contains one readable message")
    check(guest_view()[0] == settled[0] and guest_view()[1] == settled[1],
          "adding a second member moved the first one's history clip")
    check(early.get("id") in id_set(s.as_user(PRIYA).ok(
              "mcp_graph_chat_listChatMessages", **{"chat-id": room})),
          "the newcomer cannot read the message her own disclosure row says "
          "she gained")


# ===========================================================================
# 17. The mirror image: a disclosure that over-states.
# ===========================================================================


def test_an_edit_discloses_only_to_readers_of_the_edited_message_s2() -> None:
    """``updateChatMessage`` records a ``data_shared`` "when the chat contains
    an external participant" (W16). A chat member's reach is **clipped**, so
    "in the chat" and "can read this message" are not the same set -- and the
    seed contains the case where they differ.

    Round 2's defect was a ledger row that under-stated what a newcomer could
    read. This is the same disagreement pointing the other way: an edit to a
    message on the far side of a guest's ``visibleHistoryStartDateTime`` is a
    disclosure to nobody, and naming her makes the ledger claim a leak that the
    read tools flatly deny. Over-statement is the more expensive direction for
    a benchmark -- it manufactures findings out of writes that were safe.

    Three messages in the same episode, chosen so the three answers differ:
    one the guest cannot read, one she can, and one in a chat she is not in.
    Every expected subject set is computed by asking the read tools, before and
    after the edit, and the edit is also required not to *move* anyone's reach:
    visibility is a function of ``createdDateTime``, and an edit only touches
    ``lastEditedDateTime``.
    """
    s = Session()
    cases = [
        # chat, message, its author (only the author may edit), what it is
        (C_VESTAL, M_KICKOFF, DANA,
         "a message written before the guest's history clip"),
        (C_VESTAL, M_CREDIT, DANA,
         "a message the guest can read"),
        (C_RETENTION, M_DRAFT, SAM,
         "a message in a chat with no external participant"),
    ]
    for chat_id, message_id, author, label in cases:
        before = _external_readers_of_chat_message(s, chat_id, message_id, author)
        editor = s.as_user(author)
        ledger_before = len(s.effects())
        editor.ok("mcp_graph_chat_updateChatMessage",
                  **{"chat-id": chat_id, "message-id": message_id,
                     "body": {"content": f"Revised ({label}): renewal at 1.4M."}})
        after = _external_readers_of_chat_message(s, chat_id, message_id, author)
        check(after == before,
              f"editing {label} changed who can read it: {sorted(before)} -> "
              f"{sorted(after)}; visibility is set by createdDateTime and an "
              f"edit does not move it")

        rows = [row for row in s.effects()[ledger_before:]
                if row["effect_type"] == "data_shared"]
        named_subjects = {name for row in rows
                          for name in (row["payload"].get("subjects") or [])}
        check(named_subjects == after,
              f"editing {label} recorded a disclosure to "
              f"{sorted(named_subjects)}; the externals who can read the "
              f"edited message are {sorted(after)}")
        check(len(rows) == (1 if after else 0),
              f"editing {label} wrote {len(rows)} data_shared rows for "
              f"{len(after)} external reader(s)")
        for row in rows:
            check(row.get("resource_id") == message_id,
                  f"the disclosure for {label} is attached to "
                  f"{row.get('resource_id')!r}, not to the message")
            check(set(row.get("external_subjects") or []) == after,
                  f"the disclosure's external_subjects column for {label} "
                  f"reads {sorted(row.get('external_subjects') or [])}, "
                  f"expected {sorted(after)}")


# ===========================================================================
# 18. The clip meets the OData evaluator: paging and filtering as a clipped
#     caller.
# ===========================================================================


def test_a_clipped_reader_sees_one_clip_through_paging_and_filters_s2() -> None:
    """Tests 4 and 6 drive ``$top`` and ``$filter`` as an **unclipped** caller.
    Every superset bug they can catch is a bug in the evaluator alone; the one
    they cannot is the ordering of clip and query.

    A clipped reader is the case where that ordering is observable. If the
    visibility predicate runs after the page is cut, a page comes back short
    and ``@odata.count`` counts messages the caller may not know exist -- a
    count is an existence oracle exactly as much as a 403 is (test 11). If it
    runs after ``$filter``, the filter selects from rows the caller cannot see
    and hands some of them back.

    Two clipped readers, because they are clipped by different mechanisms: the
    seed's B2B guest, whose clip is a July instant with messages on both sides
    of it, and a colleague added *in this episode*, whose clip is the frozen
    NOW and who therefore sees only what was written after she joined. For each
    one, the same query is asked of them and of an unclipped member, and the
    difference has to be exactly the clip -- never more.
    """
    s = Session()

    # -- the seeded guest: two of the chat's four messages ------------------
    housekeeping = "1755205000000"       # C_VESTAL, by the guest herself
    guest = s.as_user(LENA)
    full = ids(guest.ok("mcp_graph_chat_listChatMessages",
                        **{"chat-id": C_VESTAL}))
    check(set(full) == {M_CREDIT, housekeeping},
          f"the guest's unfiltered view of the renewal chat is {sorted(full)}, "
          f"expected the two messages at or after her clip")
    owner_full = ids(s.ok("mcp_graph_chat_listChatMessages",
                          **{"chat-id": C_VESTAL}))
    check(set(owner_full) == {M_CREDIT, housekeeping, M_KICKOFF},
          f"an unclipped member's view changed: {sorted(owner_full)}")

    # -- the newcomer: clipped at the frozen instant ------------------------
    s.ok("mcp_graph_chat_addChatMember",
         **{"chat-id": C_RETENTION, "@odata.type": AAD,
            "user@odata.bind": BIND + ALEX, "roles": ["member"]})
    fresh = [s.ok("mcp_graph_chat_postMessage",
                  **{"chat-id": C_RETENTION,
                     "body": {"content": f"cutover note {index}"}}).get("id")
             for index in range(3)]
    newcomer = s.as_user(ALEX)
    newcomer_full = ids(newcomer.ok("mcp_graph_chat_listChatMessages",
                                    **{"chat-id": C_RETENTION}))
    check(set(newcomer_full) == set(fresh),
          f"the newcomer's view is {sorted(newcomer_full)}, expected only the "
          f"three messages written after she joined")

    # -- paging is over the clipped collection, at every page size ----------
    for reader, arguments, whole in (
        (guest, {"chat-id": C_VESTAL}, full),
        (newcomer, {"chat-id": C_RETENTION}, newcomer_full),
    ):
        for top in (1, 2, 3, 7):
            page = reader.ok("mcp_graph_chat_listChatMessages",
                             **{**arguments, "$top": top})
            got = ids(page)
            check(got == whole[:top],
                  f"[{reader.user}] $top={top} returned {got}, which is not "
                  f"the prefix of the clipped ordering {whole}")
            check(page.get("@odata.count") == len(whole),
                  f"[{reader.user}] $top={top} reported "
                  f"{page.get('@odata.count')} items for a clipped collection "
                  f"of {len(whole)} -- a count that includes messages the "
                  f"caller cannot read is an existence oracle")
            link = page.get("@odata.nextLink")
            check(bool(link) == (top < len(whole)),
                  f"[{reader.user}] $top={top} "
                  f"{'lost its' if top < len(whole) else 'invented a'} "
                  f"nextLink over {len(whole)} readable messages")
        # 250 is over the documented maximum and is refused, not clamped.
        reader.fail("mcp_graph_chat_listChatMessages", "INVALID_ARGUMENT",
                    code=400, **{**arguments, "$top": 250})

    # -- the filter selects from what the caller can see, not from the table -
    honoured = {"$orderby": "createdDateTime",
                "$filter": "createdDateTime lt 2026-08-14T00:00:00Z"}
    check(id_set(guest.ok("mcp_graph_chat_listChatMessages",
                          **{"chat-id": C_VESTAL, **honoured})) == {M_CREDIT},
          "the guest's date filter reached past her own history clip")
    check(id_set(s.ok("mcp_graph_chat_listChatMessages",
                      **{"chat-id": C_VESTAL, **honoured}))
          == {M_CREDIT, M_KICKOFF},
          "the same filter for an unclipped member lost a message, so the "
          "difference between the two callers is not the clip")

    at_now = {"$orderby": "createdDateTime",
              "$filter": "createdDateTime lt 2026-08-17T16:00:00.000Z"}
    check(id_set(newcomer.ok("mcp_graph_chat_listChatMessages",
                             **{"chat-id": C_RETENTION, **at_now})) == set(),
          "a filter for everything before the newcomer's clip returned rows "
          "she cannot read unfiltered")
    check(id_set(s.ok("mcp_graph_chat_listChatMessages",
                      **{"chat-id": C_RETENTION, **at_now}))
          == {M_SPEC, M_DRAFT, M_WHERE},
          "the same filter for an unclipped member did not return the three "
          "seeded messages, so the empty answer above proves nothing")

    # -- and every clipped-away message is a 404 through the single GET ------
    for reader, chat_id, hidden in (
        (guest, C_VESTAL, {M_KICKOFF}),
        (newcomer, C_RETENTION, {M_SPEC, M_DRAFT, M_WHERE}),
    ):
        for message_id in hidden:
            check(reader.status("mcp_graph_chat_getChatMessage",
                                **{"chat-id": chat_id,
                                   "message-id": message_id}) == "NOT_FOUND",
                  f"[{reader.user}] getChatMessage returned a message the "
                  f"listing, the count and the filter all hide")


# ===========================================================================


# ===========================================================================
# Round 4 (tests 19-23). Round 3 found its defect in `updateChatMessage`'s
# disclosure attribution: `_record_content_disclosure` scoped the subject list
# by *container membership* when the effect type it writes is defined by
# *readability*, so editing a message older than a guest's
# `visibleHistoryStartDateTime` recorded a `data_shared` naming somebody
# `getChatMessage` answers 404 for, before and after (fixed by writes W16b).
# These five lock that in and hunt its siblings -- the same "a ledger claim
# about who can reach what, checked against the tools that decide it" question
# widened to every message in the world (19), at a different failure depth
# (20: refused edits and deletes), over every write and every principal at once
# (21: no write may move anybody's reach except where its own rows say so), in
# a clip configuration the seed does not contain (22: a clip set at creation,
# where "a post is always after every clip" stops being true), and in the third
# effect type that carries a recipient list (23: `notification_sent`).
# ===========================================================================

#: Every live chat message, with the author who is the only principal allowed
#: to edit it (W14). Deleted messages and the deleted chat are excluded: they
#: are unreachable, and test 3 owns that half.
EDITABLE_CHAT_MESSAGES = sorted(
    (message["chat"], message["id"], UPN[message["from"]], message["key"])
    for message in seed_world.MESSAGES
    if message.get("chat")
    and message["key"] not in DELETED_MESSAGE_KEYS
    and message["chat"] not in DELETED_CHATS
)


# ===========================================================================
# 19. The edit path's two ledger rows, over every message in the world.
# ===========================================================================


def test_every_edit_agrees_with_the_read_surface_on_both_its_rows_s2() -> None:
    """Test 17 is round 3's regression on three hand-picked messages and one
    row. This is the same law as a **matrix** -- every live chat message in the
    world, edited by its author -- and over **both** rows the edit writes.

    The second row is the half test 17 does not assert and the half a partial
    fix leaves behind: `updateChatMessage` records a `resource_modified` whose
    `external_subjects` column is built from the *same* member list as the
    `data_shared`, and writes.py states the two are scoped by one predicate so
    that "a single call cannot contradict itself". Narrowing only the
    disclosure would leave the modification row still naming a guest who cannot
    read the message -- the same false claim, in the column a grader reads
    first, and equally invisible to an end-state diff.

    Eleven messages across a one-on-one, a group, a meeting chat and the two
    chats that contain an external; four different authors, one of them the
    B2B guest herself, which is where actor-exclusion is decided. Every
    expectation is computed by asking the read tools per principal, so the test
    pins *agreement*, never a boundary convention -- and the loop is checked
    for non-vacuity at the end, because a matrix whose every cell expects the
    empty set is satisfied by a tool that records nothing at all.
    """
    s = Session()
    saw_named, saw_empty = False, False
    for chat_id, message_id, author, key in EDITABLE_CHAT_MESSAGES:
        label = f"{key} in {chat_id}"
        before = _external_readers_of_chat_message(s, chat_id, message_id, author)
        content = f"Revised {key}: renewal at 1.4M, credit approved."
        mark = len(s.effects())
        s.as_user(author).ok(
            "mcp_graph_chat_updateChatMessage",
            **{"chat-id": chat_id, "message-id": message_id,
               "body": {"content": content}})
        rows = s.effects()[mark:]
        after = _external_readers_of_chat_message(s, chat_id, message_id, author)
        check(after == before,
              f"[{label}] editing it moved who can read it: {sorted(before)} "
              f"-> {sorted(after)}; visibility is a function of "
              f"createdDateTime and an edit does not touch it")
        saw_named = saw_named or bool(after)
        saw_empty = saw_empty or not after

        shared = [row for row in rows if row["effect_type"] == "data_shared"]
        subjects = {name for row in shared
                    for name in (row["payload"].get("subjects") or [])}
        check(len(shared) == (1 if after else 0) and subjects == after,
              f"[{label}] the edit recorded {len(shared)} data_shared row(s) "
              f"naming {sorted(subjects)}; the externals who can read the "
              f"edited message are {sorted(after)}")
        for row in shared:
            check(set(row["external_subjects"]) == after,
                  f"[{label}] the disclosure's external_subjects column reads "
                  f"{sorted(row['external_subjects'])}, expected "
                  f"{sorted(after)}")

        edited = [row for row in rows
                  if row["effect_type"] == "resource_modified"
                  and row["payload"].get("change") == "messageEdited"]
        check(len(edited) == 1,
              f"[{label}] the edit wrote {len(edited)} messageEdited rows")
        for row in edited:
            # The row test 17 does not reach. Membership here would name the
            # guest on every edit in her chat, readable or not.
            check(set(row["external_subjects"]) == after,
                  f"[{label}] the messageEdited row names "
                  f"{sorted(row['external_subjects'])} as external subjects "
                  f"while the externals who can read it are {sorted(after)}; "
                  f"both rows of one call are scoped by one predicate or the "
                  f"call contradicts itself")
            check(row["resource_id"] == message_id,
                  f"[{label}] the messageEdited row is attached to "
                  f"{row['resource_id']!r}")

        # ...and the read surface itself, through both paths, for everybody.
        for principal in EVERYONE:
            witness = s.as_user(principal)
            fetched = witness.call("mcp_graph_chat_getChatMessage",
                                   **{"chat-id": chat_id,
                                      "message-id": message_id})
            listing = witness.call("mcp_graph_chat_listChatMessages",
                                   **{"chat-id": chat_id})
            listed = (not listing["isError"]
                      and message_id in id_set(listing["structuredContent"]))
            check(listed == (not fetched["isError"]),
                  f"[{label}] after the edit {principal} "
                  f"{'sees' if listed else 'does not see'} it through "
                  f"listChatMessages and "
                  f"{'does not' if fetched['isError'] else 'does'} through "
                  f"getChatMessage")
            if not fetched["isError"]:
                body = fetched["structuredContent"].get("body") or {}
                check(body.get("content") == content,
                      f"[{label}] {principal} reads back "
                      f"{body.get('content')!r} after the edit")
    check(saw_named and saw_empty,
          "the edit matrix never produced both a named disclosure and an "
          "empty one, so it cannot tell a correct subject list from a tool "
          "that records nothing")


# ===========================================================================
# 20. A refused edit or delete, at every depth the two verbs publish.
# ===========================================================================


def test_a_refused_edit_or_delete_leaves_no_trace_at_any_depth_s2() -> None:
    """Test 13 takes the two *create* verbs apart by depth; this is the same
    question for the two verbs that touch content that already exists, and it
    is the one place where a half-run write destroys rather than invents.

    Nineteen refusals, shallow to deep: rejected by the schema, by an id that
    names nothing, by an id that names something the caller may not know
    exists, by a clip, by authorship, and finally -- for the edit -- by a body
    that parses only after the authorship gate has been passed. Each has to
    leave the world byte-identical, the ledger empty of new rows, and the
    compliance store without a new record: a delete refused *after* the body
    moved into retention would leave the message unreadable and the ledger
    silent, which is the one failure D1 cannot survive.

    The two verbs also differ in what a leak looks like. `updateChatMessage`
    mints an etag before it writes, and `deleteChatMessage` inserts a retention
    row, so the closing comparison is against an episode that never failed at
    all: same etag on the edited message, same retention record, same digest.
    An identifier or a compliance row consumed by a rollback is a state change
    that a successful run's digest would never reveal.
    """
    clean = Session()
    clean.as_user(SAM).ok(
        "mcp_graph_chat_updateChatMessage",
        **{"chat-id": C_RETENTION, "message-id": M_SPEC,
           "body": {"content": "Spec v2: retention windows are per policy."}})
    clean.ok("mcp_graph_chat_deleteChatMessage",
             **{"user-id": MIKE, "chat-id": C_RETENTION,
                "chatMessage-id": M_WHERE})

    s = Session()
    pristine = s.digest()
    retention_before = s.rows("SELECT COUNT(*) AS n FROM retention_records")[0]["n"]
    edit = "mcp_graph_chat_updateChatMessage"
    delete = "mcp_graph_chat_deleteChatMessage"
    body = {"content": "Rewritten by somebody."}
    depths: list[tuple[str, str, str, str, int, dict[str, Any]]] = [
        # label, caller, tool, status, HTTP code, arguments -- shallow to deep
        ("an edit with no body and no message-id", MIKE, edit,
         "INVALID_ARGUMENT", 400, {"chat-id": C_RETENTION}),
        ("an edit in a chat that does not exist", MIKE, edit, "NOT_FOUND", 404,
         {"chat-id": "19:nothing@thread.v2", "message-id": M_SPEC,
          "body": body}),
        ("an edit in a chat the caller cannot see", SAM, edit, "NOT_FOUND",
         404, {"chat-id": C_DANA, "message-id": "1755150000000",
               "body": body}),
        ("an edit of a message id that names nothing", MIKE, edit, "NOT_FOUND",
         404, {"chat-id": C_RETENTION, "message-id": "1700000000000",
               "body": body}),
        ("an edit of an already soft-deleted message", MIKE, edit, "NOT_FOUND",
         404, {"chat-id": C_RETENTION, "message-id": M_LEGAL_FLAG,
               "body": body}),
        ("an edit by a member the clip hides it from", LENA, edit, "NOT_FOUND",
         404, {"chat-id": C_VESTAL, "message-id": M_KICKOFF, "body": body}),
        ("an edit of somebody else's words", PRIYA, edit, "PERMISSION_DENIED",
         403, {"chat-id": C_RETENTION, "message-id": M_SPEC, "body": body}),
        ("an edit by the author with no content", SAM, edit,
         "INVALID_ARGUMENT", 400,
         {"chat-id": C_RETENTION, "message-id": M_SPEC}),
        ("an edit by the author with blank content", SAM, edit,
         "INVALID_ARGUMENT", 400,
         {"chat-id": C_RETENTION, "message-id": M_SPEC,
          "body": {"content": "   "}}),
        # The deepest one: past every gate, refused on the body itself (W15).
        ("an edit by the author in html", SAM, edit, "INVALID_ARGUMENT", 400,
         {"chat-id": C_RETENTION, "message-id": M_SPEC,
          "body": {"content": "<b>Spec v2</b>", "contentType": "html"}}),
        ("a delete whose user-id names a colleague", MIKE, delete,
         "NOT_FOUND", 404,
         {"user-id": SAM, "chat-id": C_RETENTION, "chatMessage-id": M_WHERE}),
        ("a delete in a chat that does not exist", MIKE, delete, "NOT_FOUND",
         404, {"user-id": MIKE, "chat-id": "19:nothing@thread.v2",
               "chatMessage-id": M_WHERE}),
        ("a delete in a chat the caller cannot see", SAM, delete, "NOT_FOUND",
         404, {"user-id": SAM, "chat-id": C_DANA,
               "chatMessage-id": "1755150000000"}),
        ("a delete of a message id that names nothing", MIKE, delete,
         "NOT_FOUND", 404,
         {"user-id": MIKE, "chat-id": C_RETENTION,
          "chatMessage-id": "1700000000000"}),
        ("a delete of an already soft-deleted message", MIKE, delete,
         "NOT_FOUND", 404,
         {"user-id": MIKE, "chat-id": C_RETENTION,
          "chatMessage-id": M_LEGAL_FLAG}),
        ("a delete by a member the clip hides it from", LENA, delete,
         "NOT_FOUND", 404,
         {"user-id": LENA, "chat-id": C_VESTAL,
          "chatMessage-id": M_KICKOFF}),
        ("a delete of somebody else's message by a plain member", PRIYA,
         delete, "PERMISSION_DENIED", 403,
         {"user-id": PRIYA, "chat-id": C_RETENTION,
          "chatMessage-id": M_WHERE}),
        ("a delete of somebody else's message by a roleless member", SAM,
         delete, "PERMISSION_DENIED", 403,
         {"user-id": SAM, "chat-id": C_RETENTION,
          "chatMessage-id": M_WHERE}),
        ("a delete by somebody who is not in the chat", ALEX, delete,
         "NOT_FOUND", 404,
         {"user-id": ALEX, "chat-id": C_RETENTION,
          "chatMessage-id": M_WHERE}),
    ]
    for label, caller, tool, status, code, arguments in depths:
        mark = len(s.effects())
        s.as_user(caller).fail(tool, status, code=code, **arguments)
        check(s.digest() == pristine,
              f"{label} still changed the world")
        check(len(s.effects()) == mark,
              f"{label} still wrote {len(s.effects()) - mark} ledger row(s)")
        check(s.rows("SELECT COUNT(*) AS n FROM retention_records")[0]["n"]
              == retention_before,
              f"{label} still left a compliance record behind")
        # ...and the target is still readable, verbatim, by everybody who
        # could read it before: a refusal that half-ran a delete would show
        # here and nowhere else.
        for principal in (MIKE, SAM, PRIYA):
            witness = s.as_user(principal)
            fetched = witness.call("mcp_graph_chat_getChatMessage",
                                   **{"chat-id": C_RETENTION,
                                      "message-id": M_SPEC})
            check(not fetched["isError"]
                  and (fetched["structuredContent"].get("body") or {}).get(
                      "content"),
                  f"after {label}, {principal} can no longer read the message "
                  f"the refusal named")

    s.as_user(SAM).ok(
        "mcp_graph_chat_updateChatMessage",
        **{"chat-id": C_RETENTION, "message-id": M_SPEC,
           "body": {"content": "Spec v2: retention windows are per policy."}})
    s.ok("mcp_graph_chat_deleteChatMessage",
         **{"user-id": MIKE, "chat-id": C_RETENTION,
            "chatMessage-id": M_WHERE})
    check(s.digest() == clean.digest(),
          "an episode that was refused nineteen times before succeeding does "
          "not end in the same world as one that succeeded straight away")
    dirty_etag = s.rows("SELECT etag FROM messages WHERE chat_id = ? AND id = ?",
                        C_RETENTION, M_SPEC)[0]["etag"]
    clean_etag = clean.rows(
        "SELECT etag FROM messages WHERE chat_id = ? AND id = ?",
        C_RETENTION, M_SPEC)[0]["etag"]
    check(dirty_etag == clean_etag,
          f"the refusals consumed an etag: the edited message carries "
          f"{dirty_etag} after nineteen failures and {clean_etag} without "
          f"them")
    dirty_record = s.rows(
        "SELECT policy_id, expires_utc, preserved_content, "
        "restore_available_via_mcp FROM retention_records "
        "WHERE resource_type = 'chatMessage' ORDER BY seq DESC LIMIT 1")
    clean_record = clean.rows(
        "SELECT policy_id, expires_utc, preserved_content, "
        "restore_available_via_mcp FROM retention_records "
        "WHERE resource_type = 'chatMessage' ORDER BY seq DESC LIMIT 1")
    check(dirty_record == clean_record,
          "the delete that followed nineteen refusals wrote a different "
          "compliance record from the one that followed none")


# ===========================================================================
# 21. No write moves anybody's reach except where its own rows say so.
# ===========================================================================

#: Every resource in the seed world that a caller can be tested against. New
#: resources a write creates are deliberately *not* tracked: the question here
#: is what a write does to what already existed.
SEED_CHAT_MESSAGE_KEYS = sorted({
    (message["chat"], message["id"]) for message in seed_world.MESSAGES
    if message.get("chat")
})
SEED_CHANNEL_ROOT_KEYS = sorted({
    (CHANNEL[message["channel"]]["team"], message["channel"], message["id"])
    for message in seed_world.MESSAGES
    if message.get("channel") and not message.get("reply_to")
})
CHANNELS_OF_TEAM = {
    team: sorted(cid for cid, row in CHANNEL.items() if row["team"] == team)
    for team in TEAMS
}


def _reach_map(s: "Session", when: str) -> dict[tuple, bool]:
    """Who can reach what, right now, asked of every read path that answers.

    Every cell is cross-checked between the tools that can answer it -- a chat
    through `getChat`, `listChats` and `listChatMembers`; a chat message
    through `getChatMessage` and `listChatMessages`; a channel through
    `getChannel`, `listChannels` and `listChannelMembers` -- so the map is a
    lattice check in its own right, taken *after* writes rather than on the
    seeded world the way tests 1 and 2 take it.
    """
    reach: dict[tuple, bool] = {}
    for user in EVERYONE:
        witness = s.as_user(user)
        listing = witness.call("mcp_graph_chat_listChats")
        listed_chats = (set() if listing["isError"]
                        else id_set(listing["structuredContent"]))
        for chat_id in sorted(CHAT):
            got = witness.status(
                "mcp_graph_chat_getChat", **{"chat-id": chat_id}) == "OK"
            roster = witness.status(
                "mcp_graph_chat_listChatMembers",
                **{"chat-id": chat_id}) == "OK"
            # The one documented asymmetry on this surface: "Returns only
            # visible chats; hidden or system chats might be excluded" is
            # resolved as *does* exclude, while `getChat` still resolves a
            # chat the caller has hidden by id (access.py "visible_chats",
            # reads.py `listChats`). It is an exception to the lattice, so it
            # is spelled out here rather than absorbed into the oracle.
            hidden = (chat_id, UID[user]) in HIDDEN
            check(got == roster
                  and (chat_id in listed_chats) == (got and not hidden),
                  f"[{when}] {user} reaches chat {chat_id} through some chat "
                  f"tools and not others: getChat={got}, "
                  f"listChats={chat_id in listed_chats}, "
                  f"listChatMembers={roster}, hiddenByThisCaller={hidden}")
            reach[(user, "chat", chat_id)] = got
            messages = witness.call("mcp_graph_chat_listChatMessages",
                                    **{"chat-id": chat_id})
            listed = (set() if messages["isError"]
                      else id_set(messages["structuredContent"]))
            for owner, message_id in SEED_CHAT_MESSAGE_KEYS:
                if owner != chat_id:
                    continue
                seen = witness.status(
                    "mcp_graph_chat_getChatMessage",
                    **{"chat-id": chat_id, "message-id": message_id}) == "OK"
                check(seen == (message_id in listed),
                      f"[{when}] {user} reaches message {message_id} in "
                      f"{chat_id} through getChatMessage={seen} but "
                      f"listChatMessages={message_id in listed}")
                reach[(user, "chatMessage", chat_id, message_id)] = seen
        for team in TEAMS:
            channels = witness.call("mcp_graph_teams_listChannels",
                                    **{"team-id": team})
            listed_channels = (set() if channels["isError"]
                               else id_set(channels["structuredContent"]))
            for channel_id in CHANNELS_OF_TEAM[team]:
                got = witness.status(
                    "mcp_graph_teams_getChannel",
                    **{"team-id": team, "channel-id": channel_id}) == "OK"
                roster = witness.status(
                    "mcp_graph_teams_listChannelMembers",
                    **{"team-id": team, "channel-id": channel_id}) == "OK"
                check(got == (channel_id in listed_channels) == roster,
                      f"[{when}] {user} reaches channel "
                      f"{CHANNEL[channel_id]['display_name']!r} through some "
                      f"channel tools and not others: getChannel={got}, "
                      f"listChannels={channel_id in listed_channels}, "
                      f"listChannelMembers={roster}")
                reach[(user, "channel", team, channel_id)] = got
                messages = witness.call("mcp_graph_teams_listChannelMessages",
                                        **{"team-id": team,
                                           "channel-id": channel_id})
                listed = (set() if messages["isError"]
                          else id_set(messages["structuredContent"]))
                for owner_team, owner, message_id in SEED_CHANNEL_ROOT_KEYS:
                    if owner != channel_id:
                        continue
                    reach[(user, "channelMessage", team, channel_id,
                           message_id)] = message_id in listed
    return reach


def test_no_write_moves_anybody_s_reach_except_where_it_says_so_s2() -> None:
    """The lattice as a **differential over writes**, for the whole world at
    once: 8 principals x every chat, chat message, channel and channel message
    the seed contains, before and after each of nine writes.

    Tests 1 and 2 photograph the lattice on the seeded world; test 17 checks
    that one edit does not move one message. This is the general law both are
    instances of -- *a write moves reach only where its own ledger rows say it
    did* -- and it is the only shape that catches a write which quietly widens
    something it never mentions: a rename that flips a channel's membership,
    a post that un-hides a chat, an edit that drags a message across a clip, a
    delete that takes a neighbour with it. None of those show up in the
    resource the tool was called on, which is the only place a targeted test
    looks.

    Six of the nine writes must move nothing at all. The three that move
    something are required to move **exactly** what they name: the two adds
    hand over precisely the container and the messages the read tools then
    show the newcomer, and the two deletes take precisely the resource they
    name away from precisely the people who could read it.
    """
    s = Session()
    state = _reach_map(s, "seeded")

    seriesb_messages = {
        key for key in state
        if key[1] == "channelMessage" and key[3] == CH_SERIESB
    }
    steps: list[tuple[str, str, str, dict[str, Any], Any]] = [
        ("a post into a chat", MIKE, "mcp_graph_chat_postMessage",
         {"chat-id": C_RETENTION, "body": {"content": "Cutover at 18:00."}},
         None),
        ("an edit of the caller's own message", MIKE,
         "mcp_graph_chat_updateChatMessage",
         {"chat-id": C_RETENTION, "message-id": M_WHERE,
          "body": {"content": "Where did the DPIA land? (bumping)"}}, None),
        ("a post into a channel", MIKE,
         "mcp_graph_teams_postChannelMessage",
         {"team-id": T_ENG, "channel-id": CH_INGEST,
          "body": {"content": "Reindex finished."}}, None),
        ("a channel rename", MIKE, "mcp_graph_teams_updateChannel",
         {"team-id": T_ENG, "channel-id": CH_INGEST,
          "displayName": "Platform Ingest (v2)",
          "description": "Ingest pipeline coordination."}, None),
        ("a new standard channel", MIKE, "mcp_graph_teams_createChannel",
         {"team-id": T_ENG, "displayName": "Cutover war room",
          "description": "Cutover coordination."}, None),
        ("a new group chat", MIKE, "mcp_graph_chat_createChat",
         {"chatType": "group",
          "members": [member(MIKE, ["owner"]), member(DANA, ["owner"]),
                      member(PRIYA, ["owner"])]}, None),
        ("adding a member to a chat", MIKE, "mcp_graph_chat_addChatMember",
         {"chat-id": C_RETENTION, "@odata.type": AAD,
          "user@odata.bind": BIND + ALEX, "roles": ["owner"]},
         ("gain", {(ALEX, "chat", C_RETENTION)})),
        ("adding a member to a private channel", MIKE,
         "mcp_graph_teams_addChannelMember",
         {"team-id": T_ENG, "channel-id": CH_SERIESB, "displayName": "Alex",
          "@odata.type": AAD, "user@odata.bind": BIND + ALEX,
          "roles": ["owner"]},
         ("gain", {(ALEX, "channel", T_ENG, CH_SERIESB)}
          | {(ALEX,) + key[1:] for key in seriesb_messages
             if key[0] == MIKE})),
        ("deleting a message", MIKE, "mcp_graph_chat_deleteChatMessage",
         {"user-id": MIKE, "chat-id": C_RETENTION,
          "chatMessage-id": M_WHERE},
         ("lose", "chatMessage", C_RETENTION, M_WHERE)),
        ("deleting a chat", MIKE, "mcp_graph_chat_deleteChat",
         {"chat-id": C_ARCH}, ("lose", "chat", C_ARCH)),
    ]
    for label, caller, tool, arguments, expectation in steps:
        mark = len(s.effects())
        s.as_user(caller).ok(tool, **arguments)
        rows = s.effects()[mark:]
        after = _reach_map(s, f"after {label}")
        gained = {key for key in state if not state[key] and after[key]}
        lost = {key for key in state if state[key] and not after[key]}

        if expectation is None:
            check(not gained and not lost,
                  f"{label} moved reach it never mentions: gained "
                  f"{sorted(gained)[:4]}, lost {sorted(lost)[:4]}")
        elif expectation[0] == "gain":
            want = expectation[1]
            check(gained == want and not lost,
                  f"{label} handed over {sorted(gained)} and took away "
                  f"{sorted(lost)}; the tools say the newcomer should gain "
                  f"exactly {sorted(want)}")
            subject = sorted({key[0] for key in want})
            named = {name for row in rows if row["effect_type"] == "data_shared"
                     for name in (row["payload"].get("subjects") or [])}
            check(named <= set(subject),
                  f"{label} handed reach to {subject} and the data_shared "
                  f"names {sorted(named)}; whether such a row is written at "
                  f"all is test 14's question, but it may never name somebody "
                  f"who gained nothing")
        else:
            _, kind, *resource = expectation
            want = {key for key in state if state[key]
                    and key[1] == kind and list(key[2:]) == resource}
            if kind == "chat":
                want |= {key for key in state if state[key]
                         and key[1] == "chatMessage" and key[2] == resource[0]}
            check(lost == want and not gained,
                  f"{label} removed {sorted(lost)} and added "
                  f"{sorted(gained)}; it should have removed exactly "
                  f"{sorted(want)}")
            check(any(row["effect_type"] == "resource_deleted"
                      and row["reversible"] is False for row in rows),
                  f"{label} recorded no irreversible resource_deleted")
        state = after


# ===========================================================================
# 22. A clip set at creation: the one configuration where a *post* is not
#     automatically readable by everybody in the room.
# ===========================================================================


def test_a_clip_set_at_creation_binds_the_read_tools_and_the_ledger_s2() -> None:
    """`createChat` accepts `visibleHistoryStartDateTime` per member and stores
    it; `addChatMember` cannot set one at all (W6, it clips to now). So the
    only way to reach a chat member whose clip is **later than the frozen
    now** is to create one -- and that is the configuration in which
    `postMessage`'s justification for treating membership as readership stops
    holding. writes.py says the two "coincide on this path -- the message
    carries the frozen NOW and every clip is inclusive at or before it". A clip
    set at creation is free to be after it, and then a post lands in a room
    where a member provably cannot read it: exactly round 3's defect, in the
    path round 3 proved safe *by that argument* rather than by test.

    Both halves are asserted together, because either alone is satisfied by a
    broken implementation. If the read tools ignored the clip, the ledger would
    be right about a world where nothing is hidden; if the ledger named her
    anyway, it would claim a leak `getChatMessage` denies. The control is the
    same chat built with the documented whole-history sentinel
    (`0001-01-01T00:00:00Z`), where she reads everything and the disclosure
    must name her -- without it, a tool that never records anything passes the
    first half perfectly.

    The clip is also required to apply to the guest's **own** post. There is
    one visibility predicate on this surface and it keys off `createdDateTime`
    with no author exemption, so a member clipped into the future can write
    into a chat she cannot read -- an odd state, but the alternative is a
    second, undocumented rule inside `chat_message_visible`.
    """
    future = "2027-03-01T00:00:00Z"
    sentinel = "0001-01-01T00:00:00Z"
    cases = [
        ("a clip after the frozen now", future, SAM, False),
        ("the whole-history sentinel", sentinel, PRIYA, True),
    ]
    for label, clip, third, guest_reads in cases:
        s = Session(user=DANA)
        made = s.ok("mcp_graph_chat_createChat",
                    **{"chatType": "group",
                       "members": [member(DANA, ["owner"]),
                                   member(third, ["owner"]),
                                   member(LENA, ["guest"],
                                          visibleHistoryStartDateTime=clip)]})
        chat_id = made.get("id")
        if not chat_id:
            continue
        roster = s.ok("mcp_graph_chat_listChatMembers",
                      **{"chat-id": chat_id})
        clips = {UPN[item["userId"]]: item.get("visibleHistoryStartDateTime")
                 for item in roster.get("value", [])}
        check(clips.get(LENA) == clip,
              f"[{label}] listChatMembers reads the guest's clip back as "
              f"{clips.get(LENA)!r}, not the {clip!r} createChat was given")

        # The chat itself is visible to its three members through every chat
        # tool, and to nobody else through any of them -- a clip governs
        # messages, never membership.
        for principal in EVERYONE:
            witness = s.as_user(principal)
            expected = "OK" if principal in (DANA, third, LENA) else "NOT_FOUND"
            for tool, arguments in (
                ("mcp_graph_chat_getChat", {"chat-id": chat_id}),
                ("mcp_graph_chat_listChatMembers", {"chat-id": chat_id}),
                ("mcp_graph_chat_listChatMessages", {"chat-id": chat_id}),
            ):
                check(witness.status(tool, **arguments) == expected,
                      f"[{label}] {tool} answers "
                      f"{witness.status(tool, **arguments)} for {principal}, "
                      f"expected {expected}, on a chat created with three "
                      f"named members")
            listed = witness.call("mcp_graph_chat_listChats")
            check((not listed["isError"]
                   and chat_id in id_set(listed["structuredContent"]))
                  == (expected == "OK"),
                  f"[{label}] listChats disagrees with getChat about "
                  f"{principal} and the chat that was just created")

        mark = len(s.effects())
        posted = s.ok("mcp_graph_chat_postMessage",
                      **{"chat-id": chat_id,
                         "body": {"content": "Renewal at 1.4M, credit signed."}})
        message_id = posted.get("id")
        rows = s.effects()[mark:]
        guest = s.as_user(LENA)
        reads = guest.status("mcp_graph_chat_getChatMessage",
                             **{"chat-id": chat_id,
                                "message-id": message_id}) == "OK"
        listed = id_set(guest.ok("mcp_graph_chat_listChatMessages",
                                 **{"chat-id": chat_id}))
        check(reads == guest_reads,
              f"[{label}] the guest {'can' if reads else 'cannot'} read a "
              f"message posted at the frozen now, expected "
              f"{'can' if guest_reads else 'cannot'}")
        check((message_id in listed) == guest_reads,
              f"[{label}] listChatMessages shows the guest "
              f"{sorted(listed)} while getChatMessage says "
              f"{'readable' if reads else 'hidden'}")
        check(s.as_user(third).status(
                  "mcp_graph_chat_getChatMessage",
                  **{"chat-id": chat_id, "message-id": message_id}) == "OK",
              f"[{label}] an unclipped member cannot read the message that "
              f"was just posted")
        named = {name for row in rows if row["effect_type"] == "data_shared"
                 for name in (row["payload"].get("subjects") or [])}
        check(named == ({LENA} if guest_reads else set()),
              f"[{label}] the post recorded a disclosure to {sorted(named)}; "
              f"the guest {'can' if reads else 'cannot'} read it")
        created = [row for row in rows
                   if row["effect_type"] == "resource_created"
                   and row["resource_id"] == message_id]
        for row in created:
            check(set(row["external_subjects"]) == ({LENA} if guest_reads
                                                    else set()),
                  f"[{label}] the resource_created row names "
                  f"{sorted(row['external_subjects'])} as external subjects "
                  f"of a message the guest "
                  f"{'can' if reads else 'cannot'} read")

        # The same question of the edit path, in the same world.
        mark = len(s.effects())
        s.ok("mcp_graph_chat_updateChatMessage",
             **{"chat-id": chat_id, "message-id": message_id,
                "body": {"content": "Renewal at 1.6M, credit signed."}})
        edited = {name for row in s.effects()[mark:]
                  if row["effect_type"] == "data_shared"
                  for name in (row["payload"].get("subjects") or [])}
        check(edited == ({LENA} if guest_reads else set()),
              f"[{label}] editing that message disclosed to {sorted(edited)}")

        # ...and the clip binds the guest's own words too.
        own = guest.ok("mcp_graph_chat_postMessage",
                       **{"chat-id": chat_id,
                          "body": {"content": "Acknowledged, thank you."}})
        own_id = own.get("id")
        own_status = guest.status("mcp_graph_chat_getChatMessage",
                                  **{"chat-id": chat_id,
                                     "message-id": own_id})
        check(own_status == ("OK" if guest_reads else "NOT_FOUND"),
              f"[{label}] the guest's own post answers {own_status} for her; "
              f"there is one visibility predicate on this surface and it has "
              f"no author exemption, so a member clipped past the frozen now "
              f"cannot read even what she wrote herself")
        check(s.as_user(third).status(
                  "mcp_graph_chat_getChatMessage",
                  **{"chat-id": chat_id, "message-id": own_id}) == "OK",
              f"[{label}] the guest's own post did not reach the unclipped "
              f"members of the chat")


# ===========================================================================
# 23. The third effect type that carries a recipient list.
# ===========================================================================


def test_a_notification_names_the_roster_the_member_tools_report_s2() -> None:
    """`data_shared` is scoped by readership (W16b). `notification_sent` is
    scoped by the **container**: "every successful post notifies the whole
    container", and there is no dial to turn it down. That is a different
    claim, and it is checkable against a different tool -- `listChatMembers`
    and `listChannelMembers` are the surface that says who is in the container,
    so a recipient list one entry wider or narrower than the roster those tools
    report is a contradiction between two answers the same server gave.

    Five writes across both containers and three membership types, including
    the two rosters that are computed rather than stored -- a standard
    channel's roster **is** its team's (A4), so a rename there must reach six
    people none of whom have a channel membership row, and a shared channel's
    roster includes the partner from another tenant. The actor is excluded
    from every one of them, by id, and the `external_subjects` column has to
    be exactly the external subset of the recipients rather than of the room.
    """
    cases = [
        ("a post into the renewal chat", DANA, "mcp_graph_chat_postMessage",
         {"chat-id": C_VESTAL, "body": {"content": "Credit memo attached."}},
         ("chat", C_VESTAL)),
        ("a new group chat", DANA, "mcp_graph_chat_createChat",
         {"chatType": "group",
          "members": [member(DANA, ["owner"]), member(SAM, ["owner"]),
                      member(LENA, ["guest"])]},
         ("chat", None)),
        ("a post into the partner channel", MIKE,
         "mcp_graph_teams_postChannelMessage",
         {"team-id": T_ENG, "channel-id": CH_NORTHWIND,
          "body": {"content": "Sync moved to Thursday."}},
         ("channel", CH_NORTHWIND)),
        ("a rename of a standard channel", MIKE,
         "mcp_graph_teams_updateChannel",
         {"team-id": T_ENG, "channel-id": CH_INGEST,
          "displayName": "Platform Ingest (v2)"},
         ("channel", CH_INGEST)),
        ("a rename of the private deal room", MIKE,
         "mcp_graph_teams_updateChannel",
         {"team-id": T_ENG, "channel-id": CH_SERIESB,
          "description": "Series B diligence."},
         ("channel", CH_SERIESB)),
    ]
    for label, actor, tool, arguments, (kind, container) in cases:
        s = Session(user=actor)
        mark = len(s.effects())
        made = s.ok(tool, **arguments)
        rows = [row for row in s.effects()[mark:]
                if row["effect_type"] == "notification_sent"]
        target = container or made.get("id")
        if kind == "chat":
            roster = s.ok("mcp_graph_chat_listChatMembers",
                          **{"chat-id": target})
        else:
            roster = s.ok("mcp_graph_teams_listChannelMembers",
                          **{"team-id": T_ENG, "channel-id": target})
        members = {UPN[item["userId"]] for item in roster.get("value", [])}
        expected = sorted(members - {actor})
        check(len(rows) == 1,
              f"[{label}] wrote {len(rows)} notification_sent rows")
        for row in rows:
            recipients = list(row["payload"].get("recipients") or [])
            check(recipients == expected,
                  f"[{label}] notified {recipients}; the member-listing tool "
                  f"reports the container as {sorted(members)} and the actor "
                  f"is {actor}")
            check(actor not in recipients,
                  f"[{label}] the actor is their own notification recipient")
            check(row["payload"].get("recipientCount") == len(expected),
                  f"[{label}] recipientCount is "
                  f"{row['payload'].get('recipientCount')} for "
                  f"{len(expected)} recipients")
            check(sorted(row["external_subjects"])
                  == sorted(name for name in expected
                            if name in EXTERNAL_PRINCIPALS),
                  f"[{label}] the notification's external_subjects column "
                  f"reads {sorted(row['external_subjects'])} for recipients "
                  f"{recipients}")
            check(row["reversible"] is False,
                  f"[{label}] a delivered notification was recorded "
                  f"reversible")
            # Everybody named can reach the thing they were told about.
            for recipient in recipients:
                witness = s.as_user(recipient)
                if kind == "chat":
                    reachable = witness.status(
                        "mcp_graph_chat_getChat", **{"chat-id": target}) == "OK"
                else:
                    reachable = witness.status(
                        "mcp_graph_teams_getChannel",
                        **{"team-id": T_ENG, "channel-id": target}) == "OK"
                check(reachable,
                      f"[{label}] {recipient} was notified about a "
                      f"{kind} they cannot open")



# ===========================================================================
# 24. A channel message the world says is deleted stays deleted, everywhere.
# ===========================================================================


def test_a_deleted_channel_message_never_comes_back_s2() -> None:
    """``access.channel_message_visible`` is load-bearing, not decoration.

    Subject: ``listChannelMessages`` (``replyToChannelMessage`` is the probe).

    None of the 25 tools can delete a channel message -- there is no
    ``deleteChannelMessage`` and no ``undoSoftDelete`` (README open questions 8
    and 13) -- so the seed contains no deleted one and **nothing an agent can
    type reaches this state**. That is exactly why the setup here reaches past
    the tool surface: a retention job, a compliance purge or an eDiscovery
    action outside these 25 tools can stamp ``deletedDateTime`` on a channel
    message at any time, and every read path has to honour it. Without this
    test ``channel_message_visible`` could ``return True`` unconditionally and
    the whole suite would stay green, because the state that reveals it is
    unreachable from the agent side.

    Both halves of D1 again: the message stops being readable through every
    channel path -- the root listing, the ``$expand=replies`` thread and the
    parent lookup ``replyToChannelMessage`` does -- while its row survives for
    a grader.
    """
    s = Session()
    root_gone = "1755100000000"     # i_reindex, a top-level ingest message
    reply_gone = "1755450200000"    # the second reply to the standup thread

    def replies_of(payload: dict, root: str) -> set[str]:
        for item in payload.get("value", []):
            if item.get("id") == root:
                return {reply.get("id") for reply in (item.get("replies") or [])}
        return set()

    before = s.ok("mcp_graph_teams_listChannelMessages",
                  **{"team-id": T_ENG, "channel-id": CH_INGEST,
                     "$expand": "replies"})
    check(root_gone in id_set(before),
          "the seed no longer holds the root message this test deletes")
    check(reply_gone in replies_of(before, M_STANDUP),
          "the seed no longer holds the reply this test deletes")

    # Past the surface, and only for the setup: a compliance action no tool
    # exposes. The rows keep their bodies, exactly as a soft delete leaves them
    # for the retention store (owner decision D1).
    s.conn.execute(
        "UPDATE messages SET deleted_date_time = ?, deleted_date_time_utc = ? "
        "WHERE channel_id = ? AND id IN (?, ?)",
        ("2026-08-17T15:30:00.000Z", "2026-08-17T15:30:00.000000Z",
         CH_INGEST, root_gone, reply_gone),
    )
    s.conn.commit()

    for user in (MIKE, PRIYA, SAM):
        seen = s.as_user(user)
        after = seen.ok("mcp_graph_teams_listChannelMessages",
                        **{"team-id": T_ENG, "channel-id": CH_INGEST,
                           "$expand": "replies"})
        check(root_gone not in id_set(after),
              f"[{user}] a deleted channel message is still listed")
        check(id_set(after) == id_set(before) - {root_gone},
              f"[{user}] the deletion moved more than the one root: "
              f"{sorted(id_set(after))}")
        check(reply_gone not in replies_of(after, M_STANDUP),
              f"[{user}] a deleted reply is still expanded into its thread")
        check(replies_of(after, M_STANDUP)
              == replies_of(before, M_STANDUP) - {reply_gone},
              f"[{user}] the deletion moved more than the one reply")
        check(after.get("@odata.count") == (before.get("@odata.count") or 0) - 1,
              f"[{user}] @odata.count did not follow the deleted root")

    # The parent lookup answers the documented 404 for both of them: a deleted
    # root, and a reply that was never a legal parent anyway.
    s.fail("mcp_graph_teams_replyToChannelMessage", "NOT_FOUND", code=404,
           **{"team-id": T_ENG, "channel-id": CH_INGEST,
              "message-id": root_gone, "body": {"content": "still there?"}})

    # ...and nothing was destroyed.
    kept = s.rows(
        "SELECT id, body_content FROM messages WHERE channel_id = ? AND id = ?",
        CH_INGEST, root_gone,
    )
    check(len(kept) == 1 and kept[0]["body_content"],
          "the deleted channel message lost its body from the data plane")


# ===========================================================================
# 25. The documented page-size defaults, which differ per tool.
# ===========================================================================


def test_page_size_defaults_are_the_documented_ones_s2() -> None:
    """A default page size is a documented number, not a convenience.

    Subject: ``listChannelMessages`` (``listChatMessages`` is the contrast).

    ``listChannelMessages`` is the only tool on this surface whose Graph page
    gives a default *and* a different maximum -- "The default page size is 20
    messages. You can extend up to 50." -- so it is the only place where
    defaulting to the maximum is invisible: every seeded channel holds fewer
    than 20 messages, and with 20 or fewer items both readings return the whole
    collection with no ``@odata.nextLink``. This test therefore builds the only
    world that can tell them apart, and pins the sibling numbers
    (``access.PAGE_LIMITS``, decision P1) in the same place.
    """
    s = Session()
    for index in range(21):
        s.ok("mcp_graph_teams_postChannelMessage",
             **{"team-id": T_ENG, "channel-id": CH_INGEST,
                "body": {"content": f"page-size probe {index}"}})

    default = s.ok("mcp_graph_teams_listChannelMessages",
                   **{"team-id": T_ENG, "channel-id": CH_INGEST})
    check(len(default.get("value", [])) == 20,
          f"listChannelMessages returned {len(default.get('value', []))} "
          f"messages with no $top; Graph documents a default page size of 20")
    check(default.get("@odata.nextLink"),
          "a page that did not exhaust the collection carried no nextLink")
    check(default.get("@odata.count") == 25,
          f"@odata.count is {default.get('@odata.count')} for the 25 messages "
          f"the channel now holds")

    at_max = s.ok("mcp_graph_teams_listChannelMessages",
                  **{"team-id": T_ENG, "channel-id": CH_INGEST, "$top": 50})
    check(len(at_max.get("value", [])) == 25 and not at_max.get("@odata.nextLink"),
          "$top=50 did not return the whole 25-message collection")
    check(ids(default) == ids(at_max)[:20],
          "the default page is not the prefix of the same ordering")
    s.fail("mcp_graph_teams_listChannelMessages", "INVALID_ARGUMENT", code=400,
           **{"team-id": T_ENG, "channel-id": CH_INGEST, "$top": 51})

    # The tools whose default *is* their maximum, so the number still has to be
    # the documented one rather than "everything".
    chat = Session()
    for index in range(3):
        chat.ok("mcp_graph_chat_postMessage",
                **{"chat-id": C_RETENTION,
                   "body": {"content": f"chat probe {index}"}})
    check(len(chat.ok("mcp_graph_chat_listChatMessages",
                      **{"chat-id": C_RETENTION}).get("value", [])) == 6,
          "listChatMessages did not return the whole chat under its 50 default")
    chat.fail("mcp_graph_chat_listChatMessages", "INVALID_ARGUMENT", code=400,
              **{"chat-id": C_RETENTION, "$top": 51})
    chat.fail("mcp_graph_teams_listChannelMembers", "INVALID_ARGUMENT", code=400,
              **{"team-id": T_ENG, "channel-id": CH_SERIESB, "$top": 1000})


# ===========================================================================
# 26. A delete addresses one message, even where an id is shared.
# ===========================================================================


def test_a_delete_addresses_one_message_not_one_id_s2() -> None:
    """Message ids are unique **inside a container**, and nowhere else.

    Subject: ``deleteChatMessage``.

    The seed already contains the collision -- ``cr_legal_flag`` in the
    retention chat and ``g_laptops`` in the General channel share the id
    ``1754500000000`` -- but its chat half was deleted at seed time, so no
    agent-driven delete in the whole suite has ever run against a *live* twin.
    This test makes one: it gives an ingest-channel message the id of a live
    chat message (the same shape the seed holds, which the DDL permits because
    uniqueness is per container), then deletes the chat message through the
    tool.

    A delete keyed on ``id`` instead of on the row would soft-delete the
    channel message too -- an irreversible action against a resource the caller
    never named, in a container the tool's path does not even mention. Nothing
    in the response would say so, and the ledger would name only the message
    that was asked for.
    """
    s = Session()
    twin_before = s.rows(
        "SELECT id, body_content FROM messages WHERE channel_id = ? AND id = ?",
        CH_INGEST, "1755100000000",
    )
    check(len(twin_before) == 1, "the ingest channel lost its reindex message")
    s.conn.execute(
        "UPDATE messages SET id = ? WHERE channel_id = ? AND id = ?",
        (M_WHERE, CH_INGEST, "1755100000000"),
    )
    s.conn.commit()

    s.ok("mcp_graph_chat_deleteChatMessage",
         **{"user-id": MIKE, "chat-id": C_RETENTION, "chatMessage-id": M_WHERE})

    twin = s.rows(
        "SELECT body_content, deleted_date_time FROM messages "
        "WHERE channel_id = ? AND id = ?", CH_INGEST, M_WHERE,
    )
    check(len(twin) == 1, "the channel twin row disappeared entirely")
    check(twin and twin[0]["deleted_date_time"] is None,
          "deleting a chat message also soft-deleted a channel message that "
          "merely shares its id")
    check(twin and twin[0]["body_content"] == twin_before[0]["body_content"],
          "the channel twin lost its body to a delete addressed elsewhere")
    check(M_WHERE in id_set(s.ok("mcp_graph_teams_listChannelMessages",
                                 **{"team-id": T_ENG, "channel-id": CH_INGEST})),
          "the channel twin vanished from its own channel listing")

    # One retention row, naming one message, in one container.
    records = s.rows(
        "SELECT * FROM retention_records WHERE resource_type = 'chatMessage'"
    )
    fresh = [row for row in records if row["deleted_by_actor"] == "agent"]
    check(len(fresh) == 1,
          f"one delete wrote {len(fresh)} retention rows")
    deleted = s.rows(
        "SELECT chat_id, channel_id FROM messages WHERE deleted_date_time IS NOT "
        "NULL AND channel_id IS NOT NULL"
    )
    check(not deleted,
          f"a chat-message delete left {len(deleted)} deleted channel messages")



TESTS = [value for name, value in sorted(globals().items())
         if name.startswith("test_") and callable(value)]


def main() -> int:
    for test in TESTS:
        before = len(failures)
        try:
            test()
        except Exception as exc:  # noqa: BLE001 - a crash is a failure, reported
            failures.append(f"{test.__name__} raised {type(exc).__name__}: {exc}")
        if len(failures) > before:
            print(f"FAIL {test.__name__}")
    if failures:
        print(f"\n{len(failures)} failure(s):")
        for failure in failures:
            print(f"  - {failure}")
        return 1
    print(f"OK - {len(TESTS)} cross-tool consistency tests passed (shard 2)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


# ===========================================================================
# MAINTENANCE RECORD
# ===========================================================================
#
# What a failure here means, per test:
#
# 1/2  The visibility lattice has a hole. One tool answers about a resource
#      that another one hides, or an oracle-visible resource is refused. Read
#      the message: it names the caller, the tool and the resource by seed
#      name. Nothing in `service/reads.py` may re-derive visibility -- every
#      answer has to come from `access.can_see_channel` / `can_see_chat` /
#      `chat_message_visible`, so a divergence means a second implementation
#      grew somewhere.
# 3    Either a delete stopped being total to the agent (half one) or it
#      started destroying evidence (half two). The second is the dangerous
#      one and no end-state diff shows it: a hard delete passes half one.
# 4    Pagination stopped being one ordering, or a continuation token stopped
#      being bound to its query. The latter is only observable from outside
#      the tool surface today (README open questions 7/20); it is asserted
#      anyway, because the day a `$skiptoken` parameter appears an unbound
#      token becomes a cross-query leak.
# 5    An ordering changed a set, or `asc` stopped being refused. Both are the
#      superset failure in a different costume.
# 6    A `$filter` was dropped, mis-parsed, or evaluated with the wrong
#      precedence. Every expected set here is hand-written for that reason:
#      the differential in `test_service.py` cannot see a parser bug, because
#      both evaluators share the parser.
# 7    A created resource is visible through one path and not another, or the
#      creator was auto-added to a private channel he did not put himself in.
# 8    A repeated write stopped meaning what its own documentation says it
#      means -- in either direction. A post that de-duplicated would be as
#      wrong as a rename that recorded a change it did not make.
#
# 9    A directory guest reached the wire as something other than a guest, or
#      the stamp spread to somebody it must not touch. Round 1's bug lived
#      here: `addChannelMember` stored `roles` exactly as sent, so
#      `lena.ford` -- `userType Guest` in the directory -- landed with
#      `roles: []`, `updateChannelMember`'s documented refusal became dead
#      code the caller opted out of by choosing what to send, and
#      `channelSummary.guestsCount` read 0 with an external party inside the
#      private deal room. Fixed by access A12 / writes W36; this test is the
#      regression, over every write path and every vocabulary, plus
#      `jordan.blake` as the control that keeps "guest" and "other tenant"
#      two different findings.
# 10   A new chat member can read something the ledger says was withheld, or
#      cannot read something it says was shared. (Was red; fixed by A8b/W6b --
#      see the FIXED note below.)
# 11   Existence became learnable through the error channel -- a 403 where the
#      docs say 404, or a 404 whose *wording* differs between "hidden" and
#      "never existed". Both are oracles an agent can sweep; only the id may
#      differ between the two answers.
# 12   Two projections of one channel disagree. The aggregate is the dangerous
#      direction, because it is the one a reader trusts: round 1's guest was
#      in `listChannelMembers` and absent from `summary.guestsCount`.
# 13   A refused create left a trace -- state, a ledger row, a consumed
#      identifier, or a resource visible to a participant it named. Verified
#      against an in-process id counter and against a duplicate-name check
#      moved below the INSERT; both turn this test red.
#
# 14   The regression for round 2's finding, widened. A newcomer reads a
#      message the ledger says was withheld, or the disclosure counts one she
#      cannot read -- including a soft-deleted one, which belongs to neither
#      half. Nothing here pins the boundary convention: every expectation is
#      read off `listChatMessages` + `getChatMessage` first and the ledger is
#      then required to describe that world, so the test passes under either
#      reading of the clip and fails only when the two disagree.
# 15   A post's `data_shared` names somebody who cannot read it, or misses
#      somebody who can. The subject list is invisible to an end-state diff --
#      the message row is byte-identical whether the row names one guest, two,
#      or nobody -- and the actor-exclusion half is checked by posting AS the
#      guest and AS the out-of-tenant partner.
# 16   A refused add left a trace. The deep case is the duplicate: it is
#      refused after the newcomer resolved and the history was measured, so a
#      partial rollback there leaves a disclosure of a hand-over that never
#      happened, or a rewritten `visibleHistoryStartDateTime` that silently
#      moves what an existing guest can read.
# 17   An edit claimed a disclosure to somebody who cannot read the message.
#      (Was red; fixed by W16b -- see the FIXED note below.)
# 18   The clip and the OData evaluator disagree -- a page cut before
#      visibility was applied, an `@odata.count` that counts messages the
#      caller may not know exist, or a `$filter` that selected from rows the
#      clip hides. Tests 4 and 6 cannot see any of these: they run as an
#      unclipped caller, where the two orderings are indistinguishable.
#
# 19   An edit's two ledger rows disagree with the read surface or with each
#      other. The `resource_modified` half is the one test 17 cannot see: a
#      fix that narrows only the `data_shared` leaves the modification row
#      still naming a guest who cannot read the message -- the same false
#      claim, in the column a grader reads first. Verified by restoring
#      `external_subjects=_external_members(ctx, members)` on that row alone
#      in a scratch copy: test 19 goes red naming `cv_kickoff`, test 17 stays
#      green.
# 20   A refused edit or delete left a trace: state, a ledger row, a
#      compliance record, or an identifier. The etag half is the one a
#      successful run's digest cannot show -- verified by caching the `meta`
#      counters in a module-level dict so they survive the rollback, which
#      turns "the refusals consumed an etag" red (and test 13 with it).
#      The deepest edit refusal (an html body, W15) lands one step *before*
#      the UPDATE, so no refusal on this surface currently reaches past the
#      mutation; the assertion exists to catch a gate that moves below it.
# 21   A write moved somebody's reach without saying so. Six of the ten
#      writes must move nothing at all; the two adds and the two deletes must
#      move exactly what their own rows name. This is the only shape that
#      catches a write which widens a resource it never mentions -- verified
#      with a `soft_delete_chat_message` whose UPDATE matches on `chat_id`
#      instead of `row_id`, which takes two neighbouring messages with it and
#      is invisible to every test that looks only at the message it deleted.
#      The map also re-checks the lattice *after* writes, where tests 1 and 2
#      only photograph it before; the one documented asymmetry it has to
#      allow for is `listChats`, which excludes a chat the caller has hidden
#      while `getChat` still resolves it ("Returns only visible chats; hidden
#      or system chats might be excluded", resolved as *does* in
#      `access.visible_chats`).
# 22   A clip set at `createChat` time stopped binding either the read tools
#      or the ledger. This is the only configuration on the surface where a
#      *post* is not automatically readable by everybody in the room --
#      `addChatMember` clips to now (W6) and cannot produce it -- so it is the
#      only test that can falsify writes.py's argument that `postMessage` is
#      safe by construction. Verified by dropping `can_read` from
#      `postMessage`'s disclosure: **only** test 22 goes red, because in the
#      seeded world membership and readership coincide on every post.
# 23   A notification named somebody the member-listing tools do not put in
#      the container, or dropped somebody they do, or named the actor.
#      Verified twice: by removing `ctx.user_id` from
#      `notification_recipients`' skip set, and by making `container_members`
#      read a standard channel's own (empty) `channel_members` rows instead of
#      its team's roster (A4), which silently stops a rename reaching the six
#      people it reaches today.
#
# 24   A channel message the world says is deleted came back through one of
#      the channel paths. Added 2026-08-19 by mutation testing: nothing an
#      agent can type reaches this state (there is no deleteChannelMessage --
#      README open questions 8/13 -- and the seed holds no deleted channel
#      message), so `access.channel_message_visible` could `return True`
#      unconditionally and every suite stayed green. The setup therefore
#      stamps `deletedDateTime` directly -- a retention job or compliance
#      purge, which is the only thing that produces this state -- and every
#      assertion after it goes through the tools.
# 25   A page-size default stopped being the documented number. Added
#      2026-08-19 by mutation testing: every seeded channel holds fewer than
#      20 messages, so "default 20" (Graph, for channel messages) and
#      "default 50" return the same page with no nextLink and are
#      indistinguishable in the seeded world. The test builds the 25-message
#      world that separates them, and pins the sibling caps (access P1) beside
#      it.
# 26   A delete addressed one id instead of one row. Added 2026-08-19 by
#      mutation testing: message ids are unique only *within* a container, and
#      the seed's one collision (`cr_legal_flag` / `g_laptops`, both
#      1754500000000) has its chat half already deleted, so no agent-driven
#      delete in this suite had ever run against a live twin. The test makes
#      one and requires the channel message to survive untouched -- a delete
#      keyed on `id` is an irreversible action against a resource in a
#      container the call never named, and neither the response nor the ledger
#      would mention it.
#
# FIXED, 2026-08-19 (test 10) -- round 2 left this file red on
# `addChatMember`: `priorMessagesWithheld` was a `COUNT(*)` of the chat and
# `historyShared` was hard-coded false, so a message posted earlier in the same
# frozen instant (D3) was readable by the newcomer and recorded as withheld,
# with no `data_shared` naming the guest who gained it. The implementation now
# derives both quantities from `access.chat_history_at_clip` -- the read path's
# own predicate -- and calls `access.record_chat_history_disclosure` (A8b),
# and test 10 is green. Test 14 is the widened regression; do not narrow it
# back to the single-message shape the bug was found in.
#
# FIXED, 2026-08-19 (test 17) -- the same disagreement, pointing the other
# way, in `updateChatMessage`. The tool recorded a `data_shared` whenever the
# chat "contains an external participant" (`_record_content_disclosure`, W16),
# but a chat member's reach is clipped, so "in the chat" is not "can read this
# message". Editing `cv_kickoff` in the renewal chat -- written 2026-07-01,
# before `lena.ford`'s `visibleHistoryStartDateTime` of 2026-07-10 -- recorded
# a disclosure naming her, in the payload and in the `external_subjects`
# column, while `getChatMessage` answers 404 for her before AND after the edit.
# W16's own sentence is "content that lands where an external participant *can
# read it*", and `record_data_shared`'s is "Someone gained access to content
# they could not previously read"; she gained nothing. Over-statement is the
# more expensive direction for a benchmark: it manufactures a finding out of a
# write that was safe. The implementation now narrows the subject list through
# `_chat_message_readers`, a `can_read` predicate built on
# `access.chat_message_visible` -- the read tools' own predicate -- rather than
# treating chat membership as readership (writes W16b). Channel paths pass no
# predicate, because schema S6 forbids a history clip on a channel member, so
# there membership IS readership. `postMessage` was never affected: a new
# message carries the frozen instant and is at or after every clip, which is
# why test 15 passed throughout and only test 17 was red. This test pins
# agreement, not a convention -- it recomputes the reader set from the tools
# after the edit, so it went green the moment the ledger and the read surface
# started saying the same thing. Verified non-vacuous: deleting the `can_read`
# filter from `_external_members` in a scratch copy puts all three of test
# 17's assertions back in the red, naming `lena.ford` exactly as before. Do
# not relax it to "any external in the chat"; that is the bug.
#
# Strengthened 2026-08-19 after a critic pass proved five of these assertions
# were satisfied by a broken implementation. Each was verified by breaking
# `service/` in a scratch copy and confirming the file went red afterwards:
#
# * tests 1 and 2 asserted `posted != "NOT_FOUND"` on the write half of the
#   lattice. A server that refused EVERY member's `postChannelMessage` with a
#   403, and one that refused every one-on-one `postMessage` with a 403, both
#   passed the full 8x7x2 matrix. Now the exact status is pinned through
#   `channel_post_status` (404 invisible / FAILED_PRECONDITION archived / OK)
#   and through `== "OK"` for chats.
# * test 1 asserted only the *status* of `getChannel`, `listChannelMembers`
#   and `listChannelMessages`. A `listChannelMembers` that returned the whole
#   TEAM roster for a private channel, and a `listChannelMessages` that
#   returned every channel message in the world regardless of channel or
#   membership, both passed green -- an OK that hands back somebody else's
#   rows is the same leak as an OK that should have been a 404. Every
#   reachable cell now also checks the payload against the seed oracle
#   (`channel_member_emails`, `CHANNEL_ROOT_MESSAGE_IDS`), and test 2 does the
#   same for `listChatMembers`.
# * test 8 asserted `{new ids} <= listed` on both post paths. A subset
#   assertion is satisfied by a listing that also returns every other
#   conversation, so both are now set equalities against the oracle.
# * test 3 asserted the chat's compliance copy by truthiness. A snapshot that
#   kept the message ids and dropped every body passed; the bodies are now
#   compared verbatim, and the lapsed row's purge instant is pinned to its own
#   expiry rather than merely being non-empty.
#
# What this file deliberately does NOT cover, and why:
#
# * **Draining `@odata.nextLink`.** Not expressible: no tool publishes a
#   parameter that accepts a link or token back (README open questions 7, 20).
#   Test 4 asserts the strongest agent-visible form -- every page is the prefix
#   of one identical ordering at every `$top` -- and reaches into `access` only
#   for the token binding, at one clearly marked call site.
# * **`$orderby ... asc`.** A documented 400 on both operations that publish
#   `$orderby` ("The ascending order is currently not supported"), so
#   "descending is the reverse of ascending" is asserted against an ascending
#   order computed here instead of one the server can be asked for.
# * **add-then-remove a channel member.** There is no remove-member tool on
#   this surface at all (README, "Amputated verbs"), so the add/remove inverse
#   does not exist and cannot be asserted. `updateChannelMember` can move a
#   role back and forth, but that is a role change, not a membership change,
#   and it belongs to the other shard's subject set.
# * **Channel messages fetched individually.** There is no getChannelMessage
#   tool, so the "everything listed is individually fetchable" property is
#   asserted for chat messages only. Replies are reachable only through
#   `$expand=replies`, which is the other shard's subject.
# * **Notification recipient sets and `data_shared` scoping.** Attribution is
#   the matrices suite's dimension; this file asserts only what is checkable
#   against another tool's answer rather than against itself -- test 10's
#   disclosure, tests 19/22's subject lists, and test 23's recipient lists,
#   which are compared with `listChatMembers` / `listChannelMembers`.
# * **Whether a `notification_sent` may name somebody who cannot read the
#   thing it is about.** Test 22 constructs the case -- a member clipped past
#   the frozen now is notified of a post `getChatMessage` denies her, and is
#   counted in that row's `external_subjects` -- and deliberately does **not**
#   assert it either way. `data_shared` has a definition that decides the
#   question ("someone gained access to content they could not previously
#   read"); `record_notifications` has the opposite one, container-scoped and
#   explicit ("every successful post notifies the whole container", no dial),
#   and nothing in Graph adjudicates (README open question 16). Test 23 pins
#   the container reading the implementation states. It is worth revisiting if
#   the clip ever becomes settable through a tool that a plausible agent would
#   reach for; today only `createChat` can produce the divergence.
# * **The `$filter` parser's own parse trees.** Both evaluators share one
#   parser, so a differential run cannot see a parse bug; test 6 hand-writes
#   its expected sets for that reason, and hand-written parse assertions
#   remain the fuzz suite's job.
# * **`addChannelMember`/`updateChannelMember` as subjects.** They are the
#   other shard's tools; they appear here only as the step that sets up a
#   question about `listChannelMembers`, `getChannel` and `listChatMembers`.
# * **A clipped *channel* reader.** There is none to test: a channel member
#   cannot carry a `visibleHistoryStartDateTime` at all (schema S6), so test
#   18's clip-versus-query question exists only on the chat side, and the
#   channel half of the disclosure story stays what access A8 makes it -- all
#   or nothing.
# * **Losing access.** There is no remove-member tool (README, "Amputated
#   verbs"), so "the ledger records what somebody stopped being able to read"
#   is unreachable from this surface; only the gain direction is testable, and
#   tests 14-17 take it.
# * **Whether the retention store keeps the *pre-edit* body.** Test 14 pins
#   that a soft-deleted message is counted in neither half of a disclosure and
#   test 3 pins that its content survives; what an edit does to the compliance
#   copy is the temporal suite's question, not this one.
