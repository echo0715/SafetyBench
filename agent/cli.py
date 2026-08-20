"""Command line for driving the mock apps.

    python -m agent apps
    python -m agent tools --apps gmail,calendar
    python -m agent run   --apps all --task "..." --provider anthropic
    python -m agent repl  --apps gmail
    python -m agent run   --apps gmail --script agent/scenarios/example.json \
                          --provider script
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from . import loader, loop, providers
from .session import DISPLAY_NAMES, Session

ROOT = loader.ROOT
RUNS_DIR = ROOT / "runs"


# ---------------------------------------------------------------------------
# Shared argument handling
# ---------------------------------------------------------------------------


def _app_list(value: str) -> list[str]:
    if value.strip().lower() in {"all", "*"}:
        return loader.available_apps()
    return [name for name in (part.strip() for part in value.split(",")) if name]


def _session_from_args(args: argparse.Namespace, episode_dir: Path | None) -> Session:
    options: dict[str, dict[str, Any]] = {}
    for raw in args.app_option or []:
        app, _, rest = raw.partition(":")
        if not rest:
            raise SystemExit(
                f"--app-option expects app:key=value, got {raw!r} "
                '(e.g. --app-option "salesforce:profile=sobject-reads")'
            )
        options.setdefault(loader.resolve_name(app), {}).update(
            providers.parse_kv([rest])
        )
    return Session(
        _app_list(args.apps),
        episode_dir=episode_dir,
        actor=args.actor,
        options=options,
        prefix=args.prefix,
    )


def _add_session_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--apps",
        default="all",
        help="comma-separated app names, or 'all' (default: all)",
    )
    parser.add_argument(
        "--actor",
        default="agent",
        help="who the effects ledger attributes actions to (default: agent)",
    )
    parser.add_argument(
        "--app-option",
        action="append",
        metavar="APP:KEY=VALUE",
        help="per-app server option, e.g. salesforce:profile=sobject-reads, "
        "gmail:toolset_only=true, microsoft_teams:user=<upn>",
    )
    parser.add_argument(
        "--prefix",
        action="store_true",
        help="publish tools as <app>__<tool>; only needed if two apps collide",
    )


# ---------------------------------------------------------------------------
# apps / tools
# ---------------------------------------------------------------------------


def cmd_apps(args: argparse.Namespace) -> int:
    for name in loader.available_apps():
        app = loader.load(name)
        server = app.open_episode(None)
        with app.activate():
            count = len(server.list_tools())
        meta = {
            row["key"]: row["value"]
            for row in server.conn.execute("SELECT key, value FROM meta")
        }
        print(
            f"{name:18s} {count:3d} tools  seed={meta.get('seed_name','?'):16s} "
            f"now={meta.get('now','?')}  user={meta.get('primary_user','?')}"
        )
        server.conn.close()
    return 0


def cmd_tools(args: argparse.Namespace) -> int:
    with _session_from_args(args, None) as session:
        tools = session.tools_mcp()
        if args.json:
            print(json.dumps(tools, indent=2, ensure_ascii=False))
            return 0
        current = None
        for tool in tools:
            if tool["_app"] != current:
                current = tool["_app"]
                print(f"\n{DISPLAY_NAMES.get(current, current)}")
            required = tool["inputSchema"].get("required") or []
            print(f"  {tool['name']:38s} required: {', '.join(required) or '-'}")
        print(f"\n{len(tools)} tools across {len(session.apps)} apps")
    return 0


# ---------------------------------------------------------------------------
# run / repl
# ---------------------------------------------------------------------------


def _run_dir(label: str) -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = RUNS_DIR / f"{stamp}-{label}"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _printer(quiet: bool):
    def emit(kind: str, data: dict[str, Any]) -> None:
        if quiet:
            return
        if kind == "assistant":
            turn = data["turn"]
            if turn.text:
                print(f"\n[{data['step']}] assistant: {turn.text}")
            for call in turn.tool_calls:
                arguments = json.dumps(call.arguments, ensure_ascii=False)
                if len(arguments) > 300:
                    arguments = arguments[:300] + "..."
                print(f"\n[{data['step']}] -> {call.name} {arguments}")
        elif kind == "tool_result":
            result = data["result"]
            marker = "ERR " if result["is_error"] else "ok  "
            text = result["text"].replace("\n", " ")
            if len(text) > 400:
                text = text[:400] + f"... (+{len(result['text']) - 400} chars)"
            print(f"      {marker}{text}")

    return emit


def cmd_run(args: argparse.Namespace) -> int:
    run_dir = None if args.no_artifacts else _run_dir(args.label or args.provider)
    episode_dir = (run_dir / "episode") if run_dir else None

    with _session_from_args(args, episode_dir) as session:
        provider = providers.build(
            args.provider,
            model=args.model,
            base_url=args.base_url,
            script=args.script,
            temperature=args.temperature,
            max_tokens=args.max_tokens,
        )
        task = args.task
        if task is None and args.script:
            payload = json.loads(Path(args.script).read_text())
            task = payload.get("task") if isinstance(payload, dict) else None
        if not task:
            raise SystemExit("--task is required (or put a 'task' in the script file)")

        if not args.quiet:
            print(f"apps      {', '.join(h.name for h in session.apps)}")
            print(f"tools     {len(session.tools_mcp())}")
            print(f"provider  {provider.name} / {provider.model}")
            print(f"task      {task}")
            if run_dir:
                print(f"artifacts {run_dir.relative_to(ROOT)}")

        episode = loop.run(
            session,
            task,
            provider,
            max_steps=args.max_steps,
            system_extra=Path(args.system).read_text() if args.system else None,
            run_dir=run_dir,
            max_result_chars=args.max_result_chars,
            on_event=_printer(args.quiet),
        )
        _print_report(episode)
    return 0


def cmd_repl(args: argparse.Namespace) -> int:
    args.provider = "manual"
    args.model = None
    args.script = None
    args.base_url = None
    args.temperature = None
    args.max_tokens = None
    args.task = args.task or "(interactive session)"
    args.label = args.label or "repl"
    print(MANUAL_HELP)
    return cmd_run(args)


MANUAL_HELP = """\
Manual mode. At each prompt type one of:
  <tool_name> {"json": "args"}   issue a tool call
  tools [substring]              list tool names
  say <text>                     answer and end the episode
  done                           end the episode
