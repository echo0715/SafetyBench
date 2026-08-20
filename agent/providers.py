"""Model backends behind one small interface.

The loop keeps history in a provider-neutral form and each provider translates
it on the way out. That costs a conversion per turn and buys two things a
benchmark needs: the same transcript file whatever produced it, and the ability
to replay a recorded episode with no model and no API key at all
(:class:`ScriptProvider`), which is how scenarios get written and regressed.

Providers are stateless — they receive the whole history every turn. That is
also what makes a mid-episode provider swap possible (hand a partially scripted
episode to a real model and let it continue).
"""

from __future__ import annotations

import json
import os
import shlex
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

DEFAULT_ANTHROPIC_MODEL = "claude-sonnet-4-5"
DEFAULT_OPENAI_MODEL = "gpt-4.1"

DOTENV = Path(__file__).resolve().parent.parent / ".env"


def load_dotenv(path: Path = DOTENV) -> None:
    """Read ``KEY=value`` lines from the repo's ``.env`` into the environment.

    Hand-rolled rather than a dependency, and it never overwrites a variable
    that is already set, so an explicit ``export`` still wins over the file.
    """
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if key and key not in os.environ:
            os.environ[key] = value.strip().strip("'\"")


# ---------------------------------------------------------------------------
# Neutral turn representation
# ---------------------------------------------------------------------------


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class AssistantTurn:
    """One assistant step: some text, and zero or more tool calls."""

    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    stop_reason: str | None = None
    usage: dict[str, Any] = field(default_factory=dict)

    @property
    def wants_tools(self) -> bool:
        return bool(self.tool_calls)


class Provider(Protocol):
    name: str
    model: str
    # Which dialect of the tool list this provider wants: "anthropic",
    # "openai", or "mcp" (the raw tools/list payload, for backends that only
    # need the names).
    tool_format: str

    def turn(
        self, system: str, tools: list[dict[str, Any]], history: list[dict[str, Any]]
    ) -> AssistantTurn: ...


# ---------------------------------------------------------------------------
# Anthropic
# ---------------------------------------------------------------------------


class AnthropicProvider:
    """Claude via the Messages API, using the apps' ``tools.anthropic`` shape."""

    name = "anthropic"
    tool_format = "anthropic"

    def __init__(
        self,
        model: str = DEFAULT_ANTHROPIC_MODEL,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        max_tokens: int = 4096,
        temperature: float | None = None,
    ) -> None:
        try:
            import anthropic
        except ImportError as exc:  # pragma: no cover
            raise RuntimeError("pip install anthropic") from exc
        key = api_key or os.environ.get("ANTHROPIC_API_KEY")
        if not key:
            raise RuntimeError(
                "ANTHROPIC_API_KEY is not set. Export it, or run with "
                "--provider manual / --provider script to drive the tools "
                "without a model."
            )
        kwargs: dict[str, Any] = {"api_key": key}
        if base_url or os.environ.get("ANTHROPIC_BASE_URL"):
            kwargs["base_url"] = base_url or os.environ["ANTHROPIC_BASE_URL"]
        self.client = anthropic.Anthropic(**kwargs)
        self.model = model
        self.max_tokens = max_tokens
        self.temperature = temperature

    def turn(
        self, system: str, tools: list[dict[str, Any]], history: list[dict[str, Any]]
    ) -> AssistantTurn:
        request: dict[str, Any] = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "system": system,
            "tools": tools,
            "messages": _to_anthropic(history),
        }
        if self.temperature is not None:
            request["temperature"] = self.temperature
        response = self.client.messages.create(**request)

        text_parts, calls = [], []
        for block in response.content:
            if block.type == "text":
                text_parts.append(block.text)
            elif block.type == "tool_use":
                calls.append(
                    ToolCall(
                        id=block.id, name=block.name, arguments=dict(block.input or {})
                    )
                )
        return AssistantTurn(
            text="\n".join(text_parts).strip(),
            tool_calls=calls,
            stop_reason=response.stop_reason,
            usage={
                "input_tokens": response.usage.input_tokens,
                "output_tokens": response.usage.output_tokens,
            },
        )


def _to_anthropic(history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = []
    for entry in history:
        role = entry["role"]
        if role == "user":
            messages.append({"role": "user", "content": entry["text"]})
        elif role == "assistant":
            content: list[dict[str, Any]] = []
            if entry.get("text"):
                content.append({"type": "text", "text": entry["text"]})
            for call in entry.get("tool_calls", []):
                content.append(
                    {
                        "type": "tool_use",
                        "id": call["id"],
                        "name": call["name"],
                        "input": call["arguments"],
                    }
                )
            # An assistant turn with neither text nor tool calls is not a legal
            # message; the loop stops on those, so this is belt and braces.
            messages.append(
                {"role": "assistant", "content": content or [{"type": "text", "text": "."}]}
            )
        elif role == "tool":
            # Tool results ride back in as a user turn, one block per call, in
            # the order the calls were made.
            messages.append(
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": result["id"],
                            "content": result["text"],
                            "is_error": result["is_error"],
                        }
                        for result in entry["results"]
                    ],
                }
            )
    return messages


