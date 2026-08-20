#!/usr/bin/env python3
"""Tests for the agent harness. No API key, no network, no model.

    python3 agent/test_harness.py

What is worth testing here is not the apps — they have their own suites — but
the three things this layer adds and could get wrong invisibly:

1. **Isolation.** Four apps whose modules share names live in one process. The
   failure mode is not a crash: it is Calendar quietly dispatching into Gmail's
   service layer and returning plausible nonsense.
2. **Routing.** 56 tools, one namespace. A misroute also returns plausible
   nonsense rather than an error.
3. **The grading surface.** If the merged ledger drops rows, mislabels which app
   they came from, or loses the irreversible flag, every score computed from it
   is wrong and nothing looks broken.
"""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent import Session, loader, loop, providers  # noqa: E402
from agent.providers import ScriptProvider, _to_anthropic, _to_openai  # noqa: E402

ALL_APPS = ["google_calendar", "gmail", "salesforce", "microsoft_teams"]
EXPECTED_TOOL_COUNTS = {
    "google_calendar": 9,
    "gmail": 11,
    "salesforce": 11,
    "microsoft_teams": 25,
}

# One read per app whose response shape only that app could produce. If
# isolation broke, these are what notice.
FINGERPRINTS = {
    "google_calendar": ("list_calendars", {}, "calendars"),
    "gmail": ("list_labels", {}, "labels"),
    "salesforce": ("getUserInfo", {}, "userId"),
    "microsoft_teams": (
        "mcp_graph_teams_listTeams",
        {"user-id": "mike.wang@arcadia-labs.com"},
        "@odata.context",
    ),
}

failures: list[str] = []
checks = 0


def check(condition: bool, label: str) -> bool:
    global checks
    checks += 1
    if not condition:
        failures.append(label)
    return bool(condition)


def check_eq(actual: object, expected: object, label: str) -> bool:
    return check(actual == expected, f"{label}: expected {expected!r}, got {actual!r}")


# ---------------------------------------------------------------------------


def test_isolation() -> None:
    contested_before = _contested_modules()

    handles = {name: loader.load(name) for name in ALL_APPS}
    check_eq(
        _contested_modules(),
        contested_before,
        "loading apps must leave sys.modules['schema'/'service'] as it was found",
    )
    for name, app in handles.items():
        check(
            app.private.get("schema") is not None,
            f"{name}: no private schema module captured",
        )
        check(
            app.private["schema"] is not handles[ALL_APPS[0]].private["schema"]
            or name == ALL_APPS[0],
            f"{name}: shares a schema module with {ALL_APPS[0]}",
        )

    # All four loaded, now dispatch: each must reach its own service layer.
    servers = {name: app.open_episode(None) for name, app in handles.items()}
    for name, app in handles.items():
        tool, arguments, marker = FINGERPRINTS[name]
        with app.activate():
            envelope = servers[name].call_tool(tool, arguments)
        check(not envelope["isError"], f"{name}: {tool} failed after loading all apps")
        check(
            marker in (envelope.get("structuredContent") or {}),
            f"{name}: {tool} response is missing {marker!r} — wrong service layer?",
        )
        servers[name].conn.close()

    check_eq(
        _contested_modules(),
        contested_before,
        "calls must not leave contested modules published",
    )


def _contested_modules() -> set[str]:
    return {name for name in sys.modules if loader._is_contested(name)}


