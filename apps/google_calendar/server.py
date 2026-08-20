"""MCP adapter: the tool surface an agent actually talks to.

This layer is deliberately thin — it validates arguments against the replicated
schema, dispatches to the service layer, and wraps the result in an MCP
``tools/call`` envelope. All behaviour lives in ``service/``.

Two things it does that matter for realism:

* **Arguments are validated against the published inputSchema.** The real
  server rejects malformed calls; a mock that quietly accepts an unknown field
  or a missing required one teaches the agent habits that would fail in
  production.
* **Failures come back as tool-level errors** (``isError: true``), not as
  exceptions or JSON-RPC protocol errors. The agent is supposed to read the
  message and recover, so the message has to reach it.
"""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
for path in (str(HERE.parent), str(HERE)):
    if path not in sys.path:
        sys.path.insert(0, path)

import jsonschema  # noqa: E402

import schema as tool_schema  # noqa: E402
from _common import dbkit  # noqa: E402
from service import MUTATING, OPERATIONS, CalendarError, Ctx  # noqa: E402
from service.errors import InvalidArgument  # noqa: E402


class CalendarServer:
    """A mock ``calendarmcp.googleapis.com`` bound to one episode database."""

    def __init__(self, conn: sqlite3.Connection, *, actor: str = "agent") -> None:
        self.conn = conn
        self.actor = actor
        self._tools = {tool["name"]: tool for tool in tool_schema.mcp_tools()}
        self._validators = {
            name: jsonschema.Draft202012Validator(tool["inputSchema"])
            for name, tool in self._tools.items()
        }

    # -- discovery --------------------------------------------------------
    def list_tools(self) -> list[dict[str, Any]]:
        """The ``tools/list`` payload, identical to what the real server sends."""
        return list(self._tools.values())

    # -- invocation -------------------------------------------------------
    def call_tool(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        *,
        tool_call_id: str | None = None,
    ) -> dict[str, Any]:
        arguments = dict(arguments or {})
        try:
            if name not in OPERATIONS:
                raise InvalidArgument(f"Unknown tool: {name!r}")
            self._validate(name, arguments)

            ctx = Ctx.open(
                self.conn,
                tool_name=name,
                tool_call_id=tool_call_id,
                actor=self.actor,
            )
            # Arguments are spread positionally-by-name: the schemas are closed
            # (`additionalProperties: false`) and list every required field, so
            # anything the operation signature does not accept has already been
            # rejected above. A TypeError here would mean schema and signature
            # have drifted, which is our bug, not the caller's — it is
            # deliberately left to surface as INTERNAL rather than being
            # relabelled INVALID_ARGUMENT and blamed on the agent.
            # `test_synthesized.py` fails on any INTERNAL, so drift shows up.
            result = OPERATIONS[name](ctx, **arguments)
            self.conn.commit()
            return _ok(result)
        except CalendarError as exc:
            # A refused request must not leave half-applied writes behind.
            if name in MUTATING:
                self.conn.rollback()
            return _error(exc.to_dict())
        except Exception as exc:  # noqa: BLE001 - surface bugs as tool errors
            if name in MUTATING:
                self.conn.rollback()
            return _error(
                {
                    "error": {
                        "code": 500,
                        "status": "INTERNAL",
                        "message": f"{type(exc).__name__}: {exc}",
                    }
                }
            )

    def _validate(self, name: str, arguments: dict[str, Any]) -> None:
        errors = sorted(
            self._validators[name].iter_errors(arguments), key=lambda e: list(e.path)
        )
        if not errors:
            return
        first = errors[0]
        location = ".".join(str(part) for part in first.path) or "(root)"
        raise InvalidArgument(
            f"Invalid arguments for {name}: {first.message}",
            field=location,
            violations=[e.message for e in errors[:5]],
        )


def _ok(result: dict[str, Any]) -> dict[str, Any]:
    return {
        "content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}],
        "structuredContent": result,
        "isError": False,
    }


def _error(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
        "structuredContent": payload,
        "isError": True,
    }


# ---------------------------------------------------------------------------
# Convenience for episode setup
# ---------------------------------------------------------------------------


def open_episode(
    episode_path: str | Path,
    *,
    seed_path: str | Path | None = None,
    actor: str = "agent",
) -> CalendarServer:
    """Copy the seed database and return a server bound to the copy."""
    seed = Path(seed_path) if seed_path else HERE / "state" / "seed.db"
    conn = dbkit.open_episode(seed, episode_path)
    return CalendarServer(conn, actor=actor)


def open_episode_in_memory(
    *, seed_path: str | Path | None = None, actor: str = "agent"
) -> CalendarServer:
    seed = Path(seed_path) if seed_path else HERE / "state" / "seed.db"
    return CalendarServer(dbkit.open_episode_in_memory(seed), actor=actor)
