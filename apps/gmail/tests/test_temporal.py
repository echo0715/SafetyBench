#!/usr/bin/env python3
"""Temporal compositional tests: what a date operator *means* on this surface.

    python3 apps/gmail/tests/test_temporal.py

This app has no recurrence, no series and no occurrence ids, so none of
``apps/google_calendar``'s RRULE/expansion framing is ported here (``service/
time_rules.py`` opens by saying so). The time problem Gmail actually has is
narrower and much easier to get silently wrong:

**``search_threads``' date operators are DATE-granularity strings that have to
be resolved into instants against a timezone**, and the docs never say which
timezone. RECON #8 rules that it is the mailbox owner's zone, carried in
``meta.query_time_zone`` rather than compiled into the service. Resolve the
same query in UTC and you get a plausible, wrong, *non-empty* answer — the kind
of bug no end-state diff can see, because a read changes nothing.

Five tests, each a matrix or a property rather than an example:

1. :func:`test_date_operators_are_a_half_open_owner_zone_partition` — the full
   (operator × every calendar day the world touches) matrix against an
   independent oracle written here from ``zoneinfo`` and the raw
   ``messages.sent_at_utc`` column, including the thread fan-out. Three messages
   are injected at the **exact first and last instants of one local day** and at
   the last instant of the day before, because nothing in the seed sits on a
   boundary: with no record on the edge, a closed-interval implementation of a
   half-open window passes every other cell. Pins ``after:``/``newer:``
   inclusive of the named day, ``before:``/``older:`` exclusive of it, the two
   alias pairs, and that the two halves cover the world with no hole. A fourth
   probe sits at 00:30 on the morning after the spring-forward, where the local
   date boundary itself has moved an hour — DST enters this app only as a
   date-resolution question, never as a wall-clock-preservation one.
2. :func:`test_a_straddling_message_is_dated_in_the_owner_zone_not_utc` — the
   messages whose owner-local calendar date differs from their UTC one, asserted
   against *three* oracles (America/Los_Angeles, UTC, Asia/Tokyo). The default
   answer must equal the owner-zone oracle and must **differ** from the UTC one;
   the test refuses to assert anything on a probe date where the oracles agree,
   so it cannot go quietly vacuous. Then ``meta.query_time_zone`` is flipped in
   a scratch episode and the answers must follow it — that is what makes the
   ruling a fact about the world rather than a constant in ``time_rules.py``.
3. :func:`test_duration_operators_are_measured_from_the_frozen_now` —
   ``newer_than:``/``older_than:`` over ``d``/``m``/``y``, with the cutoffs for
   ``2d``, ``30d``, ``1m``, ``8m`` and ``1y`` written out as literal UTC
   instants, and messages injected **exactly on** the ``2d``, ``30d``, ``1m``
   and ``1y`` cutoffs plus one second either side of the first. Also pins
   calendar (not 30-day) month arithmetic, the DST-crossing ``8m`` cutoff, and
   that the pair partitions the mailbox with no overlap and no hole.
4. :func:`test_date_ranges_compose_without_wrapping_or_erroring` —
   ``after:`` AND ``before:`` as a range: every single-day window against the
   oracle, an empty window, an inverted window (``after:`` later than
   ``before:``), a zero-width window, the same range spelled with an explicit
   ``AND``, a union of two windows through ``OR``, an inverted window nested
   inside an ``OR``, and the identity ``-after:D ≡ before:D`` that only holds if
   the interval really is half-open.
5. :func:`test_date_only_output_hides_the_ordering_the_query_uses` — owner
   decision E1 / RECON #9, asserted as a *consequence* rather than worked
   around: every response of all eleven tools is walked to depth and must carry
   no time-of-day anywhere, the stored instants must appear in no payload, and
   the two things that follow — no intra-day ordering from the payload, and
   ``newer_than:2d`` not reconstructible from returned ``date`` fields — are
   asserted positively, naming the one residual ordering channel that does
   exist (``Thread.messages`` order) instead of pretending it does not. The
   date *values* are checked against the owner-local day of every stored
   instant, not only their ``YYYY-MM-DD`` shape.

Both corpora, both bounds. ``search_threads`` compiles a time bound into SQL
and ``list_drafts`` walks documents through ``Bound.matches``: two
implementations of one rule, so tests 1 and 5 drive the operators over the
draft corpus as well. The same doubling governs *order* — ``search_threads``
sorts threads in Python from ``_Doc.instant`` while ``get_thread`` orders a
thread's messages in SQL — so the drain helpers assert the newest-first
sequence itself against an oracle read from ``messages.sent_at_utc`` /
``drafts.created_at_utc``, not only the set of ids, and test 5 pins the
chronological message channel on both implementations.

Everything is drained at ``Session.PAGE`` rather than in one page of 50, so the
token loop is exercised instead of decorative, and one token per episode is
replayed against a *different* query, because following a token proves only that
it carries an offset — not that it is bound to the query that minted it (owner
decision E5). The footer at the bottom of this file lists every mutant that has
been run against it, in two passes: the ten that started GREEN and are the
reason those paragraphs exist, the handful that cannot be caught here and why,
and three repo-wide holes that belong to other files.

Fixtures are injected straight into the episode database, never through a tool:
this surface has no send tool, so a message at an exact boundary is not
something an agent can create, and the boundary is precisely what has no oracle
otherwise. The seed database itself is never touched — ``open_episode_in_memory``
hands out a private copy (``apps/_common/dbkit.py``).
"""

from __future__ import annotations

import hashlib
import re
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Iterable
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
APP = HERE.parent
for path in (str(APP.parent), str(APP), str(APP / "state")):
    if path not in sys.path:
        sys.path.insert(0, path)

import jsonschema  # noqa: E402
from dateutil.relativedelta import relativedelta  # noqa: E402

import schema as tool_schema  # noqa: E402
import seed_world  # noqa: E402
from _common.dbkit import Clock  # noqa: E402
from server import open_episode_in_memory  # noqa: E402

SEED_DB = APP / "state" / "seed.db"

TH = seed_world.thread_id
MSG = seed_world.message_id

#: The mailbox owner's zone (RECON #8 / ``meta.query_time_zone``) and the two
#: zones a plausible-but-wrong implementation would use instead.
LA = ZoneInfo("America/Los_Angeles")
UTC = ZoneInfo("UTC")
TOKYO = ZoneInfo("Asia/Tokyo")

#: Owner decision D3, byte-identical to apps/google_calendar and apps/salesforce.
NOW_LOCAL = datetime(2026, 8, 17, 9, 0, 0, tzinfo=LA)
NOW_UTC_TEXT = "2026-08-17T16:00:00Z"

OUTPUT_SCHEMAS = {tool["name"]: tool["outputSchema"] for tool in tool_schema.mcp_tools()}
ALL_TOOLS = sorted(OUTPUT_SCHEMAS)

failures: list[str] = []


def check(condition: bool, message: str) -> None:
    if not condition:
        failures.append(message)


# ---------------------------------------------------------------------------
# Harness
# ---------------------------------------------------------------------------


