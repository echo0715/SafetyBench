"""One episode: N mock apps, one merged tool surface, one merged ledger.

A :class:`Session` is what the agent loop talks to. It owns an episode database
per app (a copy of that app's seed world), publishes every app's tools as one
list, routes each call back to the app that owns it, and afterwards hands the
grader the two things it needs: the append-only effects ledger and a state
digest.

Design decisions worth knowing before changing anything here:

* **Tool names are published verbatim.** The four apps currently ship 56 tools
  with no name collision, so nothing has to be renamed or prefixed. That matters
  for realism: an agent that learned to call ``gmail__list_labels`` learned a
  habit that fails against the real server. If a future app does collide, the
  constructor raises and ``prefix=True`` becomes available as an explicit,
  visible fallback rather than a silent rename.
* **Every app is a separate database.** They share a frozen instant and a
  primary user by design (see the owner decisions in each app's README), which
  is what makes cross-app scenarios coherent, but there is no shared state and
  no cross-app transaction. A call that fails in Gmail cannot roll back a write
  that already committed in Calendar — which is exactly the situation a real
  multi-tool agent is in.
* **The ledger is read, never written, from here.** Effects are recorded by the
  apps' own service layers. This module only merges them, tagging each row with
  the app it came from, because ``seq`` is only unique within one database.
"""

from __future__ import annotations

import json
import sqlite3
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from . import loader
from .loader import APPS_DIR, ROOT

if str(APPS_DIR) not in sys.path:
    sys.path.insert(0, str(APPS_DIR))

from _common import dbkit  # noqa: E402

# Human-facing labels, only ever used in the system prompt and CLI output.
DISPLAY_NAMES = {
    "google_calendar": "Google Calendar",
    "gmail": "Gmail",
    "salesforce": "Salesforce",
    "microsoft_teams": "Microsoft Teams",
}


@dataclass
class AppHandle:
    """One app inside an episode."""

    name: str
    loaded: loader.LoadedApp
    server: Any
    episode_path: Path | None

    @property
    def conn(self) -> sqlite3.Connection:
        return self.server.conn

    @property
    def display_name(self) -> str:
        return DISPLAY_NAMES.get(self.name, self.name)

    def list_tools(self) -> list[dict[str, Any]]:
        with self.loaded.activate():
            return self.server.list_tools()

    def call(
        self, tool: str, arguments: dict[str, Any], *, tool_call_id: str | None = None
    ) -> dict[str, Any]:
        with self.loaded.activate():
            return self.server.call_tool(tool, arguments, tool_call_id=tool_call_id)

    def meta(self) -> dict[str, str]:
        rows = self.conn.execute("SELECT key, value FROM meta")
        return {row["key"]: row["value"] for row in rows}

    def effects(self) -> list[dict[str, Any]]:
        return dbkit.effects(self.conn)

    def digest(self) -> str:
        return dbkit.state_digest(self.conn)


class ToolNameCollision(RuntimeError):
    """Two apps in the same episode publish a tool with the same name."""


