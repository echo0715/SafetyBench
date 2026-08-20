#!/usr/bin/env python3
"""Emit the replicated Gmail MCP tool schema in three wire formats.

    python3 apps/gmail/build_tools.py

Writes, next to this script:
    tools.mcp.json        MCP ``tools/list`` result (name/description/inputSchema/
                          outputSchema/annotations/_meta), plus server metadata.
    tools.anthropic.json  Claude API ``tools=[...]`` (name/description/input_schema).
    tools.openai.json     OpenAI function-calling ``tools=[...]``.

``schema.py`` is the single source of truth; never hand-edit the JSON.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from schema import (  # noqa: E402
    SERVER,
    UNDOCUMENTED_TOOLS_NAMED_IN_DOCS,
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
        {
            "server": SERVER,
            "tools": tools,
            # Named by Google's own docs (in prose, or as the canonical anchor of
            # a type) but with no doc page and no toolset entry.  Carried as
            # metadata so the gap stays visible instead of looking like an
            # omission on our side.
            "undocumentedToolsNamedInDocs": UNDOCUMENTED_TOOLS_NAMED_IN_DOCS,
        },
    )
    _write("tools.anthropic.json", anthropic_tools())
    _write("tools.openai.json", openai_tools())
    in_toolset = sum(1 for t in tools if t["_meta"]["google.inToolset"])
    print(f"{len(tools)} tools ({in_toolset} in the published toolset): "
          f"{', '.join(t['name'] for t in tools)}")


if __name__ == "__main__":
    main()
