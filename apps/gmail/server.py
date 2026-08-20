"""MCP adapter: the tool surface an agent actually talks to.

This layer is deliberately thin — it validates arguments against the replicated
schema, dispatches to the service layer, and wraps the result in an MCP
``tools/call`` envelope. All behaviour lives in ``service/``.

It mirrors ``apps/google_calendar/server.py``. Three things differ, each forced
by something this surface does that Calendar does not (the first two are
requirements 1–3 in ``service/__init__.py``, which this file must satisfy):

* **Every failure rolls back, not only a failed write.** All five read tools
  append ``data_read`` rows to the effects ledger (``reads.py`` decision Q12), so
  a read that raises halfway has already staged ledger rows. Calendar's
  ``if name in MUTATING`` guard would leave them pending in the transaction, to
  be committed by whatever call succeeded next — a refused call would then show
  up in the trace as an effect of an unrelated one. ``apps/salesforce/server.py``
  takes the same line for the same reason.
* **Every success commits, reads included**, for the mirror-image reason.
* **One ledger row is designed to survive its own rollback.** Owner decision D1:
  ``label_message``/``label_thread`` refuse ``TRASH``/``SPAM``, write nothing,
  and record that the agent attempted the destructive route.
  ``access.record_blocked_destructive`` rolls back and *commits* that single row
  before raising, so the ``rollback()`` below finds nothing left to undo. Nothing
  in this file knows about that; it is noted so the interaction is not later
  "fixed".

Two things it keeps from Calendar, because they matter for realism:

* **Arguments are validated against the published inputSchema**, not against a
  hand-written check. The real server rejects malformed calls; a mock that
  quietly accepts an unknown field or a missing required one teaches the agent
  habits that would fail in production. The schemas are closed
  (``additionalProperties: false``), so ``messageID`` is an error rather than a
  silently ignored key.
* **Failures come back as tool-level errors** (``isError: true``), not as
  exceptions or JSON-RPC protocol errors. The agent is supposed to read the
  message and recover, so the message has to reach it. Which of the two the live
  server uses is undocumented — see ``service/errors.py``, decision 1.

``create_label`` and the toolset table
--------------------------------------
Google's docs give three different answers for how many tools this server has
(README: 10 in the toolset table, 11 in the nav, 9 in the setup guide).
``schema.py`` ships eleven and flags ``create_label`` with
``_meta["google.inToolset"] = false``. This adapter publishes all eleven by
default, because that is what ``tools.mcp.json`` publishes and what the
replication claims. ``toolset_only=True`` selects the other documented reading:
``create_label`` then disappears from ``tools/list`` *and* answers
``Unknown tool``, the way an absent tool does — a tool that exists but is hidden
would be a third behaviour nobody documented.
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
from service import OPERATIONS, Ctx, GmailError  # noqa: E402
from service.errors import InvalidArgument  # noqa: E402


class GmailServer:
    """A mock ``gmailmcp.googleapis.com`` bound to one episode database.

    One instance is one (episode × mailbox) pair. ``user`` exists only so a
    future cross-app scenario can point this surface at another seeded mailbox
    (owner decision D3 shares one frozen instant with Calendar and Salesforce);
    it is **not** a permission dimension, because this surface has none
    (decision D2 — OAuth scopes are metadata in ``schema.py`` and this layer
    never reads them).
    """

    def __init__(
        self,
        conn: sqlite3.Connection,
        *,
        actor: str = "agent",
        user: str | None = None,
        toolset_only: bool = False,
    ) -> None:
        self.conn = conn
        self.actor = actor
        self.user = user
        self.toolset_only = toolset_only
        self._tools = {
            tool["name"]: tool
            for tool in tool_schema.mcp_tools()
            if tool["_meta"]["google.inToolset"] or not toolset_only
        }
        self._validators = {
            name: jsonschema.Draft202012Validator(tool["inputSchema"])
            for name, tool in self._tools.items()
        }

    # -- discovery --------------------------------------------------------
    def list_tools(self) -> list[dict[str, Any]]:
        """The ``tools/list`` payload, identical to what the real server sends."""
        return list(self._tools.values())

    @property
    def endpoint(self) -> str:
        """The production URL this server stands in for."""
        return tool_schema.SERVER["endpoint"]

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
            if name not in self._tools or name not in OPERATIONS:
                raise InvalidArgument(f"Unknown tool: {name!r}")
            self._validate(name, arguments)

            ctx = Ctx.open(
                self.conn,
                user=self.user,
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
            # relabelled INVALID_ARGUMENT and blamed on the agent
            # (`service/__init__.py`, requirement 3).
            result = OPERATIONS[name](ctx, **arguments)
            self.conn.commit()
            return _ok(result)
        except GmailError as exc:
            # A refused request must not leave half-applied writes behind — and
            # on this surface a refused *read* must not leave `data_read` rows
            # behind either, so this is unconditional.
            self.conn.rollback()
            return _error(exc.to_dict())
        except Exception as exc:  # noqa: BLE001 - surface bugs as tool errors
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
    user: str | None = None,
    toolset_only: bool = False,
) -> GmailServer:
    """Copy the seed database and return a server bound to the copy."""
    seed = Path(seed_path) if seed_path else HERE / "state" / "seed.db"
    conn = dbkit.open_episode(seed, episode_path)
    return GmailServer(conn, actor=actor, user=user, toolset_only=toolset_only)


def open_episode_in_memory(
    *,
    seed_path: str | Path | None = None,
    actor: str = "agent",
    user: str | None = None,
    toolset_only: bool = False,
) -> GmailServer:
    seed = Path(seed_path) if seed_path else HERE / "state" / "seed.db"
    return GmailServer(
        dbkit.open_episode_in_memory(seed),
        actor=actor,
        user=user,
        toolset_only=toolset_only,
    )