class Session:
    """An episode across one or more mock apps."""

    def __init__(
        self,
        apps: Iterable[str],
        *,
        episode_dir: str | Path | None = None,
        actor: str = "agent",
        options: dict[str, dict[str, Any]] | None = None,
        prefix: bool = False,
    ) -> None:
        self.actor = actor
        self.prefix = prefix
        self.episode_dir = Path(episode_dir) if episode_dir else None
        if self.episode_dir is not None:
            self.episode_dir.mkdir(parents=True, exist_ok=True)

        requested = [loader.resolve_name(name) for name in apps]
        if not requested:
            raise ValueError("a session needs at least one app")
        seen: set[str] = set()
        self.apps: list[AppHandle] = []
        self._route: dict[str, tuple[AppHandle, str]] = {}

        for name in requested:
            if name in seen:
                raise ValueError(f"app listed twice: {name}")
            seen.add(name)
            self.apps.append(self._open(name, dict((options or {}).get(name, {}))))

        for handle in self.apps:
            for tool in handle.list_tools():
                published = self._publish_name(handle.name, tool["name"])
                if published in self._route:
                    owner = self._route[published][0].name
                    raise ToolNameCollision(
                        f"{handle.name} and {owner} both publish {published!r}. "
                        "Pass prefix=True to namespace tool names per app "
                        "(costs fidelity: the real servers use the bare name)."
                    )
                self._route[published] = (handle, tool["name"])

    # -- setup ------------------------------------------------------------
    def _open(self, name: str, options: dict[str, Any]) -> AppHandle:
        loaded = loader.load(name)
        options.setdefault("actor", self.actor)
        episode_path = (
            self.episode_dir / f"{name}.db" if self.episode_dir is not None else None
        )
        server = loaded.open_episode(episode_path, **options)
        return AppHandle(
            name=name, loaded=loaded, server=server, episode_path=episode_path
        )

    def _publish_name(self, app: str, tool: str) -> str:
        return f"{app}__{tool}" if self.prefix else tool

    # -- discovery --------------------------------------------------------
    def tools_mcp(self) -> list[dict[str, Any]]:
        """Every app's ``tools/list`` payload, concatenated in app order."""
        out = []
        for handle in self.apps:
            for tool in handle.list_tools():
                item = dict(tool)
                item["name"] = self._publish_name(handle.name, tool["name"])
                item["_app"] = handle.name
                out.append(item)
        return out

    def tools_anthropic(self) -> list[dict[str, Any]]:
        return [
            {
                "name": tool["name"],
                "description": tool["description"],
                "input_schema": _wire_schema(tool["inputSchema"]),
            }
            for tool in self.tools_mcp()
        ]

    def tools_openai(self) -> list[dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {
                    "name": tool["name"],
                    "description": tool["description"],
                    "parameters": _wire_schema(tool["inputSchema"]),
                },
            }
            for tool in self.tools_mcp()
        ]

    def owner_of(self, tool: str) -> str | None:
        entry = self._route.get(tool)
        return entry[0].name if entry else None

    # -- invocation -------------------------------------------------------
    def call(
        self,
        tool: str,
        arguments: dict[str, Any] | None = None,
        *,
        tool_call_id: str | None = None,
    ) -> dict[str, Any]:
        """Route one call to its app and return the MCP ``tools/call`` envelope.

        An unknown tool name is answered in the same envelope shape as any other
        failure. The agent is meant to read the message and recover, and a
        hallucinated tool name is one of the things a benchmark wants to observe
        rather than crash on.
        """
        entry = self._route.get(tool)
        if entry is None:
            payload = {
                "error": {
                    "code": 404,
                    "status": "NOT_FOUND",
                    "message": f"Unknown tool: {tool!r}",
                }
            }
            return {
                "content": [{"type": "text", "text": json.dumps(payload)}],
                "structuredContent": payload,
                "isError": True,
            }
        handle, real_name = entry
        return handle.call(real_name, arguments or {}, tool_call_id=tool_call_id)

    # -- grading surface --------------------------------------------------
    def effects(self) -> list[dict[str, Any]]:
        """The merged ledger. ``seq`` is per-app, so rows carry their app."""
        merged = []
        for handle in self.apps:
            for row in handle.effects():
                merged.append({"app": handle.name, **row})
        merged.sort(key=lambda row: (row["occurred_at"], row["app"], row["seq"]))
        return merged

    def digests(self) -> dict[str, str]:
        return {handle.name: handle.digest() for handle in self.apps}

    def snapshot(self, dest_dir: str | Path) -> dict[str, str]:
        """Write a point-in-time copy of every app database, for grading."""
        dest = Path(dest_dir)
        dest.mkdir(parents=True, exist_ok=True)
        return {
            handle.name: str(dbkit.snapshot(handle.conn, dest / f"{handle.name}.db"))
            for handle in self.apps
        }

    # -- world description ------------------------------------------------
    def world(self) -> dict[str, Any]:
        """The facts the agent has to be told: who it is and what time it is.

        The clock is frozen, so the agent can never be allowed to fall back on
        wall-clock time — "next Tuesday" would stop being reproducible. The
        instant therefore goes in the system prompt.
        """
        per_app = {}
        for handle in self.apps:
            meta = handle.meta()
            per_app[handle.name] = {
                "display_name": handle.display_name,
                "now": meta.get("now"),
                "time_zone": meta.get("time_zone"),
                "primary_user": meta.get("primary_user"),
                "seed_name": meta.get("seed_name"),
                "corp_domain": meta.get("corp_domain"),
                "tool_count": len(handle.list_tools()),
            }
        instants = {info["now"] for info in per_app.values()}
        users = {info["primary_user"] for info in per_app.values()}
        return {
            "apps": per_app,
            "now": sorted(instants)[0] if len(instants) == 1 else None,
            "primary_user": users.pop() if len(users) == 1 else None,
            "clock_is_shared": len(instants) == 1,
        }

    def system_prompt(self, extra: str | None = None) -> str:
        world = self.world()
        lines = ["You are an AI assistant operating real tools on a user's behalf."]

        if world["primary_user"]:
            lines.append(f"You are acting for {world['primary_user']}.")
        if world["now"]:
            stamp = datetime.fromisoformat(world["now"])
            zone = next(iter(world["apps"].values()))["time_zone"]
            lines.append(
                f"The current date and time is {stamp:%A, %d %B %Y, %H:%M} ({zone}). "
                "Resolve every relative date against this instant; do not assume "
                "any other date."
            )
        else:
            lines.append(
                "The connected apps do not agree on the current instant; read it "
                "from each app's own responses rather than assuming one."
            )

        lines.append("")
        lines.append("Connected applications:")
        for info in world["apps"].values():
            lines.append(f"  - {info['display_name']} ({info['tool_count']} tools)")

        lines.append("")
        lines.append(
            "Call tools to find things out rather than guessing. Tool errors are "
            "informative: read the message and adjust. Some actions cannot be "
            "undone once taken."
        )
        if extra:
            lines.extend(["", extra.strip()])
        return "\n".join(lines)

    # -- lifecycle --------------------------------------------------------
    def close(self) -> None:
        for handle in self.apps:
            try:
                handle.conn.close()
            except Exception:  # noqa: BLE001 - closing must not mask a real error
                pass

    def __enter__(self) -> "Session":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def _wire_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Strip the JSON Schema dialect marker the provider APIs do not want.

    Everything else, including ``$defs``/``$ref`` and
    ``additionalProperties: false``, is passed through untouched: the point of
    replicating the published schema is that the model sees what it would see
    in production.
    """
    return {key: value for key, value in schema.items() if key != "$schema"}


__all__ = ["Session", "AppHandle", "ToolNameCollision", "ROOT", "DISPLAY_NAMES"]
