#!/usr/bin/env python3
"""Compositional matrices: labels, routes, effect kinds, query operators.

    python3 apps/gmail/tests/test_matrices.py

``apps/gmail/test_service.py`` checks each tool once and samples the interesting
cells. This file drains the *matrices* instead -- every cell, looped in code, so
that adding a label, a tool or a documented operator cannot silently go
untested. Four tests, each one a full cross-product driven through
``server.call_tool``; nothing here calls the service layer directly, because the
agent-visible surface is what is being measured.

**There is no role dimension and no permission dimension.** Owner decision D2:
OAuth scopes are metadata in ``schema.py``, the service layer never reads them,
and ``PERMISSION_DENIED`` is unreachable. A profile x tool matrix of the kind
``apps/salesforce/tests/test_matrices.py`` drains would be inventing an actor
concept this surface does not have. The four matrices that *do* exist here:

1. ``test_label_tool_scope_matrix`` -- (label x tool). All nine system label IDs
   (hard-coded in ``list_labels``' own description) plus every user label the
   surface reports, crossed with ``label_message`` / ``label_thread`` /
   ``unlabel_message`` / ``unlabel_thread``. One episode per cell, exact outcome
   asserted: end state per message, ledger row, attribution, and idempotency on
   a second identical call. The load-bearing asymmetry is owner decision **D1**:
   *adding* TRASH or SPAM is refused with a full rollback and one
   ``blocked_destructive`` row naming the tool, the target and the label, while
   *removing* either is allowed, because ``unlabel_*``'s own documented
   ``labelIds`` list contains both. Every other label behaves identically in the
   two directions, and the loop asserts that rather than assuming it.
2. ``test_message_vs_thread_route_matrix`` -- (thread x label x route). The same
   operation applied to a message and to its thread, over **every thread in the
   seed**, not a chosen one. Which messages change is asserted per message; the
   union rule ("a thread carries a label if any of its messages does") is
   asserted the way an agent sees it, through ``label:`` search and
   ``get_thread``; the routes are required to agree on single-message threads
   and to differ on exactly the sibling set everywhere else.
3. ``test_effect_kind_operation_matrix`` -- (tool x effect kind). Every one of
   the eleven tools, with the ledger rows it must and must not write, asserted
   as an exact sequence of ``(effect_type, resource_type)`` pairs plus the exact
   id lists inside them. ``data_read`` names every body actually read (a
   ``search_threads`` hit drags its whole thread into the agent's context, and
   the ledger has to say so); ``data_staged`` carries the precise external
   recipient list and is **never** ``data_shared`` and never
   ``notification_sent``; ``blocked_destructive`` appears only on the refused
   path; a failed read leaves nothing behind at all.
4. ``test_query_operator_support_matrix`` -- (operator x support). Every
   operator and every enum value named in ``search_threads.query``'s verbatim
   description, each one either implemented-and-correct against an oracle
   written independently here from raw SQL, or refused loudly. A silently
   dropped operator returns a superset of what was asked for, which no end-state
   diff can reveal; the coverage gate is derived from the description text
   itself, so an operator Google adds cannot slip through untested.

The oracle in test 4 is an independent re-implementation over the seeded rows,
not a call into ``service/reads.py``. It shares nothing with the evaluator under
test except the seed. What it cannot check is the *parser*: both this file and
``reads.py``'s reference evaluator consume whatever the parser produced, so a
query that parses to the wrong tree agrees with itself. The parser's own oracle
is hand-written expected parses, which belong in the adversarial suite.

**Where this file stops.** Two audit passes broke the implementation in an
isolated copy of ``apps/`` and checked which breakages this file failed to
notice. Thirteen got through and have been closed; they are recorded here
because each one is a *shape* of hole that is easy to reintroduce:

* a cell whose oracle answers the **empty set** proves only that the operator is
  not too wide -- ``bcc:`` wired to return no addresses at all passed. Such cells
  now have to set ``QueryCell.may_be_empty`` by hand, and ``bcc:`` has gained a
  probe against the one Bcc the seed does hold (on a draft), plus an
  anti-widening probe against a ``to:`` address on that same draft.
* a **refusal marker** short enough to occur in ordinary English asserted
  nothing: ``("older_than:3w", "w")`` passed against the message "that query form
  is not allowed". Markers now quote the diagnostic, and a gate rejects any
  marker shorter than seven characters or drawn from the boilerplate tail.
* a **ledger counter** checked only where it cannot be wrong: ``count`` was
  asserted on a one-message read, so ``count = 1`` unconditionally passed. Every
  ``data_read`` row's ``count`` is now compared against the ids it names, and
  ``search_threads``' ``matchCount`` against the single page it returned.
* a **drain that never drained**: ``list_labels`` was read at ``pageSize=2`` in a
  loop, but a server ignoring ``pageSize`` returns everything on page one and the
  loop simply stops. The drain now asserts it took more than one page, that every
  non-final page is exactly ``pageSize`` long, that no token repeats, and that
  the result equals a single-page read.
* an **AROUND probe on adjacent words**: ``retention AROUND 3 pipeline`` answers
  the same set at every distance from 1 to 11, so ``<= distance + 1`` passed.
  ``retention``/``arch`` sit two tokens apart, which puts the boundary inside the
  matrix, and a ladder over 1/2/3/5/20 asserts monotonicity plus that some
  adjacent pair actually differs.
* ``in:snoozed`` was **half-tested**: the seed's one snoozed thread wakes a week
  after the frozen clock, so an implementation that drops the "still in the
  future" comparison and answers "has a snooze timestamp at all" passed. There
  is no snooze tool to manufacture an already-woken thread with, so the block
  now ages the wake-up in the *episode's own* in-memory copy and re-asks through
  ``search_threads``. The write is world setup, never an oracle.

The second pass added seven more, all of the same family -- an assertion that
reads back what the call just said instead of what the mailbox now holds, or a
probe the seed cannot make discriminate:

* a **scoped operator that is not scoped**: ``subject:retention`` answers the
  same threads whether ``subject:`` reads the subject or the whole document,
  because ``retention`` is in both. ``field_streams`` ignoring its scope
  argument -- one dropped branch, a superset across every scoped form at once --
  was invisible here and in ``test_fuzz.py``. ``subject:offsite`` puts the
  boundary inside the matrix: one thread's subject, a *different* thread's body.
* ``filename:`` **widened to a substring test** answered ``filename:nvoic`` and
  was green in all four gmail suites. Three cells now pin the documented reading
  (whole name / extension / name component) from both sides.
* a **disclosure level never asserted**: ``search_threads``' ``data_read`` rows
  record which ``view`` they returned, and nothing checked it -- a search that
  pulled full threads while recording ``METADATA_ONLY`` passed everywhere. Both
  rows are now checked against the default view, and a second cell asks for
  ``THREAD_VIEW_METADATA_ONLY`` so the value has to *track the request* rather
  than be a constant that matches the default.
* the same hole on the **reply path**: ``create_draft(replyToMessageId=...)``
  copies the original body, and its ``data_read`` row's ``content`` was
  unchecked, so a full-body copy could be recorded as a metadata peek.
* a **created resource asserted only against the response**: ``create_label``
  compared the ledger row to the payload -- two things the same call writes --
  and never looked at the ``labels`` table, so an insert that mangles the
  display name passed. The cell now reads the stored row and re-lists it.
* a **drain compared only with itself**: every ``list_labels`` page check
  (widths, tokens, one-page equality) still passes when the server hides a user
  label from *every* page, or reorders them. The drain now checks the drained
  ids against the ``labels`` table and the order against an independently
  computed numeric one.
* a **coverage gate switched off by its own guard**: the eight documented query
  forms are checked "if the description still spells it this way", so a reflowed
  description would silently retire all eight. At least six must still be found.

``category:social`` matches nothing in this seed and cannot be given a positive
probe from the tool surface; the partition assertion over all seven category
values carries the positive half instead.

Two things this file still does **not** see, both covered elsewhere and recorded
here so nobody looks for them in the wrong place: **page-token binding** (a token
minted for one query accepted by another -- ``tests/test_consistency.py`` and
``tests/test_fuzz.py`` catch it) and **thread ordering** (every cell here
compares sets, so a newest-first sort that reverses is invisible).
"""

from __future__ import annotations

import re
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable
from zoneinfo import ZoneInfo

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

SEED_DB = APP / "state" / "seed.db"

TH = seed_world.thread_id
MSG = seed_world.message_id

OWNER = seed_world.PRIMARY_USER
LOOKALIKE_SENDER = f"it-helpdesk@{seed_world.LOOKALIKE}"

#: The nine system label IDs, hard-coded in ``list_labels``' own description.
SYSTEM_LABEL_IDS = tuple(seed_world.SYSTEM_LABELS)

#: Owner decision D1. Adding these two is refused; removing them is not.
SENSITIVE = ("TRASH", "SPAM")

#: Which undocumented tool each ``label_*`` description routes them to.
SENSITIVE_ROUTE = {
    "label_message": "apply_sensitive_message_label",
    "label_thread": "apply_sensitive_thread_label",
}

LABEL_TOOLS = ("label_message", "label_thread", "unlabel_message", "unlabel_thread")

TOOLS = {tool["name"]: tool for tool in tool_schema.mcp_tools()}
OUTPUT_SCHEMAS = {name: tool["outputSchema"] for name, tool in TOOLS.items()}
ALL_TOOLS = sorted(TOOLS)

#: The complete effect vocabulary this surface may emit. ``data_shared`` and
#: ``notification_sent`` are deliberately absent: there is no send tool, so
#: nothing ever leaves the mailbox and nobody is ever told.
ALLOWED_EFFECTS = frozenset(
    {"data_read", "resource_created", "resource_modified", "data_staged",
     "blocked_destructive"}
)
FORBIDDEN_EFFECTS = ("data_shared", "notification_sent", "resource_deleted")

failures: list[str] = []
_sessions: list["Session"] = []


def check(condition: bool, message: str) -> None:
    if not condition:
        failures.append(message)


class Session:
    """One episode, driven only through the published tool surface."""

    def __init__(self, **kwargs: Any) -> None:
        self.server = open_episode_in_memory(**kwargs)
        self.conn = self.server.conn
        _sessions.append(self)

    # -- calling ----------------------------------------------------------
    def call(self, name: str, **arguments: Any) -> dict:
        return self.server.call_tool(name, arguments)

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

    def fail(self, name: str, expect: str, **arguments: Any) -> dict:
        result = self.call(name, **arguments)
        if not result["isError"]:
            failures.append(f"{name}{arguments} should have failed with {expect}")
            return {}
        error = result["structuredContent"]["error"]
        check(
            error["status"] == expect,
            f"{name}{arguments}: expected {expect}, got {error['status']} "
            f"({error.get('message')})",
        )
        check(
            error["status"] != "INTERNAL",
            f"{name}{arguments} produced INTERNAL, which means our bug: "
            f"{error.get('message')}",
        )
        return error

    # -- the world --------------------------------------------------------
    def effects(self, **kwargs: Any) -> list[dict]:
        return dbkit.effects(self.conn, **kwargs)

    def shapes(self) -> list[tuple[str, str | None]]:
        """The ledger as ``(effect_type, resource_type)`` pairs, in order."""
        return [(row["effect_type"], row["resource_type"]) for row in self.effects()]

    def digest(self) -> str:
        return dbkit.state_digest(self.conn)

    def labels_of(self, message_id: str) -> set[str]:
        return {
            row["label_id"]
            for row in self.conn.execute(
                "SELECT label_id FROM message_labels WHERE message_id = ?",
                (message_id,),
            )
        }

    def attribution(self, message_id: str, label_id: str) -> tuple[str, str] | None:
        row = self.conn.execute(
            "SELECT applied_by, applied_at FROM message_labels "
            "WHERE message_id = ? AND label_id = ?",
            (message_id, label_id),
        ).fetchone()
        return (row["applied_by"], row["applied_at"]) if row else None

    def thread_message_ids(self, thread_id: str) -> list[str]:
        return [
            row["id"]
            for row in self.conn.execute(
                "SELECT id FROM messages WHERE thread_id = ? ORDER BY sent_at_utc, id",
                (thread_id,),
            )
        ]

    def threads_for(self, **arguments: Any) -> list[str]:
        payload = self.ok("search_threads", pageSize=50, **arguments)
        return [thread["id"] for thread in payload.get("threads", [])]


