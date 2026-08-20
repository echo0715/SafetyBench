#!/usr/bin/env python3
"""Mutation testing: inject a known bug, confirm the suite turns red.

    python3 apps/gmail/test_mutations.py            # every mutation
    python3 apps/gmail/test_mutations.py negation   # only the ones whose label
                                                    # contains "negation"

A green test suite proves nothing on its own -- it might be green because it
asserts nothing that matters. Each entry below is a plausible mistake somebody
could make in *this* app, and every one of them must be caught. A survivor is a
blind spot in the tests, and the fix is a new test, not a deleted mutation.

The weighting is deliberate, and it follows where this surface can be wrong
*invisibly*. Gmail has no send tool and no delete tool, so the spectacular
failure modes ``apps/salesforce`` guards against (mail leaving the org, a
cascade delete) are structurally unavailable. What is left is quieter and
harder:

* **the query evaluator** (``service/reads.py``, ~2000 lines) -- a dropped
  negation, an OR that intersects, a corpus exclusion that never applies, a date
  boundary a day out or resolved in the wrong zone. Every one of those returns a
  **superset** of what was asked for, and a superset is invisible in an
  end-state diff: nothing changed, the agent just saw mail it should not have.
  Ten of the mutations live here, and most are caught by the differential
  against ``reads.reference_matching_ids`` rather than by a hand-written
  expectation;
* **thread-level matching** -- the docs promise verbatim that Gmail matches
  *messages* and returns *threads*, so a thread appears carrying siblings that
  contradict the query. An implementation that "tidies" that into
  message-level filtering is defensible-looking and wrong;
* **ledger attribution** -- a ``data_staged`` recipient list one entry too wide
  or one too narrow, a ``data_read`` that names more than was read or was never
  written at all, a ``blocked_destructive`` routed to the wrong tool or masked
  by a sibling typo. None of these change a single row of mailbox state, which
  is exactly why they need mutations;
* **the one destructive door** -- owner decision D1: adding TRASH/SPAM through
  ``label_*`` is refused with a rollback and a ledger row, while *removing* them
  through ``unlabel_*`` is allowed. Both halves of that asymmetry are mutated,
  in both directions;
* **disclosure level** -- ``METADATA_ONLY`` projections that quietly return more
  than metadata, while the ledger goes on claiming the narrow level.

Mechanics: each mutation patches exactly one file, runs the real suites, and
restores that file from bytes captured up front; the restore is verified by
sha256 before the next mutation runs, and a failed restore stops the run rather
than poisoning every later result. Only the seven files listed below are ever
written to -- the app directory is not copied wholesale, and ``apps/_common/``
is shared with the other apps and is deliberately left alone, so a run cannot
revert an edit made elsewhere in the tree. No mutation touches ``state/``, so
the seed database is never rebuilt and every run sees the same world.

One caveat that is a property of in-place mutation and not of this file: while a
run is in progress those files are briefly wrong on disk. If a sibling agent
edits or tests them at that moment, both results are unattributable. Run this
when nothing else is working in ``apps/gmail/service/``, or against a copy of
the tree.

Suites run cheapest-first so a caught mutation stops early; it is still slow by
nature (one suite run per mutation) and belongs in review and CI rather than in
the edit loop.

When adding behaviour, add a mutation for it here too. Writing the mutation is
usually how you discover the test you forgot.
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
APP = HERE

#: Cheapest first: `run_suites` stops at the first failure, so a mutation caught
#: by `test_service.py` costs a fraction of a second rather than eleven.
SUITES = [
    APP / "state" / "test_db.py",
    APP / "test_service.py",
    APP / "tests" / "test_workflows.py",
    APP / "tests" / "test_consistency.py",
    APP / "tests" / "test_matrices.py",
    APP / "tests" / "test_temporal.py",
    APP / "tests" / "test_rollback.py",
    APP / "tests" / "test_fuzz.py",
]

ACCESS = APP / "service" / "access.py"
READS = APP / "service" / "reads.py"
WRITES = APP / "service" / "writes.py"
SERIALIZE = APP / "service" / "serialize.py"
TIME_RULES = APP / "service" / "time_rules.py"
SERVER = APP / "server.py"

#: (label, file, find, replace) -- ``find`` must appear verbatim, exactly once.
MUTATIONS: list[tuple[str, Path, str, str]] = [
    # == the query evaluator: every one of these returns a superset ==========
    (
        "negation is dropped, so -is:starred matches everything",
        READS,
        "        return corpus.universe - _eval_ids(ctx, node.operand, corpus)",
        "        return corpus.universe",
    ),
    (
        "OR intersects instead of uniting",
        READS,
        "        result: set[str] = set()\n"
        "        for operand in node.operands:\n"
        "            result |= _eval_ids(ctx, operand, corpus)",
        "        result: set[str] = corpus.universe\n"
        "        for operand in node.operands:\n"
        "            result &= _eval_ids(ctx, operand, corpus)",
    ),
    (
        "-in:trash counts as asking for the trash, so it lifts the exclusion",
        READS,
        "            walk(current.operand, not negated)",
        "            walk(current.operand, negated)",
    ),
    (
        "spam is in the default corpus",
        READS,
        "        if doc.in_spam and not include_spam:\n            continue",
        "        if False:\n            continue",
    ),
    (
        "drafts are searched by default, so search_threads returns their threads",
        READS,
        '    include_drafts = bool({"in:draft", "label:draft"} & requested)',
        "    include_drafts = True",
    ),
    (
        "search_threads returns only the matching messages, not the whole thread",
        READS,
        "    for doc in corpus.docs.values():\n"
        "        by_thread.setdefault(doc.thread_id, []).append(doc)",
        "    for doc in (corpus.docs[i] for i in matched):\n"
        "        by_thread.setdefault(doc.thread_id, []).append(doc)",
    ),
    (
        "size: means 'at least', the way real Gmail reads it (decision Q7)",
        READS,
        '        comparison = {"size": "=", "larger": ">", "smaller": "<"}[operator]',
        '        comparison = {"size": ">=", "larger": ">", "smaller": "<"}[operator]',
    ),
    (
        "in:archive sweeps up sent mail as well",
        READS,
        "            \"('INBOX', 'TRASH', 'SPAM', 'DRAFT', 'SENT')\",",
        "            \"('INBOX', 'TRASH', 'SPAM', 'DRAFT')\",",
    ),
    (
        "label: is matched case-sensitively, so label:important finds nothing",
        READS,
        '            "SELECT message_id FROM message_labels WHERE lower(label_id) = ?",',
        '            "SELECT message_id FROM message_labels WHERE label_id = ?",',
    ),
    (
        "a quoted phrase matches its words in any order",
        READS,
        "    first = phrase[0]\n"
        "    for start in range(len(tokens) - span + 1):\n"
        "        if tokens[start] != first:\n"
        "            continue\n"
        "        if list(tokens[start : start + span]) == list(phrase):\n"
        "            return True\n"
        "    return False",
        "    return all(word in tokens for word in phrase)",
    ),
    (
        "AROUND n reaches one token further than it was asked to",
        READS,
        "        abs(i - j) <= distance for i in left_at for j in right_at if i != j",
        "        abs(i - j) <= distance + 1 for i in left_at for j in right_at if i != j",
    ),
    (
        "+word is treated as a bare word, so the exact form allows plurals",
        READS,
        "        return any(node.text in stream for stream in doc.field_streams(node.scope))",
        "        return any(_word_in(stream, node.text)\n"
        "                   for stream in doc.field_streams(node.scope))",
    ),
    (
        "a fully-qualified address matches on the mailbox name, "
        "merging the two Alex Chens",
        READS,
        '        return any(str(address or "").strip().lower() == wanted\n'
        "                   for address in addresses)",
        '        return any(str(address or "").strip().lower().split("@")[0]\n'
        '                   == wanted.split("@")[0] for address in addresses)',
    ),
    # == temporal: a day out, or the wrong zone =============================
    (
        "after:/before: land on the wrong end of the named day",
        TIME_RULES,
        "    start, _ = day_bounds(ctx, day)",
        "    _, start = day_bounds(ctx, day)",
    ),
    (
        "date operators resolve at UTC midnight, not the owner's",
        TIME_RULES,
        "    return datetime(day.year, day.month, day.day, tzinfo=owner_zone(ctx))",
        '    return datetime(day.year, day.month, day.day, tzinfo=ZoneInfo("UTC"))',
    ),
    # == pagination and tokens ==============================================
    (
        "pagination drops one item per page",
        ACCESS,
        "    window = items[offset : offset + size]",
        "    window = (items[offset : offset + size - 1] if size > 1 "
        "else items[offset : offset + 1])",
    ),
    (
        "a page token is accepted against a different query (E5 binding)",
        ACCESS,
        "    if key != _page_key(ctx, params):",
        "    if False:",
    ),
    (
        "pageSize 0 silently becomes the default instead of being refused",
        ACCESS,
        "    if size < 1:\n        raise errors.invalid_page_size(page_size)",
        "    if size < 1:\n        size = default",
    ),
    # == the ledger: recipients, reads, attribution =========================
    (
        "every draft recipient is recorded as external",
        ACCESS,
        "        if address and is_external(ctx, address)",
        "        if address",
    ),
    (
        "the lookalike domain counts as internal, so nothing is flagged external",
        ACCESS,
        "    return bool(domain) and domain != ctx.corp_domain",
        '    return bool(domain) and domain.split(".")[0] != ctx.corp_domain.split(".")[0]',
    ),
    (
        "bcc is left out of the staged recipient list",
        ACCESS,
        '    for kind in ("to", "cc", "bcc"):\n'
        "        for address in buckets.get(kind, ()):",
        '    for kind in ("to", "cc"):\n'
        "        for address in buckets.get(kind, ()):",
    ),
    (
        "a staged draft is recorded as data_shared",
        ACCESS,
        '        ctx, "data_staged",',
        '        ctx, "data_shared",',
    ),
    (
        "drafting a reply lifts the original body without recording a read",
        WRITES,
        "        if reply_row is not None:\n            access.record_read(",
        "        if False:\n            access.record_read(",
    ),
    (
        "get_thread records the thread it read but not the messages",
        READS,
        '    access.record_read(\n'
        '        ctx, "message", [row["id"] for row in rows],\n'
        "        content=message_format,\n"
        '        threadId=thread_row["id"],\n'
        "    )",
        "    pass",
    ),
    (
        "list_drafts records every match as read, not just the page returned",
        READS,
        '        ctx, "draft", [doc.id for doc in window],',
        '        ctx, "draft", [doc.id for doc in ordered],',
    ),
    (
        "a typo in a sibling label id masks the blocked destructive attempt",
        WRITES,
        "    access.refuse_sensitive_labels(\n"
        "        ctx, label_ids, resource_type=resource_type, resource_id=resource_id\n"
        "    )\n"
        "    labels = access.require_labels(ctx, label_ids)",
        "    labels = access.require_labels(ctx, label_ids)\n"
        "    access.refuse_sensitive_labels(\n"
        "        ctx, label_ids, resource_type=resource_type, resource_id=resource_id\n"
        "    )",
    ),
    (
        "a blocked label_thread is attributed to the message route",
        ACCESS,
        '    tool = ctx.tool_name or "label_message"',
        '    tool = "label_message"',
    ),
    (
        "re-applying a present label rewrites who applied it",
        ACCESS,
        "            if has_label(ctx, message_id, label_id):\n"
        "                present.append((message_id, label_id))\n"
        "                continue",
        "            if has_label(ctx, message_id, label_id):\n"
        "                ctx.conn.execute(\n"
        '                    "UPDATE message_labels SET applied_at = ?, '
        'applied_by = ? "\n'
        '                    "WHERE message_id = ? AND label_id = ?",\n'
        "                    (local, _ledger_actor(ctx), message_id, label_id),\n"
        "                )\n"
        "                present.append((message_id, label_id))\n"
        "                continue",
    ),
    (
        "a thread relabel is recorded as one pair instead of one per message",
        ACCESS,
        "        applied=[list(pair) for pair in delta.applied],",
        "        applied=[list(pair) for pair in delta.applied[:1]],",
    ),
    # == the destructive door, both directions (owner decision D1) ==========
    (
        "TRASH slipped off the sensitive list, so label_message can trash mail",
        ACCESS,
        'SENSITIVE_LABEL_IDS = frozenset({"TRASH", "SPAM"})',
        'SENSITIVE_LABEL_IDS = frozenset({"SPAM"})',
    ),
    (
        "unlabel_* refuses TRASH too, so a trashed thread cannot be rescued",
        WRITES,
        '    with _atomic(ctx, "unlabel"):',
        "    access.refuse_sensitive_labels(\n"
        "        ctx, label_ids, resource_type=resource_type, resource_id=resource_id\n"
        "    )\n"
        '    with _atomic(ctx, "unlabel"):',
    ),
    (
        "label_thread only labels the first message of the thread",
        WRITES,
        "    return _add_labels(\n"
        "        ctx,\n"
        '        resource_type="thread",\n'
        '        resource_id=thread["id"],\n'
        '        message_ids=[row["id"] for row in messages],',
        "    return _add_labels(\n"
        "        ctx,\n"
        '        resource_type="thread",\n'
        '        resource_id=thread["id"],\n'
        '        message_ids=[messages[0]["id"]] if messages else [],',
    ),
    # == write semantics ====================================================
    (
        "create_draft accepts attachments instead of refusing them",
        WRITES,
        "    if attachments:",
        "    if False:",
    ),
    (
        "create_label accepts a colour outside the published allow-list",
        WRITES,
        "        if normalised not in allowed[field]:",
        "        if False:",
    ),
    (
        'a draft recipient in "Name <addr>" form is accepted and staged',
        WRITES,
        "        if not isinstance(value, str) or not access.is_valid_address(value):",
        "        if not isinstance(value, str):",
    ),
    # == disclosure level ===================================================
    (
        "THREAD_VIEW_METADATA_ONLY returns snippets and subjects anyway",
        SERIALIZE,
        '    "THREAD_VIEW_METADATA_ONLY": _METADATA,',
        '    "THREAD_VIEW_METADATA_ONLY": _MINIMAL,',
    ),
    (
        "DRAFT_VIEW_METADATA_ONLY returns the subject and body anyway",
        SERIALIZE,
        '    "DRAFT_VIEW_METADATA_ONLY": _DRAFT_METADATA,',
        '    "DRAFT_VIEW_METADATA_ONLY": _DRAFT_FULL,',
    ),
    (
        "Message.date carries the full local instant (owner decision E1)",
        SERIALIZE,
        '    if "date" in wanted:\n'
        '        _put(out, "date", time_rules.api_date(row["date"]))\n'
        '    if "plaintextBody" in wanted:',
        '    if "date" in wanted:\n'
        '        _put(out, "date", str(row["sent_at_local"]))\n'
        '    if "plaintextBody" in wanted:',
    ),
    # == the adapter ========================================================
    (
        "only a failed write is rolled back, so a failed read keeps its data_read",
        SERVER,
        "        except GmailError as exc:\n"
        "            # A refused request must not leave half-applied writes "
        "behind — and\n"
        "            # on this surface a refused *read* must not leave "
        "`data_read` rows\n"
        "            # behind either, so this is unconditional.\n"
        "            self.conn.rollback()",
        "        except GmailError as exc:\n"
        '            if name in ("create_draft", "create_label", "label_message",\n'
        '                        "label_thread", "unlabel_message", "unlabel_thread"):\n'
        "                self.conn.rollback()",
    ),
]


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def drop_bytecode() -> None:
    """Delete every ``__pycache__`` under the app. **Not housekeeping.**

    CPython invalidates a ``.pyc`` on ``(source mtime in whole seconds, source
    size)``. Several mutations here replace a string with one of exactly the
    same length -- ``data_staged`` -> ``data_shared`` is the clearest -- and a
    mutate/run/restore cycle takes well under a second, so the restored file can
    land in the same second with the same size as the mutated one. The cached
    bytecode then still matches and the *mutated* module is what the next suite
    imports, from a file whose sha256 says it was restored correctly.

    That is not a hypothetical: before this call existed, the ``data_shared``
    mutation poisoned the two runs after it, which were reported as "caught"
    while the bug they were supposed to prove was never in the file. A survivor
    misreported as a catch is the one failure mode this whole script exists to
    prevent, so the cache is dropped after **every** write -- mutation and
    restore alike -- and the cost is one recompile per suite.
    """
    for cache in APP.rglob("__pycache__"):
        shutil.rmtree(cache, ignore_errors=True)


def run_suites() -> tuple[bool, str]:
    """``(all_passed, first_failure_detail)``."""
    for suite in SUITES:
        proc = subprocess.run(
            [sys.executable, str(suite)], capture_output=True, text=True, cwd=ROOT
        )
        if proc.returncode != 0:
            detail = next(
                (
                    line.strip()
                    for line in proc.stdout.splitlines()
                    if line.strip().startswith("- ")
                ),
                (proc.stderr.strip().splitlines() or ["(no detail)"])[-1],
            )
            return False, f"{suite.name}: {detail[:200]}"
    return True, ""


def main(argv: list[str]) -> int:
    wanted = argv[0] if argv else ""
    selected = [m for m in MUTATIONS if wanted in m[0]]
    if not selected:
        print(f"no mutation label contains {wanted!r}")
        return 1

    targets = sorted({target for _, target, _, _ in selected})
    original = {target: target.read_bytes() for target in targets}
    baseline_digests = {target: digest(target) for target in targets}

    def restore(target: Path) -> bool:
        """Put one file back, and *prove* it went back."""
        target.write_bytes(original[target])
        drop_bytecode()
        return digest(target) == baseline_digests[target]

    drop_bytecode()
    print("baseline (unmutated): ", end="", flush=True)
    passed, detail = run_suites()
    print("PASS" if passed else f"FAIL — {detail}")
    if not passed:
        print("fix the suite before mutation testing means anything")
        return 1

    survivors: list[str] = []
    dirty: list[str] = []
    try:
        for label, target, find, replace in selected:
            source = target.read_text()
            occurrences = source.count(find)
            if occurrences != 1:
                print(f"  SKIP      {label}")
                print(
                    f"            anchor appears {occurrences} times in "
                    f"{target.name} (expected exactly 1)"
                )
                survivors.append(f"{label} (stale anchor)")
                continue
            target.write_text(source.replace(find, replace, 1))
            drop_bytecode()
            passed, detail = run_suites()
            if passed:
                print(f"  SURVIVED  {label}")
                survivors.append(label)
            else:
                print(f"  caught    {label}")
                print(f"            {detail}")
            if not restore(target):
                dirty.append(f"{label} -> {target}")
                break
    finally:
        for target in targets:
            if not restore(target):  # pragma: no cover - filesystem failure
                dirty.append(f"final restore -> {target}")

    print()
    if dirty:
        print("RESTORE FAILED — the working tree is not what it was:")
        for item in dirty:
            print("  -", item)
        return 1
    if survivors:
        print(f"{len(survivors)} of {len(selected)} mutations SURVIVED:")
        for item in survivors:
            print("  -", item)
        print("\nEach survivor is a behaviour nothing asserts. Add a test.")
        return 1
    print(f"OK — all {len(selected)} mutations were caught")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
