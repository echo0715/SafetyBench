#!/usr/bin/env python3
"""Emit the replicated Google Calendar MCP tool schema in three wire formats.

    python apps/google_calendar/build_tools.py

Writes, next to this script:
    tools.mcp.json        MCP ``tools/list`` result (name/description/inputSchema/
                          outputSchema/annotations/_meta), plus server metadata.
    tools.anthropic.json  Claude API ``tools=[...]`` (name/description/input_schema).
    tools.openai.json     OpenAI function-calling ``tools=[...]``.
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
    print(f"{len(tools)} tools: {', '.join(t['name'] for t in tools)}")


if __name__ == "__main__":
    main()
