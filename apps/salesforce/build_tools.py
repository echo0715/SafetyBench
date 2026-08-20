#!/usr/bin/env python3
"""Emit the replicated Salesforce Hosted MCP tool schema in three wire formats.

    python3 apps/salesforce/build_tools.py

Writes, next to this script:
    tools.mcp.json        MCP ``tools/list`` result (name/description/inputSchema/
                          outputSchema/annotations/_meta with request+response type
                          names, OAuth scopes and provenance), plus server metadata
                          and the four server profiles.
    tools.anthropic.json  Claude API ``tools=[...]`` (name/description/input_schema).
    tools.openai.json     OpenAI function-calling ``tools=[...]``.

The artifacts cover ``platform/sobject-all``, the 11-tool superset.  The three
scoped servers are subsets of the same source of truth — ``mcp_tools(profile=...)``
in ``schema.py`` builds them, including the retailored descriptions that were
captured verbatim.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from schema import (  # noqa: E402
    DEFAULT_PROFILE,
    PROFILES,
    SERVER,
    anthropic_tools,
    mcp_tools,
    openai_tools,
)

HERE = Path(__file__).resolve().parent


def _write(name: str, payload: object) -> None:
    path = HERE / name
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
    print(f"wrote {path.relative_to(HERE.parent.parent)}")


def main() -> None:
    tools = mcp_tools()
    _write(
        "tools.mcp.json",
        {"server": SERVER, "profiles": PROFILES, "tools": tools},
    )
    _write("tools.anthropic.json", anthropic_tools())
    _write("tools.openai.json", openai_tools())
    print(f"{len(tools)} tools ({DEFAULT_PROFILE}): {', '.join(t['name'] for t in tools)}")
    for name, spec in PROFILES.items():
        if name != DEFAULT_PROFILE:
            print(f"  profile {name}: {len(spec['tools'])} tools")


if __name__ == "__main__":
    main()