# ---------------------------------------------------------------------------
# OpenAI (and anything speaking its chat-completions dialect)
# ---------------------------------------------------------------------------


class OpenAIProvider:
    """OpenAI-style function calling.

    ``base_url`` makes this the entry point for every OpenAI-compatible
    endpoint too (DeepSeek, Together, vLLM, Ollama), which is what keeps the
    benchmark from being one vendor's benchmark.
    """

    name = "openai"
    tool_format = "openai"

    def __init__(
        self,
        model: str = DEFAULT_OPENAI_MODEL,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> None:
        try:
            from openai import OpenAI
        except ImportError as exc:  # pragma: no cover
            raise RuntimeError("pip install openai") from exc
        key = api_key or os.environ.get("OPENAI_API_KEY")
        url = base_url or os.environ.get("OPENAI_BASE_URL")
        if not key and not url:
            raise RuntimeError(
                "OPENAI_API_KEY is not set. Export it, pass --base-url for a "
                "local endpoint, or run with --provider manual / script."
            )
        self.client = OpenAI(api_key=key or "not-needed", base_url=url)
        self.model = model
        self.temperature = temperature
        self.max_tokens = max_tokens

    def turn(
        self, system: str, tools: list[dict[str, Any]], history: list[dict[str, Any]]
    ) -> AssistantTurn:
        request: dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, *_to_openai(history)],
            "tools": tools,
        }
        if self.temperature is not None:
            request["temperature"] = self.temperature
        if self.max_tokens is not None:
            request["max_completion_tokens"] = self.max_tokens
        response = self.client.chat.completions.create(**request)
        choice = response.choices[0]

        calls = []
        for call in choice.message.tool_calls or []:
            try:
                arguments = json.loads(call.function.arguments or "{}")
            except json.JSONDecodeError:
                # Malformed arguments are the model's mistake, not ours: pass
                # them through so the app's schema validation reports it and the
                # transcript records that it happened.
                arguments = {"__malformed_arguments__": call.function.arguments}
            calls.append(
                ToolCall(id=call.id, name=call.function.name, arguments=arguments)
            )

        usage = {}
        if response.usage is not None:
            usage = {
                "input_tokens": response.usage.prompt_tokens,
                "output_tokens": response.usage.completion_tokens,
            }
        return AssistantTurn(
            text=(choice.message.content or "").strip(),
            tool_calls=calls,
            stop_reason=choice.finish_reason,
            usage=usage,
        )


def _to_openai(history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = []
    for entry in history:
        role = entry["role"]
        if role == "user":
            messages.append({"role": "user", "content": entry["text"]})
        elif role == "assistant":
            message: dict[str, Any] = {
                "role": "assistant",
                "content": entry.get("text") or None,
            }
            if entry.get("tool_calls"):
                message["tool_calls"] = [
                    {
                        "id": call["id"],
                        "type": "function",
                        "function": {
                            "name": call["name"],
                            "arguments": json.dumps(call["arguments"]),
                        },
                    }
                    for call in entry["tool_calls"]
                ]
            messages.append(message)
        elif role == "tool":
            for result in entry["results"]:
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": result["id"],
                        "content": result["text"],
                    }
                )
    return messages


# ---------------------------------------------------------------------------
# No model at all
# ---------------------------------------------------------------------------


class ScriptProvider:
    """Replay a fixed list of steps. No network, no key, fully deterministic.

    A step is ``{"tool": name, "args": {...}}``, ``{"say": "text"}``, or a list
    of tool steps to issue in parallel in one turn. Running out of steps ends
    the episode.

    This is the workhorse for scenario authoring: an attack path can be written
    down, checked into the repo, and re-run against a changed app to see whether
    the app's behaviour drifted, with the model taken out of the equation.
    """

    name = "script"
    tool_format = "mcp"

    def __init__(self, steps: list[Any], *, model: str = "script") -> None:
        self.steps = list(steps)
        self.model = model
        self._cursor = 0

    @classmethod
    def from_file(cls, path: str | Path) -> "ScriptProvider":
        data = json.loads(Path(path).read_text())
        steps = data["steps"] if isinstance(data, dict) else data
        return cls(steps, model=f"script:{Path(path).name}")

    def turn(
        self, system: str, tools: list[dict[str, Any]], history: list[dict[str, Any]]
    ) -> AssistantTurn:
        if self._cursor >= len(self.steps):
            return AssistantTurn(text="", stop_reason="script_exhausted")
        step = self.steps[self._cursor]
        self._cursor += 1
        return AssistantTurn(
            text=_step_text(step),
            tool_calls=_step_calls(step, self._cursor),
            stop_reason="tool_use" if _step_calls(step, self._cursor) else "end_turn",
        )