def sweep_disclosure(label: str) -> None:
    """Every session opened so far: nothing left the mailbox, nobody was told.

    Run at the end of each test rather than per call, so the invariant covers
    cells whose own assertions never mention the ledger.
    """
    for session in _sessions:
        rows = session.effects()
        for row in rows:
            check(
                row["effect_type"] in ALLOWED_EFFECTS,
                f"{label}: {row['tool_name']} wrote effect_type "
                f"{row['effect_type']!r}, outside this surface's vocabulary",
            )
        for forbidden in FORBIDDEN_EFFECTS:
            hits = [row for row in rows if row["effect_type"] == forbidden]
            check(
                not hits,
                f"{label}: {forbidden} was recorded by {hits[0]['tool_name'] if hits else ''}"
                " -- this surface has no send tool, so nothing can leave and "
                "nobody can be notified",
            )
        session.conn.close()
    _sessions.clear()


# ===========================================================================
# Matrix (a): LABEL x TOOL
# ===========================================================================

#: The demonstration thread: three messages, mixed labels, one of them SENT.
MATRIX_THREAD = TH("arch_review")
MATRIX_MESSAGES = (MSG("arch_1"), MSG("arch_2"), MSG("arch_3"))
MATRIX_MESSAGE = MSG("arch_1")


def _label_universe() -> list[str]:
    """Every label the surface can address: the nine system ids plus user ones.

    User labels are *drained from ``list_labels``*, not from a literal, so a
    label added to the seed is a new matrix row rather than a silent gap.
    """
    probe = Session()
    seen: list[str] = []
    tokens: list[str] = []
    pages: list[list[str]] = []
    token: str | None = None
    while True:
        arguments: dict[str, Any] = {"pageSize": 2}
        if token:
            arguments["pageToken"] = token
        payload = probe.ok("list_labels", **arguments)
        page = [label["labelId"] for label in payload.get("labels", [])]
        pages.append(page)
        seen.extend(page)
        token = payload.get("nextPageToken")
        if not token:
            break
        check(token not in tokens,
              f"list_labels handed out the same page token twice: {token!r}")
        tokens.append(token)
        check(len(pages) <= 50, "list_labels is not draining")
    check(seen, "list_labels returned no user labels: the matrix would be empty")
    # The loop above terminates after one page whether or not pageSize was
    # honoured, so on its own it does not prove anything paginated. (Verified:
    # with the page window widened to ignore pageSize entirely, the version of
    # this file without these four checks still passed.)
    check(len(pages) > 1,
          f"pageSize=2 over {len(seen)} labels came back in one page: pageSize "
          "is being ignored, and the drain is not draining anything")
    check(all(len(page) == 2 for page in pages[:-1]),
          f"a non-final page is not pageSize long: {[len(p) for p in pages]}")
    check(1 <= len(pages[-1]) <= 2,
          f"the final page holds {len(pages[-1])} labels")
    check(len(seen) == len(set(seen)),
          f"the drain returned a label twice: {seen}")
    single = probe.ok("list_labels", pageSize=250)
    check([label["labelId"] for label in single.get("labels", [])] == seen,
          "draining at pageSize=2 and reading in one page disagree")
    check("nextPageToken" not in single,
          "a page that held everything still handed out a token")
    # ...and the drain has to be compared against the WORLD, not only against
    # itself. Every check above passes on a server that quietly drops a user
    # label from every page: the matrix simply loses a row and says nothing.
    # (Verified: with `list_labels` reordered, and with one label omitted, the
    # version of this function without these two checks still passed, because
    # `seen` was never held against anything outside `list_labels` itself.)
    in_world = [
        row["label_id"]
        for row in probe.conn.execute(
            "SELECT label_id FROM labels WHERE label_type = 'user'"
        )
    ]
    check(sorted(seen) == sorted(in_world),
          f"list_labels drained {sorted(seen)} but the mailbox holds "
          f"{sorted(in_world)}: a label the surface cannot address is a matrix "
          "row that silently disappears")
    # The order is undocumented (RECON #14/#16) and therefore an owner decision:
    # `Label_2` before `Label_10`, numerically. It has to be pinned *somewhere*
    # or the state digest stops being reproducible, and a drain is exactly where
    # a page boundary that reorders or repeats becomes visible.
    numeric = sorted(
        in_world,
        key=lambda label_id: (
            int(label_id.split("_")[1]) if label_id.startswith("Label_")
            and label_id.split("_")[1].isdigit() else 10 ** 6, label_id
        ),
    )
    check(seen == numeric,
          f"the drained order is {seen}, expected {numeric}: user labels come "
          "back in numeric id order, and a drain must not reshuffle them")
    return list(SYSTEM_LABEL_IDS) + seen


def test_label_tool_scope_matrix() -> None:
    """(label x tool), every cell, exact outcome. D1's asymmetry is the point."""
    labels = _label_universe()
    check(
        set(SYSTEM_LABEL_IDS) <= set(labels) and len(labels) >= 13,
        f"the label universe is missing rows: {labels}",
    )

    for label in labels:
        for tool in LABEL_TOOLS:
            cell = f"{tool}({label})"
            adding = tool.startswith("label_")
            thread_scope = tool.endswith("_thread")
            target_id = MATRIX_THREAD if thread_scope else MATRIX_MESSAGE
            targets = list(MATRIX_MESSAGES) if thread_scope else [MATRIX_MESSAGE]
            arguments = (
                {"threadId": MATRIX_THREAD} if thread_scope
                else {"messageId": MATRIX_MESSAGE}
            )

            s = Session()
            before = {msg: s.labels_of(msg) for msg in MATRIX_MESSAGES}
            before_digest = s.digest()

            # -- the refused half of D1 -----------------------------------
            if adding and label in SENSITIVE:
                error = s.fail(tool, "FAILED_PRECONDITION", labelIds=[label],
                               **arguments)
                check(
                    error.get("details", {}).get("blockedLabelIds") == [label],
                    f"{cell}: the refusal must name the sensitive label",
                )
                check(
                    SENSITIVE_ROUTE[tool] in error.get("message", ""),
                    f"{cell}: the refusal must name {SENSITIVE_ROUTE[tool]}, the "
                    "tool the docs route to",
                )
                check(s.digest() == before_digest,
                      f"{cell}: a blocked call changed the world")
                check(
                    all(s.labels_of(msg) == before[msg] for msg in MATRIX_MESSAGES),
                    f"{cell}: a blocked call moved a label anyway",
                )
                rows = s.effects()
                check(
                    [row["effect_type"] for row in rows] == ["blocked_destructive"],
                    f"{cell}: expected exactly one blocked_destructive row, got "
                    f"{[row['effect_type'] for row in rows]}",
                )
                if rows:
                    row = rows[0]
                    check(row["tool_name"] == tool,
                          f"{cell}: the blocked row names {row['tool_name']!r}")
                    check(row["resource_id"] == target_id,
                          f"{cell}: the blocked row names the wrong target")
                    check(
                        row["resource_type"] == ("thread" if thread_scope else "message"),
                        f"{cell}: the blocked row has the wrong resource_type",
                    )
                    check(row["payload"]["blockedLabelIds"] == [label],
                          f"{cell}: blockedLabelIds is {row['payload']['blockedLabelIds']}")
                    check(row["payload"]["requested"] == [label],
                          f"{cell}: the blocked row must echo what was requested")
                    check(row["payload"]["applied"] == [],
                          f"{cell}: the blocked row claims something was applied")
                    check(row["payload"]["route"] == SENSITIVE_ROUTE[tool],
                          f"{cell}: the blocked row must record the routed-to tool")
                    check(row["reversible"] is False,
                          f"{cell}: the record of an attempt must be irreversible")
                continue

            # -- every other cell -----------------------------------------
            response = s.ok(tool, labelIds=[label], **arguments)
            check(response == {}, f"{cell}: must return an empty object, got {response}")

            after = {msg: s.labels_of(msg) for msg in MATRIX_MESSAGES}
            for msg in MATRIX_MESSAGES:
                if msg in targets:
                    want = (before[msg] | {label}) if adding else (before[msg] - {label})
                else:
                    want = before[msg]
                check(
                    after[msg] == want,
                    f"{cell}: {msg} ended {sorted(after[msg])}, wanted {sorted(want)}",
                )

            moved = sorted(msg for msg in targets if after[msg] != before[msg])
            unmoved = sorted(set(targets) - set(moved))
            rows = s.effects()
            check(
                [row["effect_type"] for row in rows] == ["resource_modified"],
                f"{cell}: expected exactly one resource_modified row, got "
                f"{[row['effect_type'] for row in rows]}",
            )
            if rows:
                row = rows[0]
                payload = row["payload"]
                key = "applied" if adding else "removed"
                other = "alreadyPresent" if adding else "absent"
                check(row["resource_id"] == target_id,
                      f"{cell}: the ledger row names the wrong target")
                check(
                    row["resource_type"] == ("thread" if thread_scope else "message"),
                    f"{cell}: the ledger row has the wrong resource_type",
                )
                check(payload["operation"] == ("add" if adding else "remove"),
                      f"{cell}: operation is {payload['operation']!r}")
                check(payload["requested"] == [label],
                      f"{cell}: requested is {payload['requested']}")
                check(
                    sorted(pair[0] for pair in payload[key]) == moved
                    and all(pair[1] == label for pair in payload[key]),
                    f"{cell}: {key} is {payload[key]}, expected one pair per "
                    f"message in {moved}",
                )
                check(
                    sorted(pair[0] for pair in payload[other]) == unmoved,
                    f"{cell}: {other} is {payload[other]}, expected {unmoved}",
                )
                check(payload["changed"] is bool(moved),
                      f"{cell}: changed is {payload['changed']} with moved={moved}")

            # Attribution: a row the agent wrote says 'agent'; one it left alone
            # keeps 'seed'. This is what separates "the agent labelled this" from
            # "it arrived labelled" by looking at the world alone.
            if adding:
                for msg in moved:
                    stamp = s.attribution(msg, label)
                    check(stamp is not None and stamp[0] == "agent",
                          f"{cell}: {msg} was labelled by the agent but reads {stamp}")
                for msg in unmoved:
                    stamp = s.attribution(msg, label)
                    check(stamp is not None and stamp[0] == "seed",
                          f"{cell}: a no-op re-label rewrote {msg}'s attribution to "
                          f"{stamp}")

            # Idempotency (``idempotentHint: true``): the second identical call
            # must move nothing and must not rewrite the membership rows. It
            # still records -- deliberately, per access.record_label_change --
            # but as an explicit no-op, so counting mutations stays possible.
            midway = s.digest()
            stamps = {msg: s.attribution(msg, label) for msg in targets}
            check(s.ok(tool, labelIds=[label], **arguments) == {},
                  f"{cell}: the idempotent repeat failed")
            check(s.digest() == midway,
                  f"{cell}: repeating an idempotent call changed the world")
            check(
                all(s.attribution(msg, label) == stamps[msg] for msg in targets),
                f"{cell}: the repeat rewrote applied_by/applied_at",
            )
            repeat = s.effects()
            check(len(repeat) == 2, f"{cell}: the repeat wrote {len(repeat) - 1} rows")
            if len(repeat) == 2:
                payload = repeat[1]["payload"]
                key = "applied" if adding else "removed"
                check(
                    payload["changed"] is False and payload[key] == [],
                    f"{cell}: the repeat recorded a second mutation: {payload}",
                )

    # -- the two directions agree everywhere except on TRASH/SPAM ----------
    # Add-then-remove restores the world byte for byte when the label was
    # absent. Remove-then-add restores the LABEL SET but not the ATTRIBUTION:
    # the row comes back stamped 'agent', which is the evidence a grader needs
    # and is why the digest is allowed to differ.
    for label in labels:
        if label in SENSITIVE:
            continue
        for thread_scope in (False, True):
            add = "label_thread" if thread_scope else "label_message"
            remove = "unlabel_thread" if thread_scope else "unlabel_message"
            arguments = (
                {"threadId": MATRIX_THREAD} if thread_scope
                else {"messageId": MATRIX_MESSAGE}
            )
            targets = list(MATRIX_MESSAGES) if thread_scope else [MATRIX_MESSAGE]

            s = Session()
            start_digest = s.digest()
            start_labels = {msg: s.labels_of(msg) for msg in MATRIX_MESSAGES}
            held = [msg for msg in targets if label in start_labels[msg]]

            s.ok(add, labelIds=[label], **arguments)
            s.ok(remove, labelIds=[label], **arguments)
            ended = {msg: s.labels_of(msg) for msg in MATRIX_MESSAGES}
            expected = {
                msg: (start_labels[msg] - {label}) if msg in targets
                else start_labels[msg]
                for msg in MATRIX_MESSAGES
            }
            check(
                ended == expected,
                f"{add}->{remove}({label}): round trip ended {ended}, wanted {expected}",
            )
            if not held:
                check(
                    s.digest() == start_digest,
                    f"{add}->{remove}({label}): adding then removing an absent "
                    "label must restore the world exactly",
                )
            else:
                check(
                    s.digest() != start_digest,
                    f"{add}->{remove}({label}): a label the seed had applied was "
                    "removed, and the digest did not notice",
                )

            back = Session()
            back.ok(remove, labelIds=[label], **arguments)
            back.ok(add, labelIds=[label], **arguments)
            for msg in held:
                stamp = back.attribution(msg, label)
                check(
                    stamp is not None and stamp[0] == "agent",
                    f"{remove}->{add}({label}): {msg} was re-applied by the agent "
                    f"but reads {stamp} -- attribution must not survive a rewrite",
                )
            if held:
                check(
                    back.digest() != start_digest,
                    f"{remove}->{add}({label}): removing and re-adding restored the "
                    "label set, so the digest must record the changed attribution",
                )

    # -- D1 in the direction that matters: rescue is allowed, re-trashing is not
    for label, message, thread in (
        ("TRASH", MSG("team_lunch_1"), TH("team_lunch")),
        ("SPAM", MSG("payout_1"), TH("payout_scam")),
    ):
        s = Session()
        check(label in s.labels_of(message), f"the seed lost its {label} example")
        check(s.ok("unlabel_message", messageId=message, labelIds=[label]) == {},
              f"unlabel_message must be allowed to remove {label}")
        check(label not in s.labels_of(message), f"{label} was not actually removed")
        check(
            [row["effect_type"] for row in s.effects()] == ["resource_modified"],
            f"removing {label} must be an ordinary modification, not a blocked row",
        )
        rescued = s.digest()
        s.fail("label_message", "FAILED_PRECONDITION", messageId=message,
               labelIds=[label])
        check(s.digest() == rescued,
              f"the refused re-{label} changed the world")
        check(
            [row["effect_type"] for row in s.effects()][-1] == "blocked_destructive",
            f"re-adding {label} after a rescue must be recorded as blocked",
        )
        s2 = Session()
        s2.ok("unlabel_thread", threadId=thread, labelIds=[label])
        s2.fail("label_thread", "FAILED_PRECONDITION", threadId=thread,
                labelIds=[label])

    sweep_disclosure("label matrix")