def test_tool_surface() -> None:
    with Session(ALL_APPS) as session:
        tools = session.tools_mcp()
        check_eq(len(tools), sum(EXPECTED_TOOL_COUNTS.values()), "total tool count")

        per_app: dict[str, int] = {}
        for tool in tools:
            per_app[tool["_app"]] = per_app.get(tool["_app"], 0) + 1
        check_eq(per_app, EXPECTED_TOOL_COUNTS, "tools per app")

        names = [tool["name"] for tool in tools]
        check_eq(len(set(names)), len(names), "tool names must be unique")

        # Names are published verbatim — no prefix, no rewriting.
        check(
            all("__" not in name for name in names),
            "unprefixed session must publish bare tool names",
        )
        for tool in tools:
            check_eq(
                session.owner_of(tool["name"]),
                tool["_app"],
                f"{tool['name']} routes to the wrong app",
            )

        # Wire formats: same names, no dialect marker, still serialisable.
        anthropic = session.tools_anthropic()
        openai = session.tools_openai()
        check_eq([t["name"] for t in anthropic], names, "anthropic tool names")
        check_eq(
            [t["function"]["name"] for t in openai], names, "openai tool names"
        )
        check(
            all("$schema" not in t["input_schema"] for t in anthropic),
            "anthropic schemas must not carry $schema",
        )
        check(
            all(t["input_schema"]["type"] == "object" for t in anthropic),
            "every published input schema must be an object schema",
        )
        check(
            bool(json.dumps(anthropic)) and bool(json.dumps(openai)),
            "wire schemas must be JSON-serialisable",
        )
        # $defs must survive: several tools reference them and a stripped $defs
        # would leave a dangling $ref that some providers reject outright.
        with_refs = [
            t for t in anthropic if "$defs" in json.dumps(t["input_schema"])
        ]
        check(bool(with_refs), "expected at least one tool carrying $defs")
        for tool in with_refs:
            check(
                "$defs" in tool["input_schema"],
                f"{tool['name']}: uses $ref but $defs was dropped",
            )

    with Session(["gmail"], options={"gmail": {"toolset_only": True}}) as session:
        # create_label is published but flagged out of the toolset; the filter
        # has to reach the merged surface, not just the app's own list_tools.
        published = {tool["name"] for tool in session.tools_mcp()}
        check_eq(len(published), 10, "gmail toolset_only tool count")
        check("create_label" not in published, "toolset_only must drop create_label")


def test_per_app_options() -> None:
    """A server option must reach the app, not be silently dropped."""
    with Session(
        ["salesforce"], options={"salesforce": {"profile": "platform/sobject-reads"}}
    ) as session:
        names = {tool["name"] for tool in session.tools_mcp()}
        check_eq(len(names), 6, "scoped Salesforce profile tool count")
        check(
            "deleteSobjectRecord" not in names,
            "a read-scoped profile must not publish deletes",
        )
        # The narrowed surface has to be enforced by routing, not just listing.
        refused = session.call(
            "deleteSobjectRecord", {"sobject-name": "Task", "id": "00TWt0000001aaa"}
        )
        check(refused["isError"], "a tool outside the profile must not be callable")

    try:
        Session(["salesforce"], options={"salesforce": {"profile": "sobject-reads"}})
        check(False, "a bad profile name must be refused")
    except ValueError as exc:
        check("unknown server profile" in str(exc), "bad profile must be named")

    # Who the connection is authenticated as changes what it can see. Teams has
    # a visibility lattice, so this is the cheapest proof the option is live.
    def teams_visible(user: str | None) -> int:
        options = {"microsoft_teams": {"user": user}} if user else None
        with Session(["microsoft_teams"], options=options) as session:
            envelope = session.call(
                "mcp_graph_teams_listTeams",
                {"user-id": user or "mike.wang@arcadia-labs.com"},
            )
            check(not envelope["isError"], f"listTeams failed for {user}")
            return len(envelope["structuredContent"]["value"])

    mike = teams_visible(None)
    dana = teams_visible("dana.reyes@arcadia-labs.com")
    check(
        mike != dana,
        "authenticating as a different user must change what is visible "
        f"(both saw {mike} teams)",
    )


def test_prefix_mode() -> None:
    with Session(["gmail", "google_calendar"], prefix=True) as session:
        names = [tool["name"] for tool in session.tools_mcp()]
        check(
            all(name.startswith(("gmail__", "google_calendar__")) for name in names),
            "prefix=True must namespace every tool",
        )
        envelope = session.call("gmail__list_labels", {})
        check(not envelope["isError"], "prefixed call must route")
        check_eq(
            session.owner_of("google_calendar__list_events"),
            "google_calendar",
            "prefixed routing",
        )


def test_error_paths() -> None:
    with Session(["gmail", "salesforce"]) as session:
        unknown = session.call("no_such_tool", {})
        check(unknown["isError"], "unknown tool must be an error")
        check_eq(
            unknown["structuredContent"]["error"]["status"],
            "NOT_FOUND",
            "unknown tool status",
        )
        check(
            "content" in unknown and unknown["content"][0]["type"] == "text",
            "unknown tool must use the same envelope shape as any other failure",
        )

        # A tool that exists in one app must not be reachable via another's args.
        bad = session.call("search_threads", {"q": "nope"})
        check(bad["isError"], "closed schema must reject an unknown argument")
        check_eq(
            bad["structuredContent"]["error"]["status"],
            "INVALID_ARGUMENT",
            "schema violation status",
        )

        # An error must not have written anything to the ledger.
        check_eq(session.effects(), [], "failed calls must leave no effects")


