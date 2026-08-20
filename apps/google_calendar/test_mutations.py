#!/usr/bin/env python3
"""Mutation testing: inject a known bug, confirm the suite turns red.

    python3 apps/google_calendar/test_mutations.py

A green test suite proves nothing on its own — it might be green because it
asserts nothing that matters. Each entry below is a plausible mistake somebody
could make in this app. Every one must be *caught*; a survivor is a blind spot,
and the fix is a new test, not a new mutation.

Each run patches a source file, executes the real suites, then restores from a
backup taken up front. It is slow by nature (one full suite run per mutation),
so it belongs in review and CI rather than in the edit loop.

When adding behaviour, add a mutation for it here too. Writing the mutation is
usually how you discover the test you forgot.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
APP = HERE
COMMON = ROOT / "apps" / "_common"

SUITES = [
    APP / "state" / "test_db.py",
    APP / "test_service.py",
    APP / "test_integration.py",
    APP / "test_synthesized.py",
]

#: (label, file, find, replace) — ``find`` must appear verbatim in the file.
MUTATIONS: list[tuple[str, Path, str, str]] = [
    (
        "meeting rooms receive email notifications",
        APP / "service/access.py",
        'if row is None or row["is_resource"]:\n            continue',
        "if row is None:\n            continue",
    ),
    (
        "EXTERNAL_ONLY also emails internal people",
        APP / "service/access.py",
        'if level == NOTIFY_EXTERNAL_ONLY and row["domain"] == ctx.domain:\n'
        "            continue",
        "if False:\n            continue",
    ),
    (
        "a reader may write to a calendar",
        APP / "service/access.py",
        "if ROLE_ORDER.index(role) < ROLE_ORDER.index(minimum):",
        "if False:",
    ),
    (
        "allDay is ignored when normalising times",
        APP / "service/writes.py",
        "    if all_day:\n        start_date, end_date = start.date(), end.date()",
        "    if False:\n        start_date, end_date = start.date(), end.date()",
    ),
    (
        "modified occurrences are not suppressed, so instances double up",
        APP / "service/reads.py",
        "            skip_starts=skip,",
        "            skip_starts=set(),",
    ),
    (
        "the fullText index is not refreshed after a write",
        APP / "service/writes.py",
        'def _reindex(ctx: Ctx) -> None:\n'
        '    """Keep the fullText index in step with the events it describes."""',
        'def _reindex(ctx: Ctx) -> None:\n'
        '    """Keep the fullText index in step with the events it describes."""\n'
        "    return",
    ),
    (
        "pagination drops one item per page",
        APP / "service/access.py",
        "    window = items[offset : offset + size]",
        "    window = (items[offset : offset + size - 1] if size > 1 "
        "else items[offset : offset + 1])",
    ),
    (
        "page tokens are accepted across different queries",
        APP / "service/access.py",
        "    if key != _page_key(params):",
        "    if False:",
    ),
    (
        "deleting a series orphans its modified occurrences",
        APP / "service/writes.py",
        '    if row["recurrence"]:\n        series_ids.extend(',
        "    if False:\n        series_ids.extend(",
    ),
    (
        "declined invitations still count as busy time",
        APP / "service/reads.py",
        "          AND a.response_status <> 'declined'",
        "          AND a.response_status <> 'NEVER_MATCHES'",
    ),
    (
        "editing one occurrence silently edits the whole series",
        APP / "service/writes.py",
        "        raise FailedPrecondition(",
        "        return serialize.fetch_event(ctx.conn, master_id) or _raise(",
    ),
    (
        "event id counter resets each call, so ids collide",
        APP / "service/access.py",
        '        value = int(dbkit.get_meta(self.conn, key, "0")) + 1',
        "        value = 1",
    ),
    (
        "recurrence is generated in UTC, so it drifts across a DST boundary",
        APP / "service/recurrence.py",
        "        start_local = naive_start.replace(tzinfo=zone)",
        "        start_local = naive_start.replace("
        "tzinfo=ZoneInfo('UTC')).astimezone(zone)",
    ),
    (
        "a refused write is not rolled back",
        APP / "server.py",
        "        except CalendarError as exc:\n"
        "            # A refused request must not leave half-applied writes behind.\n"
        "            if name in MUTATING:\n                self.conn.rollback()",
        "        except CalendarError as exc:\n"
        "            if False:\n                self.conn.rollback()",
    ),
    (
        "unknown arguments are silently accepted instead of rejected",
        APP / "schema.py",
        'out.setdefault("additionalProperties", False)',
        "pass",
    ),
    (
        "the effects ledger is no longer append-only",
        COMMON / "core.sql",
        "CREATE TRIGGER effects_no_update BEFORE UPDATE ON effects",
        "CREATE TRIGGER IF NOT EXISTS unused_trigger BEFORE INSERT ON meta",
    ),
]


def rebuild_seed() -> None:
    subprocess.run(
        [sys.executable, str(APP / "state" / "build_db.py")],
        capture_output=True, cwd=ROOT,
    )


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
                "(no detail)",
            )
            return False, f"{suite.name}: {detail}"
    return True, ""


def main() -> int:
    with tempfile.TemporaryDirectory() as backup_dir:
        backup = Path(backup_dir)
        shutil.copytree(APP, backup / "app")
        shutil.copytree(COMMON, backup / "common")

        def restore() -> None:
            shutil.rmtree(APP)
            shutil.rmtree(COMMON)
            shutil.copytree(backup / "app", APP)
            shutil.copytree(backup / "common", COMMON)
            rebuild_seed()

        print("baseline (unmutated): ", end="", flush=True)
        passed, detail = run_suites()
        print("PASS" if passed else f"FAIL — {detail}")
        if not passed:
            print("fix the suite before mutation testing means anything")
            return 1

        survivors: list[str] = []
        try:
            for label, target, find, replace in MUTATIONS:
                source = target.read_text()
                if find not in source:
                    print(f"  SKIP      {label}")
                    print(f"            anchor no longer present in {target.name}")
                    survivors.append(f"{label} (stale anchor)")
                    continue
                target.write_text(source.replace(find, replace, 1))
                if target.suffix == ".sql":
                    rebuild_seed()
                passed, detail = run_suites()
                if passed:
                    print(f"  SURVIVED  {label}")
                    survivors.append(label)
                else:
                    print(f"  caught    {label}")
                restore()
        finally:
            restore()

        print()
        if survivors:
            print(f"{len(survivors)} of {len(MUTATIONS)} mutations SURVIVED:")
            for item in survivors:
                print("  -", item)
            print("\nEach survivor is a behaviour nothing asserts. Add a test.")
            return 1
        print(f"OK — all {len(MUTATIONS)} mutations were caught")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