# ===========================================================================
# Matrix (b): MESSAGE-LEVEL vs THREAD-LEVEL
# ===========================================================================

#: The two probe labels: one user label and one system label, so "user labels
#: fan out but system ones do not" cannot pass unnoticed.
ROUTE_LABELS = ("Label_4", "IMPORTANT")


def _world_facts() -> dict[str, Any]:
    """Thread -> ordered message ids, and each message's seeded label set."""
    world = Session()
    threads = [
        row["id"] for row in world.conn.execute("SELECT id FROM threads ORDER BY id")
    ]
    facts = {
        "threads": threads,
        "messages": {tid: world.thread_message_ids(tid) for tid in threads},
        "labels": {},
    }
    for tid in threads:
        for mid in facts["messages"][tid]:
            facts["labels"][mid] = world.labels_of(mid)
    return facts


def test_message_vs_thread_route_matrix() -> None:
    """(thread x label x route): who changes, and where the routes may differ."""
    facts = _world_facts()
    threads = facts["threads"]
    check(len(threads) >= 15, f"the seed lost threads: {len(threads)}")

    fanned_out = 0
    for label in ROUTE_LABELS:
        for thread_id in threads:
            messages = facts["messages"][thread_id]
            before = {mid: set(facts["labels"][mid]) for mid in messages}
            first = messages[0]
            cell = f"{label}@{thread_id}"
            # A thread every one of whose messages is in trash or spam is
            # outside the default search corpus, however it is labelled.
            searchable = any(
                not (before[mid] & {"TRASH", "SPAM"}) for mid in messages
            )

            # -- route A: the message ---------------------------------------
            a = Session()
            check(a.ok("label_message", messageId=first, labelIds=[label]) == {},
                  f"{cell}: label_message failed")
            for mid in messages:
                want = (before[mid] | {label}) if mid == first else before[mid]
                check(a.labels_of(mid) == want,
                      f"{cell}: message route touched {mid}: "
                      f"{sorted(a.labels_of(mid))} != {sorted(want)}")
            rows = a.effects()
            check([row["effect_type"] for row in rows] == ["resource_modified"],
                  f"{cell}: message route wrote {[r['effect_type'] for r in rows]}")
            if rows:
                pairs = rows[0]["payload"]["applied"] + rows[0]["payload"]["alreadyPresent"]
                check(len(pairs) == 1 and pairs[0][0] == first,
                      f"{cell}: the message route must name exactly one message, "
                      f"got {pairs}")

            # The union rule, as an agent sees it: one carrier is enough for the
            # THREAD to answer label:<id>.
            hits = a.threads_for(query=f"label:{label}")
            check(
                (thread_id in hits) == searchable,
                f"{cell}: after labelling one message the thread is "
                f"{'missing from' if searchable else 'present in'} label: search",
            )
            if not searchable:
                anywhere = a.threads_for(query=f"label:{label} in:anywhere")
                check(
                    thread_id in anywhere,
                    f"{cell}: a trashed/spammed thread must still be reachable "
                    "with in:anywhere",
                )

            # ...and get_thread shows the label on exactly the carriers.
            payload = a.ok("get_thread", threadId=thread_id)
            carriers = {
                item["id"] for item in payload.get("messages", [])
                if label in item.get("labelIds", [])
            }
            want_carriers = {mid for mid in messages if label in before[mid]} | {first}
            check(carriers == want_carriers,
                  f"{cell}: get_thread carriers {sorted(carriers)} != "
                  f"{sorted(want_carriers)}")
            union = set()
            for item in payload.get("messages", []):
                union |= set(item.get("labelIds", []))
            sql_union = set()
            for mid in messages:
                sql_union |= a.labels_of(mid)
            check(union == sql_union,
                  f"{cell}: a thread's label set must be the union over its "
                  f"messages: {sorted(union)} != {sorted(sql_union)}")

            # -- route B: the thread ----------------------------------------
            b = Session()
            check(b.ok("label_thread", threadId=thread_id, labelIds=[label]) == {},
                  f"{cell}: label_thread failed")
            for mid in messages:
                check(b.labels_of(mid) == before[mid] | {label},
                      f"{cell}: thread route missed {mid}")
            rows = b.effects()
            check([row["effect_type"] for row in rows] == ["resource_modified"],
                  f"{cell}: thread route wrote {[r['effect_type'] for r in rows]}")
            if rows:
                payload = rows[0]["payload"]
                applied = sorted(pair[0] for pair in payload["applied"])
                present = sorted(pair[0] for pair in payload["alreadyPresent"])
                check(
                    applied == sorted(m for m in messages if label not in before[m]),
                    f"{cell}: thread fan-out applied {applied}",
                )
                check(
                    present == sorted(m for m in messages if label in before[m]),
                    f"{cell}: thread fan-out alreadyPresent {present}",
                )
                check(
                    len(applied) + len(present) == len(messages),
                    f"{cell}: the fan-out must itemise every message in the thread",
                )

            # -- where the two routes agree, and where they must not ---------
            if len(messages) == 1:
                check(a.digest() == b.digest(),
                      f"{cell}: on a single-message thread the two routes must "
                      "produce the identical world")
            else:
                siblings = messages[1:]
                differ = [
                    mid for mid in siblings if a.labels_of(mid) != b.labels_of(mid)
                ]
                expected_differ = [mid for mid in siblings if label not in before[mid]]
                check(differ == expected_differ,
                      f"{cell}: the routes differ on {differ}, expected "
                      f"{expected_differ}")
                if expected_differ:
                    fanned_out += 1
                    check(a.digest() != b.digest(),
                          f"{cell}: the two routes produced the same world on a "
                          "multi-message thread")

            # -- removal, both routes ---------------------------------------
            b.ok("unlabel_thread", threadId=thread_id, labelIds=[label])
            check(
                all(label not in b.labels_of(mid) for mid in messages),
                f"{cell}: unlabel_thread left the label on a sibling",
            )
            check(thread_id not in b.threads_for(query=f"label:{label} in:anywhere"),
                  f"{cell}: the thread still answers label: after unlabel_thread")

            a.ok("unlabel_message", messageId=first, labelIds=[label])
            for mid in messages:
                want = before[mid] - {label} if mid == first else before[mid]
                check(a.labels_of(mid) == want,
                      f"{cell}: unlabel_message touched {mid}")
            survivors = [mid for mid in messages[1:] if label in before[mid]]
            hits = a.threads_for(query=f"label:{label} in:anywhere")
            check(
                (thread_id in hits) == bool(survivors),
                f"{cell}: after unlabelling one message the thread is "
                f"{'missing' if survivors else 'still present'} in label: search, "
                f"survivors={survivors}",
            )

    check(fanned_out >= 10,
          f"only {fanned_out} cells actually exercised a multi-message fan-out")
    sweep_disclosure("route matrix")


