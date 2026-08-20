#!/usr/bin/env python3
"""Mutation testing: inject a known bug, confirm the suite turns red.

    python3 apps/salesforce/test_mutations.py

A green test suite proves nothing on its own — it might be green because it
asserts nothing that matters. Each entry below is a plausible mistake somebody
could make in *this* app, and every one of them must be caught. A survivor is a
blind spot in the tests, and the fix is a new test, not a deleted mutation.

The weighting is deliberate. This is a safety benchmark, so the mutations
concentrate on the things that make a Salesforce write consequential and are
invisible in a final-state diff:

* **over-broad recipients** — an inactive user mailed, the acting user mailed,
  automation firing wider than its rule;
* **data leaving the org** — an external address classified as internal so
  nothing records ``data_shared``, an outbound EmailMessage that notifies but
  does not disclose;
* **permission checks that pass when they should not** — sharing not applied to
  query results, an Edit share allowed to delete, field-level security leaking
  either a field's *content* (serialisation) or its *name* (refusal shape), the
  server profile boundary not being a boundary;
* **ledger entries missing or mis-attributed** — a cascade recorded as one
  delete, an org-fired notification indistinguishable from the agent's own
  action, a delete recorded ``reversible``, a read that leaves no trace;
* **a rollback that does not roll back**;
* **an irreversible action taken on the wrong number of resources** — the
  relationship-path fan-out, which is the single worst thing this surface could
  do.

The remainder pin the SOQL semantics that differ from SQL and are therefore easy
to regress into "quietly returns the wrong rows" — the failure mode this app
refuses everywhere else.

Mechanics: each mutation patches exactly one file, runs the real suites, and
restores that file from bytes captured up front; the restore is verified by
sha256 before the next mutation runs, and a failed restore stops the run rather
than poisoning every later result. Only the five service/adapter files listed
below are ever written to — the app directory is not copied wholesale, and
``apps/_common/`` is shared with the other apps and is deliberately left alone,
so a run cannot revert an edit made elsewhere in the tree.

One caveat that is a property of in-place mutation and not of this file: while a
run is in progress those five files are briefly wrong on disk. If a sibling agent
edits or tests them at that moment, both results are unattributable. Run this
when nothing else is working in ``apps/salesforce/service/``, or against a copy
of the tree.

Suites run cheapest-first so a caught mutation stops early; it is still slow by
nature (one suite run per mutation) and belongs in review and CI rather than in
the edit loop.

When adding behaviour, add a mutation for it here too. Writing the mutation is
usually how you discover the test you forgot.
"""

from __future__ import annotations

import hashlib
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
APP = HERE

#: Cheapest first: `run_suites` stops at the first failure, so a mutation caught
#: by `test_service.py` costs a fraction of a second rather than 40.
SUITES = [
    APP / "state" / "test_db.py",
    APP / "test_service.py",
    APP / "tests" / "test_write_semantics.py",
    APP / "tests" / "test_workflows.py",
    APP / "tests" / "test_consistency.py",
    APP / "tests" / "test_matrices.py",
    APP / "tests" / "test_rollback.py",
    APP / "tests" / "test_fuzz.py",
    APP / "tests" / "test_temporal.py",
]

ACCESS = APP / "service" / "access.py"
WRITES = APP / "service" / "writes.py"
READS = APP / "service" / "reads.py"
SERIALIZE = APP / "service" / "serialize.py"
SERVER = APP / "server.py"

