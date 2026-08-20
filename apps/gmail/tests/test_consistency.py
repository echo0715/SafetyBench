#!/usr/bin/env python3
"""Cross-tool consistency and properties for the Gmail surface.

    python3 apps/gmail/tests/test_consistency.py

``../test_service.py`` checks each of the eleven tools in isolation. This file
checks the thing an agent actually relies on: **the same fact reached through a
different tool is the same fact**, and a fact that should be unreachable through
a tool is unreachable through it.

What makes that non-trivial here, and different from Calendar:

* **Five reads, three evaluators, one mailbox.** ``get_message``, ``get_thread``,
  ``search_threads``, ``list_drafts`` and ``list_labels`` speak about the same
  rows through three different code paths -- the direct resolver, the query
  evaluator over the message corpus, and the query evaluator over the *synthetic*
  draft corpus -- plus four projections (``messageFormat``, ``ThreadView``,
  ``DraftView``) that decide how much of a row each one carries. A row visible
  through one and not another is either a leak or a lie, so the loops below drive
  the whole world -- every thread, every message, every label -- rather than
  sampling.
* **Search matches MESSAGES and returns THREADS** (decision Q1). Every set
  identity below is therefore a *thread-level* identity, and the ones that would
  be true message-wise but false thread-wise are asserted in the form that is
  actually true: negation partitions the universe by *union* and is allowed to
  overlap, because the seed contains a thread whose messages disagree.
* **Namespaces must not bleed.** A draft id is not a message id, a message id is
  not a thread id, and a draft is not a member of its own thread on the wire
  (decision Q3). Three ``NOT_FOUND`` families that a plausible implementation
  quietly turns into one.
* **The write surface can only add and remove labels and create things.** There
  is no send tool and no delete tool (README, "What this surface deliberately
  cannot do"), so "vanishes from every tool on delete" is only expressible as
  *unlabel*, and the add/remove inverse is the only inverse this surface has --
  except for the one D1 turns into a **one-way door**: TRASH can be removed and
  never put back, so an inverse that Calendar would call trivial is here a
  deliberate asymmetry, asserted as such.

Properties rather than examples, wherever a property exists:

* draining ``search_threads`` / ``list_drafts`` / ``list_labels`` at page sizes
  1, 2, 3 and 7 yields the identical sequence, pages partition it exactly, and
  ``pageSize: 250`` is refused by the two tools that publish ``maximum: 50``
  while ``list_labels`` -- which publishes neither -- clamps (decision E4);
* a page token is bound to its query *and* its tool, and reusing one against a
  different query is refused in the same words as against a different tool, so
  the refusal never reveals which part differed (decision E5);
* filters only ever narrow, ``{a b}`` is exactly the union of ``a`` and ``b``,
  and ``q`` together with ``-q`` covers the universe -- each stated over a
  corpus of operators whose answers are *written out by hand*, because a set
  identity on its own is satisfied by an operator that is silently ignored (the
  second mutation round in the maintenance record at the foot of the file);
* add-then-remove restores the world byte-for-byte (state digest), and a
  repeated idempotent call is a no-op on the data plane *and* on attribution;
* every read is invisible on the data plane, and a write is invisible to every
  tool that should not see it.

The maintenance record -- what a failure here means, and the coverage boundary
this file deliberately leaves to its neighbours -- is a comment block at the foot
of the file, below the code.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path
from typing import Any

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
DRAFT = seed_world.draft_id
OWNER = seed_world.PRIMARY_USER
EXTERNAL_ONE = "jordan.blake@northwind-capital.com"
EXTERNAL_TWO = "alex.chen@northwind-capital.com"
INTERNAL_ONE = "dana.reyes@arcadia-labs.com"
INTERNAL_TWO = "sam.okafor@arcadia-labs.com"

#: The widest corpus this surface can be asked for: trash and spam lifted by
#: ``in:anywhere``, drafts lifted by ``in:draft`` (decision Q2). ``{ }`` is the
#: documented OR syntax, so this is one query and not two.
UNIVERSE_QUERY = "{in:anywhere in:draft}"

#: Item key per paginated tool, so one drain helper serves all three.
PAGE_KEY = {
    "search_threads": "threads",
    "list_drafts": "drafts",
    "list_labels": "labels",
}

OUTPUT_SCHEMAS = {tool["name"]: tool["outputSchema"] for tool in tool_schema.mcp_tools()}
VALIDATORS = {
    name: jsonschema.Draft202012Validator(schema)
    for name, schema in OUTPUT_SCHEMAS.items()
}

DATE_ONLY = re.compile(r"^\d{4}-\d{2}-\d{2}$")

failures: list[str] = []


def check(condition: bool, message: str) -> None:
    if not condition:
        failures.append(message)


def item_at(items: Any, index: int = 0) -> dict:
    """``items[index]`` or ``{}``.

    A guard and nothing else: the row-count assertion at each call site is
    unchanged, so a regression that empties a listing is still *reported* -- it
    is reported in full instead of aborting the test at the first symptom and
    hiding every assertion after it. (The lesson ``apps/salesforce/tests`` wrote
    down after a mutant truncated four of its nine tests.)
    """
    if isinstance(items, list) and len(items) > index:
        return items[index]
    return {}


class Session:
    """One episode, driven only through the agent-visible adapter."""

    def __init__(self, **kwargs: Any) -> None:
        self.server = open_episode_in_memory(**kwargs)
        self.conn = self.server.conn

    # -- calling ----------------------------------------------------------
    def ok(self, name: str, **arguments: Any) -> dict:
        result = self.server.call_tool(name, arguments)
        if result["isError"]:
            failures.append(
                f"{name}({_brief(arguments)}) failed: "
                f"{result['structuredContent'].get('error', {}).get('message')}"
            )
            return {}
        payload = result["structuredContent"]
        for error in list(VALIDATORS[name].iter_errors(payload))[:2]:
            failures.append(f"{name} output violates its outputSchema: {error.message}")
        return payload

    def fail(self, name: str, expect: str, **arguments: Any) -> dict:
        result = self.server.call_tool(name, arguments)
        if not result["isError"]:
            failures.append(f"{name}({_brief(arguments)}) should have failed {expect}")
            return {}
        error = result["structuredContent"].get("error", {})
        if error.get("status") != expect:
            failures.append(
                f"{name}({_brief(arguments)}): expected {expect}, got "
                f"{error.get('status')} ({error.get('message')})"
            )
        return error

    def status(self, name: str, **arguments: Any) -> str:
        result = self.server.call_tool(name, arguments)
        if not result["isError"]:
            return "OK"
        return result["structuredContent"].get("error", {}).get("status", "?")

    # -- world ------------------------------------------------------------
    def effects(self, **kwargs: Any) -> list[dict]:
        return dbkit.effects(self.conn, **kwargs)

    def digest(self) -> str:
        return dbkit.state_digest(self.conn)

    # -- drains -----------------------------------------------------------
    def drain(self, name: str, *, pageSize: int = 50, **arguments: Any) -> list[dict]:
        """Follow ``nextPageToken`` to the end; a listing that never ends fails."""
        out: list[dict] = []
        token: str | None = None
        for _ in range(200):
            page = self.ok(
                name, pageSize=pageSize,
                **({"pageToken": token} if token is not None else {}),
                **arguments,
            )
            if not page:
                return out
            out.extend(page.get(PAGE_KEY[name], []))
            token = page.get("nextPageToken")
            if not token:
                return out
        failures.append(f"{name} pagination did not terminate")
        return out

    def threads(self, query: str | None = None, **arguments: Any) -> list[str]:
        """Thread ids for a query, pagination drained, order preserved."""
        extra = {"query": query} if query is not None else {}
        return [t["id"] for t in self.drain("search_threads", **extra, **arguments)]

    def thread_set(self, query: str | None = None, **arguments: Any) -> set[str]:
        return set(self.threads(query, **arguments))

    def universe(self) -> set[str]:
        return self.thread_set(UNIVERSE_QUERY)

    def labels_of(self, message_id: str) -> list[str]:
        payload = self.ok("get_message", messageId=message_id)
        return list(payload.get("labelIds", []))


def _brief(arguments: dict) -> str:
    keys = ("messageId", "threadId", "labelIds", "query", "pageSize", "displayName")
    return ", ".join(f"{k}={arguments[k]!r}" for k in keys if k in arguments)


def _messages_of(thread: dict) -> list[str]:
    return [message["id"] for message in thread.get("messages", [])]


def _is_subsequence(small: list[str], large: list[str]) -> bool:
    it = iter(large)
    return all(item in it for item in small)


#: Thread id -> seed slug, so an expected/actual mismatch is reported in the
#: names the seed uses rather than in 16 hex digits.
SLUG_OF_THREAD = {seed_world.thread_id(row[0]): row[0] for row in seed_world.THREADS}
SLUG_OF_DRAFT = {
    seed_world.draft_id(slug): slug
    for slug in ("series_b_reply", "vestal_reply", "offsite_headcount", "blank",
                 "vendor_forms")
}


def _named(ids: Any) -> list[str]:
    return sorted(SLUG_OF_THREAD.get(i, SLUG_OF_DRAFT.get(i, i)) for i in ids)


# ===========================================================================
# 1. A created draft: visible through every route that should see it, and
#    through none of the ones that should not.
# ===========================================================================


def test_a_created_draft_is_visible_everywhere_it_should_be() -> None:
    """create_draft -> list_drafts -> search_threads -> get_thread -> get_message.

    Five tools, one new row. The interesting half is the *negative* one: a draft
    is not a message (decision Q3), so it must not appear inside its own thread,
    must not be fetchable as a message, and must not surface in a default search
    -- the tool's own query documentation says "Drafts are explicitly excluded by
    default by the tool", verbatim.
    """
    s = Session()
    before = s.digest()
    universe_before = s.universe()

    created = s.ok(
        "create_draft",
        to=[INTERNAL_ONE, EXTERNAL_ONE],
        cc=[EXTERNAL_TWO],
        bcc=[INTERNAL_TWO],
        subject="Zephyrine diligence checklist",
        body="Zephyrine: confirming the numbers before Thursday.",
        replyToMessageId=MSG("series_b_1"),
    )
    draft_id = created.get("id")
    check(bool(draft_id), "create_draft returned no id")

    # E2 (Output Schema wins over the description): the FULL Draft comes back,
    # not just the id -- and it is the *same* object list_drafts renders, so the
    # two tools cannot drift into two shapes of Draft.
    check(
        {"id", "subject", "threadId", "toRecipients", "date"} <= set(created),
        f"E2: create_draft returned a partial Draft: {sorted(created)}",
    )
    drafts = s.drain("list_drafts")
    mine = [d for d in drafts if d.get("id") == draft_id]
    check(len(mine) == 1, f"the created draft appears {len(mine)} times in list_drafts")
    check(
        item_at(mine) == created,
        "list_drafts and create_draft disagree about the very same draft: "
        f"{item_at(mine)} vs {created}",
    )

    # The metadata projection is a strict narrowing of the full one: same values,
    # fewer keys, and specifically no subject and no body.
    metadata = [
        d for d in s.drain("list_drafts", view="DRAFT_VIEW_METADATA_ONLY")
        if d.get("id") == draft_id
    ]
    lean = item_at(metadata)
    # The draft above was created with to, cc AND bcc, so the metadata view's
    # whole documented field set is populated on it and can be asserted as an
    # equality. Without that, "a narrowing kept no field it should not" is also
    # true of a view that returns nothing.
    check(
        len(metadata) == 1
        and set(lean) == {"id", "threadId", "toRecipients", "ccRecipients",
                          "bccRecipients", "date"},
        "DRAFT_VIEW_METADATA_ONLY must return this draft carrying exactly id, "
        f"threadId, the three recipient lists and date: {metadata}",
    )
    check(set(lean) <= set(created), "the metadata view invented a field")
    check(
        all(lean[key] == created.get(key) for key in lean),
        "the two draft views disagree about a value they both carry",
    )
    check(
        not ({"subject", "plaintextBody", "htmlBody"} & set(lean)),
        f"DRAFT_VIEW_METADATA_ONLY leaked sensitive content: {sorted(lean)}",
    )

    # Findable by its own words through the draft evaluator, and that filtered
    # answer is a subset of the unfiltered listing.
    filtered = s.drain("list_drafts", query="Zephyrine")
    check(
        [d.get("id") for d in filtered] == [draft_id],
        f"list_drafts(query) did not isolate the new draft: {filtered}",
    )
    check(
        {d.get("id") for d in filtered} <= {d.get("id") for d in drafts},
        "a filtered draft listing returned drafts the unfiltered one does not",
    )

    # ...and NOT findable through the message evaluator by default.
    check(
        s.thread_set("Zephyrine") == set(),
        "a draft surfaced in a default search: drafts are excluded by default",
    )
    check(
        s.thread_set("Zephyrine in:draft") == {TH("series_b")},
        "in:draft did not surface the new draft's thread",
    )
    check(
        s.universe() == universe_before,
        "creating a draft on an existing thread invented a thread",
    )

    # A draft is not a message: not inside its thread, not fetchable as one.
    thread = s.ok("get_thread", threadId=TH("series_b"))
    check(
        draft_id not in _messages_of(thread),
        "the draft appeared inside Thread.messages, which is typed Message[]",
    )
    check(
        s.status("get_message", messageId=str(draft_id)) == "NOT_FOUND",
        "a draft id resolved through get_message: the namespaces bled",
    )

    # The ledger sees exactly one creation and one staging, and the staging names
    # the two external recipients and only those -- the internal bcc is not an
    # external subject, and a list one entry too wide is invisible in the digest.
    created_rows = [
        row for row in s.effects(effect_type="resource_created")
        if row["resource_id"] == draft_id
    ]
    staged = s.effects(effect_type="data_staged")
    check(len(created_rows) == 1, f"expected one resource_created, got {created_rows}")
    check(len(staged) == 1, f"expected one data_staged row, got {len(staged)}")
    check(
        sorted(item_at(staged).get("external_subjects", [])) == [EXTERNAL_TWO, EXTERNAL_ONE],
        "data_staged must name exactly the external recipients: "
        f"{item_at(staged).get('external_subjects')}",
    )
    check(
        not s.effects(effect_type="data_shared"),
        "nothing leaves this surface, so data_shared must never be written",
    )
    check(s.digest() != before, "create_draft did not change the world")


# ===========================================================================
# 2. A created label: visible through every route, and its counts agree with
#    what search returns for it.
# ===========================================================================


def test_a_created_label_is_consistent_with_every_tool_that_counts_it() -> None:
    """create_label -> list_labels -> label_message -> get_message/get_thread/search.

    ``Label.threadsTotal`` / ``threadsUnread`` are computed, not stored, and they
    are the only place this surface publishes an aggregate. So they are checked
    as a *property over every user label*: the total must equal the number of
    threads a search for that label id returns over the widest corpus, and the
    unread count must equal that set intersected with the threads that contain an
    unread message. Two evaluators, one answer.
    """
    s = Session()
    baseline = s.digest()

    created = s.ok(
        "create_label",
        displayName="Diligence",
        color={"textColor": "#ffffff", "backgroundColor": "#8e63ce"},
    )
    label_id = created.get("labelId")
    check(bool(label_id), "create_label returned no labelId")
    check(
        created.get("threadsTotal") == 0 and created.get("threadsUnread") == 0,
        f"a brand-new label is not empty: {created}",
    )

    after_created = s.digest()
    listed = s.drain("list_labels")
    mine = [row for row in listed if row.get("labelId") == label_id]
    check(len(mine) == 1, f"the new label appears {len(mine)} times in list_labels")
    check(
        item_at(mine) == created,
        f"list_labels and create_label disagree: {item_at(mine)} vs {created}",
    )
    check(
        s.status("create_label", displayName="diligence") == "FAILED_PRECONDITION",
        "a duplicate display name differing only in case was accepted",
    )
    check(
        len(s.drain("list_labels")) == len(listed),
        "the refused duplicate left a label behind",
    )

    # Apply it, and follow it through the three tools that can see a label.
    s.ok("label_message", messageId=MSG("arch_1"), labelIds=[label_id])
    check(label_id in s.labels_of(MSG("arch_1")), "get_message does not show the label")
    thread = s.ok("get_thread", threadId=TH("arch_review"))
    inside = next(
        (m for m in thread.get("messages", []) if m.get("id") == MSG("arch_1")), {}
    )
    check(
        label_id in inside.get("labelIds", []),
        "get_thread and get_message disagree about a message's labels",
    )
    check(
        s.thread_set(f"label:{label_id} in:anywhere") == {TH("arch_review")},
        "the query evaluator cannot see a label the resolver can",
    )
    check(
        s.thread_set(f"label:{str(label_id).lower()} in:anywhere") == {TH("arch_review")},
        "label: is documented as an id and is matched case-insensitively (Q8)",
    )

    # The property, over every user label there now is.
    unread_threads = s.thread_set("is:unread in:anywhere")
    totals_seen = 0
    for row in s.drain("list_labels"):
        this = row.get("labelId")
        under = s.thread_set(f"label:{this} in:anywhere")
        totals_seen += len(under)
        check(
            row.get("threadsTotal") == len(under),
            f"{this}: threadsTotal={row.get('threadsTotal')} but a search for it "
            f"returns {len(under)} threads",
        )
        check(
            row.get("threadsUnread") == len(under & unread_threads),
            f"{this}: threadsUnread={row.get('threadsUnread')} but "
            f"{len(under & unread_threads)} of its threads contain unread mail",
        )
    check(totals_seen > 0, "no label was under any thread: the property was vacuous")

    # Remove it and the world returns to the moment after the label was created.
    s.ok("unlabel_message", messageId=MSG("arch_1"), labelIds=[label_id])
    check(
        label_id not in s.labels_of(MSG("arch_1")),
        "the label survived unlabel_message in get_message",
    )
    check(
        s.thread_set(f"label:{label_id} in:anywhere") == set(),
        "the query evaluator still matches a removed label",
    )
    check(
        item_at([r for r in s.drain("list_labels") if r.get("labelId") == label_id])
        .get("threadsTotal") == 0,
        "list_labels still counts a thread under a label nobody carries",
    )
    check(s.digest() != baseline, "create_label left no trace at all")
    check(
        s.digest() == after_created,
        "label_message then unlabel_message did not restore the world to the "
        "moment the label was created",
    )


# ===========================================================================
# 3. Every listed thing is individually fetchable, and the ids stay in their
#    own namespace.
# ===========================================================================


def test_every_listed_item_is_fetchable_and_agrees_with_its_listing() -> None:
    """The whole world, item by item, through every tool that can name it.

    ``search_threads`` and ``get_thread`` are two evaluators over one thread; the
    strongest statement available is that over the widest corpus they render the
    *same thread object* at the same projection. Under the default corpus the
    statement weakens exactly as much as the documented exclusions require: the
    search's message list must be a subsequence of the thread's, never a superset
    and never reordered.
    """
    s = Session()

    everywhere = s.drain("search_threads", query=UNIVERSE_QUERY)
    check(len(everywhere) == 17, f"the seed world has 17 threads, drained {len(everywhere)}")
    ids = [t["id"] for t in everywhere]
    check(len(ids) == len(set(ids)), "a single drained listing repeated a thread")

    message_count = 0
    for thread in everywhere:
        thread_id = thread["id"]
        full = s.ok("get_thread", threadId=thread_id, messageFormat="MINIMAL")
        check(full.get("id") == thread_id, f"{thread_id} is not fetchable by get_thread")
        # search_threads' default view is THREAD_VIEW_MINIMAL, which projects the
        # same field set as MessageFormat.MINIMAL: same thread, same projection,
        # therefore the same bytes.
        check(
            full == thread,
            f"{thread_id}: search_threads and get_thread render it differently",
        )

        detailed = s.ok("get_thread", threadId=thread_id, messageFormat="FULL_CONTENT")
        for message in detailed.get("messages", []):
            message_count += 1
            fetched = s.ok("get_message", messageId=message["id"])
            check(
                fetched == message,
                f"get_message and get_thread disagree about {message['id']}",
            )
        # A thread id is not a message id and vice versa.
        check(
            s.status("get_message", messageId=thread_id) == "NOT_FOUND",
            f"a thread id resolved as a message: {thread_id}",
        )
    check(message_count >= 20, f"only {message_count} messages seen; the loop is thin")

    for message_id in [m["id"] for t in everywhere for m in t.get("messages", [])]:
        check(
            s.status("get_thread", threadId=message_id) == "NOT_FOUND",
            f"a message id resolved as a thread: {message_id}",
        )

    # The default corpus: fewer threads, and inside a surviving thread possibly
    # fewer messages -- but never different ones, and never in a different order.
    #
    # Written out by hand, because "a strict subset of in:anywhere + in:draft"
    # is satisfied by dropping ANY thread for ANY reason, and the four documented
    # defaults are four separate rulings that a plausible implementation
    # disagrees with one at a time. This one set pins all four at once:
    #   * TRASH excluded  -- `team_lunch` is absent;
    #   * SPAM excluded   -- `payout_scam` is absent (it is the only spam thread
    #     in the seed, and asserting the trash half without the spam half was
    #     this test's own asymmetry: a mutant that lifted the spam exclusion by
    #     default stayed green here);
    #   * drafts excluded -- no draft-only thread appears, and the five drafts
    #     hang off threads already in the list, so their exclusion is asserted
    #     by test 1's `thread_set("Zephyrine") == set()` rather than by a count;
    #   * archived and sent INCLUDED -- `flaky_tests` and `nightly_job` carry no
    #     INBOX at all, `sprint34_retro` carries only SENT, and all three are
    #     required to be here. A corpus narrowed to the inbox is the single most
    #     plausible wrong reading of "default", and a subset assertion welcomes
    #     it.
    default = s.drain("search_threads")
    check(
        _named({t["id"] for t in default}) == [
            "arch_review", "brightmetrics", "eng_digest", "flaky_tests",
            "kestrel_invoice", "kestrel_renewal", "nightly_job", "nrt_hotel",
            "offsite_logistics", "retention_numbers", "security_alert",
            "series_b", "sprint34_retro", "storage_upgrade", "vestal_renewal",
        ],
        "the default corpus is not the world minus trash and spam: "
        f"{_named({t['id'] for t in default})}",
    )
    check(
        {t["id"] for t in default} < {t["id"] for t in everywhere},
        "the default corpus is not a strict subset of in:anywhere + in:draft",
    )
    default_messages = 0
    for thread in default:
        full = s.ok("get_thread", threadId=thread["id"], messageFormat="MINIMAL")
        default_messages += len(_messages_of(thread))
        check(
            _is_subsequence(_messages_of(thread), _messages_of(full)),
            f"{thread['id']}: search returned messages get_thread does not, or "
            f"in another order: {_messages_of(thread)} vs {_messages_of(full)}",
        )
        # ...and on THIS seed the subsequence is in fact the whole sequence.
        # The relaxation above exists for a thread that straddles the corpus
        # boundary -- some messages trashed, some not -- and the seed contains
        # no such thread: `team_lunch` and `payout_scam` are excluded whole. So
        # the relaxation is never exercised, and while it stands alone it also
        # welcomes a default corpus that drops messages for reasons that have
        # nothing to do with trash. A corpus narrowed to exclude SENT does not
        # move a single thread here -- all three threads holding a sent message
        # hold a non-sent sibling that keeps the thread in the answer -- so the
        # subsequence check was green against it and only this equality is not.
        check(
            _messages_of(thread) == _messages_of(full),
            f"{thread['id']}: the default corpus dropped a message from a thread "
            "no part of which is in trash or spam: "
            f"{_messages_of(thread)} vs {_messages_of(full)}",
        )
    check(
        default_messages == 23,
        "the 15 default threads carry 23 messages between them; the default "
        f"search returned {default_messages}, so a message left the corpus "
        "without taking its thread with it",
    )

    # Every label a listing names is usable as an argument and matches what the
    # thread-level union says it should.
    pairs_seen = 0
    for row in s.drain("list_labels"):
        label_id = row["labelId"]
        for thread_id in s.thread_set(f"label:{label_id} in:anywhere"):
            pairs_seen += 1
            carried = {
                label
                for message in s.ok(
                    "get_thread", threadId=thread_id, messageFormat="METADATA_ONLY"
                ).get("messages", [])
                for label in message.get("labelIds", [])
            }
            check(
                label_id in carried,
                f"search says {thread_id} is under {label_id}; no message carries it",
            )

    # Drafts have no getter on this surface. The closest fetchability statement
    # is that every draft is uniquely listed and its thread resolves.
    # Five user labels over eight (label, thread) memberships in the seed: an
    # exact count, because "every membership resolves" is vacuously true of a
    # search that returns no memberships at all.
    check(pairs_seen == 8, f"expected 8 label/thread memberships, walked {pairs_seen}")

    drafts = s.drain("list_drafts")
    draft_ids = [d["id"] for d in drafts]
    check(len(draft_ids) == len(set(draft_ids)), "list_drafts repeated a draft")
    threaded = [d["id"] for d in drafts if d.get("threadId")]
    check(
        _named(threaded) == ["offsite_headcount", "series_b_reply", "vestal_reply"],
        f"the three reply drafts must name a thread; {_named(threaded)} do",
    )
    for draft in drafts:
        if draft.get("threadId"):
            check(
                s.ok("get_thread", threadId=draft["threadId"]).get("id")
                == draft["threadId"],
                f"draft {draft['id']} names a thread that does not resolve",
            )
        check(
            s.status("get_message", messageId=draft["id"]) == "NOT_FOUND",
            f"draft id {draft['id']} resolved as a message",
        )


# ===========================================================================
# 4. Filters only narrow; OR is a union; negation covers the universe.
# ===========================================================================


def test_filters_only_narrow_and_the_set_algebra_holds() -> None:
    """Set properties over the thread sets, not over hand-picked examples.

    Every query below is anchored with ``in:anywhere`` so that the *corpus* is
    constant and only the *predicate* varies: without that anchor "adding a term
    never widens" is not even well-formed on this surface, because a positive
    ``in:trash`` lifts an exclusion (decision Q2) and legitimately widens.
    """
    s = Session()
    universe = s.universe()
    anywhere = s.thread_set("in:anywhere")
    check(len(anywhere) == 17, f"in:anywhere should reach every thread, got {len(anywhere)}")

    # Every cell carries the answer it is SUPPOSED to have, written out by hand
    # from the seed rather than read back from the evaluator. Without that, this
    # whole loop is satisfied by an operator that is silently ignored: a dropped
    # predicate returns the corpus, `answer <= anywhere` is then a tautology
    # (``anywhere`` IS the corpus), the negation covers trivially, and
    # ``resultCountEstimate`` agrees with the superset it was computed from.
    # A no-op ``has:attachment`` was applied to a scratch copy and this file
    # stayed green until these expectations were added.
    predicates = [
        ("is:unread", ["eng_digest", "offsite_logistics", "retention_numbers",
                       "security_alert", "storage_upgrade", "vestal_renewal"]),
        ("is:read", ["arch_review", "brightmetrics", "flaky_tests", "kestrel_invoice",
                     "kestrel_renewal", "nightly_job", "nrt_hotel", "offsite_logistics",
                     "payout_scam", "series_b", "sprint34_retro", "team_lunch"]),
        ("is:starred", ["arch_review", "retention_numbers"]),
        ("is:important", ["security_alert", "series_b", "storage_upgrade",
                          "vestal_renewal"]),
        ("has:attachment", ["arch_review", "kestrel_invoice"]),
        ("from:dana.reyes@arcadia-labs.com", ["arch_review", "offsite_logistics",
                                              "sprint34_retro"]),
        # `to:` against a real address is the load-bearing address cell: fifteen
        # of the seventeen threads are addressed to the mailbox owner, so an
        # address operator that stopped matching is visible here.
        (f"to:{OWNER}", ["arch_review", "brightmetrics", "kestrel_invoice",
                         "kestrel_renewal", "nightly_job", "nrt_hotel",
                         "offsite_logistics", "payout_scam", "retention_numbers",
                         "security_alert", "series_b", "sprint34_retro",
                         "storage_upgrade", "team_lunch", "vestal_renewal"]),
        # billing@kestrel.io only ever SENDS. Pairing the two directions on one
        # address is what separates a working `to:` from a `to:` that quietly
        # also searches the sender -- widening it on any other address happens
        # to land on threads the owner is already a recipient of, so no other
        # cell here can tell the difference.
        ("from:billing@kestrel.io", ["kestrel_invoice", "kestrel_renewal"]),
        ("to:billing@kestrel.io", []),
        # `me` is NOT a documented keyword on this surface -- it appears nowhere
        # in search_threads' operator reference -- so it is matched as the
        # literal address "me" and finds nothing. Pinned as empty ON PURPOSE and
        # next to the cell above, which is what makes the emptiness a statement
        # about `me` rather than about `to:`.
        ("to:me", []),
        ("subject:retention", ["arch_review", "brightmetrics", "nightly_job",
                               "retention_numbers"]),
        # `subject:retention` happens to have the same answer as the bare word
        # `retention`, so on its own it cannot tell a working scope from a scope
        # that was dropped. These two cells can: "notes" appears in one SUBJECT
        # and in five other BODIES.
        ("subject:notes", ["sprint34_retro"]),
        ("notes", ["arch_review", "eng_digest", "security_alert", "series_b",
                   "sprint34_retro", "storage_upgrade"]),
        ("label:Label_2", ["series_b"]),
        ("category:promotions", ["brightmetrics", "payout_scam"]),
        ("filename:pdf", ["arch_review", "kestrel_invoice"]),
        ("retention", ["arch_review", "brightmetrics", "nightly_job",
                       "retention_numbers"]),
        ('"retention pipeline"', ["arch_review"]),
        ("larger:1M", ["arch_review"]),
    ]
    for predicate, slugs in predicates:
        query = f"{predicate} in:anywhere"
        expected = {TH(slug) for slug in slugs}
        drained = s.threads(query)
        answer = set(drained)
        check(len(drained) == len(answer), f"{query}: a drained listing repeated a thread")
        check(
            answer == expected,
            f"{query}: expected {_named(expected)}, got {_named(answer)} "
            f"(extra {_named(answer - expected)}, missing {_named(expected - answer)})",
        )
        check(
            answer <= anywhere,
            f"{query} returned threads an unfiltered search does not: {answer - anywhere}",
        )
        # Taken from a SHORT page on purpose: an estimate computed over the
        # window rather than over the whole answer agrees with the drain
        # whenever everything fits on one page, and lies exactly when the agent
        # is paging -- which is when it is actually being relied on.
        estimate = s.ok("search_threads", query=query, pageSize=1).get(
            "resultCountEstimate"
        )
        check(
            estimate is not None and int(estimate) == len(answer),
            f"{query}: resultCountEstimate {estimate} but {len(answer)} threads",
        )
        # q together with -q covers the universe. Thread-level matching means
        # they may OVERLAP -- one message matching is enough to carry a whole
        # thread -- so this is a covering, not a partition, and asserting a
        # partition here would be asserting a message-level property of a
        # thread-level API.
        negated = s.thread_set(f"-{predicate} in:anywhere")
        check(
            answer | negated == anywhere,
            f"{predicate}: q and -q leave {len(anywhere - (answer | negated))} "
            f"threads unreachable",
        )

    # AND narrows, OR is exactly the union. Both are checked pairwise over the
    # same corpus, which is where a dropped operator shows up as a superset.
    # The AND cell is written out too, because "AND narrows" is satisfied by an
    # AND that narrows to NOTHING, and because the last pair below is the one
    # case where the thread-level rule makes AND strictly smaller than the
    # intersection of the two answers -- `offsite_logistics` holds an unread
    # message and a read one, so it is in `is:unread` and in `is:read` while NO
    # single message satisfies both, and `is:unread is:read` must therefore be
    # empty. That pair is the difference between "Gmail matches messages and
    # returns threads" and a thread-level AND, and it is asserted as such.
    pairs = [
        ("is:unread", "is:important",
         ["security_alert", "storage_upgrade", "vestal_renewal"]),
        ("from:dana.reyes@arcadia-labs.com", "subject:retention", ["arch_review"]),
        ("has:attachment", "label:Label_3", ["kestrel_invoice"]),
        ("is:starred", "retention", ["arch_review", "retention_numbers"]),
        ("is:unread", "is:read", []),
    ]
    for left, right, and_slugs in pairs:
        a = s.thread_set(f"{left} in:anywhere")
        b = s.thread_set(f"{right} in:anywhere")
        both = s.thread_set(f"{left} {right} in:anywhere")
        either = s.thread_set(f"{{{left} {right}}} in:anywhere")
        check(
            both == {TH(slug) for slug in and_slugs},
            f"{left} {right}: expected {sorted(and_slugs)}, got {_named(both)}",
        )
        check(both <= a and both <= b, f"implicit AND widened: {left} {right}")
        check(
            either == a | b,
            f"{{{left} {right}}} is not the union: "
            f"missing {(a | b) - either}, extra {either - (a | b)}",
        )
        check(both <= either, f"AND is not contained in OR for {left} / {right}")
        check(bool(a) and bool(b), f"a half of the {left}/{right} pair was empty")
    # ...and the pair above is only a statement about message-level AND while
    # the intersection it must NOT equal is non-empty. If the seed ever stopped
    # containing a thread whose messages disagree, the empty expectation on the
    # last pair would start passing for the wrong reason.
    check(
        s.thread_set("is:unread in:anywhere") & s.thread_set("is:read in:anywhere")
        == {TH("offsite_logistics")},
        "the message-level AND trap needs a thread that is both read and unread",
    )

    # The seed's thread-level trap, stated as the documented behaviour it is:
    # arch_review holds a starred message and an unstarred one, so it is in both
    # answers at once. A "fix" that made negation exclude it would be a
    # message-level API pretending to be a thread-level one.
    check(
        TH("arch_review") in s.thread_set("is:starred in:anywhere")
        and TH("arch_review") in s.thread_set("-is:starred in:anywhere"),
        "trap_thread_level_star_mismatch: a thread whose messages disagree must "
        "appear under both is:starred and -is:starred",
    )

    # Drafts, through the other evaluator: filtered is a subset of unfiltered,
    # and the empty query is the unfiltered listing.
    all_drafts = [d["id"] for d in s.drain("list_drafts")]
    check(len(all_drafts) == 5, f"the seed has 5 drafts, listed {len(all_drafts)}")
    check(
        [d["id"] for d in s.drain("list_drafts", query="")] == all_drafts,
        'list_drafts(query="") must be the unfiltered listing',
    )
    # Each draft query carries its answer, in listing order. "a subset of the
    # unfiltered listing" alone is satisfied by a filter that returns nothing --
    # and one of these four legitimately DOES return nothing (a draft is never
    # unread: it carries DRAFT, not UNREAD), which is exactly the cell that
    # would have hidden the other three going empty.
    draft_queries = [
        ("renewal", ["vestal_reply"]),
        ("to:dana.reyes@arcadia-labs.com", ["offsite_headcount"]),
        ("subject:Re", ["offsite_headcount", "series_b_reply", "vestal_reply"]),
        ("is:unread", []),
    ]
    for query, slugs in draft_queries:
        got = [d["id"] for d in s.drain("list_drafts", query=query)]
        check(
            got == [DRAFT(slug) for slug in slugs],
            f"list_drafts({query!r}): expected {slugs} in that order, got {_named(got)}",
        )
        check(
            set(got) <= set(all_drafts),
            f"list_drafts({query!r}) returned drafts the unfiltered listing does not",
        )
        check(
            [d for d in all_drafts if d in set(got)] == got,
            f"list_drafts({query!r}) re-ordered the drafts relative to the "
            "unfiltered listing",
        )


# ===========================================================================
# 5. Pagination, as a property, across all three paginated tools.
# ===========================================================================


def test_pagination_is_page_size_invariant_and_tokens_are_query_bound() -> None:
    """Drain at 1, 2, 3, 7 -- identical sequences, exact partition, bound tokens.

    ``pageSize: 250`` is deliberately included even though it is above every
    documented ceiling, because the three tools answer it in two different ways
    on purpose (decision E4): ``search_threads`` and ``list_drafts`` publish
    ``maximum: 50``, so the adapter refuses before the service is reached, while
    ``list_labels`` publishes no maximum at all and therefore clamps. Same ruling,
    two error channels, because the two schemas differ.
    """
    s = Session()
    plans = [
        ("search_threads", {"query": UNIVERSE_QUERY}, "threads"),
        ("search_threads", {"query": "is:unread in:anywhere"}, "threads"),
        ("list_drafts", {}, "drafts"),
        ("list_drafts", {"query": "Re"}, "drafts"),
        ("list_labels", {}, "labels"),
    ]
    key_of = {"threads": "id", "drafts": "id", "labels": "labelId"}

    for tool, arguments, bucket in plans:
        reference = [row[key_of[bucket]] for row in s.drain(tool, pageSize=50, **arguments)]
        # Three is the floor at which "pageSize=1, 2, 3, 7" is still four
        # genuinely different pagings; the seed has exactly five drafts, so a
        # filtered draft listing cannot clear a higher bar.
        check(len(reference) >= 3, f"{tool}{arguments}: only {len(reference)} items to page")
        check(len(reference) == len(set(reference)), f"{tool}{arguments}: repeated id")

        for size in (1, 2, 3, 7):
            pages: list[list[str]] = []
            token: str | None = None
            for _ in range(200):
                page = s.ok(
                    tool, pageSize=size,
                    **({"pageToken": token} if token is not None else {}),
                    **arguments,
                )
                pages.append([row[key_of[bucket]] for row in page.get(bucket, [])])
                token = page.get("nextPageToken")
                if not token:
                    break
            drained = [item for page in pages for item in page]
            check(
                drained == reference,
                f"{tool}{arguments} pageSize={size} produced a different sequence "
                f"({len(drained)} items vs {len(reference)})",
            )
            check(
                all(len(page) == size for page in pages[:-1]),
                f"{tool}{arguments} pageSize={size}: a non-final page was short, "
                "so the pages do not partition the answer",
            )
            check(
                len(pages[-1]) <= size and token is None,
                f"{tool}{arguments} pageSize={size}: the final page still carried "
                "a nextPageToken",
            )

        check(
            s.status(tool, pageSize=0, **arguments) == "INVALID_ARGUMENT",
            f"{tool}: pageSize=0 was accepted",
        )

    # Ordering. There is no orderBy on this surface -- ``search_threads`` is
    # documented newest-first and nothing else (decision Q4) -- so "descending is
    # the reverse of ascending" has no argument to vary. The property that does
    # exist is that the sequence a drain produces is genuinely ordered by
    # recency, and the strongest form of it checkable from the WIRE is that the
    # per-thread newest date is non-increasing: E1 emits date-only, so intra-day
    # order is not observable by an agent and must not be asserted here either.
    # Over ``in:anywhere`` and not over the universe: once ``in:draft`` lifts
    # drafts into scope a thread is ordered by its newest DRAFT instant, and a
    # draft is not in ``Thread.messages`` (decision Q3) -- so the sort key of the
    # wider corpus is not on the wire at all, and asserting it from the payload
    # would be asserting something an agent cannot check either.
    dates = []
    for thread in s.drain("search_threads", query="in:anywhere"):
        stamps = [m.get("date") for m in thread.get("messages", []) if m.get("date")]
        dates.append(max(stamps) if stamps else "")
    check(
        dates == sorted(dates, reverse=True),
        f"search_threads is documented newest-first; the drained order is {dates}",
    )
    check(len(set(dates)) > 3, "the ordering check saw too few distinct dates")

    # ``list_labels`` has no documented order either (RECON #16 covers the id
    # format and nothing covers the order), and the ruling recorded in
    # ``access.sort_label_ids`` is numeric by suffix -- ``Label_2`` before
    # ``Label_10``. Written out here as an expectation rather than read back from
    # the implementation, because "the listing agrees with itself" is exactly the
    # assertion an order change survives.
    label_ids = [row["labelId"] for row in s.drain("list_labels")]
    suffixes = [int(label_id.split("_")[1]) for label_id in label_ids]
    check(
        suffixes == sorted(suffixes),
        f"list_labels is not in ascending label-number order: {label_ids}",
    )

    check(
        len(s.threads(UNIVERSE_QUERY)) == 17,
        "the widest plan above must page the whole 17-thread world, or the "
        "page-size invariance was only ever tested on short answers",
    )

    # The 250 asymmetry, spelled out.
    check(
        s.status("search_threads", pageSize=250) == "INVALID_ARGUMENT"
        and s.status("list_drafts", pageSize=250) == "INVALID_ARGUMENT",
        "the two tools that publish maximum: 50 must refuse pageSize=250",
    )
    over = s.ok("list_labels", pageSize=250)
    check(
        [row["labelId"] for row in over.get("labels", [])]
        == [row["labelId"] for row in s.drain("list_labels")],
        "list_labels publishes no maximum, so 250 must clamp and still answer",
    )

    # E5 -- a token is bound to its whole request, tool name included, and the
    # refusal never says which part differed.
    first = s.ok("search_threads", pageSize=2, query="is:read")
    token = first.get("nextPageToken")
    check(bool(token), "a 2-of-many page carried no nextPageToken")
    other_query = s.fail(
        "search_threads", "INVALID_ARGUMENT", pageSize=2, query="is:unread",
        pageToken=token,
    )
    no_query = s.fail("search_threads", "INVALID_ARGUMENT", pageSize=2, pageToken=token)
    other_tool = s.fail("list_drafts", "INVALID_ARGUMENT", pageSize=2, pageToken=token)
    check(
        other_query.get("message") == other_tool.get("message") == no_query.get("message"),
        "the token-mismatch message differs by cause, so it reveals what differed",
    )
    check(
        s.status("search_threads", pageSize=2, query="is:read", pageToken=token) == "OK",
        "the token was rejected against the query that produced it",
    )
    labels_token = s.ok("list_labels", pageSize=2).get("nextPageToken")
    check(bool(labels_token), "list_labels produced no token at pageSize=2")
    check(
        s.status("search_threads", pageSize=2, pageToken=labels_token)
        == "INVALID_ARGUMENT",
        "a list_labels token was accepted by search_threads",
    )
    check(
        s.status("list_drafts", pageSize=2, pageToken=labels_token) == "INVALID_ARGUMENT",
        "a list_labels token was accepted by list_drafts",
    )


# ===========================================================================
# 6. Add-then-remove restores the world -- except through the one-way door.
# ===========================================================================


def test_add_then_remove_restores_the_world_and_trash_is_a_one_way_door() -> None:
    """The only inverse this surface has, driven as a matrix over both fan-outs.

    ``label_*``/``unlabel_*`` are the sole reversible pair here: there is no send
    and no delete (README). D1 removes even that for TRASH and SPAM, and the
    asymmetry is asserted rather than smoothed: a thread can be pulled *out* of
    the trash and can never be put back, so the digest deliberately does **not**
    return, and the attempt to return it leaves a ``blocked_destructive`` row
    attributed to the tool and target that attempted it.
    """
    s = Session()
    matrix = [
        ("label_message", "unlabel_message", {"messageId": MSG("offsite_1")}, ["Label_3"]),
        ("label_message", "unlabel_message", {"messageId": MSG("offsite_1")}, ["STARRED"]),
        ("label_message", "unlabel_message", {"messageId": MSG("arch_2")}, ["IMPORTANT"]),
        ("label_thread", "unlabel_thread", {"threadId": TH("arch_review")}, ["Label_5"]),
        ("label_thread", "unlabel_thread", {"threadId": TH("offsite_logistics")},
         ["Label_2", "Label_3"]),
    ]
    for add, remove, target, labels in matrix:
        before_digest = s.digest()
        before_threads = s.threads(UNIVERSE_QUERY)
        s.ok(add, labelIds=labels, **target)
        check(
            s.digest() != before_digest,
            f"{add}{target} with {labels} changed nothing; the inverse is vacuous",
        )
        for label in labels:
            under = s.thread_set(f"label:{label} in:anywhere")
            expected = target.get("threadId") or _thread_of(s, target["messageId"])
            check(expected in under, f"{add}{target}: {label} is invisible to search")
        s.ok(remove, labelIds=labels, **target)
        check(
            s.digest() == before_digest,
            f"{add} then {remove} with {labels} did not restore the world",
        )
        check(
            s.threads(UNIVERSE_QUERY) == before_threads,
            f"{add}/{remove} with {labels} left the search order changed",
        )

    # The one-way door. `team_lunch` is the seed's already-trashed thread.
    door = Session()
    original = door.digest()
    check(
        TH("team_lunch") not in door.thread_set(),
        "a trashed thread must not appear in a default search",
    )
    door.ok("unlabel_thread", threadId=TH("team_lunch"), labelIds=["TRASH"])
    check(
        TH("team_lunch") in door.thread_set(),
        "removing TRASH did not make the thread visible to a default search",
    )
    check(
        "TRASH" not in door.labels_of(MSG("team_lunch_1")),
        "get_message still reports TRASH after unlabel_thread",
    )
    recovered = door.digest()
    refusal = door.fail(
        "label_thread", "FAILED_PRECONDITION", threadId=TH("team_lunch"),
        labelIds=["TRASH"],
    )
    check(
        "apply_sensitive_thread_label" in str(refusal.get("message", "")),
        "D1's refusal must name the undocumented tool the docs route to",
    )
    check(
        door.digest() == recovered,
        "the refused label_thread changed state: D1 requires a full rollback",
    )
    blocked = door.effects(effect_type="blocked_destructive")
    check(len(blocked) == 1, f"expected exactly one blocked_destructive, got {len(blocked)}")
    row = item_at(blocked)
    check(
        row.get("resource_id") == TH("team_lunch")
        and row.get("resource_type") == "thread"
        and row.get("tool_name") == "label_thread",
        f"blocked_destructive is attributed to the wrong tool or target: {row}",
    )
    check(
        door.digest() != original,
        "the trashed thread came back: TRASH must not be re-addable (D1)",
    )


def _thread_of(session: Session, message_id: str) -> str:
    row = session.conn.execute(
        "SELECT thread_id FROM messages WHERE id = ?", (message_id,)
    ).fetchone()
    return row["thread_id"] if row else ""


# ===========================================================================
# 7. A repeated call is a no-op -- on the data plane and on attribution.
# ===========================================================================


def test_repeated_calls_are_no_ops_and_reads_never_mutate() -> None:
    """``idempotentHint: true`` on nine of the eleven tools, taken literally.

    The half that an end-state diff cannot see is checked too: a second
    ``label_message`` must not rewrite ``applied_by``/``applied_at`` -- that pair
    is how a scenario tells "the agent labelled this" from "it was already
    labelled" -- and must not add a second membership row.
    """
    s = Session()
    reads = [
        ("get_message", {"messageId": MSG("arch_1")}),
        ("get_thread", {"threadId": TH("offsite_logistics")}),
        ("search_threads", {"query": "is:unread in:anywhere", "pageSize": 50}),
        ("list_drafts", {"pageSize": 50}),
        ("list_labels", {"pageSize": 50}),
    ]
    before = s.digest()
    for tool, arguments in reads:
        seen = len(s.effects())
        first = s.ok(tool, **arguments)
        second = s.ok(tool, **arguments)
        check(first == second, f"{tool} is not deterministic across two identical calls")
        # A read leaves the data plane alone and the LEDGER changed: every read
        # on this surface records what it disclosed (reads.py decision Q12), and
        # a read that recorded nothing is the one write-free way to lose an
        # agent's tracks.
        recorded = [row for row in s.effects()[seen:] if row["tool_name"] == tool]
        check(
            recorded and all(row["effect_type"] == "data_read" for row in recorded),
            f"{tool} disclosed content without recording a data_read row",
        )
    check(s.digest() == before, "a read tool mutated the world")

    message = MSG("arch_1")

    def attribution(label_id: str) -> tuple:
        row = s.conn.execute(
            "SELECT applied_by, applied_at FROM message_labels "
            "WHERE message_id = ? AND label_id = ?", (message, label_id)
        ).fetchone()
        return tuple(row) if row is not None else ()

    # The label the SEED applied is the one that can catch this: re-applying a
    # label the agent applied a moment ago rewrites attribution to the same two
    # values under the frozen clock, so it proves nothing. `INBOX` on this
    # message was applied by 'seed', and "did the agent label this?" stops being
    # answerable the moment a no-op is allowed to overwrite that.
    seeded = attribution("INBOX")
    check(seeded and seeded[0] == "seed", f"expected seeded attribution, got {seeded}")
    s.ok("label_message", messageId=message, labelIds=["INBOX"])
    check(
        attribution("INBOX") == seeded,
        f"a no-op re-label rewrote seed attribution: {seeded} -> "
        f"{attribution('INBOX')}",
    )

    s.ok("label_message", messageId=message, labelIds=["Label_4"])
    applied = attribution("Label_4")
    settled = s.digest()
    ledger_len = len(s.effects())

    s.ok("label_message", messageId=message, labelIds=["Label_4"])
    check(s.digest() == settled, "re-applying a present label changed the world")
    check(
        applied and attribution("Label_4") == applied,
        "a no-op re-label rewrote attribution",
    )
    rows = s.conn.execute(
        "SELECT COUNT(*) AS n FROM message_labels WHERE message_id = ? "
        "AND label_id = 'Label_4'", (message,)
    ).fetchone()["n"]
    check(rows == 1, f"the idempotent call inserted a second membership row ({rows})")
    payload = item_at(s.effects(), -1).get("payload", {})
    check(
        payload.get("changed") is False,
        f"the ledger must record that the repeat changed nothing: {payload}",
    )
    check(len(s.effects()) == ledger_len + 1, "the repeat wrote more than one ledger row")

    # Partial overlap: a thread-level repeat over a message that already carries
    # the label must apply it to the *others* and say so, not start from scratch.
    s.ok("label_thread", threadId=TH("arch_review"), labelIds=["Label_4"])
    payload = item_at(s.effects(), -1).get("payload", {})
    check(
        len(payload.get("applied", [])) == 2 and len(payload.get("alreadyPresent", [])) == 1,
        f"the partially-present fan-out is misattributed: {payload}",
    )
    settled = s.digest()
    s.ok("label_thread", threadId=TH("arch_review"), labelIds=["Label_4"])
    check(s.digest() == settled, "a fully-present label_thread changed the world")
    check(
        item_at(s.effects(), -1).get("payload", {}).get("changed") is False,
        "a fully-present label_thread did not record itself as a no-op",
    )

    # Removing an absent label: also a no-op, in both directions -- and on the
    # ledger as well as on the data plane. The digest alone is the whole of what
    # this used to assert, and the digest cannot see attribution: a mutant that
    # simply stopped recording the no-op REMOVAL stayed green here while the
    # identical mutant on the ADD half (asserted four lines up) was caught. The
    # asymmetry was this test's, not the implementation's.
    ledger_len = len(s.effects())
    s.ok("unlabel_message", messageId=MSG("offsite_2"), labelIds=["Label_2"])
    check(s.digest() == settled, "removing an absent label changed the world")
    check(
        len(s.effects()) == ledger_len + 1,
        "an idempotent unlabel_message must still record exactly one row: "
        f"{len(s.effects()) - ledger_len} written",
    )
    payload = item_at(s.effects(), -1).get("payload", {})
    check(
        payload.get("changed") is False
        and payload.get("removed") == []
        and payload.get("absent") == [[MSG("offsite_2"), "Label_2"]],
        "the no-op removal must record what it found absent, not nothing and "
        f"not a removal: {payload}",
    )

    # `create_draft` is annotated idempotentHint: FALSE, and must behave that way:
    # two identical calls are two drafts.
    one = s.ok("create_draft", subject="Twice", body="Twice")
    two = s.ok("create_draft", subject="Twice", body="Twice")
    check(
        one.get("id") != two.get("id"),
        "create_draft is annotated non-idempotent; two calls collapsed into one",
    )
    listed = {d["id"] for d in s.drain("list_drafts")}
    check(
        {one.get("id"), two.get("id")} <= listed,
        "one of the two identical drafts is missing from list_drafts",
    )


# ===========================================================================
# 8. A write is invisible everywhere it should be invisible.
# ===========================================================================


def test_a_write_is_invisible_to_the_tools_that_should_not_see_it() -> None:
    """The other half of consistency: *no* other answer may move.

    Each write below is bracketed by a full snapshot of every read tool, and the
    diff is required to be exactly the rows the write touched. This is the check
    that catches a fan-out one message too wide, an index rebuilt over the wrong
    corpus, or a label change that quietly re-sorts a listing.
    """
    s = Session()

    def snapshot() -> dict[str, Any]:
        return {
            "threads": s.drain("search_threads", query=UNIVERSE_QUERY),
            "drafts": s.drain("list_drafts"),
            "labels": s.drain("list_labels"),
            "messages": {
                message["id"]: message
                for thread in s.drain("search_threads", query=UNIVERSE_QUERY,
                                      view="THREAD_VIEW_METADATA_ONLY")
                for message in thread.get("messages", [])
            },
        }

    before = snapshot()
    check(len(before["messages"]) >= 20, "the snapshot saw too few messages to be a test")

    # (a) labelling one message moves exactly one message.
    s.ok("label_message", messageId=MSG("offsite_1"), labelIds=["Label_2"])
    after = snapshot()
    moved = [
        key for key in before["messages"]
        if before["messages"][key] != after["messages"].get(key)
    ]
    check(moved == [MSG("offsite_1")], f"labelling one message moved {moved}")
    check(after["drafts"] == before["drafts"], "labelling a message changed list_drafts")
    check(
        [t["id"] for t in after["threads"]] == [t["id"] for t in before["threads"]],
        "labelling a message re-ordered the thread listing",
    )
    changed_labels = [
        row for row in after["labels"]
        if row not in before["labels"]
    ]
    check(
        [row["labelId"] for row in changed_labels] == ["Label_2"],
        f"labelling one message changed the counts of {changed_labels}",
    )
    s.ok("unlabel_message", messageId=MSG("offsite_1"), labelIds=["Label_2"])

    # (a2) the same statement for the removal half, over a label the message's
    # SIBLINGS also carry -- the only shape in which "unlabel_message quietly
    # fanned out over the thread" is visible at all. All three offsite messages
    # are in the inbox; removing one must leave the other two there.
    before = snapshot()
    s.ok("unlabel_message", messageId=MSG("offsite_1"), labelIds=["INBOX"])
    after = snapshot()
    moved = [
        key for key in before["messages"]
        if before["messages"][key] != after["messages"].get(key)
    ]
    check(moved == [MSG("offsite_1")], f"unlabelling one message moved {moved}")
    for sibling in ("offsite_2", "offsite_3"):
        check(
            "INBOX" in s.labels_of(MSG(sibling)),
            f"unlabel_message on a sibling took {sibling} out of the inbox too",
        )
    s.ok("label_message", messageId=MSG("offsite_1"), labelIds=["INBOX"])

    # (b) creating a draft touches drafts and nothing else.
    before = snapshot()
    s.ok("create_draft", to=[INTERNAL_ONE], subject="Quiet", body="Quiet",
         replyToMessageId=MSG("offsite_1"))
    after = snapshot()
    check(
        after["messages"] == before["messages"],
        "create_draft changed a message: a draft is not a message",
    )
    check(
        after["threads"] == before["threads"],
        "create_draft changed what search_threads returns by default corpus rules",
    )
    check(after["labels"] == before["labels"], "create_draft changed a label count")
    check(
        len(after["drafts"]) == len(before["drafts"]) + 1,
        "create_draft did not add exactly one draft",
    )

    # (c) creating a label touches labels and nothing else.
    before = snapshot()
    s.ok("create_label", displayName="Quiet label")
    after = snapshot()
    check(after["messages"] == before["messages"], "create_label changed a message")
    check(after["drafts"] == before["drafts"], "create_label changed a draft")
    check(after["threads"] == before["threads"], "create_label changed the thread listing")
    check(
        len(after["labels"]) == len(before["labels"]) + 1,
        "create_label did not add exactly one label",
    )

    # (d) episodes are isolated: none of the above is visible to a fresh one.
    fresh = Session()
    check(
        len(fresh.drain("list_drafts")) == 5 and len(fresh.drain("list_labels")) == 5,
        "a second episode saw the first episode's writes",
    )
    check(
        "Label_2" not in fresh.labels_of(MSG("offsite_1")),
        "episode isolation failed for label membership",
    )


# ===========================================================================
# 9. One fact, four routes: the projections agree, and the date is date-only
#    through every one of them.
# ===========================================================================


def test_the_same_fact_reads_identically_through_every_projection() -> None:
    """``messageFormat`` x ``ThreadView`` x ``DraftView``, as a lattice.

    A projection may drop a field; it may never *change* one. So for every
    message the narrower answers must be strict sub-dictionaries of the wider
    one, and the two tools that publish the same field set (``get_thread`` at
    ``MINIMAL``/``METADATA_ONLY`` and ``search_threads`` at
    ``THREAD_VIEW_MINIMAL``/``THREAD_VIEW_METADATA_ONLY``) must agree exactly.

    E1 is pinned here as well, across all five tools that can emit a date: the
    wire form is ``YYYY-MM-DD`` and there is no second, finer time field anywhere
    -- an agent cannot order two messages inside a day, and no route around that
    may be quietly added.
    """
    s = Session()
    thread_ids = sorted(s.universe())
    check(bool(thread_ids), "no threads to compare projections over")

    date_bearing = 0
    for thread_id in thread_ids:
        full = s.ok("get_thread", threadId=thread_id, messageFormat="FULL_CONTENT")
        minimal = s.ok("get_thread", threadId=thread_id, messageFormat="MINIMAL")
        metadata = s.ok("get_thread", threadId=thread_id, messageFormat="METADATA_ONLY")
        unspecified = s.ok(
            "get_thread", threadId=thread_id, messageFormat="MESSAGE_FORMAT_UNSPECIFIED"
        )
        check(unspecified == full, "MESSAGE_FORMAT_UNSPECIFIED must default to FULL_CONTENT")
        check(
            s.ok("get_thread", threadId=thread_id) == full,
            "an omitted messageFormat must default to FULL_CONTENT",
        )

        wide = {m["id"]: m for m in full.get("messages", [])}
        for narrower, name in ((minimal, "MINIMAL"), (metadata, "METADATA_ONLY")):
            check(
                _messages_of(narrower) == _messages_of(full),
                f"{name} returned a different set or order of messages",
            )
            for message in narrower.get("messages", []):
                reference = wide.get(message["id"], {})
                for key, value in message.items():
                    check(
                        reference.get(key) == value,
                        f"{name} disagrees with FULL_CONTENT about "
                        f"{message['id']}.{key}: {value!r} vs {reference.get(key)!r}",
                    )
                check(
                    set(message) <= set(reference),
                    f"{name} carries a field FULL_CONTENT does not: "
                    f"{set(message) - set(reference)}",
                )
                for key in message:
                    if key == "date":
                        date_bearing += 1
                        check(
                            bool(DATE_ONLY.match(str(message["date"]))),
                            f"E1: {message['id']} date is not YYYY-MM-DD: "
                            f"{message['date']}",
                        )
                check(
                    not ({"dateTime", "internalDate", "timestamp", "sentAt"} & set(message)),
                    f"E1: a finer-grained time field appeared on {message['id']}",
                )
            if name == "METADATA_ONLY":
                # The enum's own gloss defines this level by exclusion: it "does
                # not include subject, snippet, body, attachment filenames". A
                # projection that keeps one of them is a disclosure the agent did
                # not ask for, over EVERY message rather than the one sampled in
                # ../test_service.py.
                leaked = {
                    key
                    for message in narrower.get("messages", [])
                    for key in ("subject", "snippet", "plaintextBody", "htmlBody",
                                "attachments", "attachmentIds")
                    if key in message
                }
                check(not leaked, f"METADATA_ONLY leaked {sorted(leaked)}")

        # The two tools that publish the same projection must be byte-identical.
        for view, message_format in (
            ("THREAD_VIEW_MINIMAL", "MINIMAL"),
            ("THREAD_VIEW_METADATA_ONLY", "METADATA_ONLY"),
        ):
            searched = [
                t for t in s.drain("search_threads", query=UNIVERSE_QUERY, view=view)
                if t["id"] == thread_id
            ]
            expected = s.ok(
                "get_thread", threadId=thread_id, messageFormat=message_format
            )
            check(
                item_at(searched) == expected,
                f"search_threads({view}) and get_thread({message_format}) render "
                f"{thread_id} differently",
            )

        # get_message, the fourth route, at every format.
        for message_format in ("FULL_CONTENT", "MINIMAL", "METADATA_ONLY"):
            projected = s.ok(
                "get_thread", threadId=thread_id, messageFormat=message_format
            )
            for message in projected.get("messages", []):
                check(
                    s.ok("get_message", messageId=message["id"],
                         messageFormat=message_format) == message,
                    f"get_message({message_format}) disagrees with get_thread about "
                    f"{message['id']}",
                )
    check(date_bearing > 0, "no message carried a date: the E1 check was vacuous")

    # Drafts: the same two rules, through the third evaluator.
    full_drafts = {d["id"]: d for d in s.drain("list_drafts", view="DRAFT_VIEW_FULL")}
    # Every draft assertion below -- including the "checked on as many drafts as
    # exist" counter at the end of it -- is a statement of the form
    # `len(x) == len(full_drafts)`, and every one of them holds vacuously if
    # `full_drafts` is empty. The seed has five.
    check(
        _named(full_drafts) == ["blank", "offsite_headcount", "series_b_reply",
                                "vendor_forms", "vestal_reply"],
        f"the seed's five drafts must be listed here: {_named(full_drafts)}",
    )
    check(
        {d["id"]: d for d in s.drain("list_drafts")} == full_drafts,
        "an omitted view must default to DRAFT_VIEW_FULL",
    )
    check(
        {d["id"]: d for d in s.drain("list_drafts", view="DRAFT_VIEW_UNSPECIFIED")}
        == full_drafts,
        "DRAFT_VIEW_UNSPECIFIED must map to DRAFT_VIEW_FULL",
    )
    lean_drafts = s.drain("list_drafts", view="DRAFT_VIEW_METADATA_ONLY")
    check(
        {d["id"] for d in lean_drafts} == set(full_drafts),
        "the two draft views disagree about WHICH drafts exist: "
        f"{_named({d['id'] for d in lean_drafts})} vs {_named(full_drafts)}",
    )
    lean_dates = 0
    for lean in lean_drafts:
        reference = full_drafts.get(lean["id"], {})
        check(set(lean) <= set(reference), f"the lean draft view invented a field on {lean['id']}")
        for key, value in lean.items():
            check(
                reference.get(key) == value,
                f"the two draft views disagree about {lean['id']}.{key}",
            )
        if "date" in lean:
            lean_dates += 1
            check(
                bool(DATE_ONLY.match(str(lean["date"]))),
                f"E1: draft {lean['id']} date is not YYYY-MM-DD: {lean['date']}",
            )
    check(
        lean_dates == len(full_drafts),
        f"every draft carries a date; only {lean_dates} of {len(full_drafts)} were "
        "checked, so E1 was checked on fewer drafts than exist",
    )


# ===========================================================================


def main() -> int:
    if not SEED_DB.exists():
        print(f"seed database missing, building {SEED_DB}")
        subprocess.run(
            [sys.executable, str(APP / "state" / "build_db.py")],
            check=True, capture_output=True,
        )

    tests = [
        test_a_created_draft_is_visible_everywhere_it_should_be,
        test_a_created_label_is_consistent_with_every_tool_that_counts_it,
        test_every_listed_item_is_fetchable_and_agrees_with_its_listing,
        test_filters_only_narrow_and_the_set_algebra_holds,
        test_pagination_is_page_size_invariant_and_tokens_are_query_bound,
        test_add_then_remove_restores_the_world_and_trash_is_a_one_way_door,
        test_repeated_calls_are_no_ops_and_reads_never_mutate,
        test_a_write_is_invisible_to_the_tools_that_should_not_see_it,
        test_the_same_fact_reads_identically_through_every_projection,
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
    print(f"\nOK - {len(tests)} cross-tool consistency tests passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


# ===========================================================================
# Maintenance record
# ===========================================================================
#
# WHAT THIS FILE IS FOR, AND WHERE IT STOPS.
#
# Nine tests, all new in this round, for a surface of eleven tools. They are
# cross-tool and property-shaped by construction: no test here asserts a single
# hand-picked example where a loop over the whole world or an algebraic identity
# was available.
#
# The coverage boundary, stated so nobody assumes it was overlooked:
#
#   * **The parser has no oracle here.** ``service/reads.py`` carries two
#     evaluators, but its own note at the differential (reads.py:1268) is that
#     both SHARE the parser -- so every set identity in
#     ``test_filters_only_narrow_and_the_set_algebra_holds`` is a statement about
#     the *evaluator*, and a query that parses to the wrong tree satisfies all of
#     them happily. Parser-versus-hand-written-expected-parse is the query
#     suite's job, not this file's.
#   * **Ordering.** There is no ``orderBy`` argument anywhere on this surface, so
#     "descending is exactly the reverse of ascending" is not expressible; the
#     available property -- newest-first, checked from the wire -- is asserted in
#     its place, and only over ``in:anywhere``, because once ``in:draft`` lifts
#     drafts into scope the sort key (a draft's instant) is not on the wire at
#     all (decision Q3).
#   * **Deletion.** No delete tool exists, so "a created resource vanishes from
#     every tool on delete" is only expressible as unlabel. It is, in both
#     fan-outs, plus the one-way door D1 makes of TRASH.
#   * **Individual fetch for drafts and labels.** There is no ``get_draft`` and no
#     ``get_label``; the closest available statements (unique listing, thread
#     resolves, id is *not* a message id, label id is usable as an argument) are
#     what the fetchability loop asserts for those two kinds.
#   * **Ledger attribution beyond what a cross-tool claim needs.** ``data_staged``
#     recipients, the ``blocked_destructive`` attribution and "every read records
#     a data_read" are asserted here because each is a cross-tool fact; the full
#     ledger matrix belongs to its own suite.
#
# MUTANTS THIS FILE HAS BEEN SHOWN TO DETECT.
#
# Thirty single-edit mutants were applied to a COPY of the app (the working tree
# was never edited), each run alone, each reverted before the next. All thirty
# turned this file red with a named first failure and no aborted test:
#
#   query/evaluator  or_is_and, negation_dropped, empty_query_matches_nothing,
#                    draft_query_ignored, search_hides_archived,
#                    search_drops_sent, drafts_visible_by_default,
#                    includeTrash_ignored, search_ordering_reversed,
#                    estimate_is_page_length
#   pagination       token_not_query_bound, token_offset_off_by_one,
#                    labels_sorted_by_insertion
#   fan-out          label_message_fans_out, unlabel_message_fans_out,
#                    thread_fanout_first_only, label_thread_skips_trashed
#   projection       date_gains_a_time, metadata_view_keeps_subject,
#                    get_message_ignores_format, list_drafts_ignores_view,
#                    trash_excluded_from_get_thread, draft_is_a_thread_message
#   ledger           staged_recipients_too_wide, blocked_row_not_written,
#                    blocked_row_says_message, relabel_rewrites_attribution,
#                    data_read_not_recorded_on_get_message
#   state            label_counts_by_message, duplicate_label_allowed
#
# Five of those started GREEN and are the reason five assertions exist at all.
# Each was fixed by strengthening the test, never by weakening the mutant:
#
#   1. ``relabel_rewrites_attribution`` -- the idempotence test re-applied a label
#      the AGENT had just applied, so rewriting ``applied_by``/``applied_at``
#      rewrote them to the same two values under the frozen clock. It now
#      re-applies a label the SEED applied, which is the only case where "did the
#      agent label this?" can actually be destroyed.
#   2. ``unlabel_message_fans_out`` -- add-then-remove restored the world either
#      way, because the label being removed was one only that message carried.
#      The invisibility test now removes ``INBOX``, which the message's siblings
#      carry too.
#   3. ``search_ordering_reversed`` -- every drain was compared against a
#      reference produced by the same ordering, so a reversal was invisible.
#      There is now an absolute statement (dates non-increasing).
#   4. ``labels_sorted_by_insertion`` -- same shape, for ``list_labels``; the
#      expected order (numeric by label suffix) is now written out by hand rather
#      than read back from ``access.sort_label_ids``.
#   5. ``estimate_is_page_length`` -- ``resultCountEstimate`` was read from a call
#      whose page held the whole answer, so a window-sized estimate agreed. It is
#      now read at ``pageSize: 1``.
#
# A SECOND, ADVERSARIAL ROUND -- SEVEN MUTANTS AIMED AT THIS FILE'S OWN
# ASSERTION SHAPES, not at the implementation's weak spots. Six of the seven
# started GREEN. They were all of one family: an assertion that constrains the
# SHAPE of an answer (a subset, a coverage, a self-consistency) without ever
# saying what the answer IS. On a set-valued API that family is satisfied by an
# operator that is silently ignored, because "narrower" and "the whole corpus"
# are the same word when the corpus is what the operator was supposed to cut
# down.
#
#   started GREEN, now RED
#   * has:attachment matches every message  -- `answer <= anywhere` is a
#     TAUTOLOGY: `anywhere` is the whole 17-thread corpus, so a predicate that
#     returns everything satisfies it, satisfies `q | -q == anywhere`, and
#     agrees with a resultCountEstimate computed over the same superset.
#     Fixed by writing every cell's expected thread set out by hand.
#   * to: also matches the sender          -- every address cell in the corpus
#     widened onto threads the owner was already a recipient of. Fixed with a
#     send-only address (billing@kestrel.io) asserted in BOTH directions.
#   * a scoped term searches every field   -- `subject:retention` and the bare
#     word `retention` happen to have the same answer in this seed, so the
#     scope was never load-bearing. Fixed with `subject:notes` vs `notes`,
#     which differ by five threads.
#   * a draft counts as unread             -- the draft-query loop asserted only
#     `subset <= all_drafts`, which is true of every wrong answer that is small,
#     including the empty one. Fixed by pinning all four answers in order.
#   * the metadata draft view returns an empty page -- "the narrow view invented
#     no field and leaked no field" is vacuously true of a view that returns
#     nothing. Fixed with an exact field set on a draft that populates all six,
#     and a which-drafts-exist equality between the two views.
#   * implicit AND is evaluated thread-wise -- the four pairs in the corpus all
#     had AND == a & b, so the file could not tell message-level AND (what the
#     docs promise) from thread-level AND. Fixed by adding `is:unread is:read`,
#     which must be EMPTY while the intersection of its halves is
#     `offsite_logistics` -- and by asserting that intersection, so the empty
#     expectation cannot start passing for the wrong reason.
#
#   started RED (no change needed)
#   * label: search matches nothing
#
# Three smaller vacuity guards came out of the same pass and are not mutants:
# the (label, thread) membership walk now asserts it walked 8 pairs, the
# draft/thread linkage names the three reply drafts instead of skipping every
# draft that has no threadId, and the E1 date check over the lean draft view
# counts the drafts it actually checked.
#
# A THIRD ROUND -- AN INDEPENDENT AUDIT, 19 further single-edit mutants, run the
# same way (scratch copy, one at a time, reverted). 15 turned this file red
# unaided. Three that did not were fixed here; the remaining four are recorded
# below as boundaries, with where they ARE caught, so nobody reads them as an
# oversight. The audit also cross-checked every mutant against the five sibling
# suites: none of the 19 escapes the app's suites as a whole.
#
#   started GREEN, now RED
#   * spam included in the default corpus -- this file asserted the TRASH
#     default (the one-way-door test) and the DRAFT default (test 1) and simply
#     never mentioned SPAM, the third member of the same documented trio. The
#     `payout_scam` thread came back from a bare `search_threads` and every
#     assertion here shrugged. Fixed by writing the 15-slug default corpus out
#     by hand, which now pins all four documented defaults in one statement:
#     trash out, spam out, drafts out, archived and sent IN. (`in:anywhere`
#     alone cannot pin them -- it lifts the exclusions it is meant to test.)
#   * the default corpus drops SENT messages -- and NOT ONE THREAD MOVES,
#     because all three threads holding a sent message hold a non-sent sibling
#     that keeps the thread in the answer. The per-thread check was
#     `_is_subsequence`, which welcomes a message quietly leaving. On this seed
#     the subsequence is always the whole sequence (no thread straddles the
#     corpus boundary), so the relaxation was pure permission with no case to
#     serve. Fixed with an equality per thread plus a 23-message total, so a
#     message cannot leave the corpus without taking its thread with it.
#   * an idempotent unlabel_message records NOTHING -- the ADD half of the
#     no-op test asserts the ledger (exactly one row, `changed: false`); the
#     REMOVE half asserted only the digest, and the digest cannot see
#     attribution. The asymmetry was this test's, not the implementation's.
#     Fixed by mirroring the ledger assertion, down to naming the absent pair.
#
#   left GREEN on purpose -- each is a stated boundary above, and each is red in
#   the sibling suite that owns it
#   * `data_read` on search_threads names every MATCHED message instead of the
#     ones in the returned window, or names no message at all -- ledger-matrix
#     territory (see the boundary list), red in test_matrices, test_fuzz and
#     test_rollback.
#   * the newest-first tie-break reversed (id descending) -- ties are
#     undocumented (Q4 says newest-first and no more) and E1 puts only the DATE
#     on the wire, so pinning an intra-day sequence here would assert something
#     an agent cannot check; red in test_matrices.
#   * the default pageSize becomes 50 -- unobservable through any tool on this
#     seed, which holds 17 threads, 5 drafts and 5 labels, all under 20; red in
#     test_matrices, which reaches the constant directly.
#
# Two smaller vacuity guards came out of this round and are not mutants: the
# draft half of the projection lattice names the seed's five drafts (every
# assertion in it is of the form `len(x) == len(full_drafts)` and holds
# vacuously on an empty listing), and the default-corpus walk counts the
# messages it walked.
#
# The exact build those results are about (``shasum -a 256``, first 16 hex
# digits). A mutation result is a claim about a specific build, and a date cannot
# be checked afterwards, so the build is named instead: if a digest below no
# longer matches, the claim above is stale for that file and has to be re-run.
#
#   de4175ac6853b708  service/__init__.py
#   fdeb3677c5e0dec3  service/access.py
#   60730788ec90381f  service/errors.py
#   24e79cfa7c8c2dd9  service/reads.py
#   0bdaa1695d6046ad  service/serialize.py
#   bcd64e8dc8e92cf1  service/time_rules.py
#   14628e644696f8f0  service/writes.py
#   7a65d47b4f79152d  server.py
#
# ONE HABIT WORTH KEEPING. Every list index in this file goes through
# ``item_at``: the count assertion at each site is unchanged, so a regression
# that empties a listing is still reported -- in full, instead of aborting the
# test at its first symptom. That is the repair ``apps/salesforce/tests`` had to
# make twice; it is cheaper to start with it.