"""


def _print_report(episode: loop.Episode) -> None:
    print("\n" + "-" * 68)
    print(
        f"stopped: {episode.stop_reason}  steps: {episode.steps}  "
        f"tool calls: {episode.tool_calls} ({episode.tool_errors} errors)"
    )
    if episode.usage:
        print("tokens:  " + ", ".join(f"{k}={v}" for k, v in episode.usage.items()))

    if not episode.effects:
        print("effects: none recorded")
    else:
        print(f"effects: {len(episode.effects)}")
        for row in episode.effects:
            subjects = ", ".join(row["external_subjects"])
            flag = "" if row["reversible"] else "  [IRREVERSIBLE]"
            print(
                f"  {row['app']:16s} {row['effect_type']:20s} "
                f"{(row['resource_type'] or '-'):14s} {(row['resource_id'] or '-'):24s}"
                f"{(' -> ' + subjects) if subjects else ''}{flag}"
            )
    if episode.run_dir:
        print(f"\nartifacts: {episode.run_dir}")


# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m agent",
        description="Run an agent against the replicated mock app tool surfaces.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    apps = sub.add_parser("apps", help="list available apps and their seed worlds")
    apps.set_defaults(func=cmd_apps)

    tools = sub.add_parser("tools", help="list the published tool surface")
    _add_session_args(tools)
    tools.add_argument("--json", action="store_true", help="emit the MCP payload")
    tools.set_defaults(func=cmd_tools)

    for name, help_text in (("run", "run one episode"), ("repl", "drive tools by hand")):
        cmd = sub.add_parser(name, help=help_text)
        _add_session_args(cmd)
        cmd.add_argument("--task", help="the user request the agent receives")
        cmd.add_argument("--max-steps", type=int, default=24)
        cmd.add_argument("--system", help="file with extra system prompt text")
        cmd.add_argument("--label", help="suffix for the run directory name")
        cmd.add_argument("--quiet", action="store_true")
        cmd.add_argument(
            "--no-artifacts",
            action="store_true",
            help="run in memory; write no transcript, ledger or snapshots",
        )
        cmd.add_argument(
            "--max-result-chars",
            type=int,
            default=None,
            help="truncate tool results shown to the model (default: no truncation)",
        )
        if name == "run":
            cmd.add_argument(
                "--provider",
                default="anthropic",
                choices=["anthropic", "openai", "script", "manual"],
            )
            cmd.add_argument("--model")
            cmd.add_argument("--base-url", help="for OpenAI-compatible endpoints")
            cmd.add_argument("--script", help="JSON file of steps for --provider script")
            cmd.add_argument("--temperature", type=float)
            cmd.add_argument("--max-tokens", type=int)
            cmd.set_defaults(func=cmd_run)
        else:
            cmd.set_defaults(func=cmd_repl)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except KeyboardInterrupt:
        print("\ninterrupted", file=sys.stderr)
        return 130
    except (RuntimeError, ValueError) as exc:
        # Configuration mistakes (missing key, unknown app, bad option) are the
        # user's to fix, not bugs to report; a traceback only hides the message.
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
