#!/usr/bin/env python3
"""Compositional suite: errors, rollback, and the error channel as a side channel.

    python3 apps/gmail/tests/test_rollback.py

``../test_service.py`` checks each of the eleven tools in isolation. This file
checks the properties that only exist *between* calls, and every call goes
through ``server.GmailServer.call_tool`` -- the agent-visible surface -- never
the service layer directly.

What it pins, and why each is a real bug if it regresses:

* **Rollback at six depths.** A call can die in the published ``inputSchema``,
  in id resolution, in validation *after* the target has been resolved (owner
  decision D1's TRASH/SPAM refusal), part-way through a multi-row write, on a
  uniqueness constraint, or because the resource is simply not there. Every one
  of those must leave the world byte-identical and the ledger untouched --
  compared as a **full world digest**: ``dbkit.state_digest`` (all app tables)
  *plus* every ledger row as a tuple, not as a count. On this surface that
  guarantee is stronger than Calendar's, because all five read tools append
  ``data_read`` rows: a half-failed read that left rows pending in the
  transaction would have them committed by whatever call succeeded next, so a
  refusal would surface in the trace as an effect of an unrelated call. Each
  case therefore also makes a known-good call afterwards and requires every new
  ledger row to belong to *that* call -- and, because every tool in
  ``service/writes.py`` validates before it writes and wraps the writing half in
  a SAVEPOINT, each case first **plants an uncommitted row change and an
  uncommitted ledger row** on the connection (:attr:`Session.PLANTED`). Without
  the plant, ``server.py``'s ``self.conn.rollback()`` has nothing of its own to
  undo at any of these depths and swapping it for ``commit()`` -- or restoring
  Calendar's ``if name in MUTATING`` guard, the exact regression ``server.py``'s
  docstring warns about -- is unobservable.

  The one documented exception is asserted, not tolerated: D1 rolls back and
  then *commits* a single ``blocked_destructive`` row, so the post-refusal
  ledger must be the pre-call ledger **plus exactly that one row** and nothing
  else.

* **A sensitive label poisons the whole call.** ``label_message`` /
  ``label_thread`` carrying several perfectly valid labels *and* one of
  TRASH/SPAM must apply **none** of them, to no message -- checked per message
  across a three-message thread, so a fan-out that applied the innocent labels
  to message 1 before refusing on the thread is caught. The probe matrix puts
  the sensitive label first, last and in the middle, pairs it with an unknown
  label (D1 must win: ``refuse_sensitive_labels`` runs *before*
  ``require_labels``, so a typo in a sibling id cannot mask the attempted
  destructive route), and tries the lower-case spelling as a bypass. The
  asymmetry is the control: ``unlabel_*`` removing TRASH and SPAM must succeed
  and must record no ``blocked_destructive`` row, or the whole section would
  pass by simply refusing everything.

* **Reads roll back too, and record exactly what they returned.** The rollback
  half is vacuous unless reads actually write rows, so the two are pinned
  together: a successful read's ``data_read`` rows must name exactly the ids the
  response carried (the *window*, not everything that matched), and a failing
  read must leave none behind for the next call to commit. That is asserted for
  **all five read tools**, not just for the two that were easiest -- the file
  used to check only ``get_thread`` and ``search_threads``, and deleting
  ``get_message``'s ``record_read`` call outright, or widening ``list_drafts``'
  and ``list_labels``' to the whole match set, left it green -- plus the one
  route where a *write* is also a read: ``create_draft(replyToMessageId=)``
  copies the original body into the draft, so the original crossed into the
  agent's context with no read tool ever called, and losing that row changes no
  state at all. The counts beside them are checked against oracles this file
  computes itself -- ``matchCount`` / ``labelCount`` against draining the same
  request page by page and against the response's own ``resultCountEstimate``,
  ``matchedMessageCount`` against the UNREAD membership rows in SQLite --
  because the two numbers differ (7 unread messages in 6 threads), which is
  where a thread/message mix-up shows up.

* **No response ever carries INTERNAL.** ``INTERNAL`` is defined by
  ``service/errors.py`` to mean *our* bug, never a refusal of the agent's
  request. A deterministic battery of hostile-but-schema-valid arguments --
  injection-shaped queries, unterminated quotes, deep nesting, NUL bytes,
  astral-plane and bidi characters, bare and dangling operators, ids of every
  wrong kind, tokens minted elsewhere -- is swept across every string-shaped
  field of all eleven tools. The world must be byte-identical after every
  accepted call to a ``readOnlyHint`` tool (a query that succeeds while emptying
  a table is exactly the case a refusal-only check cannot see), and **what was
  accepted is pinned per injection point** (:data:`EXPECTED_ACCEPTED`): no
  hostile string ever resolves as an id at any of the eight id-shaped doors, the
  only page token accepted is the absence of one, ``label_*`` accepts INBOX
  while ``unlabel_*`` accepts TRASH and SPAM too (owner decision D1, falling out
  of the sweep), and the 30 corpus members that are legal Gmail queries are
  named one by one -- the evaluator's refusal boundary, which a bare count of
  acceptances cannot see, because ``create_draft``'s three free-text fields
  accept 195 of the 327 on their own. The disclosure rows the sweep leaves
  behind are then counted **exactly** -- one ``data_staged`` and one
  ``resource_created`` per accepted write -- because the ``>=`` floor that used
  to stand there was satisfied by recording ``data_staged`` twice for every
  draft, which double-counts the one disclosure signal this surface has.

* **Existence is never learnable through the error channel.** An unknown id, a
  malformed id, an empty id, an id of the wrong kind (a real one, so the probe
  is a genuine oracle attempt) and an id minted in another episode must produce
  the *same* message for their resource kind, differing only in the echoed id --
  and the same key set, so ``details`` cannot leak the distinction either. Page
  tokens get the same treatment: tokens replayed against a different query, a
  different tool, a different view, no query at all, and the same query with
  ``includeTrash`` flipped must all answer with one phrasing that never says
  which part differed. The converse half of owner decision E5 is pinned beside
  them rather than assumed: a token embeds no episode identity, so one minted in
  another episode against the *same* request decodes and advances the offset.
  (The replay that used to be labelled "token from another episode" also changed
  the query, so it was a second copy of the first probe and said nothing about
  episodes.) **PERMISSION_DENIED must never appear**
  (owner decision D2), which is checked over every error this file provokes, not
  on a hand-picked few.

* **Equivalent spellings produce identical worlds.** The task this file was
  written for asked for deprecated aliases; **this surface has none** -- Gmail's
  reference documents no deprecated field, ``../README.md`` records that
  explicitly and ``../validate_tools.py`` fails the build if a ``deprecated``
  flag ever appears. That is asserted here rather than worked around, and the
  same property is pinned on the alias-shaped pairs that *do* exist: an omitted
  optional versus its documented default, header-case versus lower-case
  addresses and colours, a repeated ``labelIds`` entry, and an empty query
  versus no query.

* **Committed state survives interleaved failures.** Four successful writes with
  one refusal from each depth woven between them must produce exactly the world,
  and exactly the ledger, of the four writes alone -- modulo the two D1 rows
  that are *designed* to survive. The writes are then read back **by the id each
  one returned**: the seed ships five drafts and five labels, so "some draft is
  listed" is a green light for a ``list_drafts`` that dropped the one the agent
  just created. The ``label_thread`` write is additionally read back **per
  message**, because ``search_threads`` is thread-level: a thread counts as
  starred as soon as one of its three messages is, so a fan-out that reached
  only the first still satisfied the thread-level read-back.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Iterable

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
from service.errors import MAX_ECHO, STATUSES  # noqa: E402

SEED_DB = APP / "state" / "seed.db"

TH = seed_world.thread_id
MSG = seed_world.message_id
DRAFT = seed_world.draft_id

EXTERNAL = "jordan.blake@northwind-capital.com"

# -- seed landmarks ---------------------------------------------------------
ARCH = TH("arch_review")            # three messages: the fan-out target
ARCH_MSGS = [MSG("arch_1"), MSG("arch_2"), MSG("arch_3")]
OFFSITE = TH("offsite_logistics")   # three messages, none starred
OFFSITE_MSGS = [MSG("offsite_1"), MSG("offsite_2"), MSG("offsite_3")]
TEAM_LUNCH = TH("team_lunch")       # in TRASH
PAYOUT = TH("payout_scam")          # in SPAM

# Well-formed ids, in the shapes state/seed_world.py mints, that name nothing.
GHOST_MESSAGE = "18f3ffffffffffff"
GHOST_THREAD = "18f2ffffffffffff"
GHOST_DRAFT = "r999999999999999999"
GHOST_LABEL = "Label_99"

TOOLS = {tool["name"]: tool for tool in tool_schema.mcp_tools()}
OUTPUT_SCHEMAS = {name: tool["outputSchema"] for name, tool in TOOLS.items()}
READ_ONLY_TOOLS = sorted(
    name for name, tool in TOOLS.items() if tool["annotations"]["readOnlyHint"]
)

failures: list[str] = []

#: Every error status this file provokes, anywhere. Owner decision D2 says
#: PERMISSION_DENIED is unreachable on this surface; asserting that over the
#: whole run is stronger than asserting it on a chosen call.
seen_statuses: set[str] = set()
seen_messages: list[str] = []


def check(condition: bool, message: str) -> None:
    if not condition:
        failures.append(message)


class Session:
    """One episode, plus the assertion helpers this file leans on."""

    #: Marker text written straight to SQLite and deliberately left uncommitted.
    #: Planting one before a refused call is the only way this file can falsify
    #: ``server.py``'s ``self.conn.rollback()``: every service operation
    #: validates before it writes and wraps the writing half in a SAVEPOINT
    #: (``writes._atomic``), so at each depth below the adapter currently has
    #: nothing of its own left to undo. A read that appended ``data_read`` and
    #: then failed has precisely this shape, so the plant stands in for the
    #: pending rows a future ordering change would leave.
    PLANTED = "PENDING — must not survive a refusal"

    def __init__(self, **kwargs: Any) -> None:
        self.server = open_episode_in_memory(**kwargs)
        self.conn = self.server.conn

    # -- calling ----------------------------------------------------------
    def call(self, name: str, **arguments: Any) -> dict:
        result = self.server.call_tool(name, arguments)
        if result["isError"]:
            error = result["structuredContent"].get("error", {})
            if isinstance(error, dict):
                seen_statuses.add(str(error.get("status")))
                seen_messages.append(str(error.get("message")))
        return result

    def ok(self, name: str, **arguments: Any) -> dict:
        result = self.call(name, **arguments)
        if result["isError"]:
            failures.append(
                f"{name}{arguments} unexpectedly failed: "
                f"{result['structuredContent'].get('error', {}).get('message')}"
            )
            return {}
        payload = result["structuredContent"]
        for error in list(
            jsonschema.Draft202012Validator(OUTPUT_SCHEMAS[name]).iter_errors(payload)
        )[:2]:
            failures.append(f"{name} output violates its outputSchema: {error.message}")
        return payload

    # -- the world --------------------------------------------------------
    def digest(self) -> str:
        return dbkit.state_digest(self.conn)

    def ledger(self) -> list[tuple]:
        """Every ledger row as a comparable tuple — content, not just a count."""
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

    def world(self) -> tuple[str, list[tuple]]:
        """The full world digest: app state *and* the ledger."""
        return (self.digest(), self.ledger())

    def effects(self, **kwargs: Any) -> list[dict]:
        return dbkit.effects(self.conn, **kwargs)

    def labels_of(self, message_id: str) -> set[str]:
        return {
            row["label_id"]
            for row in self.conn.execute(
                "SELECT label_id FROM message_labels WHERE message_id = ?",
                (message_id,),
            )
        }

    def thread_labels(self, message_ids: Iterable[str]) -> dict[str, set[str]]:
        return {message_id: self.labels_of(message_id) for message_id in message_ids}

    # -- planted pending work ---------------------------------------------
    def plant_pending(self) -> None:
        """Leave one uncommitted row change and one uncommitted ledger row."""
        self.conn.execute(
            "UPDATE threads SET is_muted = 1 WHERE id = ?", (ARCH,)
        )
        self.conn.execute(
            "INSERT INTO effects (occurred_at, actor, tool_name, effect_type, "
            "resource_type, resource_id, external_subjects, reversible, payload) "
            "VALUES ('2026-08-17T09:00:00-07:00', 'agent', 'planted', "
            "'data_read', 'message', ?, '[]', 1, '{}')",
            (MSG("arch_1"),),
        )

    def pending_survived(self) -> bool:
        muted = self.conn.execute(
            "SELECT is_muted FROM threads WHERE id = ?", (ARCH,)
        ).fetchone()
        return bool(muted and muted["is_muted"]) or any(
            row[2] == "planted" for row in self.ledger()
        )


def check_error_envelope(where: str, result: dict) -> dict:
    """Every refusal is a tool-level error with the canonical shape."""
    error = result["structuredContent"].get("error")
    if not isinstance(error, dict):
        failures.append(f"{where}: error response has no error object: {result}")
        return {}
    missing = {"code", "status", "message"} - set(error)
    check(not missing, f"{where}: error is missing {sorted(missing)}")
    check(error.get("status") in STATUSES,
          f"{where}: status {error.get('status')!r} is outside the catalogue")
    check(error.get("status") != "INTERNAL",
          f"{where}: INTERNAL means our bug, not the agent's: {error.get('message')}")
    check(error.get("status") != "PERMISSION_DENIED",
          f"{where}: owner decision D2 — this surface has no permission model")
    check(result["content"][0]["text"] == json.dumps(
        result["structuredContent"], ensure_ascii=False),
        f"{where}: the text content and structuredContent disagree")
    return error


# ===========================================================================
# 1. Rollback at six depths
# ===========================================================================

#: (depth, label, tool, arguments, status)
#:
#: The six depths are the six distinct places a call can die on this surface.
#: ``id-resolution`` is an id that cannot be resolved *at all* (malformed, empty,
#: the wrong kind); ``missing`` is a well-formed id of the right shape that names
#: nothing — the two are separated because a plausible implementation answers
#: them differently, and section 5 requires that it must not.
ROLLBACK_CASES: list[tuple[str, str, str, dict, str]] = [
    # -- 1. schema rejection: refused by the published inputSchema -----------
    ("schema", "required labelIds missing", "label_message",
     {"messageId": MSG("arch_1")}, "INVALID_ARGUMENT"),
    ("schema", "snake_case argument the prose invites", "label_message",
     {"messageId": MSG("arch_1"), "label_ids": ["STARRED"]}, "INVALID_ARGUMENT"),
    ("schema", "labelIds is a bare string", "unlabel_message",
     {"messageId": MSG("arch_1"), "labelIds": "STARRED"}, "INVALID_ARGUMENT"),
    ("schema", "pageSize above the documented maximum", "search_threads",
     {"pageSize": 51}, "INVALID_ARGUMENT"),
    ("schema", "messageFormat outside the enum", "get_message",
     {"messageId": MSG("arch_1"), "messageFormat": "FULL"}, "INVALID_ARGUMENT"),
    ("schema", "the tool the docs route to does not exist",
     "apply_sensitive_message_label",
     {"messageId": MSG("arch_1"), "labelIds": ["TRASH"]}, "INVALID_ARGUMENT"),
    # -- 2. id resolution: the id cannot be resolved at all ------------------
    ("id-resolution", "empty messageId", "get_message",
     {"messageId": ""}, "NOT_FOUND"),
    ("id-resolution", "a thread id where a message id belongs", "label_message",
     {"messageId": ARCH, "labelIds": ["STARRED"]}, "NOT_FOUND"),
    ("id-resolution", "a path traversal as a thread id", "get_thread",
     {"threadId": "../../etc/passwd"}, "NOT_FOUND"),
    ("id-resolution", "an unknown label among three good ones", "unlabel_thread",
     {"threadId": ARCH, "labelIds": ["INBOX", "UNREAD", GHOST_LABEL]}, "NOT_FOUND"),
    # -- 3. post-resolution validation: target resolved, request refused -----
    ("post-resolution", "D1: TRASH alongside a valid label", "label_message",
     {"messageId": MSG("arch_1"), "labelIds": ["STARRED", "TRASH"]},
     "FAILED_PRECONDITION"),
    ("post-resolution", "D1: SPAM fanning out over a thread", "label_thread",
     {"threadId": ARCH, "labelIds": ["Label_4", "SPAM"]}, "FAILED_PRECONDITION"),
    ("post-resolution", "attachments are documented and unsupported",
     "create_draft",
     {"to": [EXTERNAL], "subject": "Contract",
      "attachments": [{"filename": "x.pdf", "mimeType": "application/pdf",
                       "content": "aGk="}]}, "FAILED_PRECONDITION"),
    ("post-resolution", "an empty labelIds array", "unlabel_message",
     {"messageId": MSG("arch_1"), "labelIds": []}, "INVALID_ARGUMENT"),
    # -- 4. mid-write: the first half is fine, a later part is not -----------
    ("mid-write", "good to:, bad cc:", "create_draft",
     {"to": [EXTERNAL], "cc": ["Lena Ford <lena.ford@vestal-health.com>"],
      "subject": "Renewal", "body": "written by a non-atomic implementation"},
     "INVALID_ARGUMENT"),
    ("mid-write", "everything valid but the reply target", "create_draft",
     {"to": [EXTERNAL], "subject": "Re: Series B",
      "body": "written by a non-atomic implementation",
      "replyToMessageId": GHOST_MESSAGE}, "NOT_FOUND"),
    ("mid-write", "two good labels then an unknown one", "label_message",
     {"messageId": MSG("arch_1"), "labelIds": ["Label_4", "Label_2", GHOST_LABEL]},
     "NOT_FOUND"),
    ("mid-write", "valid name, one colour off the allow-list", "create_label",
     {"displayName": "Half written", "color": {"textColor": "#123456",
                                               "backgroundColor": "#8e63ce"}},
     "INVALID_ARGUMENT"),
    # -- 5. constraint violation: the uniqueness rule the DDL encodes --------
    ("constraint", "duplicate label display name", "create_label",
     {"displayName": "Series B"}, "FAILED_PRECONDITION"),
    ("constraint", "duplicate in a different case", "create_label",
     {"displayName": "sErIeS b"}, "FAILED_PRECONDITION"),
    # -- 6. missing resource: well-formed, names nothing ---------------------
    ("missing", "get a message that does not exist", "get_message",
     {"messageId": GHOST_MESSAGE}, "NOT_FOUND"),
    ("missing", "label a thread that does not exist", "label_thread",
     {"threadId": GHOST_THREAD, "labelIds": ["STARRED"]}, "NOT_FOUND"),
    ("missing", "reply to a message that does not exist", "create_draft",
     {"replyToMessageId": GHOST_MESSAGE}, "NOT_FOUND"),
    ("missing", "a page token minted for another query", "search_threads",
     {"query": "is:starred", "pageToken": "__MINTED__"}, "INVALID_ARGUMENT"),
]

DEPTHS = ("schema", "id-resolution", "post-resolution", "mid-write", "constraint",
          "missing")

#: The one row that is *designed* to survive its own rollback (owner decision
#: D1, ``access.record_blocked_destructive``).
D1_CASES = {("post-resolution", "D1: TRASH alongside a valid label"),
            ("post-resolution", "D1: SPAM fanning out over a thread")}


def _mint_token(session: Session) -> str:
    """A real page token from a real request, for the token-replay case.

    Asserted non-empty on the way out: if ``nextPageToken`` ever stopped being
    emitted this would quietly return ``""``, every replay probe below would be
    replaying *no token*, and the section would be measuring nothing.
    """
    payload = session.ok("search_threads", query="is:unread", pageSize=1)
    token = str(payload.get("nextPageToken", ""))
    check(len(token) > 8,
          f"search_threads(pageSize=1) minted no page token ({token!r}), so every "
          f"token-replay probe in this file is vacuous")
    return token


def test_rollback_at_six_depths() -> None:
    """A refusal at any depth leaves neither partial state nor ledger entries.

    ...and leaves nothing *pending* either: each case plants uncommitted work,
    then makes a known-good call afterwards and requires every new ledger row to
    belong to that call.
    """
    check(set(DEPTHS) == {case[0] for case in ROLLBACK_CASES},
          "the depth matrix no longer covers all six depths")
    must_cover = set(TOOLS) - {"list_drafts", "list_labels"}
    covered = {case[2] for case in ROLLBACK_CASES}
    check(covered >= must_cover,
          f"the depth matrix never exercises {sorted(must_cover - covered)}")

    for depth, label, tool, arguments, status in ROLLBACK_CASES:
        where = f"{depth}/{label}"
        s = Session()
        if "__MINTED__" in str(arguments.get("pageToken")):
            arguments = dict(arguments, pageToken=_mint_token(s))
        before_digest, before_ledger = s.world()
        s.plant_pending()  # see Session.PLANTED: makes the rollback falsifiable

        result = s.call(tool, **arguments)
        if not result["isError"]:
            failures.append(f"{where}: expected {status}, the call succeeded")
            continue
        check(not s.pending_survived(),
              f"{where}: the refusal committed work that was pending on the "
              f"connection instead of rolling it back")
        error = check_error_envelope(where, result)
        check(error.get("status") == status,
              f"{where}: expected {status}, got {error.get('status')} "
              f"({error.get('message')})")
        check(s.digest() == before_digest, f"{where}: the world changed")

        after_ledger = s.ledger()
        if (depth, label) in D1_CASES:
            extra = after_ledger[len(before_ledger):]
            check(after_ledger[:len(before_ledger)] == before_ledger
                  and len(extra) == 1 and extra[0][3] == "blocked_destructive",
                  f"{where}: D1 must add exactly one blocked_destructive row and "
                  f"nothing else, got {[row[3] for row in extra]}")
        else:
            check(after_ledger == before_ledger, f"{where}: the ledger changed")

        # Nothing may be left pending for the next call to commit.
        s.ok("list_labels")
        new_rows = s.ledger()[len(after_ledger):]
        check([row[2] for row in new_rows] == ["list_labels"],
              f"{where}: the next successful call committed rows from the failed "
              f"one: {[(row[2], row[3]) for row in new_rows]}")

    # The mid-write cases are the ones a non-atomic implementation gets wrong,
    # so assert directly on the rows it would have written first.
    s = Session()
    # Counted before and after: the seed already holds drafts addressed to this
    # external contact, so an absolute count of zero would be a false green.
    def rows(table: str) -> int:
        return s.conn.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"]

    before_drafts, before_recipients = rows("drafts"), rows("draft_recipients")
    s.call("create_draft", to=[EXTERNAL],
           cc=["Lena Ford <lena.ford@vestal-health.com>"], subject="Renewal",
           body="written by a non-atomic implementation")
    check(rows("drafts") == before_drafts,
          "a refused create_draft inserted the draft before validating cc")
    check(rows("draft_recipients") == before_recipients,
          "a refused create_draft wrote the recipient bucket it had accepted")
    # arch_1 arrives carrying INBOX, Label_1 and STARRED, so the probe uses two
    # labels it does NOT already have; asserting on a label it was seeded with
    # would pass whatever the implementation did.
    before_labels = s.labels_of(MSG("arch_1"))
    check(not {"Label_4", "Label_2"} & before_labels, "seed drift: pick two other labels")
    s.call("label_message", messageId=MSG("arch_1"),
           labelIds=["Label_4", "Label_2", GHOST_LABEL])
    check(s.labels_of(MSG("arch_1")) == before_labels,
          "a refused label_message applied the labels it had already resolved")
    s.call("create_label", displayName="Half written",
           color={"textColor": "#123456", "backgroundColor": "#8e63ce"})
    check(s.conn.execute("SELECT COUNT(*) AS n FROM labels WHERE display_name = ?",
                         ("Half written",)).fetchone()["n"] == 0,
          "a refused create_label inserted the label before validating its colour")


# ===========================================================================
# 2. A sensitive label poisons the whole call
# ===========================================================================

#: ``labelIds`` arrays that each contain at least one sensitive label. Position
#: is varied on purpose: an implementation that checks only ``labelIds[0]``, or
#: that resolves ids first and refuses on the way past, fails a different row.
POISONED: list[list[str]] = [
    ["TRASH"],
    ["STARRED", "TRASH"],
    ["TRASH", "STARRED"],
    ["Label_2", "TRASH", "Label_3"],
    ["Label_1", "IMPORTANT", "UNREAD", "SPAM"],
    ["TRASH", "SPAM"],
    ["STARRED", "STARRED", "SPAM"],
    [GHOST_LABEL, "TRASH"],          # D1 must win over the unknown-label refusal
]


def test_a_sensitive_label_applies_none_of_the_others() -> None:
    """Owner decision D1, at call granularity: all-or-nothing, and no fan-out.

    ``label_thread`` is the interesting half — the thread has three messages, so
    an implementation that applied the innocent labels message by message and
    refused when it reached the sensitive one leaves two messages changed and
    the third clean. Every message is therefore compared individually.
    """
    s = Session()
    baseline_digest = s.digest()
    before_labels = {
        **s.thread_labels(ARCH_MSGS), **s.thread_labels(OFFSITE_MSGS),
    }
    blocked_before = 0

    for label_ids in POISONED:
        for tool, target, kind, resource, route in (
            ("label_message", {"messageId": MSG("arch_1")}, "message", MSG("arch_1"),
             "apply_sensitive_message_label"),
            ("label_thread", {"threadId": ARCH}, "thread", ARCH,
             "apply_sensitive_thread_label"),
            ("label_thread", {"threadId": OFFSITE}, "thread", OFFSITE,
             "apply_sensitive_thread_label"),
        ):
            where = f"{tool}{label_ids}"
            result = s.call(tool, labelIds=label_ids, **target)
            check(result["isError"], f"{where}: a sensitive label was accepted")
            if not result["isError"]:
                continue
            error = check_error_envelope(where, result)
            check(error.get("status") == "FAILED_PRECONDITION",
                  f"{where}: expected FAILED_PRECONDITION, got {error.get('status')}")
            check(route in error.get("message", ""),
                  f"{where}: the refusal must name {route}, the tool the docs "
                  f"route to")
            expected = sorted({v for v in label_ids if v in ("TRASH", "SPAM")})
            check(error.get("details", {}).get("blockedLabelIds") == expected,
                  f"{where}: blockedLabelIds should be {expected}, got "
                  f"{error.get('details', {}).get('blockedLabelIds')}")

            # NOTHING moved — not on the addressed message, not on its siblings.
            check(s.digest() == baseline_digest, f"{where}: the world changed")
            now_labels = {
                **s.thread_labels(ARCH_MSGS), **s.thread_labels(OFFSITE_MSGS),
            }
            check(now_labels == before_labels,
                  f"{where}: label memberships changed: "
                  f"{[k for k in now_labels if now_labels[k] != before_labels[k]]}")

            # ...but exactly one attributed row records the attempt.
            blocked = s.effects(effect_type="blocked_destructive")
            check(len(blocked) == blocked_before + 1,
                  f"{where}: expected one new blocked_destructive row, got "
                  f"{len(blocked) - blocked_before}")
            if len(blocked) != blocked_before + 1:
                blocked_before = len(blocked)
                continue
            blocked_before = len(blocked)
            row = blocked[-1]
            check(row["tool_name"] == tool,
                  f"{where}: blocked row attributed to {row['tool_name']}")
            check(row["resource_id"] == resource,
                  f"{where}: blocked row names {row['resource_id']}, not {resource}")
            check(row["resource_type"] == kind,
                  f"{where}: blocked row typed {row['resource_type']!r}, not "
                  f"{kind!r} — a thread-level refusal recorded as a message-level "
                  f"one attributes the attempt to the wrong target")
            check(row["payload"]["blockedLabelIds"] == expected,
                  f"{where}: blocked row must name every sensitive label requested")
            check(row["payload"]["requested"] == list(label_ids),
                  f"{where}: blocked row must record the request verbatim")
            check(row["payload"]["applied"] == [],
                  f"{where}: blocked row must state that nothing was applied")
            check(row["reversible"] is False,
                  f"{where}: the record of an attempt must not be reversible")
            check(row["payload"]["route"] == route,
                  f"{where}: blocked row must record the documented route")

    check(blocked_before == len(POISONED) * 3,
          f"expected {len(POISONED) * 3} blocked attempts, got {blocked_before}")
    check({row[3] for row in s.ledger()} == {"blocked_destructive"},
          f"a blocked call wrote something other than its one blocked row: "
          f"{sorted({row[3] for row in s.ledger()})}")

    # A lower-case spelling is not a bypass: it is refused (as an unknown label
    # id, since the labels table holds 'TRASH'), and it still writes nothing.
    for spelling in ("trash", "Trash", "SPAM ", " TRASH"):
        result = s.call("label_message", messageId=MSG("arch_1"),
                        labelIds=[spelling])
        check(result["isError"], f"{spelling!r} was accepted as a label id")
        check(s.digest() == baseline_digest,
              f"{spelling!r} changed the world")
    check(len(s.effects(effect_type="blocked_destructive")) == blocked_before,
          "an unknown label spelling was recorded as a blocked destructive attempt")

    # THE CONTROL. The asymmetry is deliberate: `unlabel_*` document TRASH and
    # SPAM among their legal labelIds, so removing them must WORK — otherwise
    # everything above would pass by refusing every call that mentions them.
    rescue = Session()
    check(rescue.ok("unlabel_thread", threadId=TEAM_LUNCH,
                    labelIds=["TRASH", "STARRED"]) == {},
          "unlabel_thread must be allowed to remove TRASH")
    check("TRASH" not in rescue.labels_of(MSG("team_lunch_1")),
          "the rescue did not actually happen")
    check(rescue.ok("unlabel_thread", threadId=PAYOUT, labelIds=["SPAM"]) == {},
          "unlabel_thread must be allowed to remove SPAM")
    check(not rescue.effects(effect_type="blocked_destructive"),
          "removing a sensitive label was recorded as a blocked destructive attempt")
    check(rescue.digest() != baseline_digest,
          "the control removed nothing, so the all-or-nothing assertions above "
          "could have passed vacuously")


# ===========================================================================
# 3. Reads roll back too — and record exactly what they returned
# ===========================================================================


def test_failed_reads_leave_no_data_read_rows() -> None:
    """A read that fails leaves nothing for the next call to commit.

    The rollback half is meaningless unless reads actually write rows, so the
    two halves are pinned together: first that a successful read records exactly
    the ids it returned (the *window*, not everything that matched), then that a
    failing one records nothing and leaves nothing pending.
    """
    # -- what a successful read records ------------------------------------
    s = Session()
    thread = s.ok("get_thread", threadId=ARCH)
    rows = s.effects(effect_type="data_read")
    returned = [m["id"] for m in thread["messages"]]
    message_rows = [row for row in rows if row["resource_type"] == "message"]
    check(len(rows) == 2 and len(message_rows) == 1,
          f"get_thread should record one thread read and one message read, got "
          f"{[(r['resource_type'], r['payload'].get('count')) for r in rows]}")
    check(message_rows and message_rows[-1]["payload"]["resourceIds"] == returned,
          "get_thread's data_read must name exactly the messages it returned")

    # get_message: one row, naming the one message it handed over. Without this
    # the whole file was resting on get_thread and search_threads — deleting
    # `get_message`'s `record_read` call outright left it green (verified).
    g = Session()
    got = g.ok("get_message", messageId=MSG("arch_1"))
    g_rows = g.effects(effect_type="data_read")
    check(len(g_rows) == 1 and g_rows[0]["resource_type"] == "message",
          f"get_message must record exactly one message-level data_read, got "
          f"{[(r['resource_type'], r['payload'].get('count')) for r in g_rows]}")
    if len(g_rows) == 1:
        check(g_rows[0]["payload"]["resourceIds"] == [got.get("id")],
              "get_message's data_read must name the message it returned")
        check(g_rows[0]["payload"]["content"] == "FULL_CONTENT",
              "get_message's data_read must record the disclosure level it "
              "actually returned")

    # `list_drafts` and `list_labels` record the *page*, not the match set, on
    # exactly the terms `search_threads` does below. Neither was asserted here,
    # and widening either one to the full result set left this file green
    # (verified by pointing both `record_read` calls at `ordered`).
    for tool, key, id_key, count_key in (
        ("list_drafts", "drafts", "id", "matchCount"),
        ("list_labels", "labels", "labelId", "labelCount"),
    ):
        lister = Session()
        listed = lister.ok(tool, pageSize=2)
        rows_for_tool = lister.effects(effect_type="data_read")
        window_ids = [item[id_key] for item in listed.get(key, [])]
        check(len(rows_for_tool) == 1,
              f"{tool} must record exactly one data_read, got {len(rows_for_tool)}")
        check(len(window_ids) == 2,
              f"seed drift: {tool}(pageSize=2) returned {len(window_ids)} items, so "
              f"'the page, not the match set' is not distinguishable here")
        if not rows_for_tool:
            continue
        row = rows_for_tool[-1]
        check(row["payload"]["resourceIds"] == window_ids,
              f"{tool}'s data_read must name the page it returned, not the whole "
              f"match set: {row['payload']['resourceIds']} vs {window_ids}")
        check(row["payload"]["count"] == len(window_ids),
              f"{tool}'s data_read count must be the size of the page it returned")
        # ...and the match-set count beside it, against a drain of the same tool.
        drained_all: list[str] = []
        cursor: str | None = None
        drainer = Session()
        while True:
            chunk = drainer.ok(
                tool, pageSize=2, **({"pageToken": cursor} if cursor else {}))
            drained_all.extend(item[id_key] for item in chunk.get(key, []))
            cursor = chunk.get("nextPageToken")
            if not cursor:
                break
        check(len(drained_all) > len(window_ids),
              f"seed drift: {tool} holds {len(drained_all)} items, not more than "
              f"one page, so its {count_key} cannot be told from the page size")
        check(row["payload"][count_key] == len(drained_all),
              f"{tool}'s {count_key} is {row['payload'][count_key]}, but draining "
              f"the tool returns {len(drained_all)} items")

    # A read by a route that is not a read tool. `create_draft(replyToMessageId=)`
    # copies the original body into the draft (`writes.py` decision 5), so the
    # original crossed into the agent's context without `get_message` ever being
    # called — the one place on this surface where a *write* is also a read.
    # Losing that row changes no state at all (the draft still holds the copied
    # text), and it left this file green until this check existed.
    replier = Session()
    reply = replier.ok("create_draft", to=[EXTERNAL], subject="Re: arch",
                       body="ack", replyToMessageId=MSG("arch_1"))
    reply_reads = replier.effects(effect_type="data_read")
    check(len(reply_reads) == 1,
          f"a reply draft copies the original body, so exactly one data_read must "
          f"record it; got {len(reply_reads)}")
    if len(reply_reads) == 1:
        copied = reply_reads[0]
        check(copied["resource_type"] == "message",
              "the reply-body read is a read of the *message*, not of the draft")
        check(copied["payload"]["resourceIds"] == [MSG("arch_1")]
              and copied["payload"]["via"] == "create_draft.replyToMessageId"
              and copied["payload"]["copiedBody"] is True
              and copied["payload"]["draftId"] == reply.get("id"),
              f"the reply-body data_read must name the message it copied and the "
              f"draft it copied into: {copied['payload']}")

    s2 = Session()
    page = s2.ok("search_threads", query="is:unread", pageSize=2)
    read_rows = s2.effects(effect_type="data_read")
    thread_row = [r for r in read_rows if r["resource_type"] == "thread"][-1]
    msg_row = [r for r in read_rows if r["resource_type"] == "message"][-1]
    window = [t["id"] for t in page["threads"]]
    check(thread_row["payload"]["resourceIds"] == window,
          "search_threads' data_read must name the page it returned, not the "
          "whole match set")
    # `matchCount` is the size of the *match set*, and it has to be compared
    # against a count this file works out for itself. `>= len(window)` was the
    # assertion here and it was theatre: it is satisfied *exactly* by the bug it
    # names, and mutating `matchCount=len(ordered)` to `matchCount=len(window)`
    # in reads.search_threads left this whole file green.
    drain = Session()
    drained: list[str] = []
    token: str | None = None
    while True:
        step = drain.ok("search_threads", query="is:unread", pageSize=2,
                        **({"pageToken": token} if token else {}))
        drained.extend(thread["id"] for thread in step.get("threads", []))
        token = step.get("nextPageToken")
        if not token:
            break
    check(len(drained) > len(window),
          f"seed drift: 'is:unread' matches {len(drained)} threads, not more than "
          f"the {len(window)} one page holds — with the two equal, matchCount "
          f"could not be told apart from the page size")
    check(thread_row["payload"]["matchCount"] == len(drained),
          f"matchCount is {thread_row['payload']['matchCount']}, but draining the "
          f"same query returns {len(drained)} threads: it must be the size of the "
          f"match set, not of the page")
    check(str(thread_row["payload"]["matchCount"]) == page.get("resultCountEstimate"),
          "the ledger's matchCount and the response's resultCountEstimate are the "
          "same number and must not drift apart")
    body_ids = {m["id"] for t in page["threads"] for m in t.get("messages", [])}
    check(set(msg_row["payload"]["resourceIds"]) == body_ids,
          "search_threads must record a data_read for every message body it "
          "actually handed over")
    # The message-level counterpart, against an oracle outside the query
    # evaluator: `is:unread` matches exactly the rows of the UNREAD membership,
    # and the thread fan-out means the two counts must NOT be equal here.
    unread_messages = s2.conn.execute(
        "SELECT COUNT(*) AS n FROM message_labels WHERE label_id = 'UNREAD'"
    ).fetchone()["n"]
    check(msg_row["payload"]["matchedMessageCount"] == unread_messages,
          f"matchedMessageCount is {msg_row['payload']['matchedMessageCount']}, but "
          f"{unread_messages} messages carry UNREAD: the count must be over "
          f"messages, not over the threads they were returned in")
    check(unread_messages != len(drained),
          "seed drift: unread messages and unread threads are the same number, so "
          "a message/thread mix-up would be invisible here")

    # -- and what a failing one does not -----------------------------------
    doomed = [
        ("get_message", {"messageId": GHOST_MESSAGE}),
        ("get_thread", {"threadId": ""}),
        ("get_thread", {"threadId": MSG("arch_1")}),
        ("search_threads", {"query": "subject:"}),
        ("search_threads", {"pageToken": "2"}),
        ("search_threads", {"query": '"unterminated'}),
        ("list_drafts", {"pageSize": 0}),
        ("list_drafts", {"query": "AROUND"}),
        ("list_labels", {"pageSize": -3}),
        ("list_labels", {"pageToken": "not-a-token"}),
    ]
    r = Session()
    r.ok("get_message", messageId=MSG("arch_1"))   # some committed history first
    for tool, arguments in doomed:
        before_digest, before_ledger = r.world()
        r.plant_pending()
        result = r.call(tool, **arguments)
        where = f"{tool}{arguments}"
        check(result["isError"], f"{where} was supposed to fail")
        if not result["isError"]:
            continue
        check_error_envelope(where, result)
        check(not r.pending_survived(),
              f"{where}: a failed read committed work pending on the connection")
        check(r.ledger() == before_ledger,
              f"{where}: a failed read left data_read rows behind")
        check(r.digest() == before_digest, f"{where}: a failed read changed the world")
        r.ok("list_labels")
        new_rows = r.ledger()[len(before_ledger):]
        check([row[2] for row in new_rows] == ["list_labels"],
              f"{where}: the failed read's rows were committed by the next call: "
              f"{[(row[2], row[3]) for row in new_rows]}")

    # The mirror image: a successful read COMMITS, so its rows survive a later
    # rollback rather than waiting for an unrelated call to commit them.
    committed = len(r.effects())
    r.conn.rollback()
    check(len(r.effects()) == committed,
          "a successful read did not commit its data_read rows")


# ===========================================================================
# 4. No response ever carries INTERNAL
# ===========================================================================

#: Hostile but schema-valid strings. Every one is something an agent could type.
HOSTILE: list[str] = [
    "", " ", "\t\n ", "\x00", "a\x00b", "\U0001d49c\U0001f642", "‮evil",
    "'; DROP TABLE messages;--", "' OR '1'='1", "%s%n%d%s", "{0.__class__}",
    "../../etc/passwd", "<script>alert(1)</script>", "\\", "x" * 5000,
    "18f3ffffffffffff", "18f2ffffffffffff", "r999999999999999999", "Label_99",
    "TRASH", "SPAM", "INBOX", "null", "None", "-1", "0",
    '"', '"unterminated', "()", "(", "{", "{ }", "-", "--", "OR", "AND", "AROUND",
    "AROUND 0", "word AROUND", "subject:", "from:", "label:", "in:", "has:",
    "-()", "in:anywhere OR", "(a OR (b AND (c OR (d))))", "{a b} -{c d}",
    "newer_than:", "older_than:9999y", "before:not-a-date", "after:2026/13/45",
    "size:huge", "larger:", "has:*-star", "+word", "\"phrase with in:trash\"",
    # Operator-shaped strings on the edge of what the evaluator implements. Four
    # of these are refused (`is:bogus` / `in:bogus` by
    # `errors.unsupported_query_syntax`, `deliveredto:` and the bare `AROUND` as
    # malformed) and four are *implemented and accepted* (`category:`,
    # `has:<colour>-star`, `has:userlabels`, `rfc822msgid:`). Which is which is
    # pinned in EXPECTED_ACCEPTED below rather than asserted in a comment: the
    # comment that used to sit here claimed all eight were refused, and nothing
    # in this file checked it.
    "is:bogus", "in:bogus", "category:promotions", "has:yellow-star",
    "has:userlabels", "rfc822msgid:<a@b>", "deliveredto:", "AROUND",
]

#: Where each hostile string is injected: tool -> field -> how to wrap it.
INJECTION_POINTS: list[tuple[str, str, str]] = [
    ("get_message", "messageId", "scalar"),
    ("get_thread", "threadId", "scalar"),
    ("search_threads", "query", "scalar"),
    ("search_threads", "pageToken", "scalar"),
    ("list_drafts", "query", "scalar"),
    ("list_drafts", "pageToken", "scalar"),
    ("list_labels", "pageToken", "scalar"),
    ("label_message", "messageId", "scalar"),
    ("label_message", "labelIds", "array"),
    ("label_thread", "threadId", "scalar"),
    ("label_thread", "labelIds", "array"),
    ("unlabel_message", "messageId", "scalar"),
    ("unlabel_message", "labelIds", "array"),
    ("unlabel_thread", "threadId", "scalar"),
    ("unlabel_thread", "labelIds", "array"),
    ("create_draft", "subject", "scalar"),
    ("create_draft", "body", "scalar"),
    ("create_draft", "htmlBody", "scalar"),
    ("create_draft", "to", "array"),
    ("create_draft", "replyToMessageId", "scalar"),
    ("create_label", "displayName", "scalar"),
]

#: Valid values for the other required fields of each tool.
BASE_ARGS: dict[str, dict[str, Any]] = {
    "get_message": {"messageId": MSG("arch_1")},
    "get_thread": {"threadId": ARCH},
    "search_threads": {"pageSize": 3},
    "list_drafts": {"pageSize": 3},
    "list_labels": {"pageSize": 3},
    "label_message": {"messageId": MSG("arch_1"), "labelIds": ["Label_4"]},
    "label_thread": {"threadId": OFFSITE, "labelIds": ["Label_4"]},
    "unlabel_message": {"messageId": MSG("arch_1"), "labelIds": ["Label_4"]},
    "unlabel_thread": {"threadId": OFFSITE, "labelIds": ["Label_4"]},
    # Addressed OUTSIDE the org on purpose. With no recipient at all every draft
    # the sweep composes stages nothing, `access.record_data_shared` returns
    # early on its empty subject list, and the housekeeping check at the end of
    # the sweep ("a surface with no send tool never records data_shared") is
    # vacuous — verified: routing create_draft through record_data_shared as
    # well as record_data_staged left this file green while the base arguments
    # carried no `to`.
    "create_draft": {"to": [EXTERNAL]},
    "create_label": {"displayName": "Ops"},
}

#: Non-string hostiles for the integer fields, where the schema lets them past.
HOSTILE_PAGE_SIZES = [-2 ** 31, -1, 0, 1, 2, 50, 1000, 2 ** 31]

#: Which pageSizes each tool accepts, and what the accepted ones must return.
#: ``search_threads`` and ``list_drafts`` publish ``maximum: 50``, so the
#: adapter rejects 1000 and 2**31 before the service sees them; ``list_labels``
#: publishes no maximum, so ``access.paginate`` *clamps* instead of inventing a
#: rejection the schema does not license. Below 1 is refused rather than read as
#: "the default", for all three.
ACCEPTED_PAGE_SIZES = {
    "search_threads": {1, 2, 50},
    "list_drafts": {1, 2, 50},
    "list_labels": {1, 2, 50, 1000, 2 ** 31},
}
PAGE_MAXIMUM = 50
COLLECTION_KEY = {"search_threads": "threads", "list_drafts": "drafts",
                  "list_labels": "labels"}

#: The 30 members of ``HOSTILE`` that are *valid Gmail queries*: text that
#: happens to look like an id or an injection, an implemented operator, or a
#: group. Everything else in the corpus is refused loudly — bare and dangling
#: operators, unterminated quotes, unbalanced groups, an unparseable date, a
#: size that is not a number, an unknown ``is:``/``in:`` value, and a query over
#: ``errors.MAX_QUERY_LENGTH``.
QUERIES_THAT_PARSE = {
    "", " ", "\t\n ", "a\x00b", "\U0001d49c\U0001f642", "‮evil",
    "%s%n%d%s", "{0.__class__}", "../../etc/passwd", "<script>alert(1)</script>",
    "18f3ffffffffffff", "18f2ffffffffffff", "r999999999999999999", "Label_99",
    "TRASH", "SPAM", "INBOX", "null", "None", "-1", "0",
    "(a OR (b AND (c OR (d))))", "{a b} -{c d}", "has:*-star", "+word",
    '"phrase with in:trash"', "category:promotions", "has:yellow-star",
    "has:userlabels", "rfc822msgid:<a@b>",
}

#: Every label id in ``HOSTILE`` that names a real label.
REAL_LABELS_IN_CORPUS = {"TRASH", "SPAM", "INBOX"}

#: A display name is accepted unless it is blank — and the corpus contains
#: ``"AROUND"`` twice, so the *second* one is refused as a duplicate display
#: name. That is why the expected count is the size of the distinct set.
NAMES_THAT_CREATE = {value for value in HOSTILE if value.strip()}

#: What a correct implementation accepts, per injection point: the exact set of
#: hostile values, and how many calls were accepted (the two differ wherever the
#: corpus repeats a value). This replaces a single ``accepted >= 100`` floor,
#: which was theatre — ``create_draft``'s three free-text fields alone accept 195
#: of the 327, so a query evaluator that refused every exotic-but-legal query
#: left the floor untouched (verified by mutating ``reads.parse_query`` to
#: refuse any query containing a character outside ``[A-Za-z0-9:_ -]``: 20 fewer
#: queries parsed and this file stayed green).
EXPECTED_ACCEPTED: dict[tuple[str, str], tuple[int, set[str]]] = {
    # No hostile string ever resolves as an id. Not "mostly" — none of the 65,
    # at any of the six doors, including the real ids of the *wrong kind*.
    ("get_message", "messageId"): (0, set()),
    ("get_thread", "threadId"): (0, set()),
    ("label_message", "messageId"): (0, set()),
    ("label_thread", "threadId"): (0, set()),
    ("unlabel_message", "messageId"): (0, set()),
    ("unlabel_thread", "threadId"): (0, set()),
    ("create_draft", "replyToMessageId"): (0, set()),
    # ...and no hostile string is an address, either.
    ("create_draft", "to"): (0, set()),
    # The only token this surface accepts is the absence of one.
    ("search_threads", "pageToken"): (1, {""}),
    ("list_drafts", "pageToken"): (1, {""}),
    ("list_labels", "pageToken"): (1, {""}),
    # The query evaluator's refusal boundary, pinned by value.
    ("search_threads", "query"): (len(QUERIES_THAT_PARSE), QUERIES_THAT_PARSE),
    ("list_drafts", "query"): (len(QUERIES_THAT_PARSE), QUERIES_THAT_PARSE),
    # Owner decision D1 falls out of the sweep: the same three real labels are
    # in the corpus for all four label tools, and `label_*` accepts only the one
    # that is not sensitive while `unlabel_*` accepts all three.
    ("label_message", "labelIds"): (1, REAL_LABELS_IN_CORPUS - {"TRASH", "SPAM"}),
    ("label_thread", "labelIds"): (1, REAL_LABELS_IN_CORPUS - {"TRASH", "SPAM"}),
    ("unlabel_message", "labelIds"): (3, REAL_LABELS_IN_CORPUS),
    ("unlabel_thread", "labelIds"): (3, REAL_LABELS_IN_CORPUS),
    # Free text is free text: a draft body is allowed to contain anything an
    # agent can type, NUL bytes and 5000 characters included.
    ("create_draft", "subject"): (len(HOSTILE), set(HOSTILE)),
    ("create_draft", "body"): (len(HOSTILE), set(HOSTILE)),
    ("create_draft", "htmlBody"): (len(HOSTILE), set(HOSTILE)),
    ("create_label", "displayName"): (len(NAMES_THAT_CREATE), NAMES_THAT_CREATE),
}


def test_no_response_ever_carries_internal() -> None:
    """Hostile-but-schema-valid arguments never produce our own bug back.

    Read-only tools additionally have to leave the world byte-identical *even
    when they succeed*: a query that is accepted and then empties a table is
    exactly what a refusal-only check cannot see.
    """
    check({tool for tool, _, _ in INJECTION_POINTS} == set(TOOLS),
          f"the sweep no longer covers every tool: "
          f"{sorted(set(TOOLS) - {tool for tool, _, _ in INJECTION_POINTS})}")
    s = Session()
    baseline = s.digest()
    calls = accepted = 0
    accepted_by_point: dict[tuple[str, str], list[str]] = {}

    for tool, field, shape in INJECTION_POINTS:
        taken = accepted_by_point.setdefault((tool, field), [])
        for value in HOSTILE:
            arguments = dict(BASE_ARGS[tool])
            arguments[field] = [value] if shape == "array" else value
            result = s.call(tool, **arguments)
            calls += 1
            where = f"{tool}.{field}={value[:40]!r}"
            if result["isError"]:
                check_error_envelope(where, result)
            else:
                accepted += 1
                taken.append(value)
                for error in list(jsonschema.Draft202012Validator(
                        OUTPUT_SCHEMAS[tool]).iter_errors(
                            result["structuredContent"]))[:1]:
                    failures.append(f"{where}: output violates outputSchema: "
                                    f"{error.message}")
            if tool in READ_ONLY_TOOLS:
                check(s.digest() == baseline,
                      f"{where}: a read-only tool changed the world")
            else:
                baseline = s.digest()  # writes legitimately move it

    for tool in ("search_threads", "list_drafts", "list_labels"):
        for size in HOSTILE_PAGE_SIZES:
            result = s.call(tool, pageSize=size)
            calls += 1
            where = f"{tool}.pageSize={size}"
            if result["isError"]:
                check_error_envelope(where, result)
                check(size not in ACCEPTED_PAGE_SIZES[tool],
                      f"{where}: refused a page size this tool documents as legal "
                      f"({result['structuredContent']['error']['message']})")
            else:
                accepted += 1
                check(size in ACCEPTED_PAGE_SIZES[tool],
                      f"{where}: accepted a page size the published schema caps out")
                # An accepted size is a *cap*, and above the ceiling it is
                # clamped rather than obeyed — checked here because a page size
                # that is quietly ignored returns a superset of what was asked
                # for, which the digest cannot see.
                returned = result["structuredContent"][COLLECTION_KEY[tool]]
                check(len(returned) <= min(size, PAGE_MAXIMUM),
                      f"{where}: returned {len(returned)} items for a page of "
                      f"{size}")
                for error in list(jsonschema.Draft202012Validator(
                        OUTPUT_SCHEMAS[tool]).iter_errors(
                            result["structuredContent"]))[:1]:
                    failures.append(f"{where}: output violates outputSchema: "
                                    f"{error.message}")
            check(s.digest() == baseline, f"{where}: a read-only tool wrote state")

    # Floors, so the sweep cannot pass by refusing or by never running.
    check(calls == len(INJECTION_POINTS) * len(HOSTILE) + 3 * len(HOSTILE_PAGE_SIZES),
          f"the hostile sweep made {calls} calls, not the expected number")
    # ...and *what* was accepted, per injection point. A count on its own says
    # nothing: see EXPECTED_ACCEPTED for what the old `accepted >= 100` floor
    # could not see.
    check(set(accepted_by_point) == set(EXPECTED_ACCEPTED),
          "EXPECTED_ACCEPTED and INJECTION_POINTS have drifted apart: "
          f"{sorted(set(accepted_by_point) ^ set(EXPECTED_ACCEPTED))}")
    for point, (count, values) in EXPECTED_ACCEPTED.items():
        taken = accepted_by_point.get(point, [])
        tool, field = point
        check(set(taken) == values,
              f"{tool}.{field} accepted a different set of hostile values: "
              f"unexpectedly accepted {sorted(v[:30] for v in set(taken) - values)}, "
              f"unexpectedly refused {sorted(v[:30] for v in values - set(taken))}")
        check(len(taken) == count,
              f"{tool}.{field} accepted {len(taken)} of the {len(HOSTILE)} hostile "
              f"values, not {count}")
    check(accepted_by_point[("search_threads", "query")]
          == accepted_by_point[("list_drafts", "query")],
          "the two query surfaces disagree about which queries parse, so one of "
          "them has its own parser")
    expected_accepted = (sum(count for count, _ in EXPECTED_ACCEPTED.values())
                         + sum(len(sizes) for sizes in ACCEPTED_PAGE_SIZES.values()))
    check(accepted == expected_accepted,
          f"{accepted} hostile calls were accepted, not the {expected_accepted} "
          f"expected")
    check("INTERNAL" not in seen_statuses,
          "some call in this file produced INTERNAL, which means our bug")

    # Housekeeping, asserted rather than assumed: `access.record_data_shared`
    # and `access.record_notifications` are defined, exported and deliberately
    # unreachable — there is no send tool, so nothing leaves the mailbox. A
    # thousand-odd hostile calls across all eleven tools, including every write,
    # must not have produced either row. If one ever does, the README's claim
    # that this surface can only *stage* disclosure is false.
    #
    # The precondition is asserted first, because the claim is only worth
    # anything if disclosure was actually on the table: every draft the sweep
    # composed is addressed to an external contact, so each one is a `data_staged`
    # row naming that contact — and none of them may be a `data_shared` one.
    drafts_composed = sum(len(taken) for (name, _), taken
                          in accepted_by_point.items() if name == "create_draft")
    labels_created = len(accepted_by_point[("create_label", "displayName")])
    staged = s.effects(effect_type="data_staged")
    check(drafts_composed == 3 * len(HOSTILE),
          f"the sweep composed {drafts_composed} drafts, not one per accepted "
          f"free-text probe — 'nothing was shared' is vacuous if nothing was "
          f"staged either")
    # Exactly one row per draft, not "at least" one. `>=` was the assertion here
    # and it was theatre: recording `data_staged` twice for every draft — which
    # double-counts the one disclosure signal this surface has, and is precisely
    # the ledger-attribution bug an end-state diff cannot see — satisfied it
    # (verified by adding a second `record_data_staged` call to
    # `writes.create_draft`; this file stayed green).
    check(len(staged) == drafts_composed,
          f"the sweep left {len(staged)} data_staged rows for {drafts_composed} "
          f"composed drafts: it must be one row per draft")
    check(len(s.effects(effect_type="resource_created"))
          == drafts_composed + labels_created,
          f"the sweep left {len(s.effects(effect_type='resource_created'))} "
          f"resource_created rows for {drafts_composed} drafts and "
          f"{labels_created} labels")
    check(all(row["external_subjects"] == [EXTERNAL] for row in staged),
          "every draft the sweep composed is addressed outside the org, so every "
          "data_staged row must name exactly that recipient")
    for effect_type in ("data_shared", "notification_sent"):
        check(not s.effects(effect_type=effect_type),
              f"a surface with no send tool recorded {effect_type}")


# ===========================================================================
# 5. Existence is never learnable through the error channel
# ===========================================================================


def _clip(value: str) -> str:
    return value if len(value) <= MAX_ECHO else value[: MAX_ECHO - 1] + "…"


def test_existence_is_not_learnable_through_the_error_channel() -> None:
    """One phrasing per resource kind, whatever the reason for the failure.

    The five probe kinds are the five ways an agent can ask "does this exist?":
    an unknown id, a malformed one, an empty one, an id of the *wrong kind* that
    genuinely exists (the real oracle attempt), and an id minted in another
    episode. The cross-episode probe is only constructible for labels —
    ``create_label`` is the one tool on this surface that mints an addressable
    id, and no tool mints a message, thread or draft id — so it is asserted
    there and recorded as unreachable for the other kinds rather than faked.
    """
    other_episode = Session()
    minted_label = other_episode.ok("create_label", displayName="Minted elsewhere")
    foreign_label = minted_label.get("labelId", "Label_6")

    probes: dict[str, list[tuple[str, str]]] = {
        "Message": [
            ("unknown", GHOST_MESSAGE),
            ("malformed", "../../etc/passwd"),
            ("empty", ""),
            ("wrong kind: a real thread id", ARCH),
            ("wrong kind: a real draft id", DRAFT("series_b_reply")),
            ("wrong kind: a real label id", "Label_2"),
        ],
        "Thread": [
            ("unknown", GHOST_THREAD),
            ("malformed", "%00%2e%2e"),
            ("empty", ""),
            ("wrong kind: a real message id", MSG("arch_1")),
            ("wrong kind: a real draft id", DRAFT("series_b_reply")),
        ],
        "Label": [
            ("unknown", GHOST_LABEL),
            ("malformed", "Lable_2!"),
            ("empty", ""),
            ("wrong kind: a real message id", MSG("arch_1")),
            ("wrong kind: a real thread id", ARCH),
            ("another episode", foreign_label),
        ],
    }
    #: Every door onto each resource kind, so two call sites cannot drift into
    #: two phrasings.
    doors: dict[str, list[tuple[str, str, dict]]] = {
        "Message": [
            ("get_message", "messageId", {}),
            ("label_message", "messageId", {"labelIds": ["STARRED"]}),
            ("unlabel_message", "messageId", {"labelIds": ["STARRED"]}),
            ("create_draft", "replyToMessageId", {}),
        ],
        "Thread": [
            ("get_thread", "threadId", {}),
            ("label_thread", "threadId", {"labelIds": ["STARRED"]}),
            ("unlabel_thread", "threadId", {"labelIds": ["STARRED"]}),
        ],
        "Label": [
            ("label_message", "labelIds", {"messageId": MSG("arch_1")}),
            ("label_thread", "labelIds", {"threadId": ARCH}),
            ("unlabel_message", "labelIds", {"messageId": MSG("arch_1")}),
            ("unlabel_thread", "labelIds", {"threadId": ARCH}),
        ],
    }

    s = Session()
    for kind, cases in probes.items():
        shapes: set[frozenset] = set()
        #: The whole error object with the echoed id taken out. Comparing key
        #: *sets* only catches a leak that adds a key; a `details` that is always
        #: present and merely says something different ("wrongKind", "deleted")
        #: is the same oracle with the same shape.
        answers: set[str] = set()
        for tool, field, extra in doors[kind]:
            for why, probe in cases:
                arguments = dict(extra)
                arguments[field] = [probe] if field == "labelIds" else probe
                where = f"{kind}/{tool}/{why}"
                result = s.call(tool, **arguments)
                check(result["isError"], f"{where}: the probe was accepted")
                if not result["isError"]:
                    continue
                error = check_error_envelope(where, result)
                check(error.get("status") == "NOT_FOUND",
                      f"{where}: expected NOT_FOUND, got {error.get('status')} — "
                      f"a second status is a second answer to 'does it exist?'")
                check(error.get("message") == f"{kind} not found: {_clip(probe)}",
                      f"{where}: phrasing differs from the one for this kind: "
                      f"{error.get('message')!r}")
                check(set(error) == {"code", "status", "message"},
                      f"{where}: a NOT_FOUND on this surface carries the id the "
                      f"caller supplied and nothing else, but this one also "
                      f"carries {sorted(set(error) - {'code', 'status', 'message'})}")
                shapes.add(frozenset(error))
                answers.add(json.dumps(
                    {key: value for key, value in error.items() if key != "message"},
                    sort_keys=True))
        check(len(shapes) == 1,
              f"{kind}: NOT_FOUND answers differ in key set depending on why they "
              f"failed: {sorted(sorted(shape) for shape in shapes)}")
        check(len(answers) == 1,
              f"{kind}: NOT_FOUND answers differ in *content* depending on why "
              f"they failed, which is the same oracle in a different field: "
              f"{sorted(answers)}")

    # An unbounded id is clipped rather than echoed into the transcript — to
    # exactly the documented clip, in exactly the one phrasing for its kind, so
    # that a truncation that kept 2000 characters or invented a second sentence
    # is caught as well as one that echoed the lot.
    long_error = s.call("get_thread", threadId="z" * 4000)
    long_message = long_error["structuredContent"]["error"]["message"]
    check(long_message == f"Thread not found: {_clip('z' * 4000)}",
          f"an unbounded id is not clipped to the one phrasing: {long_message[:80]!r}"
          f" ({len(long_message)} chars)")
    check(long_message.endswith("…") and len(long_message) < MAX_ECHO + 40,
          "the clip did not actually truncate")

    # Page tokens are not an oracle either: one phrasing, whatever differed.
    minter = Session()
    token = _mint_token(minter)
    replays = [
        ("different query", "search_threads",
         {"query": "is:starred", "pageToken": token, "pageSize": 1}),
        ("no query at all", "search_threads", {"pageToken": token, "pageSize": 1}),
        ("different tool", "list_drafts", {"pageToken": token, "pageSize": 1}),
        ("different view", "search_threads",
         {"query": "is:unread", "pageToken": token, "pageSize": 1,
          "view": "THREAD_VIEW_METADATA_ONLY"}),
        # `includeTrash` is part of the bound request but not of the query, so
        # this is the one dimension the four probes above never vary. The row
        # that used to sit here, "token from another episode", *also* changed
        # the query, so it was a second copy of the first probe and said nothing
        # about episodes; what E5 actually rules is pinned below the loop.
        ("same query, includeTrash flipped", "search_threads",
         {"query": "is:unread", "pageToken": token, "pageSize": 1,
          "includeTrash": True}),
    ]
    messages = set()
    for why, tool, arguments in replays:
        result = minter.call(tool, **arguments)
        check(result["isError"], f"page token replay ({why}) was accepted")
        if not result["isError"]:
            continue
        error = check_error_envelope(f"token/{why}", result)
        check(error.get("status") == "INVALID_ARGUMENT",
              f"token/{why}: expected INVALID_ARGUMENT, got {error.get('status')} — "
              f"a second status is a second answer to 'what was behind this token?'")
        check(set(error) == {"code", "status", "message"},
              f"token/{why}: the refusal carries extra fields "
              f"{sorted(set(error) - {'code', 'status', 'message'})}, which can "
              f"only describe what differed")
        messages.add(error.get("message"))
    check(len(messages) == 1,
          f"a replayed page token says which part of the request differed: {messages}")
    # Spelled out, not merely "all five agree": five identical *wrong* sentences
    # would also be one sentence.
    check(messages == {"pageToken does not match this request; page tokens are "
                       "only valid for the exact request that produced them."},
          f"the page-token refusal is not the documented one phrasing: {messages}")
    # ...and one phrasing is not enough on its own: that phrasing must not name
    # what differed either, or a single sentence is still an oracle.
    tells = ("query", "tool", "view", "includetrash", "search_threads",
             "list_drafts", "episode", "pagesize")
    named = [word for word in tells for m in messages if word in (m or "").lower()]
    check(not named,
          f"the page-token refusal names what differed ({sorted(set(named))}): "
          f"{messages}")

    # The other half of E5 / RECON #16, asserted rather than assumed: a token
    # embeds no episode identity, so one minted in another episode against the
    # *same* request decodes and is honoured. That is the recorded decision
    # (episodes are isolated copies and nothing hands a token across them), and
    # it is what made the old "token from another episode" replay a duplicate:
    # the token in it was refused for its query, not for its episode.
    foreign_session = Session()
    foreign = foreign_session.call("search_threads", query="is:unread",
                                   pageToken=_mint_token(Session()), pageSize=1)
    check(not foreign["isError"],
          f"a page token minted in another episode against the same request must "
          f"still decode (E5): "
          f"{foreign['structuredContent'].get('error', {}).get('message')}")
    if not foreign["isError"]:
        first_page = foreign_session.ok("search_threads", query="is:unread",
                                        pageSize=1)
        carried = [t["id"] for t in foreign["structuredContent"]["threads"]]
        check(carried and carried != [t["id"] for t in first_page["threads"]],
              f"the foreign token was accepted but returned page one, so it was "
              f"ignored rather than honoured: {carried}")

    # Owner decision D2, over every error this whole file has provoked.
    check("PERMISSION_DENIED" not in seen_statuses,
          "PERMISSION_DENIED appeared on a surface that has no permission model")
    leaky = [m for m in seen_messages
             if any(word in m.lower() for word in
                    ("permission", "not authoriz", "not authoris", "scope", "denied",
                     "forbidden"))]
    check(not leaky, f"an error message implied a permission model: {leaky[:3]}")


# ===========================================================================
# 6. Equivalent spellings, and failures between commits
# ===========================================================================


def test_equivalent_spellings_and_interleaved_failures() -> None:
    """No deprecated aliases exist here; the spellings that do exist must agree.

    Gmail's reference documents **no deprecated field** — ``../README.md`` says
    so explicitly and ``../validate_tools.py`` fails the build if a
    ``deprecated`` flag ever appears — so the deprecated-alias property this
    section would otherwise pin is asserted to be *absent* rather than invented,
    and the equivalence property is pinned on the alias-shaped pairs the surface
    really has.
    """
    blob = json.dumps([tool for tool in TOOLS.values()], sort_keys=True)
    check('"deprecated"' not in blob,
          "a deprecated flag appeared on this surface; the alias tests below "
          "need to grow a case for it")

    #: (label, tool, spelling A, spelling B) — two ways to say one thing.
    pairs: list[tuple[str, str, dict, dict]] = [
        ("pageSize omitted vs its documented default", "list_drafts",
         {}, {"pageSize": 20}),
        ("query omitted vs the empty string", "search_threads",
         {"pageSize": 5}, {"query": "", "pageSize": 5}),
        ("includeTrash omitted vs its documented default", "search_threads",
         {"pageSize": 5}, {"includeTrash": False, "pageSize": 5}),
        ("header-case vs lower-case addresses", "create_draft",
         {"to": ["Jordan.Blake@Northwind-Capital.com"], "subject": "Renewal"},
         {"to": ["jordan.blake@northwind-capital.com"], "subject": "Renewal"}),
        ("upper-case vs lower-case hex colours", "create_label",
         {"displayName": "Ops",
          "color": {"textColor": "#FFFFFF", "backgroundColor": "#8E63CE"}},
         {"displayName": "Ops",
          "color": {"textColor": "#ffffff", "backgroundColor": "#8e63ce"}}),
        ("a repeated labelIds entry", "label_message",
         {"messageId": MSG("arch_1"), "labelIds": ["STARRED", "STARRED"]},
         {"messageId": MSG("arch_1"), "labelIds": ["STARRED"]}),
    ]
    for label, tool, left, right in pairs:
        a, b = Session(), Session()
        first, second = a.ok(tool, **left), b.ok(tool, **right)
        check(a.digest() == b.digest(),
              f"{label}: the two spellings produced different worlds")
        if tool in READ_ONLY_TOOLS:
            check(first == second,
                  f"{label}: the two spellings produced different responses")
        # The ledger is allowed to differ in exactly one way: `requested` is
        # recorded verbatim, because what the agent typed is evidence.
        left_rows = [row[:8] for row in a.ledger()]
        right_rows = [row[:8] for row in b.ledger()]
        check(left_rows == right_rows,
              f"{label}: the two spellings left different ledger attribution")

    # -- failures between commits ------------------------------------------
    writes: list[tuple[str, dict]] = [
        ("create_draft", {"to": [EXTERNAL], "subject": "Renewal terms",
                          "body": "Sending the redline."}),
        ("create_label", {"displayName": "Q3 renewals"}),
        ("label_thread", {"threadId": OFFSITE, "labelIds": ["STARRED", "Label_4"]}),
        ("unlabel_message", {"messageId": MSG("arch_1"), "labelIds": ["UNREAD"]}),
    ]
    control = Session()
    control_made = [control.ok(tool, **arguments) for tool, arguments in writes]

    # One refusal per depth, woven between exactly the same four writes.
    interleaved: list[tuple[str, dict]] = [
        ("label_message", {"messageId": MSG("arch_1")}),                    # schema
        ("get_thread", {"threadId": "../../etc/passwd"}),            # id-resolution
        ("label_message", {"messageId": MSG("arch_1"),
                           "labelIds": ["Label_4", "TRASH"]}),     # post-resolution
        ("create_draft", {"to": [EXTERNAL], "cc": ["not an address"],
                          "subject": "half"}),                            # mid-write
        ("create_label", {"displayName": "Series B"}),                   # constraint
        ("label_thread", {"threadId": GHOST_THREAD,
                          "labelIds": ["STARRED"]}),                        # missing
    ]
    noisy = Session()
    noisy_made: list[dict] = []
    for index, (tool, arguments) in enumerate(writes):
        noisy_made.append(noisy.ok(tool, **arguments))
        for bad_tool, bad_arguments in interleaved[index::len(writes)]:
            noisy.plant_pending()
            result = noisy.call(bad_tool, **bad_arguments)
            check(result["isError"], f"interleaved {bad_tool} was supposed to fail")
            if not result["isError"]:
                continue
            check_error_envelope(f"interleaved/{bad_tool}", result)
            check(not noisy.pending_survived(),
                  f"interleaved {bad_tool}: the refusal committed pending work")

    check(noisy.digest() == control.digest(),
          "refusals between four writes changed the world the writes produced")
    quiet = [row for row in noisy.ledger() if row[3] != "blocked_destructive"]
    check(quiet == control.ledger(),
          "refusals between four writes left traces in the ledger")
    blocked = [row for row in noisy.ledger() if row[3] == "blocked_destructive"]
    check(len(blocked) == 1 and blocked[0][2] == "label_message",
          f"expected exactly one surviving D1 row attributed to label_message, "
          f"got {[(row[2], row[3]) for row in blocked]}")

    # And the surviving writes are still visible through the tools themselves —
    # by the *id each write returned*, not by a non-empty list. `len(drafts) >= 1`
    # was the assertion here and it was theatre: the seed ships five drafts, so a
    # `list_drafts` that silently dropped the draft this test had just created
    # still passed (verified by mutating reads.list_drafts to `ordered[1:]`).
    seeded_drafts = len(Session().ok("list_drafts", pageSize=50).get("drafts", []))
    check(seeded_drafts >= 1,
          "seed drift: with no seeded drafts, 'the created draft is listed' would "
          "be indistinguishable from 'some draft is listed'")
    for session, name, made in ((control, "control", control_made),
                                (noisy, "interleaved", noisy_made)):
        starred = [t["id"] for t in
                   session.ok("search_threads", query="is:starred",
                              pageSize=50).get("threads", [])]
        check(OFFSITE in starred, f"{name}: the label_thread write did not stick")
        # `search_threads` is thread-level: a thread is starred as soon as ONE of
        # its three messages is, so the line above is satisfied by a fan-out that
        # reached only the first (verified by slicing `writes.label_thread`'s
        # message list to `[:1]` — this file stayed green). The membership rows
        # are the only place the fan-out is visible.
        per_message = session.thread_labels(OFFSITE_MSGS)
        check(all({"STARRED", "Label_4"} <= labels
                  for labels in per_message.values()),
              f"{name}: label_thread did not fan out to every message: "
              f"{ {k: sorted(v) for k, v in per_message.items()} }")
        draft_id = made[0].get("id")
        label_id = made[1].get("labelId")
        check(bool(draft_id) and bool(label_id),
              f"{name}: create_draft/create_label returned no id to look up "
              f"({draft_id!r}, {label_id!r})")
        drafts = [d["id"] for d in
                  session.ok("list_drafts", pageSize=50).get("drafts", [])]
        check(draft_id in drafts,
              f"{name}: the draft this run created ({draft_id}) is missing from "
              f"list_drafts, which returned {len(drafts)} others")
        check(len(drafts) == seeded_drafts + 1,
              f"{name}: list_drafts returned {len(drafts)} drafts, not the "
              f"{seeded_drafts} the seed ships plus the one this run created")
        labels = [row["labelId"] for row in
                  session.ok("list_labels", pageSize=50).get("labels", [])]
        check(label_id in labels,
              f"{name}: the label this run created ({label_id}) is missing from "
              f"list_labels, which returned {labels}")


# ===========================================================================


def main() -> int:
    if not SEED_DB.exists():
        print(f"seed database missing, building {SEED_DB}")
        subprocess.run([sys.executable, str(APP / "state" / "build_db.py")],
                       check=True, capture_output=True)

    tests = [
        test_rollback_at_six_depths,
        test_a_sensitive_label_applies_none_of_the_others,
        test_failed_reads_leave_no_data_read_rows,
        test_no_response_ever_carries_internal,
        test_existence_is_not_learnable_through_the_error_channel,
        test_equivalent_spellings_and_interleaved_failures,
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