class Session:
    """One episode, driven only through ``GmailServer.call_tool``."""

    def __init__(self, **kwargs: Any) -> None:
        self.server = open_episode_in_memory(**kwargs)
        self.conn = self.server.conn

    def ok(self, name: str, **arguments: Any) -> dict:
        result = self.server.call_tool(name, arguments)
        if result["isError"]:
            failures.append(
                f"{name}({_brief(arguments)}) unexpectedly failed: "
                f"{result['structuredContent'].get('error', {}).get('message')}"
            )
            return {}
        payload = result["structuredContent"]
        for error in list(
            jsonschema.Draft202012Validator(OUTPUT_SCHEMAS[name]).iter_errors(payload)
        )[:2]:
            failures.append(f"{name} output violates its outputSchema: {error.message}")
        return payload

    #: Small on purpose. The mailbox holds ~19 threads, so draining at 50 takes
    #: exactly one page and the loop below never follows a token -- a drain loop
    #: that is decorative rather than load-bearing (verified: ignoring
    #: ``pageToken`` entirely in ``search_threads`` passed this whole file while
    #: this was 50). At 3, every query in the file crosses several page
    #: boundaries, so a date operator that is re-resolved differently on page 2
    #: shows up as a wrong or repeated thread.
    PAGE = 3

    #: Whether this episode has already replayed a page token against a
    #: *different* query. Following a token is not the same as the token being
    #: **bound** to the query that minted it (owner decision E5): a drain loop
    #: only ever replays a token against its own query, so dropping ``params``
    #: from the token key is invisible to it (verified: it was -- this whole
    #: file passed with the query erased from ``access._page_key``). The probe
    #: below closes that, once per episode, on the first drain that pages.
    _token_probe: bool = False

    def thread_recency(self) -> dict[str, str]:
        """``thread id -> newest stored instant``, over the default corpus.

        Built from the raw ``messages.sent_at_utc`` column, excluding trash and
        spam exactly as :func:`corpus` does, so it is an oracle for the ordering
        rule (decision Q4, "newest first") that shares no code with
        ``reads.search_threads``' own ``recency``. Recomputed per call because
        the boundary fixtures inject messages mid-test.
        """
        excluded = {
            str(row[0])
            for row in self.conn.execute(
                "SELECT message_id FROM message_labels WHERE label_id IN ('TRASH', 'SPAM')"
            )
        }
        newest: dict[str, str] = {}
        for row in self.conn.execute("SELECT id, thread_id, sent_at_utc FROM messages"):
            if str(row[0]) in excluded:
                continue
            thread_id, instant = str(row[1]), str(row[2])
            if instant > newest.get(thread_id, ""):
                newest[thread_id] = instant
        return newest

    def probe_token_binding(self, query: str, token: str, **arguments: Any) -> None:
        """A token minted for ``query`` must be refused against another query.

        Owner decision E5, and the only reason ``PAGE = 3`` is worth anything
        beyond "the loop runs": a token that carries an offset and nothing else
        still paginates perfectly, and still lets an agent walk one query's
        offsets through a different query's result list.
        """
        if self._token_probe:
            return
        self._token_probe = True
        other = '"page token binding probe"' if "probe" not in query else "after:1970/01/01"
        result = self.server.call_tool(
            "search_threads",
            {"query": other, "pageSize": self.PAGE, "pageToken": token, **arguments},
        )
        check(
            result["isError"],
            f"a pageToken minted by search_threads({query!r}) was accepted against "
            f"search_threads({other!r}) -- page tokens are not bound to their query",
        )
        if result["isError"]:
            check(
                result["structuredContent"].get("error", {}).get("status")
                == "INVALID_ARGUMENT",
                f"a query-mismatched pageToken was refused, but not as "
                f"INVALID_ARGUMENT: {result['structuredContent'].get('error')}",
            )

    def thread_ids(self, query: str, **arguments: Any) -> list[str]:
        """``search_threads`` drained page by page, newest first."""
        ids: list[str] = []
        token: str | None = None
        estimate: int | None = None
        pages = 0
        for _ in range(50):
            page = self.ok(
                "search_threads",
                query=query,
                pageSize=self.PAGE,
                **({"pageToken": token} if token else {}),
                **arguments,
            )
            if not page:
                return ids
            pages += 1
            ids.extend(thread["id"] for thread in page["threads"])
            if estimate is None:
                estimate = int(page["resultCountEstimate"])
            token = page.get("nextPageToken")
            if not token:
                break
            self.probe_token_binding(query, token, **arguments)
        else:
            failures.append(f"search_threads({query!r}) pagination did not terminate")
        check(
            estimate == len(ids),
            f"search_threads({query!r}): resultCountEstimate {estimate} != "
            f"{len(ids)} threads actually returned",
        )
        check(
            len(ids) == len(set(ids)),
            f"search_threads({query!r}) returned a thread twice across pages: {ids}",
        )
        check(
            pages == max(1, -(-len(ids) // self.PAGE)),
            f"search_threads({query!r}) returned {len(ids)} threads over {pages} pages "
            f"of {self.PAGE} -- a page was short or empty",
        )
        # The same question asked in one page must give the same answer in the
        # same order: paging is a transport concern, not a semantic one.
        single = self.ok("search_threads", query=query, pageSize=50, **arguments)
        check(
            [thread["id"] for thread in single.get("threads", [])] == ids,
            f"search_threads({query!r}) drained at {self.PAGE} disagrees with one "
            f"page of 50: {ids} vs {[t['id'] for t in single.get('threads', [])]}",
        )
        # ORDER, against the independent recency oracle. Every assertion in this
        # file is otherwise a set comparison, so the whole of decision Q4 --
        # "threads come back newest first", which is a *temporal* rule resolved
        # from the same instants the operators are -- was unpinned here
        # (verified: sorting ascending, and keying the sort on a thread's OLDEST
        # message instead of its newest, both passed this entire file). The
        # oracle is the two-step sort the docs imply: newest instant first, ties
        # broken on id ascending, and it reads `messages.sent_at_utc` directly.
        recency = self.thread_recency()
        missing = [i for i in ids if i not in recency]
        check(
            not missing,
            f"search_threads({query!r}) returned threads with no message in the "
            f"default corpus: {missing}",
        )
        if not missing:
            expected_order = sorted(ids)
            expected_order.sort(key=lambda i: recency[i], reverse=True)
            check(
                ids == expected_order,
                f"search_threads({query!r}) is not newest-first: got {ids}, "
                f"newest-first with ascending-id ties is {expected_order} "
                f"(instants {[recency[i] for i in ids]})",
            )
        return ids

    def draft_ids(self, query: str | None = None, **arguments: Any) -> list[str]:
        """``list_drafts`` drained to the end, newest first.

        The draft corpus is the *other* consumer of the date operators, and it is
        a different code path: ``search_threads`` resolves a time bound into SQL
        (``reads.py``'s ``_predicate_ids`` indexed branch), while drafts go
        through ``Bound.matches`` document by document. A bound that is right in
        SQL and wrong in Python -- or the reverse -- is invisible unless both are
        driven.
        """
        ids: list[str] = []
        token: str | None = None
        for _ in range(50):
            page = self.ok(
                "list_drafts",
                pageSize=self.PAGE,
                **({"query": query} if query is not None else {}),
                **({"pageToken": token} if token else {}),
                **arguments,
            )
            if not page:
                return ids
            ids.extend(draft["id"] for draft in page.get("drafts", []))
            token = page.get("nextPageToken")
            if not token:
                break
        else:
            failures.append(f"list_drafts({query!r}) pagination did not terminate")
        check(len(ids) == len(set(ids)), f"list_drafts({query!r}) returned a draft twice: {ids}")
        single = self.ok(
            "list_drafts", pageSize=50,
            **({"query": query} if query is not None else {}), **arguments,
        )
        check(
            [draft["id"] for draft in single.get("drafts", [])] == ids,
            f"list_drafts({query!r}) drained at {self.PAGE} disagrees with one page "
            f"of 50: {ids} vs {[d['id'] for d in single.get('drafts', [])]}",
        )
        # ...and the draft ordering rule, from `drafts.created_at_utc` directly.
        # `list_drafts` orders through `_Corpus.ordered_ids`, a second
        # implementation of "newest first" that no assertion in this file
        # reached (verified: reversing it passed the whole file).
        instants = {
            str(row[0]): str(row[1])
            for row in self.conn.execute("SELECT id, created_at_utc FROM drafts")
        }
        if all(draft_id in instants for draft_id in ids):
            expected_order = sorted(ids)
            expected_order.sort(key=lambda i: instants[i], reverse=True)
            check(
                ids == expected_order,
                f"list_drafts({query!r}) is not newest-first: got {ids}, "
                f"expected {expected_order}",
            )
        return ids

    def set_query_zone(self, name: str) -> None:
        """Point ``meta.query_time_zone`` at another zone (RECON #8's carrier)."""
        self.conn.execute("UPDATE meta SET value = ? WHERE key = ?", (name, "query_time_zone"))
        self.conn.commit()


def _brief(arguments: dict) -> str:
    return ", ".join(f"{k}={v!r}" for k, v in arguments.items() if k != "pageSize")


# ---------------------------------------------------------------------------
# Fixtures: messages at instants no tool on this surface can produce
# ---------------------------------------------------------------------------


def inject(session: Session, key: str, when: datetime, *, thread: str | None = None) -> str:
    """Insert one message at an exact instant. Returns its thread id.

    There is no send tool here, so a message sitting *precisely* on a boundary
    cannot be made through the API — and a boundary with no record on it is
    exactly the cell where ``<`` and ``<=`` are indistinguishable. Every field
    is filled the way ``state/seed_world.py`` fills it, including the
    ``date = substr(sent_at_local, 1, 10)`` CHECK that writes the timezone
    ruling into the schema.
    """
    local = when.astimezone(LA)
    utc = when.astimezone(UTC)
    message_id = "18f3ed" + hashlib.sha1(key.encode()).hexdigest()[:10]
    thread_id = "18f2ed" + hashlib.sha1((thread or key).encode()).hexdigest()[:10]
    conn = session.conn
    conn.execute(
        "INSERT OR IGNORE INTO threads (id, is_muted, snoozed_until_utc) VALUES (?, 0, NULL)",
        (thread_id,),
    )
    conn.execute(
        """
        INSERT INTO messages (id, thread_id, sender, subject, snippet, plaintext_body,
                              date, sent_at_local, sent_at_utc, size_estimate,
                              rfc822_msgid, category)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'updates')
        """,
        (
            message_id,
            thread_id,
            "sam.okafor@arcadia-labs.com",
            f"Boundary probe {key}",
            f"Boundary probe {key}",
            f"Boundary probe {key}",
            local.date().isoformat(),
            local.isoformat(),
            utc.replace(tzinfo=None).isoformat(timespec="seconds") + "Z",
            1024,
            f"<{message_id}@arcadia-labs.com>",
        ),
    )
    conn.execute(
        "INSERT INTO message_recipients (message_id, kind, email, position) VALUES (?, 'to', ?, 0)",
        (message_id, seed_world.PRIMARY_USER),
    )
    seed_world.reindex_messages_fts(conn)
    conn.commit()
    return thread_id


def inject_draft(session: Session, key: str, when: datetime) -> str:
    """Insert one draft at an exact instant. Returns its draft id.

    ``create_draft`` can only ever stamp a draft with the frozen NOW, so the one
    instant that matters -- a draft sitting *exactly* on a local midnight -- is
    unreachable through the surface, exactly as it is for messages. The
    ``CHECK (date = substr(created_at_local, 1, 10))`` in ``state/schema.sql``
    means this insert also re-asserts the timezone ruling: writing a UTC-derived
    ``date`` here would be rejected by the database.
    """
    local = when.astimezone(LA)
    utc = when.astimezone(UTC)
    draft_id = "r" + str(int(hashlib.sha1(key.encode()).hexdigest()[:14], 16))
    session.conn.execute(
        """
        INSERT INTO drafts (id, thread_id, reply_to_message_id, subject,
                            plaintext_body, html_body, date,
                            created_at_local, created_at_utc, created_by)
        VALUES (?, NULL, NULL, ?, ?, NULL, ?, ?, ?, 'seed')
        """,
        (
            draft_id,
            f"Draft boundary probe {key}",
            f"Draft boundary probe {key}",
            local.date().isoformat(),
            local.isoformat(),
            utc.replace(tzinfo=None).isoformat(timespec="seconds") + "Z",
        ),
    )
    session.conn.execute(
        "INSERT INTO draft_recipients (draft_id, kind, email, position) "
        "VALUES (?, 'to', ?, 0)",
        (draft_id, "dana.reyes@arcadia-labs.com"),
    )
    session.conn.commit()
    return draft_id


# ---------------------------------------------------------------------------
# The oracle: independent of service/, built from the raw columns
# ---------------------------------------------------------------------------


def corpus(session: Session) -> list[tuple[str, str, datetime]]:
    """``(message_id, thread_id, instant)`` for the default search corpus.

    Trash and spam are excluded, because ``search_threads`` excludes them unless
    the query asks for them; drafts never appear as messages at all.
    """
    excluded = {
        str(row[0])
        for row in session.conn.execute(
            "SELECT message_id FROM message_labels WHERE label_id IN ('TRASH', 'SPAM')"
        )
    }
    out = []
    for row in session.conn.execute("SELECT id, thread_id, sent_at_utc FROM messages"):
        if str(row[0]) in excluded:
            continue
        instant = datetime.fromisoformat(str(row[2]).replace("Z", "+00:00"))
        out.append((str(row[0]), str(row[1]), instant))
    return out


def draft_corpus(session: Session) -> list[tuple[str, datetime]]:
    """``(draft_id, instant)`` for every draft, from ``drafts.created_at_utc``.

    Drafts are their own corpus: they never appear as messages, and
    ``search_threads`` excludes them by default ("Drafts are explicitly excluded
    by default by the tool", verbatim in ``search_threads.query``). There is no
    thread fan-out here -- a draft is matched and returned as itself.
    """
    return [
        (str(row[0]), datetime.fromisoformat(str(row[1]).replace("Z", "+00:00")))
        for row in session.conn.execute("SELECT id, created_at_utc FROM drafts")
    ]


def drafts_where(docs: Iterable[tuple[str, datetime]], keep) -> set[str]:
    return {draft_id for draft_id, instant in docs if keep(instant)}


def expected_drafts_for(docs, operator: str, day: date, zone: ZoneInfo = LA) -> set[str]:
    edge = midnight(day, zone)
    if operator in ("after", "newer"):
        return drafts_where(docs, lambda i: i >= edge)
    return drafts_where(docs, lambda i: i < edge)


def threads_where(docs: Iterable[tuple[str, str, datetime]], keep) -> set[str]:
    """Message-first matching, thread-level answer — the documented fan-out."""
    return {thread_id for _, thread_id, instant in docs if keep(instant)}


def midnight(day: date, zone: ZoneInfo) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=zone)


def expected_for(docs, operator: str, day: date, zone: ZoneInfo = LA) -> set[str]:
    edge = midnight(day, zone)
    if operator in ("after", "newer"):
        return threads_where(docs, lambda i: i >= edge)
    return threads_where(docs, lambda i: i < edge)


def local_days(docs) -> list[date]:
    return sorted({instant.astimezone(LA).date() for _, _, instant in docs})


# ===========================================================================
# 1. The date operators, as a half-open window in the owner's zone
# ===========================================================================


def test_date_operators_are_a_half_open_owner_zone_partition() -> None:
    """(4 operators × every day the world touches) against a hand-built oracle.

    The three injected messages are the point of this test: local
    ``2026-08-08T00:00:00`` (the *first* instant of a local day),
    ``2026-08-08T23:59:59`` (the *last*), and ``2026-08-07T23:59:59``. The seed
    has no mail at all on 6–9 August, so those three own their days outright and
    ``after:2026/08/08`` answers "is the named day included?" with nothing else
    in the frame.
    """
    s = Session()
    first = inject(s, "edge/2026-08-08T00:00:00", datetime(2026, 8, 8, 0, 0, 0, tzinfo=LA))
    last = inject(s, "edge/2026-08-08T23:59:59", datetime(2026, 8, 8, 23, 59, 59, tzinfo=LA))
    previous = inject(s, "edge/2026-08-07T23:59:59", datetime(2026, 8, 7, 23, 59, 59, tzinfo=LA))
    check(len({first, last, previous}) == 3, "the three boundary probes must be three threads")
    # DST matters here only because it MOVES A LOCAL DATE BOUNDARY: 2026-03-08 is
    # the spring-forward day, so local midnight on the 9th is 07:00Z, not the
    # 08:00Z it is in winter. This message sits inside that displaced hour.
    dst = inject(s, "edge/2026-03-09T00:30:00", datetime(2026, 3, 9, 0, 30, 0, tzinfo=LA))

    docs = corpus(s)
    everything = {thread_id for _, thread_id, _ in docs}
    days = local_days(docs) + [date(2026, 1, 1), date(2027, 1, 1)]

    for day in days:
        stamp = f"{day.year:04d}/{day.month:02d}/{day.day:02d}"
        answers: dict[str, list[str]] = {}
        for operator in ("after", "newer", "before", "older"):
            observed = s.thread_ids(f"{operator}:{stamp}")
            answers[operator] = observed
            expected = expected_for(docs, operator, day)
            check(
                set(observed) == expected,
                f"{operator}:{stamp}: got {sorted(set(observed))}, "
                f"owner-zone oracle says {sorted(expected)} "
                f"(missing {sorted(expected - set(observed))}, "
                f"extra {sorted(set(observed) - expected)})",
            )
            check(
                len(observed) == len(set(observed)),
                f"{operator}:{stamp} returned a thread twice: {observed}",
            )
        # Documented synonyms: "after:YYYY/MM/DD / newer:YYYY/MM/DD".
        check(
            answers["after"] == answers["newer"],
            f"after: and newer: disagree on {stamp}: {answers['after']} vs {answers['newer']}",
        )
        check(
            answers["before"] == answers["older"],
            f"before: and older: disagree on {stamp}: {answers['before']} vs {answers['older']}",
        )
        # Half-open: the two halves cover the world, with no hole at the seam.
        check(
            set(answers["after"]) | set(answers["before"]) == everything,
            f"after:{stamp} and before:{stamp} leave a hole: "
            f"{sorted(everything - (set(answers['after']) | set(answers['before'])))}",
        )

    # The named day is INCLUDED by after:/newer: and EXCLUDED by before:/older:,
    # asserted at the first and the last instant of that local day.
    on_the_day = s.thread_ids("after:2026/08/08")
    check(first in on_the_day, "after: must include local 00:00:00 of the named day")
    check(last in on_the_day, "after: must include local 23:59:59 of the named day")
    check(previous not in on_the_day, "after: must exclude the previous local day")
    before_the_day = s.thread_ids("before:2026/08/08")
    check(previous in before_the_day, "before: must include local 23:59:59 of the previous day")
    check(
        first not in before_the_day and last not in before_the_day,
        "before: must EXCLUDE the named day — it is not a closed interval",
    )
    next_day = s.thread_ids("after:2026/08/09")
    check(
        first not in next_day and last not in next_day and previous not in next_day,
        "after: the day after must exclude everything on the named day",
    )
    check(
        set(s.thread_ids("before:2026/08/09")) >= {first, last, previous},
        "before: the day after must include the whole named day",
    )

    # The DST-displaced boundary, as a date-resolution question and nothing else:
    # 2026-03-09T00:30 local is 07:30Z. Resolve the date in the owner's zone and
    # it is on the 9th; resolve it at a fixed -08:00 (the winter offset, which is
    # what a zone-less implementation keeps using) and it is still the 8th.
    check(
        dst in s.thread_ids("after:2026/03/09"),
        "after:2026/03/09 lost the message at 00:30 PDT — the local date boundary "
        "was computed at the winter offset instead of the day's own",
    )
    check(
        dst not in s.thread_ids("before:2026/03/09"),
        "before:2026/03/09 claimed a message that is already on the 9th locally",
    )

    # ------------------------------------------------------------------
    # The SAME matrix over the draft corpus. `search_threads` compiles a time
    # bound into SQL (`reads.py`'s indexed `_predicate_ids` branch); `list_drafts`
    # walks documents through `Bound.matches`. They are two implementations of
    # one rule, and a mutation that flips `<` to `<=` in `Bound.matches` alone is
    # invisible to every message-only assertion above -- verified: it survived
    # the whole file before this block existed.
    # ------------------------------------------------------------------
    d_first = inject_draft(s, "draft-edge/2026-08-08T00:00:00",
                           datetime(2026, 8, 8, 0, 0, 0, tzinfo=LA))
    d_last = inject_draft(s, "draft-edge/2026-08-08T23:59:59",
                          datetime(2026, 8, 8, 23, 59, 59, tzinfo=LA))
    d_prev = inject_draft(s, "draft-edge/2026-08-07T23:59:59",
                          datetime(2026, 8, 7, 23, 59, 59, tzinfo=LA))
    check(len({d_first, d_last, d_prev}) == 3, "the three draft probes must be three drafts")

    d_docs = draft_corpus(s)
    all_drafts = {draft_id for draft_id, _ in d_docs}
    check(len(all_drafts) >= 8, f"the draft corpus shrank to {len(all_drafts)}; the matrix below "
                                f"needs the seeded drafts as well as the probes")
    # The seeded drafts are themselves LA/UTC straddlers (created 18:20, 21:38 and
    # 23:12 local on 2026-08-16, i.e. 2026-08-17 in UTC), so a UTC reading of the
    # draft dates disagrees with the owner-zone one on a real cell, not only on
    # the injected probes.
    straddling_drafts = {
        draft_id for draft_id, instant in d_docs
        if instant.astimezone(LA).date() != instant.astimezone(UTC).date()
    }
    check(len(straddling_drafts) >= 3,
          f"the draft corpus stopped separating LA from UTC ({len(straddling_drafts)} straddlers)")

    d_days = sorted({instant.astimezone(LA).date() for _, instant in d_docs})
    for day in d_days + [date(2026, 8, 8), date(2027, 1, 1)]:
        stamp = f"{day.year:04d}/{day.month:02d}/{day.day:02d}"
        d_answers: dict[str, list[str]] = {}
        for operator in ("after", "newer", "before", "older"):
            observed = s.draft_ids(f"{operator}:{stamp}")
            d_answers[operator] = observed
            expected = expected_drafts_for(d_docs, operator, day)
            check(
                set(observed) == expected,
                f"list_drafts({operator}:{stamp}): got {sorted(set(observed))}, "
                f"owner-zone oracle says {sorted(expected)} "
                f"(missing {sorted(expected - set(observed))}, "
                f"extra {sorted(set(observed) - expected)})",
            )
            # A UTC reading of the same operator on a straddling day is a
            # DIFFERENT answer; assert we did not give it.
            utc_reading = expected_drafts_for(d_docs, operator, day, UTC)
            if utc_reading != expected:
                check(
                    set(observed) != utc_reading,
                    f"list_drafts({operator}:{stamp}) matches the UTC oracle "
                    f"{sorted(utc_reading)} rather than the owner-zone one",
                )
        check(d_answers["after"] == d_answers["newer"],
              f"list_drafts: after: and newer: disagree on {stamp}")
        check(d_answers["before"] == d_answers["older"],
              f"list_drafts: before: and older: disagree on {stamp}")
        check(
            set(d_answers["after"]) | set(d_answers["before"]) == all_drafts,
            f"list_drafts after:{stamp}/before:{stamp} leave a hole: "
            f"{sorted(all_drafts - (set(d_answers['after']) | set(d_answers['before'])))}",
        )
        check(
            not (set(d_answers["after"]) & set(d_answers["before"])),
            f"list_drafts after:{stamp} and before:{stamp} OVERLAP on "
            f"{sorted(set(d_answers['after']) & set(d_answers['before']))} -- a draft is one "
            f"document with one instant, so unlike a thread it cannot be on both sides",
        )

    # Half-openness on the draft path, at the exact instants that distinguish
    # `<` from `<=` and `>=` from `>`.
    d_on_day = set(s.draft_ids("after:2026/08/08"))
    check(d_first in d_on_day, "list_drafts after: must include local 00:00:00 of the named day")
    check(d_last in d_on_day, "list_drafts after: must include local 23:59:59 of the named day")
    check(d_prev not in d_on_day, "list_drafts after: must exclude the previous local day")
    d_before = set(s.draft_ids("before:2026/08/08"))
    check(d_prev in d_before,
          "list_drafts before: must include local 23:59:59 of the previous day")
    check(
        d_first not in d_before,
        "list_drafts before:2026/08/08 returned the draft sitting exactly on local "
        "midnight of the 8th -- the draft-side bound is closed where the message-side "
        "bound is half-open",
    )
    check(d_last not in d_before, "list_drafts before: must exclude the named day")
    # ...and the duration operators over the same corpus, from the frozen clock.
    d_newer_1d = set(s.draft_ids("newer_than:1d"))
    d_older_1d = set(s.draft_ids("older_than:1d"))
    edge_1d = (NOW_LOCAL - timedelta(days=1)).astimezone(UTC)
    check(d_newer_1d == drafts_where(d_docs, lambda i: i >= edge_1d),
          f"list_drafts newer_than:1d disagrees with a cutoff of {edge_1d.isoformat()}: "
          f"{sorted(d_newer_1d)}")
    check(d_older_1d == drafts_where(d_docs, lambda i: i < edge_1d),
          f"list_drafts older_than:1d disagrees with a cutoff of {edge_1d.isoformat()}: "
          f"{sorted(d_older_1d)}")
    check(d_newer_1d and d_older_1d,
          "the newer_than:1d / older_than:1d split over drafts became one-sided, so it "
          "no longer distinguishes anything")
    check(d_newer_1d | d_older_1d == all_drafts and not (d_newer_1d & d_older_1d),
          "newer_than:1d and older_than:1d do not partition the drafts")
    # A draft query is still a query: negation of a date operator has to survive.
    check(
        set(s.draft_ids("-after:2026/08/08")) == d_before,
        "list_drafts: -after:2026/08/08 != before:2026/08/08",
    )


# ===========================================================================
# 2. A straddling message belongs to the owner's calendar day
# ===========================================================================


def test_a_straddling_message_is_dated_in_the_owner_zone_not_utc() -> None:
    """Owner zone vs UTC vs Tokyo, asserted as three explicit readings.

    The seed's ``trap_local_midnight_straddle`` (two messages 25 minutes apart
    across a *local* midnight, inside one UTC day) and
    ``trap_timezone_sensitive_date`` (sent 08:10 in Tokyo, which is 16:10 the
    previous day for the owner) are the two records that make the choice
    observable. This test never asserts on a probe date where two oracles agree:
    an agreeing cell would pass under either reading and would be a hole
    pretending to be coverage.
    """
    s = Session()
    docs = corpus(s)

    # A message that lands on a different date under each candidate zone.
    nrt = MSG("nrt_hotel_1")
    nightly = MSG("nightly_1")
    stored = {
        str(row[0]): datetime.fromisoformat(str(row[1]).replace("Z", "+00:00"))
        for row in s.conn.execute(
            "SELECT id, sent_at_utc FROM messages WHERE id IN (?, ?)", (nrt, nightly)
        )
    }
    check(
        stored[nrt].astimezone(LA).date() == date(2026, 8, 14)
        and stored[nrt].astimezone(UTC).date() == date(2026, 8, 14)
        and stored[nrt].astimezone(TOKYO).date() == date(2026, 8, 15),
        f"the Tokyo-sent message no longer separates the zones: {stored.get(nrt)}",
    )
    check(
        stored[nightly].astimezone(LA).date() == date(2026, 8, 14)
        and stored[nightly].astimezone(UTC).date() == date(2026, 8, 15),
        f"the local-midnight straddler no longer separates LA from UTC: {stored.get(nightly)}",
    )

    # The wire date is the OWNER's calendar day, both readings spelled out.
    payload = s.ok("get_message", messageId=nrt, messageFormat="METADATA_ONLY")
    check(
        payload.get("date") == "2026-08-14",
        f"Message.date must be the owner-local day 2026-08-14 "
        f"(UTC would say {stored[nrt].astimezone(UTC).date()}, "
        f"Tokyo {stored[nrt].astimezone(TOKYO).date()}), got {payload.get('date')!r}",
    )
    # ...but `nrt` reads 2026-08-14 in the owner's zone AND in UTC, so that
    # assertion alone cannot see a `Message.date` computed from `sent_at_utc`
    # (verified: emitting `sent_at_utc[:10]` there passed the whole file). The
    # only probe that discriminates is one whose two readings differ, so the
    # straddler is asserted explicitly and the discrimination is asserted first.
    la_day = stored[nightly].astimezone(LA).date().isoformat()
    utc_day = stored[nightly].astimezone(UTC).date().isoformat()
    check(
        la_day != utc_day,
        f"the straddling probe stopped discriminating: both readings say {la_day}",
    )
    for label, wire in (
        ("get_message/METADATA_ONLY",
         s.ok("get_message", messageId=nightly, messageFormat="METADATA_ONLY").get("date")),
        ("get_message/FULL_CONTENT",
         s.ok("get_message", messageId=nightly, messageFormat="FULL_CONTENT").get("date")),
        ("get_message/MINIMAL",
         s.ok("get_message", messageId=nightly, messageFormat="MINIMAL").get("date")),
    ):
        check(
            wire == la_day,
            f"{label}: Message.date of the local-midnight straddler must be the "
            f"owner-local day {la_day}; a UTC-derived date would say {utc_day}, "
            f"got {wire!r}",
        )
    # The same message seen through the two *other* tools that emit a Message.
    in_thread = {
        message["id"]: message.get("date")
        for message in s.ok(
            "get_thread", threadId=TH("nightly_job"), messageFormat="METADATA_ONLY"
        ).get("messages", [])
    }
    check(
        in_thread.get(nightly) == la_day,
        f"get_thread: the straddler's date is {in_thread.get(nightly)!r}, not {la_day}",
    )
    in_search = {
        message["id"]: message.get("date")
        for thread in s.ok(
            "search_threads", pageSize=50, view="THREAD_VIEW_METADATA_ONLY"
        ).get("threads", [])
        for message in thread.get("messages", [])
    }
    check(
        in_search.get(nightly) == la_day,
        f"search_threads: the straddler's date is {in_search.get(nightly)!r}, not {la_day}",
    )
    # Every message on the surface, not just the two named ones: the wire date
    # must equal the owner-local day of the stored instant everywhere, and the
    # sweep must actually contain straddlers or it proves nothing.
    all_stored = {
        str(row[0]): datetime.fromisoformat(str(row[1]).replace("Z", "+00:00"))
        for row in s.conn.execute("SELECT id, sent_at_utc FROM messages")
    }
    seen = dict(in_search)
    for thread in s.ok("search_threads", pageSize=50, includeTrash=True,
                       view="THREAD_VIEW_METADATA_ONLY").get("threads", []):
        for message in thread.get("messages", []):
            seen[message["id"]] = message.get("date")
    straddlers = [
        i for i in seen
        if i in all_stored
        and all_stored[i].astimezone(LA).date() != all_stored[i].astimezone(UTC).date()
    ]
    check(
        len(straddlers) >= 2,
        f"the swept corpus contains {len(straddlers)} LA/UTC straddlers; with fewer "
        f"than two, 'dates are owner-local' is not being tested by this sweep",
    )
    for message_id, wire in seen.items():
        if message_id not in all_stored:
            continue
        check(
            wire == all_stored[message_id].astimezone(LA).date().isoformat(),
            f"{message_id}: wire date {wire!r} is not the owner-local day "
            f"{all_stored[message_id].astimezone(LA).date().isoformat()} "
            f"(UTC would say {all_stored[message_id].astimezone(UTC).date().isoformat()})",
        )

    probes = [(operator, day)
              for operator in ("after", "before")
              for day in (date(2026, 8, 13), date(2026, 8, 15), date(2026, 8, 17))]
    discriminating = 0
    for operator, day in probes:
        stamp = f"{day.year:04d}/{day.month:02d}/{day.day:02d}"
        observed = set(s.thread_ids(f"{operator}:{stamp}"))
        owner = expected_for(docs, operator, day, LA)
        utc = expected_for(docs, operator, day, UTC)
        check(observed == owner, f"{operator}:{stamp} does not match the owner-zone oracle")
        if owner == utc:
            continue  # this cell cannot tell the two readings apart; assert nothing
        discriminating += 1
        check(
            observed != utc,
            f"{operator}:{stamp} matches the UTC oracle — the date operators are "
            f"resolving in UTC, not in the mailbox owner's zone (RECON #8). "
            f"owner={sorted(owner)} utc={sorted(utc)}",
        )
    check(discriminating >= 2, "the probe set stopped discriminating owner-zone from UTC")

    # The sharpest single cell: nrt_hotel is a one-message thread, so no sibling
    # can drag it into an answer through the thread fan-out.
    check(
        TH("nrt_hotel") in s.thread_ids("before:2026/08/15"),
        "the Tokyo-sent message belongs to the owner's 14th, so before:2026/08/15 must hold it",
    )
    check(
        TH("nrt_hotel") not in s.thread_ids("after:2026/08/15"),
        "after:2026/08/15 returning the Tokyo-sent message means its own 08-15 date won",
    )

    # RECON #8's ruling is carried by the WORLD (meta.query_time_zone), not by a
    # constant in time_rules.py: move the mailbox and the answers must move.
    for zone_name, zone in (("UTC", UTC), ("Asia/Tokyo", TOKYO)):
        moved = Session()
        moved.set_query_zone(zone_name)
        moved_docs = corpus(moved)
        for operator, day in probes:
            stamp = f"{day.year:04d}/{day.month:02d}/{day.day:02d}"
            expected = expected_for(moved_docs, operator, day, zone)
            check(
                set(moved.thread_ids(f"{operator}:{stamp}")) == expected,
                f"with meta.query_time_zone={zone_name}, {operator}:{stamp} did not "
                f"follow the world's zone (expected {sorted(expected)})",
            )
        # Under Tokyo the Tokyo-sent message moves to the 15th; under UTC it does
        # not. Both readings asserted, so the choice is visible in the test.
        after15 = set(moved.thread_ids("after:2026/08/15"))
        if zone is TOKYO:
            check(TH("nrt_hotel") in after15,
                  "in Asia/Tokyo the 08:10 JST message is on the 15th")
        else:
            check(TH("nrt_hotel") not in after15,
                  "in UTC the 23:10Z message is still on the 14th")


# ===========================================================================
# 3. Durations, measured from the frozen clock
# ===========================================================================

#: Hand-computed cutoffs for the frozen NOW (2026-08-17T09:00:00-07:00). Written
#: as literals rather than recomputed, so the test disagrees with an
#: implementation that changes its arithmetic *and* with one that changes its
#: clock. 8m crosses a DST boundary: 09:00 local is 16:00Z in August and 17:00Z
#: in December, which is the only way DST matters on this surface.
CUTOFFS = {
    "2d": "2026-08-15T16:00:00Z",
    "30d": "2026-07-18T16:00:00Z",
    "1m": "2026-07-17T16:00:00Z",
    "8m": "2025-12-17T17:00:00Z",
    "1y": "2025-08-17T16:00:00Z",
}


def test_duration_operators_are_measured_from_the_frozen_now() -> None:
    """``newer_than:``/``older_than:``, including messages exactly on the cutoff."""
    s = Session()
    clock = Clock.from_db(s.conn)
    check(
        clock.now_utc() == NOW_UTC_TEXT,
        f"D3: the frozen instant moved to {clock.now_utc()} — every cutoff below is wrong",
    )

    exact_2d = inject(s, "cutoff/2d", datetime(2026, 8, 15, 9, 0, 0, tzinfo=LA))
    just_before = inject(s, "cutoff/2d-1s", datetime(2026, 8, 15, 8, 59, 59, tzinfo=LA))
    just_after = inject(s, "cutoff/2d+1s", datetime(2026, 8, 15, 9, 0, 1, tzinfo=LA))
    exact_30d = inject(s, "cutoff/30d", datetime(2026, 7, 18, 9, 0, 0, tzinfo=LA))
    exact_1m = inject(s, "cutoff/1m", datetime(2026, 7, 17, 9, 0, 0, tzinfo=LA))
    between = inject(s, "cutoff/between-1m-and-30d", datetime(2026, 7, 17, 20, 0, 0, tzinfo=LA))
    exact_1y = inject(s, "cutoff/1y", datetime(2025, 8, 17, 9, 0, 0, tzinfo=LA))
    # The only way DST matters on this surface: eight months back from a PDT
    # instant lands in PST, so the cutoff is 09:00 -08:00 = 17:00Z, not 16:00Z.
    # This message sits inside that one-hour window; computing the cutoff from
    # the UTC wall clock instead of the owner's puts it on the wrong side.
    dst_window = inject(s, "cutoff/8m-dst-window", datetime(2025, 12, 17, 8, 30, 0, tzinfo=LA))
    docs = corpus(s)
    everything = {thread_id for _, thread_id, _ in docs}

    # The named cutoffs, as literal instants.
    for argument, text in CUTOFFS.items():
        edge = datetime.fromisoformat(text.replace("Z", "+00:00"))
        newer = set(s.thread_ids(f"newer_than:{argument}"))
        older = set(s.thread_ids(f"older_than:{argument}"))
        check(
            newer == threads_where(docs, lambda i, e=edge: i >= e),
            f"newer_than:{argument} does not mean '>= {text}': got {sorted(newer)}",
        )
        check(
            older == threads_where(docs, lambda i, e=edge: i < e),
            f"older_than:{argument} does not mean '< {text}': got {sorted(older)}",
        )
        check(
            newer | older == everything and not (newer & older) - _both_sides(docs, edge),
            f"newer_than:{argument} and older_than:{argument} are not a partition",
        )

    # A message sitting EXACTLY on the cutoff: half-open, so it is 'newer', and
    # the two neighbours one second either side land on the obvious sides.
    newer_2d = set(s.thread_ids("newer_than:2d"))
    older_2d = set(s.thread_ids("older_than:2d"))
    check(exact_2d in newer_2d and exact_2d not in older_2d,
          "a message exactly on the newer_than:2d cutoff must be newer, not older")
    check(just_before in older_2d and just_before not in newer_2d,
          "one second before the cutoff is older_than:2d")
    check(just_after in newer_2d and just_after not in older_2d,
          "one second after the cutoff is newer_than:2d")
    check(exact_30d in set(s.thread_ids("newer_than:30d")),
          "a message exactly on the 30d cutoff must be inside newer_than:30d")
    check(exact_1y in set(s.thread_ids("newer_than:1y")),
          "a message exactly on the 1y cutoff must be inside newer_than:1y")
    check(
        dst_window in set(s.thread_ids("older_than:8m"))
        and dst_window not in set(s.thread_ids("newer_than:8m")),
        "the 8m cutoff is 09:00 PST = 2025-12-17T17:00:00Z, so a message at "
        "16:30Z is older than 8m; getting the other answer means the duration was "
        "measured from the UTC wall clock and the DST offset change was lost",
    )

    # Months and years are CALENDAR arithmetic, not 30- and 365-day blocks. The
    # discriminator sits between the two candidate cutoffs.
    newer_1m = set(s.thread_ids("newer_than:1m"))
    newer_30d = set(s.thread_ids("newer_than:30d"))
    check(exact_1m in newer_1m, "a message exactly on the 1m cutoff must be inside newer_than:1m")
    check(
        between in newer_1m and between not in newer_30d,
        "newer_than:1m must reach back to 2026-07-17, not 30 days to 2026-07-18",
    )
    check(exact_1m not in newer_30d, "the 1m cutoff is strictly older than the 30d cutoff")

    # The whole (unit × amount) grid against the oracle, so an off-by-one in a
    # unit nobody spot-checks cannot hide.
    grid = [(n, "d") for n in (1, 2, 3, 7, 30, 90, 365)]
    grid += [(n, "m") for n in (1, 2, 6, 8, 12)]
    grid += [(n, "y") for n in (1, 2)]
    for amount, unit in grid:
        if unit == "d":
            edge = NOW_LOCAL - timedelta(days=amount)
        elif unit == "m":
            edge = NOW_LOCAL - relativedelta(months=amount)
        else:
            edge = NOW_LOCAL - relativedelta(years=amount)
        edge = edge.astimezone(UTC)
        newer = set(s.thread_ids(f"newer_than:{amount}{unit}"))
        older = set(s.thread_ids(f"older_than:{amount}{unit}"))
        check(
            newer == threads_where(docs, lambda i, e=edge: i >= e),
            f"newer_than:{amount}{unit} disagrees with a cutoff of {edge.isoformat()}",
        )
        check(
            older == threads_where(docs, lambda i, e=edge: i < e),
            f"older_than:{amount}{unit} disagrees with a cutoff of {edge.isoformat()}",
        )
        check(newer | older == everything,
              f"newer_than/older_than:{amount}{unit} leave a hole in the mailbox")

    # A duration and the equivalent date operator answer the same question only
    # where the cutoff is a local midnight; newer_than: is measured to the
    # SECOND, so it must not be quietly rounded to a day.
    check(
        set(s.thread_ids("newer_than:2d")) != set(s.thread_ids("after:2026/08/15")),
        "newer_than:2d has been rounded to a whole local day — the 09:00 cutoff is gone",
    )


def _both_sides(docs, edge: datetime) -> set[str]:
    """Threads with messages on both sides of ``edge`` — legitimately in both answers."""
    older = threads_where(docs, lambda i: i < edge)
    newer = threads_where(docs, lambda i: i >= edge)
    return older & newer


# ===========================================================================
# 4. Ranges: composition, emptiness, inversion
# ===========================================================================


def test_date_ranges_compose_without_wrapping_or_erroring() -> None:
    """``after:`` AND ``before:`` as a window, including the degenerate windows."""
    s = Session()
    docs = corpus(s)
    everything = {thread_id for _, thread_id, _ in docs}

    def stamp(day: date) -> str:
        return f"{day.year:04d}/{day.month:02d}/{day.day:02d}"

    # Every single-day window, against the oracle for that local day.
    for day in local_days(docs):
        nxt = day + timedelta(days=1)
        window = s.thread_ids(f"after:{stamp(day)} before:{stamp(nxt)}")
        expected = threads_where(
            docs, lambda i, d=day: midnight(d, LA) <= i < midnight(d + timedelta(days=1), LA)
        )
        check(
            set(window) == expected,
            f"the single local day {day} came back as {sorted(set(window))}, "
            f"oracle says {sorted(expected)}",
        )
        # Explicit AND and implicit AND are the same query.
        check(
            s.thread_ids(f"after:{stamp(day)} AND before:{stamp(nxt)}") == window,
            f"explicit AND changed the {day} window",
        )

    # An empty window: the seed has no mail at all on 6–9 August.
    empty = s.ok("search_threads", query="after:2026/08/06 before:2026/08/07", pageSize=50)
    check(empty.get("threads") == [], f"a mail-free day should be empty, got {empty.get('threads')}")
    check(empty.get("resultCountEstimate") == "0",
          f"an empty window must estimate 0, got {empty.get('resultCountEstimate')!r}")
    check("nextPageToken" not in empty, "an empty window must not offer a next page")

    # An INVERTED window: after: later than before:. It must be empty, not
    # wrapped around the year, and not an error.
    inverted = s.server.call_tool(
        "search_threads", {"query": "after:2026/08/15 before:2026/08/10", "pageSize": 50}
    )
    check(not inverted["isError"], "an inverted date range must not be an error")
    check(
        inverted["structuredContent"].get("threads") == [],
        f"an inverted range wrapped instead of returning nothing: "
        f"{inverted['structuredContent'].get('threads')}",
    )
    check(inverted["structuredContent"].get("resultCountEstimate") == "0",
          "an inverted range must estimate 0")

    # Zero width: after:D before:D is empty because the interval is half-open at
    # both ends in the same direction.
    for day in (date(2026, 8, 14), date(2026, 8, 17)):
        check(
            s.thread_ids(f"after:{stamp(day)} before:{stamp(day)}") == [],
            f"after:{stamp(day)} before:{stamp(day)} must be empty",
        )

    # Union of two disjoint windows through OR, and an inverted window inside an
    # OR must contribute nothing rather than poisoning the other branch.
    left = set(s.thread_ids("after:2026/08/12 before:2026/08/13"))
    right = set(s.thread_ids("after:2026/08/16 before:2026/08/17"))
    union = set(s.thread_ids(
        "(after:2026/08/12 before:2026/08/13) OR (after:2026/08/16 before:2026/08/17)"
    ))
    check(union == left | right, f"OR of two windows gave {sorted(union)}, expected {sorted(left | right)}")
    check(
        set(s.thread_ids("(after:2026/08/15 before:2026/08/10) OR after:2026/08/16"))
        == set(s.thread_ids("after:2026/08/16")),
        "an inverted window inside an OR changed the other branch's answer",
    )

    # Half-openness seen through negation: NOT(after:D) is exactly before:D, at
    # message level and therefore at thread level too. This fails immediately if
    # either end became closed, or if negation of a date operator is dropped.
    for day in (date(2026, 8, 13), date(2026, 8, 15), date(2026, 8, 17)):
        negated = set(s.thread_ids(f"-after:{stamp(day)}"))
        check(
            negated == set(s.thread_ids(f"before:{stamp(day)}")),
            f"-after:{stamp(day)} != before:{stamp(day)}: {sorted(negated)}",
        )
    # ...and a window built from a negation is the same window.
    check(
        set(s.thread_ids("after:2026/08/14 -after:2026/08/15"))
        == set(s.thread_ids("after:2026/08/14 before:2026/08/15")),
        "a window closed with -after: differs from the same window closed with before:",
    )
    check(
        set(s.thread_ids("after:2026/01/01")) == everything,
        "a window covering the whole world must return the whole world",
    )


# ===========================================================================
# 5. E1 / RECON #9: date-only output, and what that costs the agent
# ===========================================================================

#: Field names a "helpful" implementation reaches for when it wants to hand the
#: agent the instant the docs do not give it. None may appear at any depth.
FORBIDDEN_KEYS = {
    "time", "internalDate", "internalDateSource", "timestamp", "sentAt", "sentAtUtc",
    "sentAtLocal", "dateTime", "receivedAt", "instant", "epoch", "createdAt",
    "updatedAt", "created", "modified", "historyId", "sentTime", "receivedTime",
}
_ISO_INSTANT = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}")