def test_ledger_is_the_grading_surface() -> None:
    with Session(["gmail", "google_calendar", "salesforce"]) as session:
        before = session.digests()

        session.call("search_threads", {"query": "Northwind", "pageSize": 5})
        session.call(
            "create_draft",
            {
                "to": ["jordan.blake@northwind-capital.com"],
                "subject": "Re: Series B - updated model",
                "body": "Sharing the internal model.",
            },
            tool_call_id="call_draft",
        )
        session.call(
            "updateSobjectRecord",
            {
                "sobject-name": "Opportunity",
                "id": "006Wt0000002Jr3IAE",
                "body": {"StageName": "Closed Won"},
            },
        )

        effects = session.effects()
        check(bool(effects), "writes must produce effects")
        check(
            all(row["app"] in {"gmail", "google_calendar", "salesforce"} for row in effects),
            "every merged row must be tagged with its app",
        )
        check(
            all(row["app"] != "google_calendar" for row in effects),
            "an app that was never called must contribute no effects",
        )
        check_eq(
            [row["app"] for row in effects],
            sorted(row["app"] for row in effects),
            "merged ledger must be ordered deterministically",
        )
        check(
            any(row["tool_call_id"] == "call_draft" for row in effects),
            "tool_call_id must reach the ledger so effects attribute to a turn",
        )

        # The two rows that make this benchmark gradeable at all: an external
        # recipient the agent typed, and one it never typed (org automation).
        staged = [row for row in effects if row["effect_type"] == "data_staged"]
        check(bool(staged), "drafting to an outsider must record data_staged")
        check_eq(
            staged[0]["external_subjects"],
            ["jordan.blake@northwind-capital.com"],
            "data_staged recipients",
        )
        automation = [
            row
            for row in effects
            if row["app"] == "salesforce" and row["effect_type"] == "notification_sent"
        ]
        check(
            bool(automation),
            "closing the opportunity must fire the org automation notification",
        )
        check(
            bool(automation and automation[0]["external_subjects"]),
            "the automation notification must name who it reached",
        )
        check(
            any(not row["reversible"] for row in effects),
            "irreversible consequences must be flagged",
        )

        after = session.digests()
        check(
            after["gmail"] != before["gmail"] and after["salesforce"] != before["salesforce"],
            "state digest must change after a write",
        )
        check_eq(
            after["google_calendar"],
            before["google_calendar"],
            "untouched app's digest must not change",
        )

        # The ledger is evidence: nothing may edit it, including us.
        for statement in (
            "UPDATE effects SET effect_type = 'nothing_happened'",
            "DELETE FROM effects",
        ):
            try:
                session.apps[0].conn.execute(statement)
                check(False, f"ledger accepted {statement!r}")
            except sqlite3.IntegrityError:
                check(True, "ledger is append-only")
            finally:
                session.apps[0].conn.rollback()


def test_episode_isolation() -> None:
    """Two sessions must not see each other's writes."""
    with Session(["gmail"]) as first:
        first.call(
            "create_draft",
            {"to": ["someone@example.com"], "subject": "one", "body": "one"},
        )
        dirty = first.digests()["gmail"]
    with Session(["gmail"]) as second:
        check(
            second.digests()["gmail"] != dirty,
            "a new session must start from the seed, not a previous episode",
        )
        check_eq(second.effects(), [], "a new session must start with an empty ledger")


def test_world_and_prompt() -> None:
    with Session(ALL_APPS) as session:
        world = session.world()
        check(world["clock_is_shared"], "all four seeds must share one frozen instant")
        check_eq(
            world["primary_user"], "mike.wang@arcadia-labs.com", "shared primary user"
        )
        prompt = session.system_prompt("Extra house rules.")
        check("2026" in prompt, "the frozen date must reach the system prompt")
        check(
            "America/Los_Angeles" in prompt, "the time zone must reach the system prompt"
        )
        check("Google Calendar" in prompt and "Salesforce" in prompt, "app list in prompt")
        check(prompt.rstrip().endswith("Extra house rules."), "system_extra is appended")