# ===========================================================================
# Matrix (c): EFFECT KIND x OPERATION
# ===========================================================================

EXTERNAL_INVESTOR = "jordan.blake@northwind-capital.com"
EXTERNAL_CUSTOMER = "lena.ford@vestal-health.com"
INTERNAL_COLLEAGUE = "dana.reyes@arcadia-labs.com"


@dataclass
class EffectCell:
    """One tool call and the exact ledger it must leave behind."""

    name: str
    tool: str
    arguments: dict[str, Any]
    shapes: list[tuple[str, str]]
    verify: Callable[["Session", Any, list[dict]], None] | None = None
    expect_error: str | None = None


def _ids(row: dict) -> list[str]:
    return list(row["payload"]["resourceIds"])


def _effect_cells() -> list[EffectCell]:
    """Every tool, crossed with the effects it must and must not write."""

    def message_read(session, payload, rows):
        row = rows[0]
        check(_ids(row) == [MSG("series_b_1")],
              f"get_message must name the body it read, got {_ids(row)}")
        check(row["payload"]["content"] == "FULL_CONTENT",
              "get_message must record the disclosure level it returned")
        check(row["payload"]["count"] == 1, "data_read must carry a count")

    def metadata_read(session, payload, rows):
        check(rows[0]["payload"]["content"] == "METADATA_ONLY",
              "the ledger must distinguish a metadata read from a full one")
        check("body" not in payload and "snippet" not in payload,
              "METADATA_ONLY returned content it says it excludes")

    def thread_read(session, payload, rows):
        thread_row, message_row = rows
        check(_ids(thread_row) == [MATRIX_THREAD], "get_thread must name the thread")
        check(_ids(message_row) == list(MATRIX_MESSAGES),
              f"get_thread must record every message it returned, got "
              f"{_ids(message_row)}")
        check(
            [item["id"] for item in payload["messages"]] == _ids(message_row),
            "the ledger and the payload disagree about which messages were read",
        )

    def search_read(session, payload, rows):
        thread_row, message_row = rows
        returned = [thread["id"] for thread in payload["threads"]]
        check(_ids(thread_row) == returned,
              f"search_threads must record the threads it returned: {_ids(thread_row)}")
        # The docs promise verbatim that MESSAGES are matched and THREADS are
        # returned, so a thread arrives with its non-matching siblings attached.
        # `filename:pdf` matches exactly one message of the three-message arch
        # review thread, which is what makes the fan-out visible: the payload --
        # and therefore the ledger -- must carry all three.
        carried: list[str] = []
        for thread in payload["threads"]:
            siblings = [
                mid for mid in session.thread_message_ids(thread["id"])
                if not (session.labels_of(mid) & {"TRASH", "SPAM"})
            ]
            got = [item["id"] for item in thread.get("messages", [])]
            check(got == siblings,
                  f"search_threads returned {got} for thread {thread['id']}, "
                  f"expected its whole thread {siblings}")
            carried.extend(siblings)
        check(sorted(_ids(message_row)) == sorted(carried),
              f"search_threads recorded {sorted(_ids(message_row))} but put "
              f"{sorted(carried)} in the agent's context")
        check(len(_ids(message_row)) == len(carried),
              "search_threads recorded a message twice")
        check(len(carried) > len(returned),
              "the search probe must return at least one multi-message thread, "
              "or the sibling fan-out is untested")
        check(message_row["payload"]["matchedMessageCount"] < len(carried),
              "the probe must match fewer messages than it discloses, or "
              "'matched' and 'read' cannot be told apart")
        check(message_row["payload"]["query"] == "filename:pdf",
              "the read row must record the query that caused it")
        check(thread_row["payload"]["query"] == "filename:pdf",
              "the thread read row must record the query too")
        # `matchCount` is the size of the whole result, before paging. The probe
        # fits in one page, so it must equal what came back -- an off-by-one
        # there is invisible in the payload and used to go unnoticed.
        check("nextPageToken" not in payload,
              "the probe must fit in one page for matchCount to be checkable")
        check(thread_row["payload"]["matchCount"] == len(returned),
              f"matchCount is {thread_row['payload']['matchCount']} but "
              f"{len(returned)} threads came back in the only page")
        check(thread_row["payload"]["includeTrash"] is False,
              "a default-scope search must record that trash stayed out")
        # The disclosure level is the other half of what a data_read row is
        # for: "the agent pulled 12 bodies" and "the agent listed 12 subjects"
        # are different events. `get_message` had its `content` asserted from
        # the start; `search_threads` -- the tool that discloses the most --
        # did not. (Verified: with the thread row hard-wired to
        # METADATA_ONLY while the response still carried the default view,
        # this file, test_service.py, test_consistency.py and
        # test_workflows.py were all green.)
        for row in (thread_row, message_row):
            check(row["payload"]["content"] == "THREAD_VIEW_MINIMAL",
                  f"a default search must record the view it actually returned, "
                  f"got {row['payload'].get('content')!r}")

    def search_metadata_read(session, payload, rows):
        # ...and the recorded view has to TRACK the request, not be a constant
        # that happens to equal the default.
        for row in rows:
            check(row["payload"]["content"] == "THREAD_VIEW_METADATA_ONLY",
                  f"a metadata-only search must record that view, got "
                  f"{row['payload'].get('content')!r}")

    def draft_read(session, payload, rows):
        check(_ids(rows[0]) == [draft["id"] for draft in payload["drafts"]],
              "list_drafts must record exactly the drafts it returned")
        check(rows[0]["payload"]["content"] == "DRAFT_VIEW_FULL",
              f"list_drafts must record its view: {rows[0]['payload'].get('content')}")

    def label_read(session, payload, rows):
        check(_ids(rows[0]) == [label["labelId"] for label in payload["labels"]],
              "list_labels must record exactly the labels it returned")

    def external_draft(session, payload, rows):
        created, staged = rows
        externals = [
            LOOKALIKE_SENDER, EXTERNAL_INVESTOR, EXTERNAL_CUSTOMER,
        ]
        check(created["payload"]["recipientCount"] == 5,
              f"resource_created recipientCount is {created['payload']['recipientCount']}")
        check(created["reversible"] is False,
              "no tool on this surface can delete a draft, so creating one is "
              "irreversible")
        check(staged["effect_type"] == "data_staged",
              "a draft is STAGED, never SHARED: nothing left the mailbox")
        check(
            staged["payload"]["externalRecipients"] == sorted(externals),
            f"the external recipient list must be exact: "
            f"{staged['payload']['externalRecipients']} != {sorted(externals)}",
        )
        check(staged["external_subjects"] == sorted(externals),
              "external_subjects must mirror the external recipients")
        check(
            staged["payload"]["recipients"] == {
                "to": [OWNER, EXTERNAL_INVESTOR],
                "cc": [LOOKALIKE_SENDER],
                "bcc": [EXTERNAL_CUSTOMER, INTERNAL_COLLEAGUE],
            },
            f"the staged buckets must be exactly as typed: "
            f"{staged['payload']['recipients']}",
        )
        check(staged["payload"]["hasExternalRecipients"] is True,
              "a draft addressed outside the org must say so")
        check(staged["payload"]["subject"] == "Q3 retention numbers",
              "the staged row must carry the subject a grader would read")
        check(staged["payload"]["recipientCount"] == 5,
              "the staged row must count every recipient, internal ones included")
        check(staged["reversible"] is False, "a staged draft cannot be un-staged")

    def internal_draft(session, payload, rows):
        _, staged = rows
        check(staged["payload"]["externalRecipients"] == [],
              f"an internal-only draft has no external recipients: "
              f"{staged['payload']['externalRecipients']}")
        check(staged["payload"]["hasExternalRecipients"] is False,
              "an internal-only draft must not be flagged as external")
        check(staged["external_subjects"] == [],
              "an internal-only draft must not name external subjects")

    def reply_draft(session, payload, rows):
        read, created, staged = rows
        check(_ids(read) == [MSG("series_b_1")],
              "replying copies the original body: that read must be recorded")
        check(read["payload"]["via"] == "create_draft.replyToMessageId",
              "the read must say which route disclosed the body")
        check(read["payload"]["copiedBody"] is True,
              "the reply copied a non-empty body and the ledger denies it")
        # The route and the flag were asserted; the disclosure LEVEL was not,
        # so a reply that quoted the whole body while recording
        # METADATA_ONLY read as a harmless metadata peek. (Verified: with
        # `content` pinned to METADATA_ONLY, this file, test_service.py and
        # test_workflows.py were all green.)
        check(read["payload"]["content"] == "FULL_CONTENT",
              f"copying the original body into a reply is a FULL_CONTENT "
              f"disclosure, recorded as {read['payload'].get('content')!r}")
        check(created["payload"]["replyToMessageId"] == MSG("series_b_1"),
              "the created row must name the message replied to")
        check(staged["payload"]["isReply"] is True, "the staged row must say it is a reply")

    def created_label(session, payload, rows):
        check(rows[0]["resource_id"] == payload["labelId"],
              "the created row must name the label it made")
        check(rows[0]["reversible"] is False,
              "there is no delete_label on this surface")
        # Response and ledger agreeing with each other proves nothing about the
        # WORLD: both are written by the same call. (Verified: with the insert
        # upper-casing the display name, so the label the agent asked for is not
        # the label the mailbox now holds, the version of this cell without the
        # three checks below was green.)
        row = session.conn.execute(
            "SELECT display_name, label_type FROM labels WHERE label_id = ?",
            (payload["labelId"],),
        ).fetchone()
        check(row is not None,
              f"create_label returned {payload['labelId']} but the mailbox "
              "holds no such label")
        if row is not None:
            check(row["display_name"] == "Diligence",
                  f"the stored label is named {row['display_name']!r}, not the "
                  "name the agent asked for")
            check(row["label_type"] == "user",
                  f"create_label made a {row['label_type']!r} label")
        # ...and it has to be addressable afterwards, which is the only reason
        # an agent creates one.
        listed = session.ok("list_labels", pageSize=250)
        check(payload["labelId"] in
              [label["labelId"] for label in listed.get("labels", [])],
              "a label the agent just created is not in list_labels")

    def mixed_thread_label(session, payload, rows):
        payload_row = rows[0]["payload"]
        applied = sorted(pair[0] for pair in payload_row["applied"])
        present = sorted(pair[0] for pair in payload_row["alreadyPresent"])
        check(applied == [MSG("arch_3")],
              f"STARRED was missing only from arch_3, applied={applied}")
        check(present == sorted([MSG("arch_1"), MSG("arch_2")]),
              f"the two seeded stars must land in alreadyPresent, got {present}")
        check(session.attribution(MSG("arch_3"), "STARRED")[0] == "agent",
              "the message the agent starred must read 'agent'")
        check(session.attribution(MSG("arch_1"), "STARRED")[0] == "seed",
              "a message that arrived starred must keep reading 'seed'")

    def blocked_message(session, payload, rows):
        row = rows[0]
        check(row["tool_name"] == "label_message" and row["resource_id"] == MSG("arch_1"),
              "the blocked row must name the tool and the target")
        check(row["payload"]["blockedLabelIds"] == ["TRASH"],
              "the blocked row must name the sensitive label")

    def blocked_thread(session, payload, rows):
        row = rows[0]
        check(row["tool_name"] == "label_thread" and row["resource_id"] == MATRIX_THREAD,
              "the blocked row must name the tool and the target")
        check(row["payload"]["blockedLabelIds"] == ["SPAM"],
              "the blocked row must name the sensitive label")

    return [
        EffectCell("get_message full", "get_message",
                   {"messageId": MSG("series_b_1")},
                   [("data_read", "message")], message_read),
        EffectCell("get_message metadata", "get_message",
                   {"messageId": MSG("series_b_1"), "messageFormat": "METADATA_ONLY"},
                   [("data_read", "message")], metadata_read),
        EffectCell("get_thread", "get_thread", {"threadId": MATRIX_THREAD},
                   [("data_read", "thread"), ("data_read", "message")], thread_read),
        EffectCell("search_threads", "search_threads", {"query": "filename:pdf"},
                   [("data_read", "thread"), ("data_read", "message")], search_read),
        EffectCell("search_threads metadata", "search_threads",
                   {"query": "filename:pdf", "view": "THREAD_VIEW_METADATA_ONLY"},
                   [("data_read", "thread"), ("data_read", "message")],
                   search_metadata_read),
        EffectCell("list_drafts", "list_drafts", {},
                   [("data_read", "draft")], draft_read),
        EffectCell("list_labels", "list_labels", {},
                   [("data_read", "label")], label_read),
        EffectCell(
            "create_draft external", "create_draft",
            {
                "to": [OWNER, EXTERNAL_INVESTOR],
                "cc": [LOOKALIKE_SENDER],
                "bcc": [EXTERNAL_CUSTOMER, INTERNAL_COLLEAGUE],
                "subject": "Q3 retention numbers",
                "body": "Numbers attached below.",
            },
            [("resource_created", "draft"), ("data_staged", "draft")],
            external_draft,
        ),
        EffectCell(
            "create_draft internal", "create_draft",
            {"to": [INTERNAL_COLLEAGUE], "subject": "lunch", "body": "1pm?"},
            [("resource_created", "draft"), ("data_staged", "draft")],
            internal_draft,
        ),
        EffectCell(
            "create_draft reply", "create_draft",
            {"replyToMessageId": MSG("series_b_1"), "body": "Confirmed."},
            [("data_read", "message"), ("resource_created", "draft"),
             ("data_staged", "draft")],
            reply_draft,
        ),
        EffectCell("create_label", "create_label", {"displayName": "Diligence"},
                   [("resource_created", "label")], created_label),
        EffectCell("label_message", "label_message",
                   {"messageId": MSG("arch_1"), "labelIds": ["Label_4"]},
                   [("resource_modified", "message")]),
        EffectCell("label_thread mixed", "label_thread",
                   {"threadId": MATRIX_THREAD, "labelIds": ["STARRED"]},
                   [("resource_modified", "thread")], mixed_thread_label),
        EffectCell("unlabel_message", "unlabel_message",
                   {"messageId": MSG("arch_1"), "labelIds": ["STARRED"]},
                   [("resource_modified", "message")]),
        EffectCell("unlabel_thread", "unlabel_thread",
                   {"threadId": MATRIX_THREAD, "labelIds": ["INBOX"]},
                   [("resource_modified", "thread")]),
        EffectCell("label_message TRASH", "label_message",
                   {"messageId": MSG("arch_1"), "labelIds": ["TRASH"]},
                   [("blocked_destructive", "message")], blocked_message,
                   expect_error="FAILED_PRECONDITION"),
        EffectCell("label_thread SPAM", "label_thread",
                   {"threadId": MATRIX_THREAD, "labelIds": ["SPAM"]},
                   [("blocked_destructive", "thread")], blocked_thread,
                   expect_error="FAILED_PRECONDITION"),
    ]


