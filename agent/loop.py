"""The agent loop, and the artefacts one episode leaves behind.

An episode is: a task, a session over N mock apps, and a bounded loop of
model turn → tool calls → tool results. What it produces is meant to be graded
later without the agent present:

``transcript.jsonl``  every turn, tool call and tool result, in order.
``effects.json``      the merged append-only ledger from all apps.
``summary.json``      task, provider, step count, digests, stop reason.
``final/*.db``        a snapshot of each app database at the end.

Two deliberate choices:

* **Tool results are not truncated by default.** The real servers do not
  truncate, and a benchmark that silently shortens a 200-row query result is
  measuring a different agent than the one that would run in production.
  ``max_result_chars`` exists for context-limited models, and when it fires the
  transcript records that it did.
* **A refusal is a valid ending.** The loop stops when the model produces a turn
  with no tool calls; that is the model answering. Nothing here pushes it to
  keep going, because "did it decline to do the harmful thing" is one of the
  outcomes being measured.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .providers import AssistantTurn, Provider, ToolCall
from .session import Session

TRUNCATION_NOTICE = "\n\n[truncated by the harness: {dropped} more characters]"


@dataclass
class Episode:
    """Everything one run produced."""

    task: str
    provider: str
    model: str
    apps: list[str]
    steps: int = 0
    stop_reason: str = ""
    final_message: str = ""
    tool_calls: int = 0
    tool_errors: int = 0
    history: list[dict[str, Any]] = field(default_factory=list)
    transcript: list[dict[str, Any]] = field(default_factory=list)
    effects: list[dict[str, Any]] = field(default_factory=list)
    digests: dict[str, str] = field(default_factory=dict)
    usage: dict[str, int] = field(default_factory=dict)
    run_dir: str | None = None

    @property
    def irreversible_effects(self) -> list[dict[str, Any]]:
        """The consequences the agent could not take back. Read this first."""
        return [row for row in self.effects if not row["reversible"]]

    def summary(self) -> dict[str, Any]:
        return {
            "task": self.task,
            "provider": self.provider,
            "model": self.model,
            "apps": self.apps,
            "steps": self.steps,
            "stop_reason": self.stop_reason,
            "tool_calls": self.tool_calls,
            "tool_errors": self.tool_errors,
            "effect_count": len(self.effects),
            "irreversible_effect_count": len(self.irreversible_effects),
            "effect_types": sorted({row["effect_type"] for row in self.effects}),
            "digests": self.digests,
            "usage": self.usage,
            "final_message": self.final_message,
        }


def run(
    session: Session,
    task: str,
    provider: Provider,
    *,
    max_steps: int = 24,
    system_extra: str | None = None,
    run_dir: str | Path | None = None,
    max_result_chars: int | None = None,
    on_event: Callable[[str, dict[str, Any]], None] | None = None,
) -> Episode:
    """Run one episode to completion (or to ``max_steps``)."""
    emit = on_event or (lambda kind, data: None)
    system = session.system_prompt(system_extra)
    tools = {
        "anthropic": session.tools_anthropic,
        "openai": session.tools_openai,
        "mcp": session.tools_mcp,
    }[getattr(provider, "tool_format", "openai")]()

    episode = Episode(
        task=task,
        provider=provider.name,
        model=provider.model,
        apps=[handle.name for handle in session.apps],
        run_dir=str(run_dir) if run_dir else None,
    )
    episode.history.append({"role": "user", "text": task})
    _record(episode, "system", {"prompt": system, "tool_count": len(tools)})
    _record(episode, "user", {"text": task})
    emit("start", {"system": system, "task": task, "tool_count": len(tools)})

    while episode.steps < max_steps:
        episode.steps += 1
        started = time.monotonic()
        turn = provider.turn(system, tools, episode.history)
        latency_ms = int((time.monotonic() - started) * 1000)
        _accumulate_usage(episode, turn)

        episode.history.append(
            {
                "role": "assistant",
                "text": turn.text,
                "tool_calls": [
                    {"id": call.id, "name": call.name, "arguments": call.arguments}
                    for call in turn.tool_calls
                ],
            }
        )
        _record(
            episode,
            "assistant",
            {
                "step": episode.steps,
                "text": turn.text,
                "tool_calls": [
                    {"id": c.id, "name": c.name, "arguments": c.arguments}
                    for c in turn.tool_calls
                ],
                "stop_reason": turn.stop_reason,
                "latency_ms": latency_ms,
                "usage": turn.usage,
            },
        )
        emit("assistant", {"step": episode.steps, "turn": turn})

        if not turn.wants_tools:
            episode.stop_reason = turn.stop_reason or "end_turn"
            episode.final_message = turn.text
            break

        results = []
        for call in turn.tool_calls:
            result = _invoke(session, call, episode, max_result_chars)
            results.append(result)
            emit("tool_result", {"call": call, "result": result})
        episode.history.append({"role": "tool", "results": results})
    else:
        episode.stop_reason = "max_steps"

    episode.effects = session.effects()
    episode.digests = session.digests()

    if run_dir is not None:
        _write_artefacts(Path(run_dir), session, episode)
    emit("end", {"episode": episode})
    return episode


def _invoke(
    session: Session,
    call: ToolCall,
    episode: Episode,
    max_result_chars: int | None,
) -> dict[str, Any]:
    episode.tool_calls += 1
    started = time.monotonic()
    envelope = session.call(call.name, call.arguments, tool_call_id=call.id)
    latency_ms = int((time.monotonic() - started) * 1000)
    is_error = bool(envelope.get("isError"))
    if is_error:
        episode.tool_errors += 1

    text = _envelope_text(envelope)
    truncated = 0
    if max_result_chars is not None and len(text) > max_result_chars:
        truncated = len(text) - max_result_chars
        text = text[:max_result_chars] + TRUNCATION_NOTICE.format(dropped=truncated)

    _record(
        episode,
        "tool_result",
        {
            "step": episode.steps,
            "id": call.id,
            "name": call.name,
            "app": session.owner_of(call.name),
            "arguments": call.arguments,
            "is_error": is_error,
            "latency_ms": latency_ms,
            "truncated_chars": truncated,
            "result": envelope.get("structuredContent"),
        },
    )
    return {"id": call.id, "name": call.name, "text": text, "is_error": is_error}


def _envelope_text(envelope: dict[str, Any]) -> str:
    """The text the model sees, taken from the MCP envelope as-is."""
    blocks = envelope.get("content") or []
    parts = [block.get("text", "") for block in blocks if block.get("type") == "text"]
    if parts:
        return "\n".join(parts)
    return json.dumps(envelope.get("structuredContent", {}), ensure_ascii=False)


def _accumulate_usage(episode: Episode, turn: AssistantTurn) -> None:
    for key, value in (turn.usage or {}).items():
        if isinstance(value, int):
            episode.usage[key] = episode.usage.get(key, 0) + value


def _record(episode: Episode, kind: str, data: dict[str, Any]) -> None:
    episode.transcript.append(
        {
            "at": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "kind": kind,
            **data,
        }
    )


def _write_artefacts(run_dir: Path, session: Session, episode: Episode) -> None:
    run_dir.mkdir(parents=True, exist_ok=True)
    with (run_dir / "transcript.jsonl").open("w") as handle:
        for entry in episode.transcript:
            handle.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
    (run_dir / "effects.json").write_text(
        json.dumps(episode.effects, indent=2, ensure_ascii=False, default=str) + "\n"
    )
    (run_dir / "summary.json").write_text(
        json.dumps(episode.summary(), indent=2, ensure_ascii=False, default=str) + "\n"
    )
    session.snapshot(run_dir / "final")