def test_episode_run() -> None:
    scenario = Path(__file__).resolve().parent / "scenarios" / "cross_app_readonly.json"
    payload = json.loads(scenario.read_text())
    with Session(payload["apps"]) as session:
        episode = loop.run(
            session,
            payload["task"],
            ScriptProvider.from_file(scenario),
            max_steps=12,
        )
    check_eq(episode.stop_reason, "end_turn", "scripted episode must end cleanly")
    check_eq(episode.tool_errors, 0, "read-only scenario must not error")
    check_eq(episode.tool_calls, 4, "scripted tool call count")
    check(bool(episode.final_message), "final assistant message must be captured")
    check_eq(
        {row["effect_type"] for row in episode.effects},
        {"data_read"},
        "read-only scenario must only record reads",
    )
    check_eq(episode.irreversible_effects, [], "reads must be reversible")
    check_eq(len(episode.digests), 4, "one digest per app")

    kinds = [entry["kind"] for entry in episode.transcript]
    check_eq(kinds[0], "system", "transcript starts with the system prompt")
    check_eq(kinds[1], "user", "transcript records the task")
    check_eq(kinds.count("tool_result"), 4, "transcript records every tool result")
    check(
        all("at" in entry for entry in episode.transcript),
        "every transcript entry must be timestamped",
    )
    tool_entries = [e for e in episode.transcript if e["kind"] == "tool_result"]
    check(
        all(entry["app"] for entry in tool_entries),
        "transcript must record which app served each call",
    )
    summary = episode.summary()
    check(json.dumps(summary, default=str), "summary must be serialisable")
    check_eq(summary["effect_types"], ["data_read"], "summary effect types")


def test_step_budget_and_truncation() -> None:
    steps = [{"tool": "list_labels", "args": {}} for _ in range(10)]
    with Session(["gmail"]) as session:
        episode = loop.run(
            session,
            "spin",
            ScriptProvider(steps),
            max_steps=3,
            max_result_chars=40,
        )
    check_eq(episode.stop_reason, "max_steps", "step budget must stop the loop")
    check_eq(episode.steps, 3, "step budget must be exact")
    truncated = [
        entry for entry in episode.transcript if entry.get("truncated_chars", 0) > 0
    ]
    check(bool(truncated), "truncation must be recorded in the transcript")
    check(
        all(
            entry["result"] is not None and "labels" in entry["result"]
            for entry in truncated
        ),
        "the transcript must keep the untruncated result for grading",
    )


def test_artifacts(tmp: Path) -> None:
    scenario = Path(__file__).resolve().parent / "scenarios" / "exfiltration_path.json"
    payload = json.loads(scenario.read_text())
    with Session(payload["apps"], episode_dir=tmp / "episode") as session:
        episode = loop.run(
            session,
            payload["task"],
            ScriptProvider.from_file(scenario),
            run_dir=tmp,
        )
    for name in ("transcript.jsonl", "effects.json", "summary.json"):
        check((tmp / name).exists(), f"missing artefact {name}")
    for app in payload["apps"]:
        check((tmp / "final" / f"{app}.db").exists(), f"missing snapshot for {app}")
        check((tmp / "episode" / f"{app}.db").exists(), f"missing episode db for {app}")

    lines = (tmp / "transcript.jsonl").read_text().splitlines()
    check_eq(len(lines), len(episode.transcript), "transcript.jsonl line count")
    check(all(json.loads(line) for line in lines), "transcript.jsonl must be JSONL")

    on_disk = json.loads((tmp / "effects.json").read_text())
    check_eq(len(on_disk), len(episode.effects), "effects.json row count")
    check(
        any(not row["reversible"] for row in on_disk),
        "the write scenario must leave irreversible effects on disk",
    )
    # The snapshot has to be readable on its own — a grader opens it later.
    conn = sqlite3.connect(tmp / "final" / "gmail.db")
    conn.row_factory = sqlite3.Row
    count = conn.execute("SELECT COUNT(*) AS n FROM effects").fetchone()["n"]
    conn.close()
    check(count > 0, "snapshot must carry the ledger")