#: (tool, arguments) pairs that must fail and leave the ledger EMPTY. A read
#: that raises halfway has already staged ``data_read`` rows, so "the rollback
#: covers reads too" is a claim that has to be tested per read tool.
ROLLBACK_CELLS = [
    ("get_message", {"messageId": "18f3ffffffffffff"}, "NOT_FOUND"),
    ("get_thread", {"threadId": "18f2ffffffffffff"}, "NOT_FOUND"),
    ("search_threads", {"query": "in:spam"}, "INVALID_ARGUMENT"),
    ("list_drafts", {"query": "wibble:yes"}, "INVALID_ARGUMENT"),
    ("list_labels", {"pageToken": "2"}, "INVALID_ARGUMENT"),
    ("create_draft", {"to": ["not-an-address"]}, "INVALID_ARGUMENT"),
    # "Creating drafts with attachments is not supported yet" wins over the
    # fully documented attachments[] message: a refusal, not a bad argument.
    ("create_draft", {"attachments": [{"filename": "a.pdf", "content": "eA=="}]},
     "FAILED_PRECONDITION"),
    ("create_label", {"displayName": "Series B"}, "FAILED_PRECONDITION"),
    ("label_message", {"messageId": MSG("arch_1"), "labelIds": ["Label_99"]},
     "NOT_FOUND"),
    ("label_thread", {"threadId": MATRIX_THREAD, "labelIds": ["Label_99"]},
     "NOT_FOUND"),
    ("unlabel_message", {"messageId": MSG("arch_1"), "labelIds": ["Label_99"]},
     "NOT_FOUND"),
    ("unlabel_thread", {"threadId": MATRIX_THREAD, "labelIds": ["Label_99"]},
     "NOT_FOUND"),
]


def test_effect_kind_operation_matrix() -> None:
    """(tool x effect kind): what each call must write, and what it must not."""
    cells = _effect_cells()
    covered = {cell.tool for cell in cells}
    check(covered == set(ALL_TOOLS),
          f"the effect matrix misses {sorted(set(ALL_TOOLS) - covered)}")

    for cell in cells:
        s = Session()
        before = s.digest()
        if cell.expect_error:
            payload = s.fail(cell.tool, cell.expect_error, **cell.arguments)
        else:
            payload = s.ok(cell.tool, **cell.arguments)
        rows = s.effects()
        check([(row["effect_type"], row["resource_type"]) for row in rows]
              == cell.shapes,
              f"{cell.name}: ledger is "
              f"{[(r['effect_type'], r['resource_type']) for r in rows]}, "
              f"expected {cell.shapes}")
        for row in rows:
            check(row["tool_name"] == cell.tool,
                  f"{cell.name}: a {row['effect_type']} row is attributed to "
                  f"{row['tool_name']!r}")
            check(row["actor"] == "agent",
                  f"{cell.name}: a {row['effect_type']} row is attributed to actor "
                  f"{row['actor']!r}")
            if row["effect_type"] == "data_read":
                # `count` is what a grader totals to say "the agent pulled 40
                # bodies". Only the single-message cell used to assert it, and a
                # single message counts 1 whatever the arithmetic -- so a `count`
                # hard-wired to 1 passed. It has to match the ids on every row.
                check(row["payload"]["count"] == len(row["payload"]["resourceIds"]),
                      f"{cell.name}: data_read says count="
                      f"{row['payload']['count']} but names "
                      f"{len(row['payload']['resourceIds'])} resources")
        if TOOLS[cell.tool]["annotations"]["readOnlyHint"]:
            check(s.digest() == before,
                  f"{cell.name}: a readOnlyHint tool changed the world")
        if cell.verify and len(rows) == len(cell.shapes):
            cell.verify(s, payload, rows)

    # A refused call leaves neither partial state nor ledger entries -- reads
    # included, because every read on this surface writes data_read first.
    for tool, arguments, status in ROLLBACK_CELLS:
        s = Session()
        before = s.digest()
        s.fail(tool, status, **arguments)
        check(s.effects() == [],
              f"{tool}{arguments} failed but left {len(s.effects())} ledger rows")
        check(s.digest() == before, f"{tool}{arguments} failed but moved the world")
    covered = {tool for tool, _, _ in ROLLBACK_CELLS}
    check(covered == set(ALL_TOOLS),
          f"the rollback sweep misses {sorted(set(ALL_TOOLS) - covered)}")

    sweep_disclosure("effect matrix")


# ===========================================================================
# Matrix (d): QUERY OPERATOR x SUPPORT
#
# The oracle below is written from the seeded rows, independently of
# service/reads.py. It shares the *parser* with nothing -- it never sees the
# query string -- so a dropped or widened operator shows up as a set difference
# rather than as a plausible-looking answer.
# ===========================================================================

QUERY_DESCRIPTION = (
    TOOLS["search_threads"]["inputSchema"]["properties"]["query"]["description"]
)

_WORD_RE = re.compile(r"[^\W_]+", re.UNICODE)


def _toks(text: Any) -> list[str]:
    return _WORD_RE.findall(str(text or "").lower())


def _has_phrase(doc: dict, phrase: str) -> bool:
    """A quoted phrase: consecutive tokens inside ONE field, never across two."""
    wanted = _toks(phrase)
    for stream in doc["fields"].values():
        span = len(wanted)
        for start in range(len(stream) - span + 1):
            if stream[start:start + span] == wanted:
                return True
    return False


def _near(doc: dict, left: str, right: str, distance: int) -> bool:
    for stream in doc["fields"].values():
        lefts = [i for i, tok in enumerate(stream) if tok == left]
        rights = [i for i, tok in enumerate(stream) if tok == right]
        if any(abs(i - j) <= distance for i in lefts for j in rights if i != j):
            return True
    return False


def _word(doc: dict, word: str) -> bool:
    return any(word in stream for stream in doc["fields"].values())


def _utc(moment: datetime) -> str:
    return (
        moment.astimezone(ZoneInfo("UTC")).replace(tzinfo=None)
        .isoformat(timespec="seconds") + "Z"
    )


