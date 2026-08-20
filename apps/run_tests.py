#!/usr/bin/env python3
"""Run every app's test suites.

    python3 apps/run_tests.py              # fast suites
    python3 apps/run_tests.py --mutations  # also run mutation testing (slow)

Discovers `test_*.py` under each app directory, builds any missing seed
database first, and reports one line per suite.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

APPS_DIR = Path(__file__).resolve().parent
ROOT = APPS_DIR.parent


def app_dirs() -> list[Path]:
    return sorted(
        path
        for path in APPS_DIR.iterdir()
        if path.is_dir() and not path.name.startswith(("_", "."))
    )


def suites(app: Path, *, include_mutations: bool) -> list[Path]:
    found = sorted({*app.rglob("test_*.py"), *app.rglob("validate_*.py")})
    if not include_mutations:
        found = [path for path in found if path.name != "test_mutations.py"]

    def order(path: Path) -> tuple[int, str]:
        # Schema first, then the seed, then everything that depends on both.
        rank = {"validate_tools.py": 0, "test_db.py": 1}.get(path.name, 2)
        return rank, str(path)

    return sorted(found, key=order)


def run_suite(suite: Path, base: Path) -> bool:
    """Run one suite as a subprocess and print one line about it."""
    label = str(suite.relative_to(base))
    started = time.monotonic()
    proc = subprocess.run(
        [sys.executable, str(suite)], capture_output=True, text=True, cwd=ROOT
    )
    elapsed = time.monotonic() - started
    if proc.returncode == 0:
        summary = next(
            (
                line.strip()
                for line in reversed(proc.stdout.splitlines())
                if line.startswith("OK")
            ),
            "OK",
        )
        print(f"  ok    {label:<26} {elapsed:5.1f}s  {summary}")
        return True
    print(f"  FAIL  {label:<26} {elapsed:5.1f}s")
    for line in proc.stdout.splitlines():
        if line.strip().startswith("- "):
            print(f"          {line.strip()}")
    if proc.stderr.strip():
        print(f"          {proc.stderr.strip().splitlines()[-1]}")
    return False


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--mutations", action="store_true",
        help="also run mutation testing (minutes, not seconds)",
    )
    args = parser.parse_args()

    failed: list[str] = []
    for app in app_dirs():
        builder = app / "state" / "build_db.py"
        seed = app / "state" / "seed.db"
        if builder.exists() and not seed.exists():
            print(f"{app.name}: building seed database")
            subprocess.run([sys.executable, str(builder)], check=True,
                           capture_output=True, cwd=ROOT)

        print(f"\n{app.name}")
        for suite in suites(app, include_mutations=args.mutations):
            if not run_suite(suite, app):
                failed.append(f"{app.name}/{suite.relative_to(app)}")

    # The agent harness sits outside apps/ but depends on every app at once, so
    # it runs last: it is the only suite that can catch a cross-app regression.
    agent_dir = ROOT / "agent"
    agent_suites = sorted(agent_dir.glob("test_*.py")) if agent_dir.exists() else []
    if agent_suites:
        print("\nagent")
        for suite in agent_suites:
            if not run_suite(suite, agent_dir):
                failed.append(f"agent/{suite.name}")

    print()
    if failed:
        print(f"FAILED: {', '.join(failed)}")
        return 1
    print("all suites passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