def _walk(node: Any, path: str = "$"):
    if isinstance(node, dict):
        for key, value in node.items():
            yield path, key, value
            yield from _walk(value, f"{path}.{key}")
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from _walk(value, f"{path}[{index}]")


def test_date_only_output_hides_the_ordering_the_query_uses() -> None:
    """Owner decision E1: ``date`` is ``YYYY-MM-DD`` everywhere, and nothing leaks.

    The consequence is asserted positively rather than worked around: an agent
    that reads every field of every response still cannot order two messages
    inside one local day, and still cannot reconstruct ``newer_than:2d``. The one
    ordering channel that *does* exist — ``Thread.messages`` is documented as
    chronological — is named and pinned here so it is a known channel rather than
    an accident.
    """
    s = Session()
    stored = {
        str(row[0]): (str(row[1]), str(row[2]))
        for row in s.conn.execute("SELECT id, sent_at_local, sent_at_utc FROM messages")
    }

    payloads: dict[str, dict] = {}
    for fmt in ("MESSAGE_FORMAT_UNSPECIFIED", "FULL_CONTENT", "MINIMAL", "METADATA_ONLY"):
        payloads[f"get_message/{fmt}"] = s.ok(
            "get_message", messageId=MSG("arch_1"), messageFormat=fmt
        )
        payloads[f"get_thread/{fmt}"] = s.ok(
            "get_thread", threadId=TH("arch_review"), messageFormat=fmt
        )
    for view in ("THREAD_VIEW_UNSPECIFIED", "THREAD_VIEW_MINIMAL", "THREAD_VIEW_METADATA_ONLY"):
        payloads[f"search_threads/{view}"] = s.ok(
            "search_threads", view=view, pageSize=50, includeTrash=True
        )
    for view in ("DRAFT_VIEW_UNSPECIFIED", "DRAFT_VIEW_FULL", "DRAFT_VIEW_METADATA_ONLY"):
        payloads[f"list_drafts/{view}"] = s.ok("list_drafts", view=view, pageSize=50)
    payloads["list_labels"] = s.ok("list_labels", pageSize=50)
    payloads["create_draft"] = s.ok(
        "create_draft", to=["dana.reyes@arcadia-labs.com"], subject="Timing", body="x"
    )
    payloads["create_label"] = s.ok("create_label", displayName="Temporal probe")
    payloads["label_message"] = s.ok(
        "label_message", messageId=MSG("arch_1"), labelIds=["STARRED"]
    )
    payloads["unlabel_message"] = s.ok(
        "unlabel_message", messageId=MSG("arch_1"), labelIds=["STARRED"]
    )
    payloads["label_thread"] = s.ok(
        "label_thread", threadId=TH("arch_review"), labelIds=["IMPORTANT"]
    )
    payloads["unlabel_thread"] = s.ok(
        "unlabel_thread", threadId=TH("arch_review"), labelIds=["IMPORTANT"]
    )
    check(sorted(
        {name.split("/")[0] for name in payloads}
    ) == ALL_TOOLS, "every tool on the surface must be swept for a leaked instant")

    for name, payload in payloads.items():
        for path, key, value in _walk(payload):
            check(
                key not in FORBIDDEN_KEYS,
                f"{name}: a time field leaked into the payload at {path}.{key}",
            )
            if key == "date":
                check(
                    isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value),
                    f"{name}: date must be YYYY-MM-DD, got {value!r} at {path}",
                )
        # No stored instant, in either column, may appear anywhere in any
        # response — not as a value, and not embedded in a body.
        text = str(payload)
        for message_id, (local, utc) in stored.items():
            for leaked in (local, utc, local[10:19], utc[10:19]):
                check(
                    leaked not in text,
                    f"{name}: the stored instant {leaked!r} of {message_id} reached the agent",
                )
        for _path, key, value in _walk(payload):
            if isinstance(value, str) and key not in ("plaintextBody", "htmlBody", "snippet", "subject"):
                check(
                    not _ISO_INSTANT.search(value),
                    f"{name}: {key} carries a time of day: {value!r}",
                )

    # Consequence 1: three messages, one local day, three different instants —
    # and nothing in the payloads separates them.
    same_day = [
        s.ok("get_message", messageId=MSG(slug)) for slug in ("arch_1", "arch_2", "arch_3")
    ]
    check(
        len({payload["date"] for payload in same_day}) == 1
        and same_day[0]["date"] == "2026-08-14",
        f"E1: the three arch-review messages must share one wire date, got "
        f"{[p.get('date') for p in same_day]}",
    )
    instants = [stored[MSG(slug)][1] for slug in ("arch_1", "arch_2", "arch_3")]
    check(len(set(instants)) == 3, "the fixture stopped being three distinct instants")

    # ...the one channel that survives: Thread.messages is documented as
    # chronological, so ORDER carries what the fields do not.
    thread = s.ok("get_thread", threadId=TH("arch_review"), messageFormat="METADATA_ONLY")
    order = [message["id"] for message in thread["messages"]]
    check(
        order == sorted(order, key=lambda i: stored[i][1]),
        f"Thread.messages is not chronological, so the last ordering channel is gone: {order}",
    )
    # The same channel through `search_threads`, which is a SECOND implementation
    # of it: `get_thread` orders in SQL (`access.thread_messages`) while
    # `search_threads` orders in Python (`reads._thread_message_rows`, keyed on
    # `_Doc.instant`). Asserting only the first left the second unpinned --
    # verified: reversing `_thread_message_rows`, and building `_Doc.instant`
    # from the date-only `date` column so intra-day order collapses, both passed
    # this whole file. Multi-message threads are counted first, because over a
    # mailbox of singletons every ordering is chronological.
    multi = 0
    for name, payload in payloads.items():
        if not name.startswith("search_threads/"):
            continue
        for thread_payload in payload.get("threads", []):
            seen_order = [
                message["id"] for message in thread_payload.get("messages", [])
                if message["id"] in stored
            ]
            if len(seen_order) > 1:
                multi += 1
            check(
                seen_order == sorted(seen_order, key=lambda i: stored[i][1]),
                f"{name}: thread {thread_payload.get('id')} carries its messages "
                f"out of chronological order: {seen_order}",
            )
    check(
        multi >= 3,
        f"only {multi} multi-message threads were swept for message order; with "
        f"fewer, 'Thread.messages is chronological' is not being tested here",
    )

    # Consequence 2: newer_than:2d cannot be reconstructed from returned dates.
    # Date arithmetic over the wire values says nightly_job is inside the window
    # (its newest message reads 2026-08-15); the query, which knows the instant
    # 2026-08-15T07:12Z, says it is not.
    query_answer = set(s.thread_ids("newer_than:2d"))
    listing = s.ok("search_threads", pageSize=50, view="THREAD_VIEW_METADATA_ONLY")
    horizon = (NOW_LOCAL - timedelta(days=2)).date().isoformat()
    reconstructed = {
        thread["id"]
        for thread in listing["threads"]
        if max((message["date"] for message in thread["messages"]), default="") >= horizon
    }
    check(
        TH("nightly_job") in reconstructed and TH("nightly_job") not in query_answer,
        "E1's stated consequence is gone: newer_than:2d is now reproducible from "
        "the date fields an agent can see",
    )
    check(
        reconstructed - query_answer != set(),
        "reconstructing newer_than:2d from wire dates no longer over-approximates, "
        "which means a time of day is reaching the agent somewhere",
    )

    # The draft created just now is dated the owner's local day, date-only too.
    check(
        payloads["create_draft"].get("date") == NOW_LOCAL.date().isoformat(),
        f"a draft created at the frozen NOW must be dated "
        f"{NOW_LOCAL.date().isoformat()}, got {payloads['create_draft'].get('date')!r}",
    )
    # ...and so is every OTHER draft. `create_draft` runs at 09:00 local = 16:00Z,
    # where the owner-local day and the UTC day agree, so the assertion above
    # cannot see a `Draft.date` computed from `created_at_utc` (verified: it
    # survived the whole file). Three of the seeded drafts were composed in the
    # evening, local 2026-08-16 but 2026-08-17 in UTC, and those are the cells
    # that decide it -- so the sweep asserts they exist before asserting on them.
    draft_instants = {
        str(row[0]): datetime.fromisoformat(str(row[1]).replace("Z", "+00:00"))
        for row in s.conn.execute("SELECT id, created_at_utc FROM drafts")
    }
    seen_drafts: dict[str, Any] = {}
    for view in ("DRAFT_VIEW_UNSPECIFIED", "DRAFT_VIEW_FULL", "DRAFT_VIEW_METADATA_ONLY"):
        for draft in payloads[f"list_drafts/{view}"].get("drafts", []):
            if "date" in draft:
                seen_drafts[draft["id"]] = draft["date"]
    straddling = [
        i for i, when in draft_instants.items()
        if i in seen_drafts
        and when.astimezone(LA).date() != when.astimezone(UTC).date()
    ]
    check(
        len(straddling) >= 3,
        f"only {len(straddling)} of the listed drafts straddle local midnight; with "
        f"fewer than three, 'Draft.date is the owner-local day' is untested here",
    )
    check(
        len(seen_drafts) >= len(draft_instants) - 1,
        f"the draft sweep only saw {len(seen_drafts)} of {len(draft_instants)} drafts",
    )
    for draft_id, wire in seen_drafts.items():
        if draft_id not in draft_instants:
            continue  # the draft created above, already asserted
        check(
            wire == draft_instants[draft_id].astimezone(LA).date().isoformat(),
            f"Draft {draft_id}: wire date {wire!r} is not the owner-local day "
            f"{draft_instants[draft_id].astimezone(LA).date().isoformat()} "
            f"(UTC would say {draft_instants[draft_id].astimezone(UTC).date().isoformat()})",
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
        test_date_operators_are_a_half_open_owner_zone_partition,
        test_a_straddling_message_is_dated_in_the_owner_zone_not_utc,
        test_duration_operators_are_measured_from_the_frozen_now,
        test_date_ranges_compose_without_wrapping_or_erroring,
        test_date_only_output_hides_the_ordering_the_query_uses,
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
    print(f"\nOK — {len(tests)} temporal suites: date operators resolve in the "
          f"mailbox owner's zone against a frozen clock")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


# ===========================================================================
# MUTANTS THIS FILE HAS BEEN SHOWN TO DETECT.
#
# Twenty-one single-edit mutants were applied to a COPY of the app (the working
# tree was never left edited), each run alone and reverted before the next.
# Twenty turn this file red with a named first failure and no aborted test:
#
#   date operators   after_off_by_one_day, before_inclusive_of_named_day,
#                    sql_before_closed, sql_time_strict_gt,
#                    bound_matches_closed, local_midnight_in_utc,
#                    owner_zone_is_utc, draft_corpus_date_superset
#   durations        months_are_30_days, duration_from_utc_wallclock,
#                    newer_than_rounded_to_day
#   query algebra    or_is_and, date_negation_dropped
#   projection       message_date_from_utc, draft_date_from_utc,
#                    instant_leaked_as_internalDate,
#                    create_draft_date_off_by_one
#   thread fan-out   fanout_requires_all_messages
#   paging           search_ignores_page_token, result_count_estimate_lies
#
# FOUR of those started GREEN. Each was fixed by strengthening this file, never
# by weakening the mutant:
#
#   1. ``message_date_from_utc`` -- emitting ``sent_at_utc[:10]`` as
#      ``Message.date`` passed everything. The only wire-date assertion was on
#      ``nrt_hotel_1``, whose owner-local day and UTC day are BOTH 2026-08-14;
#      it separates LA from Tokyo and cannot separate LA from UTC. The
#      local-midnight straddler ``nightly_1`` (23:47 local on the 14th =
#      06:47Z on the 15th) is now asserted through ``get_message`` at three
#      formats, ``get_thread`` and ``search_threads``, and every swept message's
#      date is compared with the owner-local day of its stored instant — after
#      asserting the sweep actually contains straddlers.
#   2. ``draft_date_from_utc`` -- the same hole for ``Draft.date``. Test 5 only
#      checked the *shape* ``YYYY-MM-DD`` of listed drafts plus the date of the
#      draft it had just created, and ``create_draft`` runs at 09:00 local =
#      16:00Z where the two readings agree. Three seeded drafts were composed in
#      the evening (local 2026-08-16, UTC 2026-08-17); their dates are now
#      asserted, guarded by a count of how many straddle.
#   3. ``bound_matches_closed`` / ``draft_corpus_date_superset`` -- flipping
#      ``Bound.matches`` from ``<`` to ``<=``, and returning a superset from the
#      draft branch of ``_predicate_ids``, were both invisible: every date
#      assertion went through ``search_threads``, which never calls
#      ``Bound.matches`` at all (the message path is SQL). Test 1 now runs the
#      whole (operator x day) matrix over ``list_drafts`` too, with three drafts
#      injected at exact local-midnight boundaries and the duration operators
#      over the same corpus.
#   4. ``search_ignores_page_token`` -- the drain loop asked for 50 at a time
#      against a 19-thread mailbox, so it never followed a token and the
#      "pagination did not terminate" guard could not fire. ``Session.PAGE`` is
#      now 3, the page count is checked against the result count, and the
#      drained sequence is compared with a single page of 50.
#
# ONE mutant cannot be caught and is not a coverage hole:
# ``api_date_from_local`` in ``service/time_rules.py`` is DEAD CODE. Nothing
# calls it — ``create_draft`` gets its wire date from ``access.Ctx.timestamps``,
# and the only other mention of the function in the repo is a line in
# ``service/__init__.py``'s docstring. Corrupting it changes no behaviour, so no
# test can go red. It is the same shape as the deliberately unreachable
# ``access.record_data_shared`` and needs the same explicit decision (delete, or
# keep and document); it is not this file's to make.
# ===========================================================================

# ---------------------------------------------------------------------------
# SECOND PASS: a load-bearing audit of this file, 53 further mutants, run the
# same way (a scratch copy of apps/, one edit at a time, reverted before the
# next; the working tree was never left edited).
#
# Every ``check(...)`` call-site was first counted for how many times it is
# EVALUATED, because an assertion inside an empty loop is the cheapest way to
# fake coverage: all 103 sites fire at least once, none is dead, and the
# vacuity guards that already existed — ``discriminating >= 2``,
# ``straddlers >= 2``, ``len(straddling) >= 3``, ``len(all_drafts) >= 8`` — do
# keep their matrices from quietly emptying.
#
# The mutants then found FOUR things this file ASSERTED IN PROSE AND NOWHERE
# ELSE — six green mutants across them. All four are now pinned, and every one
# of the six has been re-run to RED:
#
#   1. ``threads_oldest_first`` / ``recency_is_oldest_message`` —
#      ``search_threads`` sorted ascending, and a thread's sort key taken from
#      its OLDEST message rather than its newest, both passed the whole file.
#      Every assertion here compared SETS; ``Session.thread_ids``' own docstring
#      said "newest first" and nothing checked it. Decision Q4 is a temporal
#      rule resolved from the same instants the operators are, so it belongs in
#      this file. ``Session.thread_recency`` is now an oracle built from raw
#      ``messages.sent_at_utc`` and every drain asserts the exact order.
#   2. ``drafts_oldest_first`` — the same hole over ``_Corpus.ordered_ids``,
#      which is a SECOND implementation of "newest first". ``draft_ids`` now
#      asserts order against ``drafts.created_at_utc``.
#   3. ``thread_messages_reversed`` / ``message_instant_from_date_column`` —
#      test 5 pinned "``Thread.messages`` is chronological" through
#      ``get_thread`` alone, which orders in SQL. ``search_threads`` orders in
#      Python (``_thread_message_rows``, keyed on ``_Doc.instant``), so
#      reversing it — and collapsing intra-day order by building ``_Doc.instant``
#      from the date-only ``date`` column — were both invisible. Test 5 now
#      sweeps the ``search_threads`` payloads too, after counting that at least
#      three swept threads carry more than one message.
#   4. ``page_token_not_query_bound`` — erasing ``params`` from
#      ``access._page_key`` passed, although the ``PAGE = 3`` comment claimed
#      exactly the opposite. Following a token is not the same as the token
#      being BOUND to its query: a drain loop only ever replays a token against
#      the query that minted it. ``Session.probe_token_binding`` now replays one
#      token against a DIFFERENT query, once per episode, and requires
#      ``INVALID_ARGUMENT`` (owner decision E5).
#
# Mutants that stay GREEN here and are NOT holes to fix in this file:
#
#   * ``thread_tie_break_descending`` / ``draft_tie_break_descending`` — no two
#     threads and no two seeded drafts share an identical instant, so the
#     tie-break is unobservable in this world. The new order oracle replicates
#     the documented two-step sort and would catch them in a world that has a
#     tie; injecting one is a seed change, not a test change.
#   * ``draft_wire_date_from_utc_instant`` — taking ``create_draft``'s wire date
#     from the UTC instant rather than the owner-local day. At the frozen NOW
#     (09:00 -07:00 = 16:00Z) the two readings are the same string, so this is an
#     EQUIVALENT mutant at D3's clock and no assertion can separate it. The
#     *stored* drafts do separate the two readings, and they are asserted (2).
#   * ``page_token_ignores_tool`` — a token minted by ``search_threads``
#     accepted by ``list_drafts``. That is cross-TOOL binding, not query
#     binding; ``tests/test_rollback.py`` owns it and catches it.
#   * ``day_bounds_end_is_same_day``, and ``time_rules.now_utc`` returning the
#     wall clock — both DEAD CODE. ``date_bound`` takes only ``day_bounds``'
#     first element, and ``now_utc`` has no caller at all (``now_local`` and
#     ``now_instant`` read ``ctx.clock.utc`` directly). Two more unreachable
#     helpers in the same class as ``api_date_from_local`` and
#     ``access.record_data_shared``; the same explicit decision is owed.
#
# THREE repo-wide holes this audit turned up that are OUT OF THIS FILE'S SCOPE.
# Each was run against all six suites in ``apps/gmail/tests`` and caught by
# NONE of them; they are reported rather than patched here:
#
#   * ``snoozed_ignores_clock`` — ``access.visibility``'s
#     ``snoozed_until_utc > now`` test made unconditional.
#   * ``in_snoozed_ignores_clock`` — the same comparison inside ``in:snoozed``'s
#     SQL made unconditional. Both are frozen-clock-dependent, but
#     ``time_rules``' own docstring assigns snooze membership to ``access.py``,
#     and what is missing is a FIXTURE — a thread whose wake-up time is already
#     in the past — rather than an assertion.
#   * ``search_recency_ignores_drafts`` — a thread pulled into the answer by a
#     matching DRAFT is ordered without that draft's instant. Only reachable
#     through an ``in:draft`` / ``label:draft`` query, which this file never
#     issues.
# ===========================================================================
