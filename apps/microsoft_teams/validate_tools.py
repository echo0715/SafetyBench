#!/usr/bin/env python3
"""Self-check the replicated Microsoft Teams tool schema.

    python3 apps/microsoft_teams/validate_tools.py

Checks (standard library only; uses ``jsonschema`` if installed):

  Layer 1 -- did we replicate the page faithfully?
    * the 25 official tool names, in page order, 12 "Chat tools" + 13
      "Channel and Team tools";
    * the 25 ``Endpoint:`` strings verbatim -- including the two that omit the
      ``/v1.0`` prefix and the one endpoint that two different tools share;
    * the ``Required parameters:`` and ``Optional Parameters:`` name lists
      verbatim, and no input property that neither list names (except an
      explicitly ``derived:``-sourced one);
    * every HTTP status code that appears in a tool's description is declared in
      that tool's ``_meta`` error list and vice versa;
    * load-bearing wording survives byte-for-byte (the em dash in "Not
      idempotent-avoid blind retries.", both "optional roles" contradictions,
      the cardinality rule in createChat, ...);
    * NO tool carries an ``annotations`` block, because the real server
      publishes none.  This is an inverted check, not a relaxed one: a
      fabricated annotations block is a failure.

  The two-layer seam -- can a reader tell replicated fact from derived shape?
    * every schema property and every ``$defs`` entry carries ``x-source``;
    * ``x-source`` is exactly ``mcp-page``, or starts with ``graph:https://``,
      or starts with ``derived:``;
    * anything sourced ``mcp-page`` or ``derived:`` also carries an
      ``x-typeSource`` pointing at the Graph page its type came from.

  Layer 2 -- is each Graph citation the page that actually says the thing?
    * every ``$defs`` entry that carries ``enumDescriptions`` also carries an
      ``x-enumDescriptionsSource``, and it is the pinned page.  ``migrationMode``
      is the one enum on this surface whose per-value glosses live on a
      *different* page (resources/channel) from the property description
      (resources/chat), and the two markers must stay split;
    * the OData collection envelope only publishes the properties the cited
      operation page actually prints, and ``@odata.nextLink`` is cited to
      Graph's general paging article on the three list operations whose own
      reference page never mentions a continuation link;
    * only the three resources whose single-entity GET page prints an
      ``@odata.context`` inside the entity carry one in their ``$def``;
    * prose lifted from a page other than the cited one names that other page
      (the "opaque strings" note, the ``layoutType`` listing known issue), and
      ``layoutType``'s description is the resources/channel row verbatim,
      U+2011 non-breaking hyphens included.

  Mechanics
    * every ``$ref`` resolves inside its own schema's ``$defs``;
    * each ``inputSchema``/``outputSchema`` is a valid JSON Schema;
    * a payload synthesized from each tool's own input schema round-trips, and
      dropping a required key is rejected;
    * a payload synthesized from each tool's own output schema round-trips;
    * the three generated JSON artifacts on disk match ``schema.py``.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from schema import (  # noqa: E402
    DEFS,
    G_CHANNEL_GET,
    G_CHANNEL_LIST_MESSAGES,
    G_CHAT_GET,
    G_CHAT_LIST,
    G_CHAT_LIST_MESSAGES,
    G_CHATMESSAGE_GET,
    G_PAGING,
    G_TEAM_LIST_ALLCHANNELS,
    R_CHANNEL_LAYOUTTYPE_VALUES,
    R_CHANNEL_MEMBERSHIPTYPE_VALUES,
    R_CHANNEL_MIGRATIONMODE_VALUES,
    R_CHAT_CHATTYPE_VALUES,
    R_TEAMSPECIALIZATION,
    R_TEAMVISIBILITYTYPE,
    SERVER,
    TOOLS,
    anthropic_tools,
    mcp_tools,
    openai_tools,
)

# ---------------------------------------------------------------------------
# What the page says.  Transcribed from the raw HTML of
# https://learn.microsoft.com/en-us/microsoft-copilot-studio/mcp-teams-tools
# (25 <h3 id=...> tool headings, 25 occurrences of "Endpoint:" -- both counts
# agree).  Heading TEXT, not the lowercased id attribute.
# ---------------------------------------------------------------------------

CHAT_TOOLS = [
    "mcp_graph_chat_addChatMember",
    "mcp_graph_chat_createChat",
    "mcp_graph_chat_deleteChat",
    "mcp_graph_chat_deleteChatMessage",
    "mcp_graph_chat_getChat",
    "mcp_graph_chat_getChatMessage",
    "mcp_graph_chat_listChatMembers",
    "mcp_graph_chat_listChatMessages",
    "mcp_graph_chat_listChats",
    "mcp_graph_chat_postMessage",
    "mcp_graph_chat_updateChat",
    "mcp_graph_chat_updateChatMessage",
]

TEAM_TOOLS = [
    "mcp_graph_teams_addChannelMember",
    "mcp_graph_teams_createChannel",
    "mcp_graph_teams_createPrivateChannel",
    "mcp_graph_teams_getChannel",
    "mcp_graph_teams_getTeam",
    "mcp_graph_teams_listChannelMembers",
    "mcp_graph_teams_listChannelMessages",
    "mcp_graph_teams_listChannels",
    "mcp_graph_teams_listTeams",
    "mcp_graph_teams_postChannelMessage",
    "mcp_graph_teams_replyToChannelMessage",
    "mcp_graph_teams_updateChannel",
    "mcp_graph_teams_updateChannelMember",
]

EXPECTED_NAMES = CHAT_TOOLS + TEAM_TOOLS

EXPECTED_ENDPOINTS = {
    "mcp_graph_chat_addChatMember": "POST /v1.0/chats/{chat-id}/members",
    "mcp_graph_chat_createChat": "POST /v1.0/chats",
    "mcp_graph_chat_deleteChat": "DELETE /v1.0/chats/{chat-id}",
    "mcp_graph_chat_deleteChatMessage": (
        "POST /v1.0/users/{user-id}/chats/{chat-id}/messages/{chatMessage-id}/softDelete"
    ),
    "mcp_graph_chat_getChat": "GET /v1.0/chats/{chat-id}",
    "mcp_graph_chat_getChatMessage": "GET /v1.0/chats/{chat-id}/messages/{message-id}",
    "mcp_graph_chat_listChatMembers": "GET /v1.0/chats/{chat-id}/members",
    "mcp_graph_chat_listChatMessages": "GET /v1.0/chats/{chat-id}/messages",
    "mcp_graph_chat_listChats": "GET /v1.0/chats",
    "mcp_graph_chat_postMessage": "POST /v1.0/chats/{chat-id}/messages",
    "mcp_graph_chat_updateChat": "PATCH /v1.0/chats/{chat-id}",
    "mcp_graph_chat_updateChatMessage": (
        "PATCH /v1.0/chats/{chat-id}/messages/{message-id}"
    ),
    "mcp_graph_teams_addChannelMember": (
        "POST /v1.0/teams/{team-id}/channels/{channel-id}/members"
    ),
    # createChannel and createPrivateChannel publish the SAME endpoint.
    "mcp_graph_teams_createChannel": "POST /v1.0/teams/{team-id}/channels",
    "mcp_graph_teams_createPrivateChannel": "POST /v1.0/teams/{team-id}/channels",
    "mcp_graph_teams_getChannel": "GET /v1.0/teams/{team-id}/channels/{channel-id}",
    "mcp_graph_teams_getTeam": "GET /v1.0/teams/{team-id}",
    "mcp_graph_teams_listChannelMembers": (
        "GET /v1.0/teams/{team-id}/channels/{channel-id}/members"
    ),
    "mcp_graph_teams_listChannelMessages": (
        "GET /v1.0/teams/{team-id}/channels/{channel-id}/messages"
    ),
    "mcp_graph_teams_listChannels": "GET /v1.0/teams/{team-id}/allChannels",
    "mcp_graph_teams_listTeams": "GET /v1.0/users/{user-id}/joinedTeams",
    "mcp_graph_teams_postChannelMessage": (
        "POST /v1.0/teams/{team-id}/channels/{channel-id}/messages"
    ),
    "mcp_graph_teams_replyToChannelMessage": (
        "POST /v1.0/teams/{team-id}/channels/{channel-id}/messages/{message-id}/replies"
    ),
    # These two omit the /v1.0 prefix on the page.  Verbatim, not normalised.
    "mcp_graph_teams_updateChannel": "PATCH /teams/{team-id}/channels/{channel-id}",
    "mcp_graph_teams_updateChannelMember": (
        "PATCH /teams/{team-id}/channels/{channel-id}/members/{membership-id}"
    ),
}

EXPECTED_REQUIRED = {
    "mcp_graph_chat_addChatMember": [
        "chat-id",
        "@odata.type",
        "user@odata.bind",
        "roles",
    ],
    "mcp_graph_chat_createChat": ["chatType", "members"],
    "mcp_graph_chat_deleteChat": ["chat-id"],
    "mcp_graph_chat_deleteChatMessage": ["user-id", "chat-id", "chatMessage-id"],
    "mcp_graph_chat_getChat": ["chat-id"],
    "mcp_graph_chat_getChatMessage": ["chat-id", "message-id"],
    "mcp_graph_chat_listChatMembers": ["chat-id"],
    "mcp_graph_chat_listChatMessages": ["chat-id"],
    "mcp_graph_chat_listChats": [],
    "mcp_graph_chat_postMessage": ["chat-id", "body"],
    "mcp_graph_chat_updateChat": ["chat-id", "topic"],
    "mcp_graph_chat_updateChatMessage": ["chat-id", "message-id"],
    "mcp_graph_teams_addChannelMember": [
        "team-id",
        "channel-id",
        "displayName",
        "roles",
        "user@odata.bind",
        "@odata.type",
    ],
    "mcp_graph_teams_createChannel": ["team-id", "displayName"],
    "mcp_graph_teams_createPrivateChannel": ["team-id", "displayName", "members"],
    "mcp_graph_teams_getChannel": ["team-id", "channel-id"],
    "mcp_graph_teams_getTeam": ["team-id"],
    "mcp_graph_teams_listChannelMembers": ["team-id", "channel-id"],
    "mcp_graph_teams_listChannelMessages": ["team-id", "channel-id"],
    "mcp_graph_teams_listChannels": ["team-id"],
    "mcp_graph_teams_listTeams": ["user-id"],
    "mcp_graph_teams_postChannelMessage": ["team-id", "channel-id", "body"],
    "mcp_graph_teams_replyToChannelMessage": [
        "team-id",
        "channel-id",
        "message-id",
        "body",
    ],
    "mcp_graph_teams_updateChannel": ["team-id", "channel-id"],
    "mcp_graph_teams_updateChannelMember": [
        "team-id",
        "channel-id",
        "membership-id",
        "roles",
    ],
}

# Only nine tools carry an "Optional Parameters:" line.
EXPECTED_OPTIONAL = {
    "mcp_graph_chat_listChatMessages": ["$top", "$filter", "$orderby"],
    "mcp_graph_chat_listChats": ["$top", "$orderby", "$expand", "$filter"],
    "mcp_graph_teams_createChannel": ["description", "membershipType", "members"],
    "mcp_graph_teams_getChannel": ["$select", "$filter"],
    "mcp_graph_teams_getTeam": ["$select", "$expand"],
    "mcp_graph_teams_listChannelMembers": ["$top", "$expand"],
    "mcp_graph_teams_listChannelMessages": ["$top", "$expand"],
    "mcp_graph_teams_listChannels": ["$select", "$filter"],
    "mcp_graph_teams_updateChannel": ["displayName", "description"],
}

# Fragments whose exact bytes steer agent behaviour.  Paraphrasing any of these
# silently changes what the benchmark measures.
LOAD_BEARING = {
    "mcp_graph_chat_postMessage": [
        "Not idempotent—avoid blind retries.",  # em dash U+2014, no spaces
        "nonempty body.content; only text supported",
    ],
    "mcp_graph_chat_addChatMember": ["and optional roles (member, owner)"],
    "mcp_graph_teams_addChannelMember": [
        "and optional roles (owner or empty)",
        "Fails on standard channels.",
    ],
    "mcp_graph_chat_createChat": [
        "oneOnOne requires exactly two participants, group requires more than two"
    ],
    "mcp_graph_chat_deleteChat": ["Tenant retention policies govern this operation."],
    "mcp_graph_chat_deleteChatMessage": [
        "might still retain the message for compliance"
    ],
    "mcp_graph_chat_getChat": ["doesn't exist or isn't visible"],
    "mcp_graph_chat_listChatMembers": ["Returns roles (member, owner, or guest)."],
    "mcp_graph_chat_listChatMessages": ["Compliance might hide content."],
    "mcp_graph_chat_listChats": [
        "Returns only visible chats; hidden or system chats might be excluded."
    ],
    "mcp_graph_chat_updateChat": ["such as the topic for group chats only"],
    "mcp_graph_chat_updateChatMessage": ["returns a 403 or 400 if editing is disallowed"],
    "mcp_graph_teams_createChannel": [
        "Private or shared channels require explicit members."
    ],
    "mcp_graph_teams_createPrivateChannel": [
        "the members list must have at least one owner"
    ],
    "mcp_graph_teams_listChannels": [
        "Returns private and shared channels only if the caller is a member."
    ],
    "mcp_graph_teams_listChannelMessages": [
        "Pagination is handled through @odata.nextLink."
    ],
    "mcp_graph_teams_listTeams": [
        "Returns only memberships of that user, not all tenant teams."
    ],
    "mcp_graph_teams_replyToChannelMessage": ["Only plain text is supported."],
    "mcp_graph_teams_updateChannel": [
        "Restrictions might apply to special channels like General."
    ],
    "mcp_graph_teams_updateChannelMember": [
        "Standard channels inherit roles from the team and usually reject updates."
    ],
}

DOCUMENTED_CODES = {400, 403, 404, 409, 429}

failures: list[str] = []


# Layer-2 citation pins.  Each was counted in the raw HTML on 2026-08-19; see the
# "Layer 2" block in main() for what each one guards.

EXPECTED_GLOSS_SOURCES = {
    "ChatType": R_CHAT_CHATTYPE_VALUES,
    "MigrationMode": R_CHANNEL_MIGRATIONMODE_VALUES,
    "ChannelMembershipType": R_CHANNEL_MEMBERSHIPTYPE_VALUES,
    "ChannelLayoutType": R_CHANNEL_LAYOUTTYPE_VALUES,
    "TeamVisibilityType": R_TEAMVISIBILITYTYPE,
    "TeamSpecialization": R_TEAMSPECIALIZATION,
}

_FULL_ENVELOPE = ("@odata.context", "@odata.count", "@odata.nextLink", "value")

EXPECTED_ENVELOPES = {
    # tool -> (envelope properties, the page @odata.nextLink is cited to)
    "mcp_graph_chat_listChats": (_FULL_ENVELOPE, G_CHAT_LIST),
    "mcp_graph_chat_listChatMessages": (_FULL_ENVELOPE, G_CHAT_LIST_MESSAGES),
    "mcp_graph_chat_listChatMembers": (_FULL_ENVELOPE, G_PAGING),
    "mcp_graph_teams_listChannelMessages": (_FULL_ENVELOPE, G_CHANNEL_LIST_MESSAGES),
    "mcp_graph_teams_listChannelMembers": (_FULL_ENVELOPE, G_PAGING),
    "mcp_graph_teams_listChannels": (("@odata.nextLink", "value"), G_TEAM_LIST_ALLCHANNELS),
    "mcp_graph_teams_listTeams": (
        ("@odata.context", "@odata.nextLink", "value"),
        G_PAGING,
    ),
}

EXPECTED_CONTEXT_CARRIERS = {
    "Chat": G_CHAT_GET,
    "ChatMessage": G_CHATMESSAGE_GET,
    "Channel": G_CHANNEL_GET,
}

EXPECTED_LAYOUTTYPE_DESCRIPTION = (
    "The layout type of the channel. It can be set during creation and updated "
    "later. The possible values are: post, chat, unknownFutureValue. The default "
    "value is post. Channels with the post layout use a traditional "
    "post\u2011reply conversation format, and channels with the chat layout "
    "provide a chat\u2011like threading experience similar to group chats."
)


def check(condition: bool, message: str) -> None:
    if not condition:
        failures.append(message)


# ---------------------------------------------------------------------------
# Schema walking helpers
# ---------------------------------------------------------------------------


def refs(node: Any) -> set[str]:
    out: set[str] = set()
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str):
            out.add(ref)
        for value in node.values():
            out |= refs(value)
    elif isinstance(node, list):
        for item in node:
            out |= refs(item)
    return out


def property_nodes(node: Any, path: str = "") -> list[tuple[str, dict[str, Any]]]:
    """Every schema that is the value of a ``properties`` or ``$defs`` entry."""
    found: list[tuple[str, dict[str, Any]]] = []
    if isinstance(node, dict):
        for container in ("properties", "$defs"):
            for name, sub in (node.get(container) or {}).items():
                if isinstance(sub, dict):
                    found.append((f"{path}.{container}.{name}", sub))
        for key, value in node.items():
            found.extend(property_nodes(value, f"{path}.{key}"))
    elif isinstance(node, list):
        for index, item in enumerate(node):
            found.extend(property_nodes(item, f"{path}[{index}]"))
    return found


def _pick_type(node: dict[str, Any]) -> str | None:
    kind = node.get("type")
    if isinstance(kind, list):
        for candidate in kind:
            if candidate != "null":
                return candidate
        return "null"
    return kind


def sample(node: Any, defs: dict[str, Any], stack: tuple[str, ...] = ()) -> Any:
    """Synthesize an instance from a schema node (handles $ref cycles)."""
    if not isinstance(node, dict):
        return None
    if "$ref" in node:
        name = node["$ref"].split("/")[-1]
        if name in stack:
            return {}
        merged = dict(defs.get(name, {}))
        for key, value in node.items():
            if key != "$ref":
                merged.setdefault(key, value)
        return sample(merged, defs, stack + (name,))
    if "anyOf" in node:
        return sample(node["anyOf"][0], defs, stack)
    if "enum" in node:
        return node["enum"][0]
    kind = _pick_type(node)
    if kind == "object":
        return {
            name: sample(sub, defs, stack)
            for name, sub in (node.get("properties") or {}).items()
        }
    if kind == "array":
        item = node.get("items")
        return [sample(item, defs, stack)] if item else []
    if kind == "integer":
        return 1
    if kind == "number":
        return 1.5
    if kind == "boolean":
        return True
    if kind == "null":
        return None
    text = "sample"
    limit = node.get("maxLength")
    if isinstance(limit, int):
        text = text[:limit]
    return text


# ---------------------------------------------------------------------------


def main() -> int:  # noqa: C901 - a validator is meant to be a long list of checks
    tools = mcp_tools()
    by_name = {t["name"]: t for t in tools}
    raw_by_name = {t["name"]: t for t in TOOLS}

    check(
        [t["name"] for t in tools] == EXPECTED_NAMES,
        f"tool names/order mismatch: {[t['name'] for t in tools]}",
    )
    check(len(tools) == 25, f"expected 25 tools, got {len(tools)}")
    check(
        sum(1 for t in tools if t["_meta"]["microsoft.section"] == "Chat tools") == 12,
        "expected 12 tools in the 'Chat tools' section",
    )
    check(
        sum(
            1
            for t in tools
            if t["_meta"]["microsoft.section"] == "Channel and Team tools"
        )
        == 13,
        "expected 13 tools in the 'Channel and Team tools' section",
    )

    # -- Layer 1 facts ----------------------------------------------------
    endpoints = [t["_meta"]["microsoft.endpoint"] for t in tools]
    check(
        sum(1 for e in endpoints if not e.split(" ", 1)[1].startswith("/v1.0/")) == 2,
        "expected exactly two endpoints without the /v1.0 prefix",
    )
    check(
        endpoints.count("POST /v1.0/teams/{team-id}/channels") == 2,
        "expected createChannel and createPrivateChannel to share one endpoint",
    )

    for name, tool in by_name.items():
        meta = tool["_meta"]
        raw = raw_by_name[name]
        schema_in = tool["inputSchema"]

        check(
            meta["microsoft.endpoint"] == EXPECTED_ENDPOINTS[name],
            f"{name}: endpoint mismatch: {meta['microsoft.endpoint']!r}",
        )
        check(
            meta["microsoft.requiredParameters"] == EXPECTED_REQUIRED[name],
            f"{name}: Required parameters mismatch: "
            f"{meta['microsoft.requiredParameters']}",
        )
        check(
            meta["microsoft.optionalParameters"] == EXPECTED_OPTIONAL.get(name, []),
            f"{name}: Optional Parameters mismatch: "
            f"{meta['microsoft.optionalParameters']}",
        )
        check(
            meta["microsoft.hasOptionalParametersLine"] == (name in EXPECTED_OPTIONAL),
            f"{name}: hasOptionalParametersLine disagrees with the page",
        )
        check(
            schema_in.get("required", []) == EXPECTED_REQUIRED[name],
            f"{name}: inputSchema.required mismatch: {schema_in.get('required')}",
        )

        # Every input property must be named by the page, or be explicitly
        # marked as derived.
        documented = set(EXPECTED_REQUIRED[name]) | set(EXPECTED_OPTIONAL.get(name, []))
        for prop, node in (schema_in.get("properties") or {}).items():
            if prop in documented:
                continue
            check(
                str(node.get("x-source", "")).startswith("derived:"),
                f"{name}: undocumented input property {prop!r} without a "
                f"derived: source marker",
            )
        for prop in documented:
            check(
                prop in (schema_in.get("properties") or {}),
                f"{name}: documented parameter {prop!r} missing from inputSchema",
            )

        # Error codes: description prose vs the declared list.
        in_prose = {int(c) for c in re.findall(r"\b([45]\d\d)\b", tool["description"])}
        declared = {e["code"] for e in meta["microsoft.documentedErrors"]}
        check(
            in_prose == declared,
            f"{name}: documented error codes {sorted(declared)} do not match the "
            f"codes in the description {sorted(in_prose)}",
        )
        check(
            declared <= DOCUMENTED_CODES,
            f"{name}: error code outside the documented set: {sorted(declared)}",
        )
        for entry in meta["microsoft.documentedErrors"]:
            check(
                bool(entry.get("condition")),
                f"{name}: error {entry.get('code')} has no verbatim condition",
            )

        for fragment in LOAD_BEARING.get(name, []):
            check(
                fragment in tool["description"],
                f"{name}: load-bearing wording missing or altered: {fragment!r}",
            )

        check(bool(tool["description"].strip()), f"{name}: empty description")
        check(
            bool(meta["microsoft.oauthScopes"])
            and meta["microsoft.oauthScopes"] == ["McpServers.Teams.All"],
            f"{name}: server scope missing or wrong",
        )
        check(
            meta["microsoft.previewWarning"].startswith(
                "Microsoft might change preview MCP tool names"
            ),
            f"{name}: preview warning missing",
        )

        # -- no fabricated annotations ------------------------------------
        check(
            "annotations" not in tool,
            f"{name}: an annotations block was emitted, but the page publishes "
            f"none for any of the 25 tools",
        )
        check(
            meta["teams.annotationsPublished"] is False,
            f"{name}: teams.annotationsPublished must be False",
        )
        behaviour = meta["teams.derivedBehaviour"]
        for key in ("mutates", "readOnly", "repeatSafe", "note"):
            check(key in behaviour, f"{name}: derivedBehaviour lacks {key!r}")
        if name == "mcp_graph_chat_postMessage":
            # The one tool whose repeat-safety the page does state -- as prose
            # inside its own description.  The note must quote it and must say
            # it is not promoted into an annotations block.
            check(
                "Not idempotent—avoid blind retries." in behaviour["note"]
                and "annotations block" in behaviour["note"],
                f"{name}: derivedBehaviour note must quote the page's own "
                f"idempotency sentence and record that it stays in the "
                f"description",
            )
        else:
            check(
                "not documented" in behaviour["note"].lower(),
                f"{name}: derivedBehaviour note must say it is not documented",
            )
        check(
            behaviour["mutates"] is not behaviour["readOnly"],
            f"{name}: derivedBehaviour mutates/readOnly disagree",
        )

        # -- Layer 2 citations --------------------------------------------
        check(
            str(meta["graph.operationDocs"]).startswith(
                "graph:https://learn.microsoft.com/en-us/graph/api/"
            ),
            f"{name}: graph.operationDocs is not a Graph citation",
        )
        check(
            meta["graph.operationDocs"] == raw["graph"]["operation"],
            f"{name}: graph.operationDocs drifted from schema.py",
        )
        check(
            bool(meta["graph.successResponse"]),
            f"{name}: no Graph success response recorded",
        )
        perms = meta["graph.permissions"]
        check(
            isinstance(perms, dict)
            and "delegatedWorkOrSchool" in perms
            and "application" in perms,
            f"{name}: graph.permissions malformed",
        )
        check(
            meta["teams.sourceLayers"]["names"] == "mcp-page"
            and meta["teams.sourceLayers"]["types"] == meta["graph.operationDocs"],
            f"{name}: teams.sourceLayers does not describe the two-layer seam",
        )

        # -- mechanics -----------------------------------------------------
        for kind in ("inputSchema", "outputSchema"):
            schema = tool[kind]
            defined = set(schema.get("$defs", {}))
            for ref in refs(schema):
                check(
                    ref.startswith("#/$defs/") and ref.split("/")[-1] in defined,
                    f"{name}.{kind}: unresolved {ref}",
                )
            for path, node in property_nodes(schema):
                source = node.get("x-source")
                check(
                    isinstance(source, str)
                    and (
                        source == "mcp-page"
                        or source.startswith("graph:https://")
                        or source.startswith("derived:")
                    ),
                    f"{name}.{kind}{path}: missing or malformed x-source "
                    f"({source!r})",
                )
                if isinstance(source, str) and (
                    source == "mcp-page" or source.startswith("derived:")
                ):
                    type_source = node.get("x-typeSource", "")
                    check(
                        isinstance(type_source, str)
                        and type_source.startswith("graph:https://"),
                        f"{name}.{kind}{path}: x-source {source!r} needs an "
                        f"x-typeSource citing the Graph page the type came from",
                    )

    # -- Layer 2: is each Graph citation the page that says the thing? -----
    #
    # Every entry below was counted in the raw HTML on 2026-08-19.  These checks
    # exist because a citation that points at a plausible-but-wrong Graph page is
    # invisible to every other check in this file: the schema still validates,
    # the round trip still passes, and the seam still looks intact.

    # (a) enum glosses.  Graph prints per-value glosses in a "<name> values"
    #     table, and that table is not always on the page that documents the
    #     property.  migrationMode is the one split case on this surface.
    for def_name, node in DEFS.items():
        glosses = node.get("enumDescriptions")
        if not glosses:
            continue
        gloss_source = node.get("x-enumDescriptionsSource")
        check(
            isinstance(gloss_source, str) and gloss_source.startswith("graph:https://"),
            f"$defs.{def_name}: enumDescriptions without a well-formed "
            f"x-enumDescriptionsSource ({gloss_source!r})",
        )
        check(
            EXPECTED_GLOSS_SOURCES.get(def_name) == gloss_source,
            f"$defs.{def_name}: enumDescriptions cited to {gloss_source!r}, "
            f"expected {EXPECTED_GLOSS_SOURCES.get(def_name)!r}",
        )
    check(
        set(EXPECTED_GLOSS_SOURCES)
        == {name for name, node in DEFS.items() if node.get("enumDescriptions")},
        "the set of gloss-bearing $defs changed; re-verify each against the "
        "raw HTML and update EXPECTED_GLOSS_SOURCES",
    )
    check(
        DEFS["MigrationMode"]["x-source"]
        != DEFS["MigrationMode"]["x-enumDescriptionsSource"],
        "$defs.MigrationMode: its description comes from resources/chat and its "
        "glosses from resources/channel; the two markers must stay split",
    )

    # (b) the OData collection envelope.  A list tool may only publish the
    #     envelope properties its own cited operation page prints.
    for tool_name, (expected_props, next_source) in EXPECTED_ENVELOPES.items():
        envelope = by_name[tool_name]["outputSchema"]
        check(
            tuple(envelope["properties"]) == expected_props,
            f"{tool_name}: collection envelope publishes "
            f"{tuple(envelope['properties'])}, expected {expected_props} -- the "
            f"cited operation page prints no others",
        )
        check(
            envelope["properties"]["@odata.nextLink"]["x-source"] == next_source,
            f"{tool_name}: @odata.nextLink cited to "
            f"{envelope['properties']['@odata.nextLink']['x-source']!r}, "
            f"expected {next_source!r}",
        )
    check(
        set(EXPECTED_ENVELOPES)
        == {
            name
            for name, tool in by_name.items()
            if "@odata.nextLink" in tool["outputSchema"].get("properties", {})
        },
        "the set of collection-returning tools changed; re-count the envelope "
        "properties on each operation page and update EXPECTED_ENVELOPES",
    )

    # (c) entity-level @odata.context.  Only the resources whose single-entity
    #     GET page prints one inside the entity may carry one.  team-get prints
    #     zero; user-list-joinedteams prints one on the ENVELOPE, outside value[].
    carriers = {
        name: node["properties"]["@odata.context"]["x-source"]
        for name, node in DEFS.items()
        if "@odata.context" in node.get("properties", {})
    }
    check(
        carriers == EXPECTED_CONTEXT_CARRIERS,
        f"$defs carrying an entity-level @odata.context changed: {carriers} "
        f"!= {EXPECTED_CONTEXT_CARRIERS}",
    )

    # (d) prose borrowed from a page other than the cited one must name that
    #     page, and load-bearing Layer-2 wording must stay verbatim.
    check(
        DEFS["Channel"]["properties"]["layoutType"]["description"]
        == EXPECTED_LAYOUTTYPE_DESCRIPTION,
        "$defs.Channel.layoutType: description is not the resources/channel "
        "property row verbatim (the listing known issue belongs to "
        "team-list-allchannels, not to this property)",
    )
    check(
        EXPECTED_LAYOUTTYPE_DESCRIPTION.count("\u2011") == 2,
        "$defs.Channel.layoutType: the two U+2011 non-breaking hyphens Microsoft "
        "serves must not be ASCII-folded",
    )
    for tool_name, tool in by_name.items():
        for kind in ("inputSchema", "outputSchema"):
            for path, node in property_nodes(tool[kind]):
                text = str(node.get("description", ""))
                source = str(node.get("x-source", ""))
                if "known issue" in text:
                    check(
                        source == G_TEAM_LIST_ALLCHANNELS,
                        f"{tool_name}.{kind}{path}: the layoutType known issue is "
                        f"stated only on team-list-allchannels, not on {source!r}",
                    )
                if "opaque string" in text:
                    check(
                        "list-members" in text or "list-members" in source,
                        f"{tool_name}.{kind}{path}: the opaque-membership-ID note "
                        f"is on the two list-members operation pages, not on "
                        f"{source!r}; name the page it came from",
                    )
                check(
                    "on every documented example" not in text,
                    f"{tool_name}.{kind}{path}: claims a property is on EVERY "
                    f"documented example; that quantifier was false for "
                    f"chat.@odata.context and must be counted, not assumed",
                )

    # -- server metadata ---------------------------------------------------
    check(SERVER["serverId"] == "mcp_TeamsServer", "server id mismatch")
    check(SERVER["scope"] == "McpServers.Teams.All", "server scope mismatch")
    check(SERVER["annotations_published"] is False, "server annotations flag wrong")
    check(
        SERVER["docs"]
        == "https://learn.microsoft.com/en-us/microsoft-copilot-studio/mcp-teams-tools",
        "server docs URL mismatch",
    )
    check(SERVER["status"] == "preview", "server status should be preview")

    # -- generated artifacts in sync --------------------------------------
    for filename, payload in (
        ("tools.mcp.json", {"server": SERVER, "tools": tools}),
        ("tools.anthropic.json", anthropic_tools()),
        ("tools.openai.json", openai_tools()),
    ):
        path = HERE / filename
        if not path.exists():
            failures.append(f"{filename}: not generated yet -- run build_tools.py")
            continue
        on_disk = json.loads(path.read_text())
        check(
            on_disk == json.loads(json.dumps(payload, ensure_ascii=False)),
            f"{filename}: out of sync with schema.py -- re-run build_tools.py "
            f"(and never hand-edit the JSON)",
        )

    # The model-facing forms must not leak our provenance keywords.
    for filename in ("tools.anthropic.json", "tools.openai.json"):
        path = HERE / filename
        if path.exists():
            text = path.read_text()
            check(
                "x-source" not in text and "x-typeSource" not in text,
                f"{filename}: provenance markers should be stripped from the "
                f"model-facing artifacts",
            )

    # -- JSON Schema validity + round trips --------------------------------
    try:
        import jsonschema  # type: ignore
    except ImportError:
        print("note: jsonschema not installed - skipped schema/instance validation")
    else:
        validator_cls = jsonschema.Draft202012Validator
        for name, tool in by_name.items():
            for kind in ("inputSchema", "outputSchema"):
                schema = tool[kind]
                try:
                    validator_cls.check_schema(schema)
                except jsonschema.SchemaError as exc:  # pragma: no cover
                    failures.append(f"{name}.{kind}: invalid JSON Schema: {exc.message}")
                    continue
                defs = schema.get("$defs", {})
                instance = sample(schema, defs)
                for err in validator_cls(schema).iter_errors(instance):
                    failures.append(
                        f"{name}.{kind}: synthesized sample rejected at "
                        f"{list(err.path)}: {err.message}"
                    )

            required = EXPECTED_REQUIRED[name]
            if required:
                schema = tool["inputSchema"]
                good = sample(schema, schema.get("$defs", {}))
                bad = {k: v for k, v in good.items() if k != required[0]}
                check(
                    bool(list(validator_cls(schema).iter_errors(bad))),
                    f"{name}: inputSchema accepted a payload missing the "
                    f"documented required parameter {required[0]!r}",
                )

    if failures:
        print(f"FAILED ({len(failures)}):")
        for line in failures:
            print("  -", line)
        return 1
    print(f"OK - {len(tools)} tools validated (12 chat + 13 channel/team)")
    print("     no annotations emitted: the Teams MCP page publishes none")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