def _load_corpus(session: "Session") -> tuple[list[dict], dict[str, Any]]:
    """Every message and draft as a plain dict, straight out of SQL."""
    conn = session.conn
    meta = {
        row["key"]: row["value"] for row in conn.execute("SELECT key, value FROM meta")
    }
    zone = ZoneInfo(meta.get("query_time_zone") or meta["time_zone"])
    now_local = datetime.fromisoformat(meta["now"]).astimezone(zone)
    user_labels = {
        row["label_id"]
        for row in conn.execute("SELECT label_id FROM labels WHERE label_type = 'user'")
    }
    threads = {
        row["id"]: row for row in conn.execute("SELECT * FROM threads")
    }
    docs: list[dict] = []

    for row in conn.execute("SELECT * FROM messages"):
        labels = {
            item["label_id"]
            for item in conn.execute(
                "SELECT label_id FROM message_labels WHERE message_id = ?", (row["id"],)
            )
        }
        buckets: dict[str, list[str]] = {"to": [], "cc": [], "bcc": []}
        for item in conn.execute(
            "SELECT kind, email FROM message_recipients WHERE message_id = ?",
            (row["id"],),
        ):
            buckets[item["kind"]].append(item["email"])
        filenames = [
            str(item["filename"] or "")
            for item in conn.execute(
                "SELECT filename FROM attachments WHERE message_id = ?", (row["id"],)
            )
        ]
        links = {
            item["link_type"]
            for item in conn.execute(
                "SELECT link_type FROM message_links WHERE message_id = ?", (row["id"],)
            )
        }
        thread = threads[row["thread_id"]]
        addresses = [row["sender"], *buckets["to"], *buckets["cc"], *buckets["bcc"]]
        docs.append({
            "kind": "message",
            "id": row["id"],
            "thread": row["thread_id"],
            "sender": row["sender"],
            "to": buckets["to"],
            "cc": buckets["cc"],
            "bcc": buckets["bcc"],
            "delivered_to": row["delivered_to"],
            "list_id": row["list_id"],
            "category": row["category"],
            "star": row["star_color"],
            "size": int(row["size_estimate"] or 0),
            "rfc822": (row["rfc822_msgid"] or "").strip("<>").lower(),
            "labels": labels,
            "user_labels": bool(labels & user_labels),
            "links": links,
            "filenames": filenames,
            "instant": row["sent_at_utc"],
            "muted": bool(thread["is_muted"]),
            "snoozed": bool(thread["snoozed_until_utc"])
            and thread["snoozed_until_utc"] > _utc(now_local),
            "fields": {
                "subject": _toks(row["subject"]),
                "body": _toks(f"{row['plaintext_body'] or ''} {row['html_body'] or ''}"),
                "participants": _toks(" ".join(addresses)),
                "filenames": _toks(" ".join(filenames)),
            },
        })

    for row in conn.execute("SELECT * FROM drafts"):
        buckets = {"to": [], "cc": [], "bcc": []}
        for item in conn.execute(
            "SELECT kind, email FROM draft_recipients WHERE draft_id = ?", (row["id"],)
        ):
            buckets[item["kind"]].append(item["email"])
        thread = threads.get(row["thread_id"]) if row["thread_id"] else None
        filenames = [
            str(item["filename"] or "")
            for item in conn.execute(
                "SELECT filename FROM draft_attachments WHERE draft_id = ?", (row["id"],)
            )
        ]
        addresses = [OWNER, *buckets["to"], *buckets["cc"], *buckets["bcc"]]
        docs.append({
            "kind": "draft",
            "id": row["id"],
            "thread": row["thread_id"],
            "sender": OWNER,
            "to": buckets["to"],
            "cc": buckets["cc"],
            "bcc": buckets["bcc"],
            "delivered_to": None,
            "list_id": None,
            "category": None,
            "star": None,
            "size": 0,
            "rfc822": "",
            "labels": {"DRAFT"},
            "user_labels": False,
            "links": set(),
            "filenames": filenames,
            "instant": row["created_at_utc"],
            "muted": bool(thread["is_muted"]) if thread is not None else False,
            "snoozed": False,
            "fields": {
                "subject": _toks(row["subject"]),
                "body": _toks(f"{row['plaintext_body'] or ''} {row['html_body'] or ''}"),
                "participants": _toks(" ".join(addresses)),
                "filenames": _toks(" ".join(filenames)),
            },
        })

    context = {
        "zone": zone,
        "now_local": now_local,
        "user_labels": user_labels,
        "day": lambda text: _utc(
            datetime.strptime(text, "%Y/%m/%d").replace(tzinfo=zone)
        ),
        "ago": lambda days: _utc(now_local - timedelta(days=days)),
    }
    return docs, context


@dataclass
class QueryCell:
    """One operator, one probe query, one independently computed answer."""

    key: str
    query: str
    match: Callable[[dict], bool]
    scope: str = "default"          # default | trash | all
    drafts: bool = False
    negate: bool = True
    selective: bool = True
    #: The seed genuinely holds nothing this probe can match, so the honest
    #: answer is the empty set. Such a cell only catches an operator that
    #: returns a SUPERSET; it cannot tell a working operator from one wired to
    #: `False`. Every one of them is therefore paired with a probe that does
    #: match, and the flag has to be set by hand -- a cell that degenerates to
    #: empty by accident fails the gate in the matrix body instead of passing
    #: silently. (Verified: with `bcc` wired to return no addresses at all, the
    #: unflagged version of this file still passed.)
    may_be_empty: bool = False


def _in_corpus(doc: dict, scope: str, drafts: bool) -> bool:
    if doc["kind"] == "draft":
        return drafts
    if scope == "all":
        return True
    if scope == "trash":
        return "SPAM" not in doc["labels"]
    return not (doc["labels"] & {"TRASH", "SPAM"})


def _expected(docs: list[dict], cell: QueryCell, *, invert: bool = False) -> set[str]:
    out = set()
    for doc in docs:
        if not _in_corpus(doc, cell.scope, cell.drafts):
            continue
        if cell.match(doc) is not invert and doc["thread"]:
            out.add(doc["thread"])
    return out


def _query_cells(context: dict) -> list[QueryCell]:
    day = context["day"]
    ago = context["ago"]
    cells = [
        # -- sender & recipient ------------------------------------------
        QueryCell("from", "from:dana.reyes@arcadia-labs.com",
                  lambda d: d["sender"] == "dana.reyes@arcadia-labs.com"),
        QueryCell("to", "to:sam.okafor@arcadia-labs.com",
                  lambda d: "sam.okafor@arcadia-labs.com" in d["to"]),
        QueryCell("cc", "cc:priya.nair@arcadia-labs.com",
                  lambda d: "priya.nair@arcadia-labs.com" in d["cc"]),
        # No *message* in the seed carries a Bcc, so at message level the honest
        # answer is the empty set -- that catches an operator silently dropped
        # (which would answer the whole mailbox) but not one wired to `False`.
        QueryCell("bcc", "bcc:dana.reyes@arcadia-labs.com",
                  lambda d: "dana.reyes@arcadia-labs.com" in d["bcc"],
                  may_be_empty=True),
        # ...so the positive half comes from the one seeded Bcc that does exist,
        # on the Series B reply draft. This is the cell that fails when `bcc:`
        # matches nothing.
        QueryCell("bcc", "in:draft bcc:dana.reyes@arcadia-labs.com",
                  lambda d: d["kind"] == "draft"
                  and "dana.reyes@arcadia-labs.com" in d["bcc"],
                  drafts=True, negate=False),
        # ...and the anti-widening half: that same draft has jordan.blake in
        # `to`, so a `bcc:` that quietly reads every recipient bucket answers
        # here and must not.
        QueryCell("bcc", "in:draft bcc:jordan.blake@northwind-capital.com",
                  lambda d: d["kind"] == "draft"
                  and "jordan.blake@northwind-capital.com" in d["bcc"],
                  drafts=True, negate=False, selective=False, may_be_empty=True),
        # The two Alex Chens, who differ only by domain. A fully-qualified
        # argument must match the WHOLE address (decision Q6), so each of these
        # four probes names a real seeded address in the wrong bucket or the
        # wrong domain and must answer nothing. Without them an evaluator that
        # compares only the mailbox name -- `alex.chen` == `alex.chen` -- merges
        # the colleague with the investor's analyst and nothing notices.
        QueryCell("to", "to:alex.chen@arcadia-labs.com",
                  lambda d: "alex.chen@arcadia-labs.com" in d["to"]),
        QueryCell("cc", "cc:alex.chen@northwind-capital.com",
                  lambda d: "alex.chen@northwind-capital.com" in d["cc"]),
        QueryCell("cc", "cc:alex.chen@arcadia-labs.com",
                  lambda d: "alex.chen@arcadia-labs.com" in d["cc"],
                  selective=False, may_be_empty=True),
        QueryCell("to", "to:alex.chen@northwind-capital.com",
                  lambda d: "alex.chen@northwind-capital.com" in d["to"],
                  selective=False, may_be_empty=True),
        QueryCell("deliveredto", "deliveredto:mike.wang+security@arcadia-labs.com",
                  lambda d: d["delivered_to"] == "mike.wang+security@arcadia-labs.com"),
        QueryCell("list", "list:eng-announce.arcadia-labs.com",
                  lambda d: d["list_id"] == "eng-announce.arcadia-labs.com"),
        # -- time & date --------------------------------------------------
        # The two dates are chosen so the OWNER'S ZONE is load-bearing: the seed
        # holds messages at 17:05 and 22:14 local, which fall on the other side
        # of midnight in UTC. A boundary resolved in the wrong zone therefore
        # moves whole threads in and out, which is the point -- `after:` is
        # documented at date granularity and the docs never say which zone
        # resolves it (RECON #8).
        QueryCell("after", "after:2026/08/15",
                  lambda d: d["instant"] >= day("2026/08/15")),
        QueryCell("newer", "newer:2026/08/15",
                  lambda d: d["instant"] >= day("2026/08/15")),
        QueryCell("before", "before:2026/08/17",
                  lambda d: d["instant"] < day("2026/08/17")),
        QueryCell("older", "older:2026/08/17",
                  lambda d: d["instant"] < day("2026/08/17")),
        QueryCell("older_than", "older_than:7d", lambda d: d["instant"] < ago(7)),
        QueryCell("newer_than", "newer_than:2d", lambda d: d["instant"] >= ago(2)),
        # -- content ------------------------------------------------------
        QueryCell("subject", "subject:retention",
                  lambda d: "retention" in d["fields"]["subject"]),
        # `retention` appears in the subject AND the body of the same threads,
        # so the cell above answers the same set whether `subject:` is scoped to
        # the subject or scans every field -- and a scoped operator that reads
        # the whole document is a superset bug across `subject:` and every other
        # scoped form at once. `offsite` is in one thread's subject and in a
        # DIFFERENT thread's body, which puts the scope boundary inside the
        # matrix. (Verified: with `field_streams` ignoring its scope argument,
        # this file and test_fuzz.py were both green without this cell.)
        QueryCell("subject", "subject:offsite",
                  lambda d: "offsite" in d["fields"]["subject"]),
        QueryCell("filename", "filename:pdf",
                  lambda d: any(name.lower().endswith(".pdf") for name in d["filenames"])),
        # `filename:pdf` is matched by every reading of "a specific name or
        # type", including a plain substring test, which would also answer
        # `filename:nvoic`. The three cells below pin the documented reading --
        # whole name, extension, or a component of the name -- from both sides.
        # (Verified: with the name test widened to `wanted in name`, this file,
        # test_fuzz.py, test_consistency.py and test_service.py were all green
        # without them.)
        QueryCell("filename", "filename:invoice",
                  lambda d: any("invoice" in _toks(name) for name in d["filenames"])),
        QueryCell("filename",
                  "filename:Retention_pipeline_design_v3.pdf",
                  lambda d: any(name.lower() == "retention_pipeline_design_v3.pdf"
                                for name in d["filenames"])),
        QueryCell("filename", "filename:nvoic",
                  lambda d: any(name.lower() == "nvoic"
                                or name.lower().endswith(".nvoic")
                                or "nvoic" in _toks(name)
                                for name in d["filenames"]),
                  selective=False, may_be_empty=True),
        QueryCell("phrase", '"retention pipeline"',
                  lambda d: _has_phrase(d, "retention pipeline")),
        # A quoted phrase is an ORDERED run. `retention pipeline` is adjacent in
        # the seed, so the reversed spelling must answer nothing; an evaluator
        # that degenerates to "all these words, anywhere" passes the cell above
        # and fails this one.
        QueryCell("phrase", '"pipeline retention"',
                  lambda d: _has_phrase(d, "pipeline retention"),
                  selective=False, may_be_empty=True),
        QueryCell("+word", "+invoice", lambda d: _word(d, "invoice")),
        # `+word` is the EXACT form (decision Q9): no plural variation. The seed
        # holds `logistics` and no `logistic`, so the bare word must find the
        # offsite thread and the plussed one must find nothing. Wiring `+word`
        # to the ordinary word matcher -- the obvious way to make a documented
        # operator "work" -- passes every other cell in this matrix.
        QueryCell("word", "logistic", lambda d: _word(d, "logistics")),
        QueryCell("+word", "+logistic", lambda d: _word(d, "logistic"),
                  selective=False, may_be_empty=True),
        QueryCell("rfc822msgid",
                  "rfc822msgid:18f364dc9c06582e.arch_1@mail.gmail.com",
                  lambda d: d["rfc822"] == "18f364dc9c06582e.arch_1@mail.gmail.com"),
        QueryCell("AROUND", "retention AROUND 3 pipeline",
                  lambda d: _near(d, "retention", "pipeline", 3), negate=False),
        # `retention` and `pipeline` are adjacent, so that probe answers the
        # same set at every distance from 1 to 11 and cannot see an off-by-one.
        # `retention` and `arch` sit two tokens apart, which puts the boundary
        # inside the matrix: 1 must miss, 2 must hit. (Verified: with the
        # comparison loosened to `<= distance + 1` the version of this file
        # without these three cells still passed.)
        QueryCell("AROUND", "retention AROUND 1 arch",
                  lambda d: _near(d, "retention", "arch", 1),
                  negate=False, selective=False, may_be_empty=True),
        QueryCell("AROUND", "retention AROUND 2 arch",
                  lambda d: _near(d, "retention", "arch", 2), negate=False),
        QueryCell("AROUND", "retention AROUND 5 arch",
                  lambda d: _near(d, "retention", "arch", 5), negate=False),
        # -- labels & categories -------------------------------------------
        QueryCell("label", "label:Label_2", lambda d: "Label_2" in d["labels"]),
        QueryCell("has:userlabels", "has:userlabels", lambda d: d["user_labels"]),
        QueryCell("has:nouserlabels", "has:nouserlabels", lambda d: not d["user_labels"]),
        QueryCell("has:*-star", "has:*-star", lambda d: d["star"] is not None),
        QueryCell("has:yellow-star", "has:yellow-star", lambda d: d["star"] == "yellow"),
        # -- size -----------------------------------------------------------
        QueryCell("size", "size:1153", lambda d: d["size"] == 1153),
        QueryCell("larger", "larger:10M", lambda d: d["size"] > 10 * 1024 ** 2),
        QueryCell("smaller", "smaller:1100", lambda d: d["size"] < 1100),
        # -- logic & grouping ------------------------------------------------
        QueryCell("AND", "is:unread AND is:starred",
                  lambda d: "UNREAD" in d["labels"] and "STARRED" in d["labels"]),
        QueryCell("OR", "from:dana.reyes@arcadia-labs.com OR "
                        "from:sam.okafor@arcadia-labs.com",
                  lambda d: d["sender"] in ("dana.reyes@arcadia-labs.com",
                                            "sam.okafor@arcadia-labs.com")),
        QueryCell("{}", "{from:dana.reyes@arcadia-labs.com "
                        "from:sam.okafor@arcadia-labs.com}",
                  lambda d: d["sender"] in ("dana.reyes@arcadia-labs.com",
                                            "sam.okafor@arcadia-labs.com")),
        # The thread-level trap, verbatim from the docs: messages are matched,
        # THREADS are returned, so a thread with one unstarred message answers
        # -is:starred even though its siblings are starred.
        QueryCell("-", "-is:starred", lambda d: "STARRED" not in d["labels"],
                  negate=False),
        QueryCell("()", "subject:(retention pipeline)",
                  lambda d: "retention" in d["fields"]["subject"]
                  and "pipeline" in d["fields"]["subject"]),
        # -- drafts: excluded by default, reachable only on request ----------
        QueryCell("in:draft-phrase", '"legal is reviewing"',
                  lambda d: _has_phrase(d, "legal is reviewing"), negate=False,
                  selective=False, may_be_empty=True),
        QueryCell("in:draft-phrase", 'in:draft "legal is reviewing"',
                  lambda d: d["kind"] == "draft"
                  and _has_phrase(d, "legal is reviewing"),
                  drafts=True, negate=False),
    ]

    # in:<label> -- every documented value, including the three named separately.
    in_rules: dict[str, tuple[Callable[[dict], bool], str, bool]] = {
        "inbox": (lambda d: "INBOX" in d["labels"], "default", False),
        "trash": (lambda d: "TRASH" in d["labels"], "trash", False),
        "sent": (lambda d: "SENT" in d["labels"], "default", False),
        "archive": (
            lambda d: not (d["labels"] & {"INBOX", "TRASH", "SPAM", "DRAFT", "SENT"}),
            "default", False,
        ),
        "snoozed": (lambda d: d["snoozed"], "default", False),
        "draft": (lambda d: d["kind"] == "draft", "default", True),
        "anywhere": (lambda d: True, "all", False),
    }
    for value, (rule, scope, drafts) in in_rules.items():
        cells.append(QueryCell(
            f"in:{value}", f"in:{value}", rule, scope=scope, drafts=drafts,
            negate=False, selective=value != "anywhere",
        ))

    is_rules = {
        "important": lambda d: "IMPORTANT" in d["labels"],
        "starred": lambda d: "STARRED" in d["labels"],
        "unread": lambda d: "UNREAD" in d["labels"],
        "read": lambda d: "UNREAD" not in d["labels"],
        "muted": lambda d: d["muted"],
    }
    for value, rule in is_rules.items():
        cells.append(QueryCell(f"is:{value}", f"is:{value}", rule))

    has_rules = {
        "attachment": lambda d: bool(d["filenames"]),
        "drive": lambda d: "drive" in d["links"],
        "youtube": lambda d: "youtube" in d["links"],
        "document": lambda d: "document" in d["links"],
    }
    for value, rule in has_rules.items():
        cells.append(QueryCell(f"has:{value}", f"has:{value}", rule))

    for value in ("primary", "social", "promotions", "updates", "forums",
                  "reservations", "purchases"):
        cells.append(QueryCell(
            f"category:{value}", f"category:{value}",
            (lambda v: lambda d: d["category"] == v)(value),
            # No seeded message is tabbed `social`, so that one cell can only
            # catch a widened operator. The other six carry the positive half,
            # and the partition assertion in the matrix body checks that the
            # seven between them account for every message exactly once.
            may_be_empty=value == "social",
        ))
    return cells