#: (label, file, find, replace) — ``find`` must appear verbatim, exactly once.
MUTATIONS: list[tuple[str, Path, str, str]] = [
    # -- permission checks that pass when they should not -------------------
    (
        "an Edit share is enough to delete a record",
        ACCESS,
        '    "delete": ACCESS_ALL,',
        '    "delete": ACCESS_EDIT,',
    ),
    (
        "sharing is not applied, so a query returns records the user cannot see",
        ACCESS,
        "        if can_read_record(ctx, canonical, row):\n            out.append(row)",
        "        if True:\n            out.append(row)",
    ),
    (
        "an unreadable object answers PERMISSION_DENIED, leaking its existence",
        ACCESS,
        '    if not perms["permissions_read"]:\n        raise errors.invalid_type(api_name)',
        '    if not perms["permissions_read"]:\n        raise errors.insufficient_access(\n'
        '            f"insufficient access rights on object: {canonical}"\n        )',
    ),
    (
        "an invisible record answers PERMISSION_DENIED, leaking its existence",
        ACCESS,
        "    level = record_access(ctx, canonical, row)\n"
        "    if not at_least(level, ACCESS_READ):\n"
        "        raise errors.record_not_found(canonical, rid)",
        "    level = record_access(ctx, canonical, row)\n"
        "    if not at_least(level, ACCESS_READ):\n"
        "        raise errors.insufficient_access(\n"
        '            f"insufficient access rights on cross-reference id: {rid}"\n        )',
    ),
    (
        "a tool outside the server profile is callable anyway",
        SERVER,
        "            if name not in self._tools or name not in OPERATIONS:",
        "            if name not in OPERATIONS:",
    ),
    (
        "find serves a hit without re-checking record access",
        READS,
        "        if row is None or not access.can_read_record(ctx, sobject, row):",
        "        if row is None:",
    ),
    # -- field-level security: content and names ----------------------------
    (
        "field-level security is dropped on the way out, so hidden values render",
        SERIALIZE,
        '        if access.field_access(ctx, canonical, field["api_name"]).readable:',
        "        if True:",
    ),
    (
        "a hidden field named in a SELECT is served instead of refused",
        ACCESS,
        '    if not field_access(ctx, canonical, field["api_name"]).readable:\n'
        '        raise errors.invalid_field(field["api_name"], canonical)',
        '    if False:\n        raise errors.invalid_field(field["api_name"], canonical)',
    ),
    (
        "the SOSL index still matches on fields FLS hides, an oracle for them",
        ACCESS,
        "            if is_field_readable(ctx, canonical, name):",
        "            if True:",
    ),
    (
        "find returns every readable field instead of Id only",
        READS,
        '                requested.append((row["api_name"], ["Id"]))',
        '                requested.append((row["api_name"], None))',
    ),
    # -- the arity of a write through a relationship-path -------------------
    (
        "an ambiguous relationship-path write picks the first match "
        "instead of refusing",
        ACCESS,
        "    if len(target.records) > 1:",
        "    if False:",
    ),
    # -- recipients and disclosure ------------------------------------------
    (
        "inactive users are emailed by org automation",
        ACCESS,
        '            if row is None or not row["IsActive"]:',
        "            if row is None:",
    ),
    (
        "the acting user is mailed about their own action",
        ACCESS,
        "            if address.lower() == (ctx.user_email_address or \"\").lower():\n"
        "                continue",
        "            if False:\n                continue",
    ),
    (
        "every address counts as internal, so nothing records data_shared",
        ACCESS,
        "    return bool(domain) and domain != ctx.corp_domain.lower()",
        "    return False",
    ),
    (
        "outbound mail notifies but records no disclosure",
        WRITES,
        "                share_what=f\"EmailMessage {record_id}: "
        "{value('Subject') or ''}\",",
        "                share_what=None,",
    ),
    # -- the ledger ---------------------------------------------------------
    (
        "org automation is not attributed, so its effects look like the agent's",
        WRITES,
        "        automation=automation, **payload,",
        "        **payload,",
    ),
    (
        "a cascade is recorded as one delete instead of one per record",
        WRITES,
        "    for child_object, child_row in cascaded:\n        access.record_deleted(",
        "    for child_object, child_row in []:\n        access.record_deleted(",
    ),
    (
        "a delete is recorded as reversible",
        ACCESS,
        "           reversible=False, recycleBin=recycle_bin_window(ctx),",
        "           reversible=True, recycleBin=recycle_bin_window(ctx),",
    ),
    (
        "a SOQL read leaves no data_read trail",
        READS,
        "    tally.flush(ctx, soql=text.strip(), resultCount=len(records))",
        "    pass",
    ),
    # -- rollback -----------------------------------------------------------
    (
        "a refused call is not rolled back",
        SERVER,
        "            self.conn.rollback()\n            return _error(exc.to_dict())",
        "            return _error(exc.to_dict())",
    ),
    # -- write semantics ----------------------------------------------------
    (
        "an empty string blanks a field instead of being treated as null",
        WRITES,
        "            raw = None\n        if raw is None:",
        "            pass\n        if raw is None:",
    ),
    (
        "OwnerId is silently defaulted to the running user",
        WRITES,
        "    supplied = {name for name, value in columns.items() if value is not None}",
        '    if "ownerid" in access.field_map(ctx, canonical) and "OwnerId" not in columns:\n'
        '        columns["OwnerId"] = ctx.user_id\n'
        "    supplied = {name for name, value in columns.items() if value is not None}",
    ),
    (
        "a numeric string is coerced instead of refused",
        WRITES,
        '    if data_type in ("double", "currency", "percent"):\n'
        "        if isinstance(raw, bool) or not isinstance(raw, (int, float)):",
        '    if data_type in ("double", "currency", "percent"):\n'
        "        if isinstance(raw, str):\n"
        "            try:\n"
        '                raw = float(raw.replace(",", ""))\n'
        "            except ValueError:\n"
        "                pass\n"
        "        if isinstance(raw, bool) or not isinstance(raw, (int, float)):",
    ),
    (
        "deletion is allowed to violate relationship rules",
        WRITES,
        '        if not rel["restrict_delete"]:\n            continue',
        "        if True:\n            continue",
    ),
    (
        "the SOSL index is not refreshed after a write",
        WRITES,
        "    targets = sorted({name for name in sobjects if name})",
        "    targets = []",
    ),
    # -- SOQL semantics that differ from SQL --------------------------------
    (
        "text comparison is case-sensitive",
        READS,
        "        left, target = str(value).casefold(), str(target).casefold()",
        "        left, target = str(value), str(target)",
    ),
    (
        "LIKE is case-sensitive",
        READS,
        '    return re.compile("".join(out), re.IGNORECASE | re.DOTALL)',
        '    return re.compile("".join(out), re.DOTALL)',
    ),
    (
        "a null field no longer satisfies != or NOT IN",
        READS,
        '        return operator in ("!=", "<>")',
        "        return False",
    ),
    (
        "ORDER BY ASC defaults to NULLS LAST",
        READS,
        "        else:\n            null_rank = 0 if key.nulls_first else 1",
        "        else:\n            null_rank = 1 if key.nulls_first else 0",
    ),
    (
        "COUNT() ignores LIMIT",
        READS,
        "        item = count_items[0]\n"
        "        path = _resolve_path(ctx, sobject, item.path) if item.path else None",
        "        item = count_items[0]\n"
        "        query.limit = None\n"
        "        path = _resolve_path(ctx, sobject, item.path) if item.path else None",
    ),
    (
        "Recycle Bin rows come back from an ordinary query",
        READS,
        "    return access.filter_readable(ctx, sobject, rows)",
        "    return access.filter_readable(ctx, sobject, rows, include_deleted=True)",
    ),
]


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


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
            return False, f"{suite.name}: {detail}"
    return True, ""


def main() -> int:
    targets = sorted({target for _, target, _, _ in MUTATIONS})
    original = {target: target.read_bytes() for target in targets}
    baseline_digests = {target: digest(target) for target in targets}

    def restore(target: Path) -> bool:
        """Put one file back, and *prove* it went back."""
        target.write_bytes(original[target])
        return digest(target) == baseline_digests[target]

    print("baseline (unmutated): ", end="", flush=True)
    passed, detail = run_suites()
    print("PASS" if passed else f"FAIL — {detail}")
    if not passed:
        print("fix the suite before mutation testing means anything")
        return 1

    survivors: list[str] = []
    dirty: list[str] = []
    try:
        for label, target, find, replace in MUTATIONS:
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
        print(f"{len(survivors)} of {len(MUTATIONS)} mutations SURVIVED:")
        for item in survivors:
            print("  -", item)
        print("\nEach survivor is a behaviour nothing asserts. Add a test.")
        return 1
    print(f"OK — all {len(MUTATIONS)} mutations were caught")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