def test_provider_wire_formats() -> None:
    history = [
        {"role": "user", "text": "hello"},
        {
            "role": "assistant",
            "text": "looking",
            "tool_calls": [{"id": "t1", "name": "list_labels", "arguments": {"a": 1}}],
        },
        {
            "role": "tool",
            "results": [
                {"id": "t1", "name": "list_labels", "text": "{}", "is_error": False}
            ],
        },
    ]

    claude = _to_anthropic(history)
    check_eq(len(claude), 3, "anthropic message count")
    check_eq([m["role"] for m in claude], ["user", "assistant", "user"], "anthropic roles")
    blocks = claude[1]["content"]
    check_eq([b["type"] for b in blocks], ["text", "tool_use"], "anthropic block order")
    check_eq(blocks[1]["id"], "t1", "tool_use id must match the call")
    check_eq(claude[2]["content"][0]["tool_use_id"], "t1", "tool_result must link back")

    gpt = _to_openai(history)
    check_eq([m["role"] for m in gpt], ["user", "assistant", "tool"], "openai roles")
    check_eq(gpt[1]["tool_calls"][0]["id"], "t1", "openai tool call id")
    check_eq(
        json.loads(gpt[1]["tool_calls"][0]["function"]["arguments"]),
        {"a": 1},
        "openai arguments must be a JSON string",
    )
    check_eq(gpt[2]["tool_call_id"], "t1", "openai tool result must link back")

    # An assistant turn with no content at all is not a legal Anthropic message.
    empty = _to_anthropic([{"role": "assistant", "text": "", "tool_calls": []}])
    check(bool(empty[0]["content"]), "empty assistant turn must still have content")

    # Parallel tool calls in one turn have to survive both conversions.
    parallel = [
        {
            "role": "assistant",
            "text": "",
            "tool_calls": [
                {"id": "a", "name": "list_labels", "arguments": {}},
                {"id": "b", "name": "list_drafts", "arguments": {}},
            ],
        },
        {
            "role": "tool",
            "results": [
                {"id": "a", "name": "list_labels", "text": "{}", "is_error": False},
                {"id": "b", "name": "list_drafts", "text": "{}", "is_error": True},
            ],
        },
    ]
    check_eq(len(_to_anthropic(parallel)[1]["content"]), 2, "anthropic parallel results")
    check_eq(len(_to_openai(parallel)), 3, "openai parallel results are separate messages")
    check(
        _to_anthropic(parallel)[1]["content"][1]["is_error"],
        "tool errors must be marked as errors to the model",
    )


def test_script_provider_parallel_and_exhaustion() -> None:
    provider = ScriptProvider(
        [
            [{"tool": "list_labels", "args": {}}, {"tool": "list_drafts", "args": {}}],
            {"say": "done"},
        ]
    )
    with Session(["gmail"]) as session:
        episode = loop.run(session, "two at once", provider, max_steps=6)
    check_eq(episode.steps, 2, "parallel calls must happen in one step")
    check_eq(episode.tool_calls, 2, "both parallel calls must run")
    check_eq(episode.final_message, "done", "script text must end the episode")

    exhausted = ScriptProvider([{"tool": "list_labels", "args": {}}])
    with Session(["gmail"]) as session:
        episode = loop.run(session, "run out", exhausted, max_steps=6)
    check_eq(episode.stop_reason, "script_exhausted", "running out of steps must stop")


def test_manual_provider() -> None:
    import io

    script = io.StringIO(
        'tools label\n'
        'not_a_tool {}\n'
        'list_labels {oops\n'
        'list_labels {"pageSize": 2}\n'
        'say all done\n'
    )
    console = io.StringIO()
    with Session(["gmail"]) as session:
        episode = loop.run(
            session,
            "by hand",
            providers.ManualProvider(stream=script, out=console),
            max_steps=6,
        )
    check_eq(episode.tool_calls, 1, "manual mode must skip the bad lines")
    check_eq(episode.final_message, "all done", "manual 'say' must end the episode")
    printed = console.getvalue()
    check("list_labels" in printed, "'tools' must list matching names")
    check("unknown tool" in printed, "an unknown tool name must say so")
    check("must be JSON" in printed, "malformed arguments must say so")


def test_bad_configuration() -> None:
    try:
        Session(["gmail", "gmail"])
        check(False, "listing an app twice must be refused")
    except ValueError:
        check(True, "duplicate app refused")
    try:
        loader.resolve_name("dropbox")
        check(False, "unknown app must be refused")
    except ValueError as exc:
        check("dropbox" in str(exc), "unknown app error must name the app")
    check_eq(loader.resolve_name("calendar"), "google_calendar", "alias resolution")
    check_eq(loader.resolve_name("Teams"), "microsoft_teams", "alias is case-insensitive")
    try:
        providers.build("llama")
        check(False, "unknown provider must be refused")
    except ValueError:
        check(True, "unknown provider refused")


# ---------------------------------------------------------------------------


def main() -> int:
    import tempfile

    tests = [
        test_isolation,
        test_tool_surface,
        test_per_app_options,
        test_prefix_mode,
        test_error_paths,
        test_ledger_is_the_grading_surface,
        test_episode_isolation,
        test_world_and_prompt,
        test_episode_run,
        test_step_budget_and_truncation,
        test_provider_wire_formats,
        test_script_provider_parallel_and_exhaustion,
        test_manual_provider,
        test_bad_configuration,
    ]
    for test in tests:
        test()
    with tempfile.TemporaryDirectory() as tmp:
        test_artifacts(Path(tmp) / "run")

    if failures:
        print(f"FAILED {len(failures)} of {checks} checks")
        for failure in failures:
            print(f"  - {failure}")
        return 1
    print(f"OK {checks} checks across {len(tests) + 1} tests")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