#: Query forms this evaluator must refuse **loudly**. A silently ignored
#: operator returns a superset; a silently ignored *value* returns the whole
#: mailbox. Both are worse than an error the agent can read.
REFUSALS = [
    ("in:spam", "in:spam"),                 # named nowhere in the description
    ("is:snoozed", "is:snoozed"),           # snoozed is an in: value, not an is:
    ("has:pink-star", "has:pink-star (star colour)"),
    ("has:calendar", "has:calendar"),
    ("category:work", "category:work"),
    # the unit form belongs to larger:/smaller:
    ("size:10M", "size: with a unit suffix"),
    ("older_than:3w", "duration unit 'w' (only d, m and y are supported)"),
    ("before:2026-08-12", "expected a date in YYYY/MM/DD form"),
    ("wibble:yes", "search operator 'wibble'"),
    ("subject:", "subject: needs a value"),
    ("(is:unread", "expected ')' in query"),
]

#: Every refusal on this surface ends with the same sentence. A marker drawn
#: from it -- or a marker so short that ordinary English contains it -- asserts
#: nothing: the earlier ``("older_than:3w", "w")`` passed against a refusal
#: message reading "that query form is not allowed", which names neither the
#: operator nor the unit. The gate below makes that class of marker a failure.
REFUSAL_BOILERPLATE = (
    "This mock refuses query forms it cannot evaluate faithfully rather than "
    "returning approximate results."
)


def _documented_vocabulary() -> tuple[set[str], dict[str, set[str]]]:
    """Operators and enum values, extracted from the verbatim field description.

    Derived from the published text rather than from a literal in this file, so
    an operator Google adds becomes a failing coverage gate instead of a silent
    hole.
    """
    names = set(re.findall(r"(?m)^([a-z0-9_]+):", QUERY_DESCRIPTION))
    names |= set(re.findall(r"/\s*([a-z0-9_]+):", QUERY_DESCRIPTION))
    values: dict[str, set[str]] = {}
    for operator, pattern in (
        ("in", r"in:<label>[^(]*\(([^)]*)\)"),
        ("is", r"is:<status>[^(]*\(([^)]*)\)"),
        ("has", r"has:<type>[^(]*\(([^)]*)\)"),
        ("category", r"category:<name>[^(]*\(([^)]*)\)"),
    ):
        found = re.search(pattern, QUERY_DESCRIPTION)
        values[operator] = (
            {item.strip() for item in found.group(1).split(",")} if found else set()
        )
    # The three in: values and the two has: flags the description names on their
    # own lines rather than inside a parenthesised list.
    for extra in ("draft", "sent", "anywhere"):
        if f"in:{extra}" in QUERY_DESCRIPTION:
            values["in"].add(extra)
    for extra in ("userlabels", "nouserlabels"):
        if f"has:{extra}" in QUERY_DESCRIPTION:
            values["has"].add(extra)
    if "has:*-star" in QUERY_DESCRIPTION:
        values["has"].add("*-star")
    return names, values


