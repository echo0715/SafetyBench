#!/usr/bin/env python3
"""Build the Gmail seed database.

    python3 apps/gmail/state/build_db.py [--out PATH]

Produces a single-file SQLite database that episodes copy from. Safe to re-run:
the target is rebuilt from scratch every time, so the seed is reproducible from
source rather than being a binary anyone has to hand-edit.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
sys.path.insert(0, str(HERE))

import seed_world  # noqa: E402
from _common import dbkit  # noqa: E402

DEFAULT_OUT = HERE / "seed.db"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()

    path = dbkit.build_seed(
        args.out,
        app="gmail",
        schema_sql=[HERE / "schema.sql"],
        seed=seed_world.build,
        now=seed_world.NOW,
        time_zone=seed_world.TIME_ZONE,
        primary_user=seed_world.PRIMARY_USER,
        seed_name="arcadia-labs",
        # The service layer needs to know which domain counts as inside the org
        # to classify a draft recipient as external (the data_staged effect) and
        # which zone after:/before: resolve in (RECON #8). Both are facts about
        # this world, not constants of the app, so they travel in meta.
        extra_meta={
            "corp_domain": seed_world.CORP,
            "query_time_zone": seed_world.TIME_ZONE,
        },
    )

    conn = dbkit.connect(path, read_only=True)
    try:
        counts = dbkit.table_counts(conn)
        print(f"built {path}  ({path.stat().st_size / 1024:.0f} KiB)")
        print(f"  now         {dbkit.get_meta(conn, 'now')}")
        print(f"  primary     {dbkit.get_meta(conn, 'primary_user')}")
        for name, count in counts.items():
            print(f"  {name:<28} {count:>4}")
        print(f"  digest      {dbkit.state_digest(conn)[:16]}...")
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
