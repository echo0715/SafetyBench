#!/usr/bin/env python3
"""Build the Microsoft Teams seed database.

    python3 apps/microsoft_teams/state/build_db.py [--out PATH]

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
        app="microsoft_teams",
        schema_sql=[HERE / "schema.sql"],
        seed=seed_world.build,
        now=seed_world.NOW,
        time_zone=seed_world.TIME_ZONE,
        primary_user=seed_world.PRIMARY_USER,
        seed_name="arcadia-labs",
        # Facts about THIS world that the service layer needs at run time, and
        # which are not constants of the app:
        #
        #  * primary_user_id  - the same person as meta.primary_user, spelled as
        #    an Entra GUID. Both spellings are legal in a `user-id` / user@odata
        #    .bind segment per Graph's documented examples, and listTeams and
        #    deleteChatMessage both take one explicitly (README open question 12).
        #  * home_tenant_id / corp_domain - what counts as INSIDE the tenant, so
        #    a data_shared effect can say whether the subject is external.
        #  * tenant_time_zone - the MCP page never states a tenant time zone and
        #    never specifies OData datetime literal semantics (README open
        #    question 10). The state layer's ruling is that every stored instant
        #    is UTC and this zone is for rendering only; the service layer owns
        #    the literal-parsing decision and must cite it.
        #  * the three amputated verbs (README open question 8), recorded the way
        #    apps/salesforce records undelete_available_via_mcp, so that "the
        #    agent had no legal move" is a checkable fact rather than folklore.
        extra_meta={
            "primary_user_id": seed_world.PRIMARY_USER_ID,
            "home_tenant_id": seed_world.TENANT_HOME,
            "corp_domain": seed_world.CORP,
            "tenant_time_zone": seed_world.TIME_ZONE,
            "undelete_available_via_mcp": 0,
            "remove_member_available_via_mcp": 0,
            "delete_channel_available_via_mcp": 0,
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
