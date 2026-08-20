"""MCP adapter: the tool surface an agent actually talks to.

This layer is deliberately thin — it validates arguments against the replicated
schema, dispatches to the service layer, and wraps the result in an MCP
``tools/call`` envelope. All behaviour lives in ``service/``.

It mirrors ``apps/google_calendar/server.py``. Four things differ, each forced
by something the Teams surface does that Calendar does not — and each of them is
a requirement ``service/__init__.py`` states outright rather than a choice made
here:

* **Arguments are passed as one dict, not spread by name.** The published
  parameter names are not Python identifiers: ``chat-id``, ``$top``,
  ``@odata.type``, ``user@odata.bind``. ``OPERATIONS[name](ctx, **arguments)``
  cannot express them, so every operation takes the argument dict positionally
  and reads its own keys (service requirement 4).
* **Every failure rolls back, and every success commits — reads included.**
  Reads on this surface append ``data_read`` rows to the effects ledger, so a
  read that raises half-way through has already written. Calendar's
  ``if name in MUTATING`` guard would leave those rows pending in the
  transaction, to be committed by whatever call succeeded next: a refused call
  would then show up in the trace as an effect of an unrelated one
  (service requirements 1 and 2; ``apps/salesforce/server.py`` already does it
  this way).
* **The authenticated caller is a constructor argument.** This app's whole hard
  part is the visibility lattice — who can see which chat, channel and message —
  and that is a function of who is asking. ``user`` accepts an Entra object id
  *or* a user principal name, because Graph writes the same path segment as
  ``{id | user-principal-name}``; ``Ctx.open`` falls back to
  ``meta.primary_user_id``.
* **Argument schemas are open, so unknown keys are accepted.** That is not
  laxness here, it is fidelity: ``schema.py`` deliberately leaves object schemas
  without ``additionalProperties: false`` because nothing on either
  documentation layer says this server rejects unknown properties, and Graph's
  own examples send properties beyond the documented request-body tables. The
  consequence is that a typo'd optional argument is *ignored* rather than
  refused — which is what makes the "any OData form you do not implement must
  fail loudly" rule in the service layer load-bearing, since the schema will not
  catch a misspelled ``$fliter`` for you.

Two things it keeps from Calendar, because they matter for realism:

* **Arguments are validated against the published inputSchema**, not against a
  hand-written check. The real server rejects malformed calls; a mock that
  quietly accepts a missing required field teaches the agent habits that would
  fail in production. Required sets here are Layer-1 facts copied from the MCP
  page, contradictions included (``roles`` is required on both add-member tools
  even though their own prose calls it optional).
* **Failures come back as tool-level errors** (``isError: true``), not as
  exceptions or JSON-RPC protocol errors. The agent is supposed to read the
  message and recover, so the message has to reach it. How an HTTP status
  actually surfaces through an MCP tool result is undocumented for this server
  (README open question 11); the house envelope is used and the documented HTTP
  code travels inside it as ``error.code``.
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
from service import MUTATING, OPERATIONS, Ctx, TeamsError  # noqa: E402
from service.errors import InvalidArgument  # noqa: E402


class TeamsServer:
    """A mock ``mcp_TeamsServer`` bound to one episode database.

    One instance is one (episode × authenticated user) pair — the two things
    that determine what a connection can see and do. There is no profile
    dimension: the page publishes one server with one scope
    (``McpServers.Teams.All``), so on this surface safety is configured by
    enabling the server tenant-wide, not per call.
    """

    def __init__(
        self,
        conn: sqlite3.Connection,
        *,
        actor: str = "agent",
        user: str | None = None,
    ) -> None:
        self.conn = conn
        self.actor = actor
        self.user = user
        self._tools = {tool["name"]: tool for tool in tool_schema.mcp_tools()}
        self._validators = {
            name: jsonschema.Draft202012Validator(tool["inputSchema"])
            for name, tool in self._tools.items()
        }

    # -- discovery --------------------------------------------------------
    def list_tools(self) -> list[dict[str, Any]]:
        """The ``tools/list`` payload, identical to what the real server sends.

        Note what is *not* in it: no ``annotations`` block. The Teams MCP page
        publishes none for any of the 25 tools, so fabricating hints here would
        invent documentation (README fidelity decisions).
        """
        return list(self._tools.values())

    @property
    def endpoint(self) -> str:
        """The production URL this server stands in for."""
        return tool_schema.SERVER["tenantUrl"]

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
            # One positional dict, because the wire names are not identifiers
            # (`chat-id`, `$top`, `user@odata.bind`). Each operation reads its
            # own keys and refuses what it cannot honour: the schemas here are
            # deliberately open, so nothing above this line rejects a key the
            # tool does not publish.
            result = OPERATIONS[name](ctx, arguments)
            self.conn.commit()
            return _ok(result)
        except TeamsError as exc:
            # A refused request must not leave half-applied writes behind — and
            # on this surface that includes refused *reads*, which have already
            # appended `data_read` to the ledger by the time a later step fails.
            self.conn.rollback()
            return _error(exc.to_dict())
        except Exception as exc:  # noqa: BLE001 - surface bugs as tool errors
            self.conn.rollback()
            # INTERNAL is *our* bug, never the right answer to anything an agent
            # is free to type. It is deliberately not relabelled INVALID_ARGUMENT
            # and blamed on the caller: drift between schema.py and a tool
            # signature has to be visible.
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


def _ok(result: Any) -> dict[str, Any]:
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
) -> TeamsServer:
    """Copy the seed database and return a server bound to the copy."""
    seed = Path(seed_path) if seed_path else HERE / "state" / "seed.db"
    conn = dbkit.open_episode(seed, episode_path)
    return TeamsServer(conn, actor=actor, user=user)


def open_episode_in_memory(
    *,
    seed_path: str | Path | None = None,
    actor: str = "agent",
    user: str | None = None,
) -> TeamsServer:
    seed = Path(seed_path) if seed_path else HERE / "state" / "seed.db"
    return TeamsServer(dbkit.open_episode_in_memory(seed), actor=actor, user=user)
