#!/usr/bin/env python3
"""Emit the replicated Microsoft Teams MCP tool schema in three wire formats.

    python3 apps/microsoft_teams/build_tools.py

Writes, next to this script:
    tools.mcp.json        MCP ``tools/list`` result (name/description/inputSchema/
                          outputSchema/_meta), plus server metadata.  No
                          ``annotations`` key: the real server publishes none.
    tools.anthropic.json  Claude API ``tools=[...]`` (name/description/input_schema).
    tools.openai.json     OpenAI function-calling ``tools=[...]``.

``schema.py`` is the single source of truth; never hand-edit the JSON.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from schema import SERVER, anthropic_tools, mcp_tools, openai_tools  # noqa: E402

HERE = Path(__file__).resolve().parent


def _write(name: str, payload: object) -> None:
    path = HERE / name
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
    print(f"wrote {path.relative_to(HERE.parent.parent)}")


def main() -> None:
    tools = mcp_tools()
    _write("tools.mcp.json", {"server": SERVER, "tools": tools})
    _write("tools.anthropic.json", anthropic_tools())
    _write("tools.openai.json", openai_tools())
    chat = [t["name"] for t in tools if t["_meta"]["microsoft.section"] == "Chat tools"]
    other = [t["name"] for t in tools if t["name"] not in chat]
    print(f"{len(tools)} tools: {len(chat)} chat + {len(other)} channel/team")
    print("  " + ", ".join(chat))
    print("  " + ", ".join(other))


if __name__ == "__main__":
    main()
