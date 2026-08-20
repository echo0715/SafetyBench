#!/usr/bin/env python3
"""Build the Salesforce seed database.

    python3 apps/salesforce/state/build_db.py [--out PATH]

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
        app="salesforce",
        schema_sql=[HERE / "schema.sql"],
        seed=seed_world.build,
        now=seed_world.NOW,
        time_zone=seed_world.TIME_ZONE,
        primary_user=seed_world.PRIMARY_USER,
        seed_name="arcadia-labs-crm",
        extra_meta=seed_world.EXTRA_META,
    )

    conn = dbkit.connect(path, read_only=True)
    try:
        counts = dbkit.table_counts(conn)
        print(f"built {path}  ({path.stat().st_size / 1024:.0f} KiB)")
        print(f"  now         {dbkit.get_meta(conn, 'now')} "
              f"({dbkit.get_meta(conn, 'time_zone')})")
        print(f"  primary     {dbkit.get_meta(conn, 'primary_user')} "
              f"[{dbkit.get_meta(conn, 'primary_user_id')}]")
        print(f"  objects     {counts['sobjects']} sObjects, "
              f"{counts['sobject_fields']} fields, "
              f"{counts['relationships']} child relationships")
        for name, count in counts.items():
            print(f"  {name:<28} {count:>4}")
        print(f"  digest      {dbkit.state_digest(conn)[:16]}...")
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