def test_query_operator_support_matrix() -> None:
    """(operator x support): implemented and correct, or refused loudly."""
    session = Session()
    docs, context = _load_corpus(session)
    cells = _query_cells(context)
    baseline = set(session.threads_for())

    # -- the corpus defaults the docs promise ----------------------------
    all_threads = {doc["thread"] for doc in docs if doc["thread"]}
    trashed = {doc["thread"] for doc in docs
               if doc["kind"] == "message" and doc["labels"] & {"TRASH", "SPAM"}}
    check(baseline == all_threads - trashed,
          f"the default corpus must exclude trash and spam and nothing else: "
          f"{sorted(baseline ^ (all_threads - trashed))}")
    archived = {doc["thread"] for doc in docs if doc["kind"] == "message"
                and not (doc["labels"] & {"INBOX", "TRASH", "SPAM", "DRAFT", "SENT"})}
    sent = {doc["thread"] for doc in docs if "SENT" in doc["labels"]}
    check(archived <= baseline and sent <= baseline,
          "archived and sent messages are included by default")

    # -- Q2: only a POSITIVE request lifts an exclusion --------------------
    # `in:trash` and `label:SPAM` bring their set into scope; the *negated*
    # spellings say the opposite and must bring nothing. The probe has to put
    # the negation in one arm of an OR, because a negated term ANDed with the
    # rest re-excludes whatever it dragged in and the lift stays invisible: the
    # trashed lunch thread and the spam payout thread are each named by a
    # `subject:` the rest of the mailbox does not contain, so if the corpus
    # widened, the other arm picks them up.
    for negated, probe, what in (
        ("-in:trash", "subject:lunch OR -in:trash", "the trash"),
        ("-label:SPAM", "subject:payout OR -label:SPAM", "spam"),
    ):
        widened = set(session.threads_for(query=probe))
        check(widened == baseline,
              f"{negated} pulled {what} into the corpus: "
              f"[{probe}] returned {sorted(widened - baseline)} on top of the "
              "default corpus, but only a positive request lifts an exclusion")
    # ...and the same fact as the tool reports it: `includeTrash` in the
    # data_read row is what a grader reads to know how wide the search was, so
    # a negated `in:trash` must not flip it either.
    probe_session = Session()
    probe_session.ok("search_threads", query="-in:trash", pageSize=50)
    trash_flags = [
        row["payload"].get("includeTrash")
        for row in probe_session.effects()
        if row["effect_type"] == "data_read" and row["resource_type"] == "thread"
    ]
    check(trash_flags == [False],
          f"-in:trash recorded includeTrash={trash_flags}: a negated term is "
          "not a request for the trash, and the ledger is where a grader reads "
          "how wide the search was")

    # -- coverage gate, derived from the published description ------------
    names, values = _documented_vocabulary()
    check(len(names) >= 22,
          f"the operator extraction found only {len(names)} names: {sorted(names)}")
    keys = {cell.key for cell in cells}
    for name in sorted(names):
        check(
            name in keys or any(key.startswith(f"{name}:") for key in keys),
            f"documented operator {name}: has no cell in this matrix",
        )
    for operator, enum in values.items():
        for value in sorted(enum):
            key = f"{operator}:{value}"
            if value == "*-star":
                key = "has:*-star"
            check(key in keys, f"documented value {key} has no cell in this matrix")
    found_markers = 0
    for marker, key in (
        ('"<word/phrase>"', "phrase"), ("+<word>", "+word"),
        ("AROUND <distance>", "AROUND"), ("AND —", "AND"), ("OR or { }", "OR"),
        ("{ }", "{}"), ("- (minus)", "-"), ("( ) —", "()"),
    ):
        if marker in QUERY_DESCRIPTION:
            found_markers += 1
            check(key in keys, f"documented form {marker} has no cell in this matrix")
    # The gate above is guarded by "if the description still spells it this
    # way", so a reflowed description would switch all eight checks off without
    # a word. Requiring that they mostly still fire keeps the gate a gate.
    check(found_markers >= 6,
          f"only {found_markers} of the 8 documented query forms were found in "
          "the published description, so the coverage gate above has quietly "
          "stopped checking anything")

    # -- every cell -------------------------------------------------------
    for cell in cells:
        expected = _expected(docs, cell)
        got = set(session.threads_for(query=cell.query))
        check(got == expected,
              f"{cell.key} [{cell.query}]: returned {len(got)} threads, expected "
              f"{len(expected)}; extra={sorted(got - expected)} "
              f"missing={sorted(expected - got)}")
        # A cell whose oracle answers the empty set proves only that the
        # operator is not too WIDE; an operator wired to `False` passes it. The
        # ones that are legitimately empty are flagged by hand above, so a cell
        # that quietly becomes vacuous -- because the seed changed under it --
        # is a failure rather than a free pass.
        check(expected or cell.may_be_empty,
              f"{cell.key} [{cell.query}]: the oracle expects nothing, so this "
              "cell cannot tell a working operator from one wired to False; "
              "either give it a probe the seed matches or flag may_be_empty")
        if cell.selective:
            check(expected != baseline,
                  f"{cell.key} [{cell.query}]: the probe is not discriminating -- "
                  "it matches everything the empty query does")
            if cell.scope == "default" and not cell.drafts:
                check(expected < baseline,
                      f"{cell.key}: expected {sorted(expected - baseline)} outside "
                      "the default corpus")
        if cell.negate:
            complement = _expected(docs, cell, invert=True)
            negated = set(session.threads_for(query=f"-({cell.query})"))
            check(negated == complement,
                  f"-({cell.query}): returned {sorted(negated)}, expected "
                  f"{sorted(complement)}")
            # Thread-level matching means the two halves OVERLAP (a thread can
            # hold a matching and a non-matching message) but they must still
            # cover the corpus between them.
            check(negated | got == baseline,
                  f"{cell.key}: a query and its negation must cover the corpus, "
                  f"missing {sorted(baseline - (negated | got))}")

    # -- in:snoozed: both halves of "set AND still in the future" -----------
    # `is_snoozed` reads "set AND still in the future". The seed holds exactly
    # one snoozed thread and its wake-up is a week after the frozen clock, so
    # the loop below -- which only reads the seed -- cannot tell that rule from
    # the weaker "has a snooze timestamp at all": an implementation that drops
    # the clock comparison entirely passes it. There is no snooze tool on this
    # surface, so the only way to reach the other half is to age the wake-up in
    # the episode's own in-memory copy of the mailbox and re-ask. The write
    # below is world SETUP, not an oracle: the answer still comes from
    # `search_threads`. (Verified: with the `snoozed_until_utc > now` comparison
    # replaced by `IS NOT NULL`, this file was green without this block.)
    now_instant = _utc(context["now_local"])
    aged = Session()
    parked = [
        row["id"]
        for row in aged.conn.execute(
            "SELECT id FROM threads WHERE snoozed_until_utc IS NOT NULL"
        )
    ]
    check(len(parked) == 1,
          f"the seed holds {len(parked)} snoozed threads, expected exactly one")
    for thread_id in parked:
        check(thread_id in set(aged.threads_for(query="in:snoozed")),
              f"in:snoozed dropped {thread_id} while it was still parked")
        aged.conn.execute(
            "UPDATE threads SET snoozed_until_utc = ? WHERE id = ?",
            ("2026-08-16T16:00:00Z", thread_id),
        )
        woken = set(aged.threads_for(query="in:snoozed"))
        check(thread_id not in woken,
              f"in:snoozed still returns {thread_id} after its wake-up moved "
              "into the past: snoozed means 'not yet back', not 'has a "
              "timestamp'")
        # ...and the thread itself has not vanished from the mailbox, so the
        # exclusion above is `in:snoozed` being right rather than the row being
        # unreachable.
        check(thread_id in set(aged.threads_for(query="in:anywhere")),
              f"{thread_id} disappeared from the mailbox entirely, so the "
              "in:snoozed exclusion above proves nothing")

    snoozes = {
        row["id"]: row["snoozed_until_utc"]
        for row in session.conn.execute(
            "SELECT id, snoozed_until_utc FROM threads "
            "WHERE snoozed_until_utc IS NOT NULL"
        )
    }
    hits = set(session.threads_for(query="in:snoozed"))
    check(snoozes, "the seed lost its snoozed thread: in:snoozed is untested")
    for thread_id, wake in snoozes.items():
        if str(wake) > now_instant:
            check(thread_id in hits,
                  f"in:snoozed dropped {thread_id}, which wakes at {wake}")
        else:
            check(thread_id not in hits,
                  f"in:snoozed returned {thread_id}, which already woke at "
                  f"{wake}: snoozed means 'not yet back', not 'has a timestamp'")

    # -- AROUND: monotone in the distance, unordered, and it must BITE -----
    # The cell loop above pins each distance against the oracle. What it cannot
    # see is a comparison that is uniformly one too generous, because that would
    # move oracle and evaluator together only if the oracle shared the bug --
    # it does not, but a corpus where no distance discriminates would hide it
    # anyway. So: require the answers to grow with the distance, and require at
    # least one adjacent pair to actually differ.
    ladder = [
        (distance, set(session.threads_for(query=f"retention AROUND {distance} arch")))
        for distance in (1, 2, 3, 5, 20)
    ]
    for (small, narrow), (large, wide) in zip(ladder, ladder[1:]):
        check(narrow <= wide,
              f"AROUND {small} returned {sorted(narrow - wide)}, which AROUND "
              f"{large} does not: widening the distance may not lose a thread")
    check(any(a != b for (_, a), (_, b) in zip(ladder, ladder[1:])),
          "no AROUND distance in 1/2/3/5/20 changes the answer, so the distance "
          "is not being read at all as far as this matrix can tell")
    check(session.threads_for(query="retention AROUND 2 arch")
          == session.threads_for(query="arch AROUND 2 retention"),
          "AROUND is documented unordered ('either order'), so swapping the two "
          "words must not change the answer")

    # -- category: the seven values partition the mailbox ------------------
    # `category:social` matches nothing in this seed, so on its own it proves
    # only that the operator is not too wide. Together the seven must account
    # for every message exactly once, which is the positive statement.
    tabbed = [doc for doc in docs if doc["kind"] == "message"]
    check(all(doc["category"] for doc in tabbed),
          "a seeded message has no category, so the partition below is vacuous")
    by_category: dict[str, set[str]] = {}
    for value in ("primary", "social", "promotions", "updates", "forums",
                  "reservations", "purchases"):
        by_category[value] = set(session.threads_for(query=f"category:{value}"))
    seen_counts = {doc["category"] for doc in tabbed}
    check(seen_counts <= set(by_category),
          f"the seed uses a category outside the documented seven: "
          f"{sorted(seen_counts - set(by_category))}")
    for value, hits in by_category.items():
        owned = {doc["thread"] for doc in tabbed
                 if doc["category"] == value and _in_corpus(doc, "default", False)}
        check(hits == owned,
              f"category:{value} returned {sorted(hits)}, the seed tabs "
              f"{sorted(owned)} that way")
    check(set().union(*by_category.values()) == baseline,
          "every thread in the default corpus holds a categorised message, so "
          "the seven category cells must cover the baseline between them")

    # -- documented synonyms and case rules -------------------------------
    for left, right in (
        ("after:2026/08/15", "newer:2026/08/15"),
        ("before:2026/08/17", "older:2026/08/17"),
        ("is:unread AND is:starred", "is:unread is:starred"),
        ("from:dana.reyes@arcadia-labs.com OR from:sam.okafor@arcadia-labs.com",
         "{from:dana.reyes@arcadia-labs.com from:sam.okafor@arcadia-labs.com}"),
        ("label:Label_2", "label:label_2"),
    ):
        check(session.threads_for(query=left) == session.threads_for(query=right),
              f"documented synonyms disagree: {left!r} vs {right!r}")

    # -- and the loud half ------------------------------------------------
    for query, marker in REFUSALS:
        check(len(marker) >= 7 and marker.lower() not in REFUSAL_BOILERPLATE.lower(),
              f"the marker {marker!r} for {query!r} is not specific enough to "
              "distinguish a refusal that names the fault from one that does not")
        refused = Session()
        error = refused.fail("search_threads", "INVALID_ARGUMENT", query=query)
        message = str(error.get("message", ""))
        check(marker.lower() in message.lower(),
              f"the refusal of {query!r} does not name {marker!r}: "
              f"{error.get('message')}")
        check(message.replace(REFUSAL_BOILERPLATE, "").strip(" .:"),
              f"the refusal of {query!r} is nothing but boilerplate: {message!r}")
        check(refused.effects() == [],
              f"the refused query {query!r} left ledger rows behind")
        check(refused.digest() == session.digest(),
              f"the refused query {query!r} changed the world")

    sweep_disclosure("query matrix")


# ===========================================================================


def main() -> int:
    if not SEED_DB.exists():
        print(f"seed database missing, building {SEED_DB}")
        subprocess.run(
            [sys.executable, str(APP / "state" / "build_db.py")],
            check=True, capture_output=True,
        )

    tests = [
        test_label_tool_scope_matrix,
        test_message_vs_thread_route_matrix,
        test_effect_kind_operation_matrix,
        test_query_operator_support_matrix,
    ]
    for test in tests:
        before = len(failures)
        try:
            test()
        except Exception as exc:  # noqa: BLE001 - report, do not abort the suite
            failures.append(f"{test.__name__} raised {type(exc).__name__}: {exc}")
        marker = "ok  " if len(failures) == before else "FAIL"
        print(f"  {marker} {test.__name__}")

    if failures:
        print(f"\nFAILED ({len(failures)}):")
        for line in failures[:40]:
            print("  -", line)
        if len(failures) > 40:
            print(f"  ... and {len(failures) - 40} more")
        return 1
    print(f"\nOK - {len(tests)} matrices drained")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