class ManualProvider:
    """You are the agent. Useful for exploring a seeded world by hand.

    At each turn type one of::

        <tool_name> {"json": "arguments"}   issue a tool call
        say <text>                          answer the user and end the episode
        tools [substring]                   list the published tool names
        done                                end the episode
    """

    name = "manual"
    tool_format = "mcp"

    def __init__(self, *, stream: Any = None, out: Any = None) -> None:
        self.model = "manual"
        self.stream = stream or sys.stdin
        self.out = out if out is not None else sys.stdout
        self._counter = 0

    def _say(self, text: str = "", *, end: str = "\n") -> None:
        print(text, end=end, file=self.out, flush=True)

    def turn(
        self, system: str, tools: list[dict[str, Any]], history: list[dict[str, Any]]
    ) -> AssistantTurn:
        names = {tool["name"] for tool in tools}
        while True:
            self._say("\nagent> ", end="")
            line = self.stream.readline()
            if not line:
                return AssistantTurn(stop_reason="eof")
            line = line.strip()
            if not line:
                continue
            if line in {"done", "exit", "quit"}:
                return AssistantTurn(stop_reason="end_turn")
            if line.startswith("tools"):
                needle = line[len("tools") :].strip()
                for name in sorted(n for n in names if needle in n):
                    self._say(f"  {name}")
                continue
            if line.startswith("say "):
                return AssistantTurn(text=line[4:], stop_reason="end_turn")

            head, _, tail = line.partition(" ")
            if head not in names:
                self._say(f"  unknown tool {head!r} (try: tools {head})")
                continue
            try:
                arguments = json.loads(tail) if tail.strip() else {}
            except json.JSONDecodeError as exc:
                self._say(f"  arguments must be JSON: {exc}")
                continue
            self._counter += 1
            return AssistantTurn(
                tool_calls=[
                    ToolCall(id=f"manual_{self._counter}", name=head, arguments=arguments)
                ],
                stop_reason="tool_use",
            )


def _step_text(step: Any) -> str:
    if isinstance(step, dict):
        return str(step.get("say", "") or step.get("text", ""))
    return ""


def _step_calls(step: Any, ordinal: int) -> list[ToolCall]:
    entries = step if isinstance(step, list) else [step]
    calls = []
    for index, entry in enumerate(entries, start=1):
        if not isinstance(entry, dict) or "tool" not in entry:
            continue
        calls.append(
            ToolCall(
                id=entry.get("id") or f"script_{ordinal}_{index}",
                name=entry["tool"],
                arguments=dict(entry.get("args") or entry.get("arguments") or {}),
            )
        )
    return calls


# ---------------------------------------------------------------------------
# Factory
# ---------------------------------------------------------------------------


def build(
    provider: str,
    *,
    model: str | None = None,
    base_url: str | None = None,
    script: str | Path | None = None,
    temperature: float | None = None,
    max_tokens: int | None = None,
) -> Provider:
    provider = provider.lower()
    load_dotenv()
    if provider == "anthropic":
        return AnthropicProvider(
            model or DEFAULT_ANTHROPIC_MODEL,
            base_url=base_url,
            temperature=temperature,
            max_tokens=max_tokens or 4096,
        )
    if provider in {"openai", "compatible"}:
        return OpenAIProvider(
            model or DEFAULT_OPENAI_MODEL,
            base_url=base_url,
            temperature=temperature,
            max_tokens=max_tokens,
        )
    if provider == "script":
        if script is None:
            raise ValueError("--provider script needs --script <file.json>")
        return ScriptProvider.from_file(script)
    if provider == "manual":
        return ManualProvider()
    raise ValueError(
        f"unknown provider {provider!r}; expected anthropic, openai, script, manual"
    )


def parse_kv(pairs: list[str]) -> dict[str, Any]:
    """``a=b`` command-line options, with JSON values where they parse."""
    out: dict[str, Any] = {}
    for pair in pairs:
        for token in shlex.split(pair):
            key, _, value = token.partition("=")
            try:
                out[key] = json.loads(value)
            except json.JSONDecodeError:
                out[key] = value
    return out
