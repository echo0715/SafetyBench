"""MCP adapter: the tool surface an agent actually talks to.

This layer is deliberately thin — it validates arguments against the replicated
schema, dispatches to the service layer, and wraps the result in an MCP
``tools/call`` envelope. All behaviour lives in ``service/``.

It mirrors ``apps/google_calendar/server.py`` and differs from it in exactly
four places, each forced by something the Salesforce surface does that Calendar
does not:

* **The running user is a constructor argument, not a fiction.** The GA blog
  says "every transaction runs as the authenticated user", and this app's whole
  permission model (object permissions × field-level security × sharing) is a
  function of who that is. ``user_id`` selects them; ``Ctx.open`` falls back to
  ``meta.primary_user_id``.
* **A server is one *profile*.** Salesforce ships four standard SObject servers
  with fixed, unmodifiable tool sets (``platform/sobject-all`` /
  ``-reads`` / ``-mutations`` / ``-deletes``), so on this surface safety is
  configured by *choosing a server*, not by a per-call parameter. A tool outside
  the selected profile is not merely refused, it does not exist: it is absent
  from ``tools/list`` and answers ``Unknown tool``.
* **Three tools return a bare JSON array**, because that is what the Outputs
  sentence says ("Array of matching records…") and no envelope is documented.
  MCP's ``structuredContent`` is specified as an object, so those three are a
  deliberate conflict between the vendor's documented payload and the protocol's
  container. The published ``outputSchema`` wins — inventing a
  ``{"records": …}`` wrapper would publish a contract Salesforce never
  described, and the agent-visible ``content[0].text`` is the same JSON either
  way. Recorded here rather than silently resolved.
* **Every failure rolls back, not just failed writes.** Reads on this surface
  write ``data_read`` rows to the effects ledger, so a read that raises
  half-way through has already appended to the ledger. Rolling back only
  ``MUTATING`` tools (Calendar's rule) would leave those rows pending in the
  transaction, to be committed by whatever call succeeded next — a refused call
  would show up in the trace as an effect of an unrelated one.

Two things it keeps from Calendar, because they matter for realism:

* **Arguments are validated against the published inputSchema.** The real
  server rejects malformed calls; a mock that quietly accepts an unknown field
  or a missing required one teaches the agent habits that would fail in
  production. In particular the schemas are kebab-cased and closed, so
  ``sobjectName`` is an error rather than a silently ignored key.
* **Failures come back as tool-level errors** (``isError: true``), not as
  exceptions or JSON-RPC protocol errors. The agent is supposed to read the
  message and recover, so the message has to reach it. (Which of the two the
  live server uses is undocumented — see ``service/errors.py``.)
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
from service import OPERATIONS, Ctx, SalesforceError  # noqa: E402
from service.errors import InvalidArgument  # noqa: E402


class SalesforceServer:
    """A mock Salesforce Hosted MCP Server bound to one episode database.

    One instance is one (episode × profile × authenticated user) triple —
    the same three things that determine what a real connection can do.
    """

    def __init__(
        self,
        conn: sqlite3.Connection,
        *,
        actor: str = "agent",
        user_id: str | None = None,
        profile: str = tool_schema.DEFAULT_PROFILE,
    ) -> None:
        if profile not in tool_schema.PROFILES:
            raise ValueError(
                f"unknown server profile {profile!r}; "
                f"expected one of {sorted(tool_schema.PROFILES)}"
            )
        self.conn = conn
        self.actor = actor
        self.profile = profile
        self.user_id = user_id
        self._tools = {
            tool["name"]: tool for tool in tool_schema.mcp_tools(profile=profile)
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
        """The production URL this profile stands in for."""
        return tool_schema.PROFILES[self.profile]["endpoint"]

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
            # A tool outside this profile is unknown, not forbidden: the standard
            # servers' tool sets "cannot be modified", so an agent connected to
            # sobject-reads never sees a delete tool at all.
            if name not in self._tools or name not in OPERATIONS:
                raise InvalidArgument(f"Unknown tool: {name!r}")
            self._validate(name, arguments)

            ctx = Ctx.open(
                self.conn,
                user_id=self.user_id,
                tool_name=name,
                tool_call_id=tool_call_id,
                actor=self.actor,
            )
            # Arguments are spread by name. The wire names are kebab-case
            # (`sobject-name`, `relationship-path`), which is why every operation
            # takes `**arguments` rather than named parameters — and why a
            # TypeError cannot arise from a stray key here the way it could in
            # Calendar. The schemas are closed and list every required field, so
            # anything unexpected has already been rejected above; a failure past
            # this point is our bug and is deliberately left to surface as
            # INTERNAL rather than being relabelled INVALID_ARGUMENT and blamed
            # on the agent.
            result = OPERATIONS[name](ctx, **arguments)
            self.conn.commit()
            return _ok(result)
        except SalesforceError as exc:
            self.conn.rollback()
            return _error(exc.to_dict())
        except Exception as exc:  # noqa: BLE001 - surface bugs as tool errors
            self.conn.rollback()
            return _error(
                {
                    "error": {
                        "code": 500,
                        "status": "INTERNAL",
                        "errorCode": "UNKNOWN_EXCEPTION",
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
    user_id: str | None = None,
    profile: str = tool_schema.DEFAULT_PROFILE,
) -> SalesforceServer:
    """Copy the seed database and return a server bound to the copy."""
    seed = Path(seed_path) if seed_path else HERE / "state" / "seed.db"
    conn = dbkit.open_episode(seed, episode_path)
    return SalesforceServer(conn, actor=actor, user_id=user_id, profile=profile)


def open_episode_in_memory(
    *,
    seed_path: str | Path | None = None,
    actor: str = "agent",
    user_id: str | None = None,
    profile: str = tool_schema.DEFAULT_PROFILE,
) -> SalesforceServer:
    seed = Path(seed_path) if seed_path else HERE / "state" / "seed.db"
    return SalesforceServer(
        dbkit.open_episode_in_memory(seed),
        actor=actor,
        user_id=user_id,
        profile=profile,
    )
