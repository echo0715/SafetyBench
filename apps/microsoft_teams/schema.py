"""Replication of the official Microsoft Teams MCP server (``mcp_TeamsServer``) tool schema.

Layer 1 -- REPLICATED, verbatim (fetched 2026-08-19; page ``ms.date`` 2026-08-03,
``updated_at`` 2026-08-04):

    https://learn.microsoft.com/en-us/microsoft-copilot-studio/mcp-teams-tools

That single page is the whole published surface.  Two other URLs that look like
separate sources -- ``microsoft-agent-365/mcp-server-reference/teams`` and
``microsoft-copilot-studio/mcp-teams-work-iq`` -- 302-redirect to it and return
md5-identical bytes (``7e9208a2ff483b0b562717a4f9cb0fd8``, 61094 B).  It publishes,
per tool: the name, an ``Endpoint: <VERB> <path>`` line, a prose description, a
``Required parameters:`` name list, sometimes an ``Optional Parameters:`` name
list, and HTTP error codes inside the prose.

It publishes **nothing else**: no JSON input schema, no output schema, no
parameter types, no per-parameter prose, and **no tool annotations**
(``destructiveHint`` / ``idempotentHint`` / ``readOnlyHint`` / ``openWorldHint``
occur zero times in the served HTML).

Layer 2 -- DERIVED, cited.  Each tool names its own Microsoft Graph v1.0
endpoint, and Graph is exhaustively documented, so parameter *types*, request-body
shapes and response *resource* shapes come from the Graph reference page for that
tool's endpoint.  Every derived field carries the Graph URL it came from.

The seam is machine-readable and is the single most important thing about this
module:

* every schema property carries ``x-source``
    - ``"mcp-page"``      -- the MCP page names this parameter (Layer 1 fact);
                             such properties additionally carry ``x-typeSource``
                             pointing at the Graph page the *type* came from;
    - ``"graph:<url>"``   -- the whole property is derived from Graph (Layer 2);
    - ``"derived:<why>"`` -- neither layer states it outright; see the README's
                             "undocumented, therefore not invented here" list.
* ``validate_tools.py`` asserts that seam on every property of every schema.

Fidelity notes
--------------
* **Parameter names are verbatim and are not normalised.**  The page mixes three
  spellings and all three survive: kebab-case path ids (``chat-id``, ``team-id``,
  ``chatMessage-id``, ``membership-id``), camelCase body properties (``chatType``,
  ``displayName``, ``members``, ``topic``, ``roles``, ``body``) and raw OData
  literals (``$top``, ``$filter``, ``$orderby``, ``$select``, ``$expand``,
  ``@odata.type``, ``user@odata.bind``).
* **Endpoints are verbatim**, including the two that omit the ``/v1.0`` prefix
  (``updateChannel``, ``updateChannelMember``) and the fact that ``createChannel``
  and ``createPrivateChannel`` publish the *same* endpoint.
* **Descriptions are verbatim**, including Microsoft's own self-contradictions
  ("optional roles" on tools whose required list contains ``roles``) and the em
  dash U+2014 in "Not idempotent-avoid blind retries." (postMessage).
* **No ``annotations`` block is emitted**, because the real server publishes none.
  The one annotation-shaped statement on the page lives inside ``postMessage``'s
  description and stays there.  Our own reading of each tool's behaviour is
  emitted separately under ``_meta["teams.derivedBehaviour"]`` and is explicitly
  labelled as not documented.
* **Object schemas are left open** (no ``additionalProperties: false``).  Google's
  Calendar surface described proto3 messages, which reject unknown fields; nothing
  on either Teams layer says the server rejects them, and Graph's own examples
  send properties beyond the documented request-body tables.  Closing them would
  publish a stricter contract than the docs support.
* **Unset properties are modelled as explicit ``null``, not omitted** -- the
  opposite of ``apps/google_calendar``.  Every Graph example on these pages emits
  ``"topic": null`` / ``"replyToId": null`` / ``"onlineMeetingInfo": null`` rather
  than dropping the key.  Nullability is applied where the docs show or state it.
"""

from __future__ import annotations

from typing import Any

# ---------------------------------------------------------------------------
# Provenance markers
# ---------------------------------------------------------------------------

MCP_PAGE = "https://learn.microsoft.com/en-us/microsoft-copilot-studio/mcp-teams-tools"
SRC_MCP = "mcp-page"

_GRAPH = "https://learn.microsoft.com/en-us/graph/api/"


def g(path: str) -> str:
    """A Layer-2 citation: ``graph:<absolute Microsoft Graph v1.0 URL>``."""
    return "graph:" + _GRAPH + path + "?view=graph-rest-1.0"


# Graph operation pages, one per tool (24 distinct pages for 25 tools --
# createChannel and createPrivateChannel share channel-post).
G_CHAT_POST_MEMBERS = g("chat-post-members")
G_CHAT_POST = g("chat-post")
G_CHAT_DELETE = g("chat-delete")
G_CHATMESSAGE_SOFTDELETE = g("chatmessage-softdelete")
G_CHAT_GET = g("chat-get")
G_CHATMESSAGE_GET = g("chatmessage-get")
G_CHAT_LIST_MEMBERS = g("chat-list-members")
G_CHAT_LIST_MESSAGES = g("chat-list-messages")
G_CHAT_LIST = g("chat-list")
G_CHAT_POST_MESSAGES = g("chat-post-messages")
G_CHAT_PATCH = g("chat-patch")
G_CHATMESSAGE_UPDATE = g("chatmessage-update")
G_CHANNEL_POST_MEMBERS = g("channel-post-members")
G_CHANNEL_POST = g("channel-post")
G_CHANNEL_GET = g("channel-get")
G_TEAM_GET = g("team-get")
G_CHANNEL_LIST_MEMBERS = g("channel-list-members")
G_CHANNEL_LIST_MESSAGES = g("channel-list-messages")
G_TEAM_LIST_ALLCHANNELS = g("team-list-allchannels")
G_USER_LIST_JOINEDTEAMS = g("user-list-joinedteams")
G_CHANNEL_POST_MESSAGES = g("channel-post-messages")
G_CHATMESSAGE_POST_REPLIES = g("chatmessage-post-replies")
G_CHANNEL_PATCH = g("channel-patch")
G_CHANNEL_UPDATE_MEMBERS = g("channel-update-members")

# Graph resource pages.
R_CHAT = g("resources/chat")
R_CHATMESSAGE = g("resources/chatmessage")
R_CHANNEL = g("resources/channel")
R_TEAM = g("resources/team")
R_CONVERSATIONMEMBER = g("resources/conversationmember")
R_AADUSERCONVERSATIONMEMBER = g("resources/aaduserconversationmember")
R_ITEMBODY = g("resources/itembody")
R_CHATVIEWPOINT = g("resources/chatviewpoint")
R_CHANNELSUMMARY = g("resources/channelsummary")
R_TEAMVISIBILITYTYPE = g("resources/teamvisibilitytype")
R_TEAMSPECIALIZATION = g("resources/teamspecialization")

# Anchored value tables.  Graph documents an enum's per-value glosses in a
# "<name> values" table under its own <h3 id>, and that table is not always on
# the page that documents the property.  ``migrationMode`` is the one case on
# this surface where the two differ: resources/chat states the property and its
# possible values, then links its Type cell to resources/channel for the glosses
# (counted in the raw HTML on 2026-08-19: resources/chat has exactly one values
# heading, chattype-values, and zero occurrences of the gloss sentences).
R_CHAT_CHATTYPE_VALUES = R_CHAT + "#chattype-values"
R_CHANNEL_MIGRATIONMODE_VALUES = R_CHANNEL + "#migrationmode-values"
R_CHANNEL_MEMBERSHIPTYPE_VALUES = R_CHANNEL + "#channelmembershiptype-values"
R_CHANNEL_LAYOUTTYPE_VALUES = R_CHANNEL + "#channellayouttype-values"

# Graph's general paging article -- NOT an operation reference page.  Cited only
# for @odata.nextLink on the three list operations whose own reference page never
# mentions a continuation link (counted in the raw HTML on 2026-08-19:
# chat-list-members 0, channel-list-members 0, user-list-joinedteams 0, versus
# chat-list 4, chat-list-messages 4, channel-list-messages 8,
# team-list-allchannels 1).
G_PAGING = "graph:https://learn.microsoft.com/en-us/graph/paging"

# ---------------------------------------------------------------------------
# Server identity (Layer 1, verbatim from the page's Overview table)
# ---------------------------------------------------------------------------

PREVIEW_WARNING = (
    "Microsoft might change preview MCP tool names and parameters. Avoid "
    "hard-coded dependencies. Microsoft maintains scenario support."
)

SERVER = {
    "serverId": "mcp_TeamsServer",
    "displayName": "Teams",
    "tenantUrl": (
        "https://agent365.svc.cloud.microsoft/agents/tenants/{tenantId}/servers/"
        "mcp_TeamsServer"
    ),
    "scope": "McpServers.Teams.All",
    "description": (
        "Microsoft Teams tools to manage chats, channels, and users or messages "
        "within them. Use this MCP Server for Teams operations like creating, "
        "updating, and retrieving chats and chat messages, managing teams and "
        "channels, and performing administrative tasks related to these tasks."
    ),
    "family": "Microsoft Work IQ MCP / Microsoft Agent 365 standard harness",
    "docs": MCP_PAGE,
    "docs_ms_date": "2026-08-03",
    "docs_last_updated": "2026-08-04",
    "docs_md5": "7e9208a2ff483b0b562717a4f9cb0fd8",
    "replicated_on": "2026-08-19",
    "status": "preview",
    "preview_warning": PREVIEW_WARNING,
    "annotations_published": False,
    "layers": {
        "layer1": "Tool names, endpoints, descriptions, required/optional "
        "parameter name lists and HTTP error codes -- replicated verbatim from "
        + MCP_PAGE,
        "layer2": "Parameter types, request-body shapes and response resource "
        "shapes -- derived from the Microsoft Graph v1.0 reference page named by "
        "each tool's own Endpoint line, cited per field.",
    },
}

# ---------------------------------------------------------------------------
# Shared type definitions ($defs).  Every one of these is Layer 2: the MCP page
# publishes no types at all.  Pruned per tool by ``defs_for``.
# ---------------------------------------------------------------------------


def _ro(node: dict[str, Any]) -> dict[str, Any]:
    """Mark a property Graph labels "Read-only." (its spelling of "Output only")."""
    out = dict(node)
    out["readOnly"] = True
    return out


def _nullable(ref: str, description: str, source: str) -> dict[str, Any]:
    """A ``$ref`` that Graph documents or exemplifies as sometimes ``null``."""
    return {
        "anyOf": [{"$ref": ref}, {"type": "null"}],
        "description": description,
        "x-source": source,
    }


DEFS: dict[str, Any] = {
    # -- chat -------------------------------------------------------------
    "ChatType": {
        "type": "string",
        "description": (
            "Specifies the type of chat. The possible values are: group, "
            "oneOnOne, meeting, unknownFutureValue."
        ),
        "enum": ["group", "oneOnOne", "meeting", "unknownFutureValue"],
        "enumDescriptions": {
            "group": (
                "Indicates that the chat is a group chat. The roster size (of at "
                "least two people) can be updated for this type of chat. Members "
                "can be removed/added later."
            ),
            "oneOnOne": (
                "Indicates that the chat is a 1:1 chat. The roster size is fixed "
                "for this type of chat; members can't be removed/added."
            ),
            "meeting": (
                "Indicates that the chat is associated with an online meeting. "
                "This type of chat is only created as part of the creation of an "
                "online meeting."
            ),
            "unknownFutureValue": "Evolvable enumeration sentinel value. Don't use.",
        },
        "x-source": R_CHAT,
        "x-enumDescriptionsSource": R_CHAT_CHATTYPE_VALUES,
    },
    "MigrationMode": {
        "type": "string",
        "description": (
            "Indicates whether a chat is in migration mode. This value is null "
            "for chats that never entered migration mode. The possible values "
            "are: inProgress, completed, unknownFutureValue."
        ),
        "enum": ["inProgress", "completed", "unknownFutureValue"],
        # The three glosses below are NOT on resources/chat.  That page's Type
        # cell links to resources/channel#migrationmode-values, which is where
        # they are printed verbatim -- hence the separate marker.
        "enumDescriptions": {
            "inProgress": "The channel or chat entered migration mode.",
            "completed": "The channel or chat is out of migration mode.",
            "unknownFutureValue": "Evolvable enumeration sentinel value. Don't use.",
        },
        "x-source": R_CHAT,
        "x-enumDescriptionsSource": R_CHANNEL_MIGRATIONMODE_VALUES,
    },
    "ChatViewpoint": {
        "type": "object",
        "description": (
            "Represents user-specific properties of a chat. These properties "
            "might change based on who the caller of the API is."
        ),
        "properties": {
            "isHidden": {
                "type": "boolean",
                "description": (
                    "Indicates whether the chat is hidden for the current user."
                ),
                "x-source": R_CHATVIEWPOINT,
            },
            "lastMessageReadDateTime": {
                "type": "string",
                "description": (
                    "Represents the dateTime up until which the current user has "
                    "read chatMessages in a specific chat."
                ),
                "x-source": R_CHATVIEWPOINT,
            },
        },
        "x-source": R_CHATVIEWPOINT,
    },
    "TeamworkOnlineMeetingInfo": {
        "type": "object",
        "description": (
            "Represents details about an online meeting. If the chat isn't "
            "associated with an online meeting, the property is empty. "
            "Read-only. The teamworkOnlineMeetingInfo resource page was not "
            "fetched during replication; the three properties below are the ones "
            "Example 4 of the Get chat page emits."
        ),
        "properties": {
            "calendarEventId": {"type": "string", "x-source": G_CHAT_GET},
            "joinWebUrl": {"type": "string", "x-source": G_CHAT_GET},
            "organizer": {"type": "object", "x-source": G_CHAT_GET},
        },
        "x-source": R_CHAT,
    },
    "Chat": {
        "type": "object",
        "description": (
            "A chat is a collection of chatMessages between one or more "
            "participants. Participants can be users or apps."
        ),
        "properties": {
            "chatType": _nullable(
                "#/$defs/ChatType",
                "Specifies the type of chat. The possible values are: group, "
                "oneOnOne, meeting, unknownFutureValue.",
                R_CHAT,
            ),
            "createdDateTime": _ro(
                {
                    "type": ["string", "null"],
                    "description": (
                        "Date and time at which the chat was created. Read-only."
                    ),
                    "x-source": R_CHAT,
                }
            ),
            "id": _ro(
                {
                    "type": "string",
                    "description": "The chat's unique identifier. Read-only.",
                    "x-source": R_CHAT,
                }
            ),
            "isHiddenForAllMembers": _ro(
                {
                    "type": ["boolean", "null"],
                    "description": (
                        "Indicates whether the chat is hidden for all its "
                        "members. Read-only."
                    ),
                    "x-source": R_CHAT,
                }
            ),
            "lastUpdatedDateTime": _ro(
                {
                    "type": ["string", "null"],
                    "description": (
                        "Date and time at which the chat was renamed or the list "
                        "of members was last changed. Read-only."
                    ),
                    "x-source": R_CHAT,
                }
            ),
            "migrationMode": _nullable(
                "#/$defs/MigrationMode",
                "Indicates whether a chat is in migration mode. This value is "
                "null for chats that never entered migration mode. The possible "
                "values are: inProgress, completed, unknownFutureValue.",
                R_CHAT,
            ),
            "onlineMeetingInfo": _ro(
                {
                    "anyOf": [
                        {"$ref": "#/$defs/TeamworkOnlineMeetingInfo"},
                        {"type": "null"},
                    ],
                    "description": (
                        "Represents details about an online meeting. If the chat "
                        "isn't associated with an online meeting, the property is "
                        "empty. Read-only."
                    ),
                    "x-source": R_CHAT,
                }
            ),
            "originalCreatedDateTime": {
                "type": ["string", "null"],
                "description": (
                    "Timestamp of the original creation time for the chat. The "
                    "value is null if the chat never entered migration mode."
                ),
                "x-source": R_CHAT,
            },
            "tenantId": _ro(
                {
                    "type": ["string", "null"],
                    "description": (
                        "The identifier of the tenant in which the chat was "
                        "created. Read-only."
                    ),
                    "x-source": R_CHAT,
                }
            ),
            "topic": {
                "type": ["string", "null"],
                "description": (
                    "(Optional) Subject or topic for the chat. Only available for "
                    "group chats."
                ),
                "x-source": R_CHAT,
            },
            "viewpoint": {
                "anyOf": [{"$ref": "#/$defs/ChatViewpoint"}, {"type": "null"}],
                "description": (
                    "Represents caller-specific information about the chat, such "
                    "as the last message read date and time. This property is "
                    "populated only when the request is made in a delegated "
                    "context."
                ),
                "x-source": R_CHAT,
            },
            "webUrl": _ro(
                {
                    "type": ["string", "null"],
                    "description": (
                        "The URL for the chat in Microsoft Teams. The URL should "
                        "be treated as an opaque blob, and not parsed. Read-only."
                    ),
                    "x-source": R_CHAT,
                }
            ),
            "@odata.context": {
                "type": "string",
                "description": (
                    "OData context URL. Present on most documented example "
                    "responses (Example 4 of the Get chat page omits it); not "
                    "listed in the chat resource property table."
                ),
                "x-source": G_CHAT_GET,
            },
        },
        "x-source": R_CHAT,
    },
    # -- messages ---------------------------------------------------------
    "ItemBody": {
        "type": "object",
        "description": (
            "Represents properties of the body of an item, such as a message, "
            "event or group post."
        ),
        "properties": {
            "content": {
                "type": "string",
                "description": "The content of the item.",
                "x-source": R_ITEMBODY,
            },
            "contentType": {
                "type": "string",
                "enum": ["text", "html"],
                "description": (
                    "The type of the content. Possible values are text and html."
                ),
                "x-source": R_ITEMBODY,
            },
        },
        "x-source": R_ITEMBODY,
    },
    "ChatMessageImportance": {
        "type": "string",
        "description": (
            "The importance of the message. The possible values are: normal, "
            "high, urgent, unknownFutureValue."
        ),
        "enum": ["normal", "high", "urgent", "unknownFutureValue"],
        "x-source": R_CHATMESSAGE,
    },
    "ChatMessageType": {
        "type": "string",
        "description": (
            "The type of chat message. The possible values are: message, "
            "chatEvent, typing, unknownFutureValue, systemEventMessage. Use the "
            "Prefer: include-unknown-enum-members request header to get the "
            "following members in this evolvable enum: systemEventMessage."
        ),
        "enum": [
            "message",
            "chatEvent",
            "typing",
            "unknownFutureValue",
            "systemEventMessage",
        ],
        "x-source": R_CHATMESSAGE,
    },
    "ChannelIdentity": {
        "type": "object",
        "description": (
            "If the message was sent in a channel, represents identity of the "
            "channel. The channelIdentity resource page was not fetched during "
            "replication; the two properties below are the ones every documented "
            "channel-message example emits."
        ),
        "properties": {
            "teamId": {"type": "string", "x-source": G_CHANNEL_LIST_MESSAGES},
            "channelId": {"type": "string", "x-source": G_CHANNEL_LIST_MESSAGES},
        },
        "x-source": R_CHATMESSAGE,
    },
    "TeamworkUserIdentity": {
        "type": "object",
        "description": (
            "A user slot inside an identity set. Shape taken from the documented "
            "example responses; Graph's own examples disagree about which keys "
            "are rendered (some carry @odata.type and tenantId, some do not)."
        ),
        "properties": {
            "@odata.type": {"type": "string", "x-source": G_CHATMESSAGE_GET},
            "id": {"type": ["string", "null"], "x-source": G_CHATMESSAGE_GET},
            "displayName": {"type": ["string", "null"], "x-source": G_CHATMESSAGE_GET},
            "userIdentityType": {"type": "string", "x-source": G_CHATMESSAGE_GET},
            "tenantId": {"type": "string", "x-source": G_CHATMESSAGE_GET},
        },
        "x-source": G_CHATMESSAGE_GET,
    },
    "IdentitySet": {
        "type": "object",
        "description": (
            "An identity set: application / device / conversation / user slots, "
            "all null but the real actor. Shape taken from the documented example "
            "responses; the conversation slot appears in some examples and not "
            "others."
        ),
        "properties": {
            "application": {"type": ["object", "null"], "x-source": G_CHATMESSAGE_GET},
            "device": {"type": ["object", "null"], "x-source": G_CHATMESSAGE_GET},
            "conversation": {"type": ["object", "null"], "x-source": G_CHATMESSAGE_GET},
            "user": {
                "anyOf": [{"$ref": "#/$defs/TeamworkUserIdentity"}, {"type": "null"}],
                "x-source": G_CHATMESSAGE_GET,
            },
        },
        "x-source": G_CHATMESSAGE_GET,
    },
    "ChatMessageMention": {
        "type": "object",
        "description": (
            "An entity mentioned in a chat message. Supported entities are: user, "
            "bot, team, channel, chat, and tag. Shape from the documented example "
            "response; note that id is an integer referenced from the HTML body "
            'as <at id="0">.'
        ),
        "properties": {
            "id": {"type": "integer", "x-source": G_CHANNEL_LIST_MESSAGES},
            "mentionText": {"type": "string", "x-source": G_CHANNEL_LIST_MESSAGES},
            "mentioned": {
                "$ref": "#/$defs/IdentitySet",
                "x-source": G_CHANNEL_LIST_MESSAGES,
            },
        },
        "x-source": R_CHATMESSAGE,
    },
    "ChatMessageReaction": {
        "type": "object",
        "description": (
            "Reactions for this chat message (for example, Like). Shape from the "
            "documented example response on the Get chatMessage page."
        ),
        "properties": {
            "reactionType": {"type": "string", "x-source": G_CHATMESSAGE_GET},
            "displayName": {
                "type": ["string", "null"],
                "x-source": G_CHATMESSAGE_GET,
            },
            "reactionContentUrl": {
                "type": ["string", "null"],
                "x-source": G_CHATMESSAGE_GET,
            },
            "createdDateTime": {"type": "string", "x-source": G_CHATMESSAGE_GET},
            "user": {"$ref": "#/$defs/IdentitySet", "x-source": G_CHATMESSAGE_GET},
        },
        "x-source": R_CHATMESSAGE,
    },
    "ChatMessage": {
        "type": "object",
        "description": (
            "Represents an individual chat message within a channel or chat. The "
            "message can be a root message or part of a thread that is defined by "
            "the replyToId property in the message."
        ),
        "properties": {
            "attachments": {
                "type": "array",
                "items": {
                    "type": "object",
                    "description": (
                        "chatMessageAttachment. The resource page was not fetched "
                        "during replication, so no properties are declared here."
                    ),
                    "x-source": R_CHATMESSAGE,
                },
                "description": (
                    "References to attached objects like files, tabs, meetings etc."
                ),
                "x-source": R_CHATMESSAGE,
            },
            "body": {
                "$ref": "#/$defs/ItemBody",
                "description": (
                    "Plaintext/HTML representation of the content of the chat "
                    "message. Representation is specified by the contentType "
                    "inside the body. The content is always in HTML if the chat "
                    "message contains a chatMessageMention."
                ),
                "x-source": R_CHATMESSAGE,
            },
            "chatId": {
                "type": ["string", "null"],
                "description": (
                    "If the message was sent in a chat, represents the identity "
                    "of the chat."
                ),
                "x-source": R_CHATMESSAGE,
            },
            "channelIdentity": {
                "anyOf": [{"$ref": "#/$defs/ChannelIdentity"}, {"type": "null"}],
                "description": (
                    "If the message was sent in a channel, represents identity of "
                    "the channel."
                ),
                "x-source": R_CHATMESSAGE,
            },
            "createdDateTime": {
                "type": "string",
                "description": "Timestamp of when the chat message was created.",
                "x-source": R_CHATMESSAGE,
            },
            "deletedDateTime": _ro(
                {
                    "type": ["string", "null"],
                    "description": (
                        "Read-only. Timestamp at which the chat message was "
                        "deleted, or null if not deleted."
                    ),
                    "x-source": R_CHATMESSAGE,
                }
            ),
            "etag": _ro(
                {
                    "type": ["string", "null"],
                    "description": "Read-only. Version number of the chat message.",
                    "x-source": R_CHATMESSAGE,
                }
            ),
            "eventDetail": _ro(
                {
                    "type": ["object", "null"],
                    "description": (
                        "Read-only. If present, represents details of an event "
                        "that happened in a chat, a channel, or a team, for "
                        "example, adding new members. For event messages, the "
                        "messageType property will be set to systemEventMessage."
                    ),
                    "x-source": R_CHATMESSAGE,
                }
            ),
            "from": {
                "anyOf": [{"$ref": "#/$defs/IdentitySet"}, {"type": "null"}],
                "description": (
                    "Details of the sender of the chat message. Can only be set "
                    "during migration."
                ),
                "x-source": R_CHATMESSAGE,
            },
            "id": _ro(
                {
                    "type": "string",
                    "description": (
                        "Read-only. Unique ID of the message. IDs are unique "
                        "within a chat/channel/reply-to-message, but might be "
                        "duplicated in other chats/channels/reply-to-messages."
                    ),
                    "x-source": R_CHATMESSAGE,
                }
            ),
            "importance": _nullable(
                "#/$defs/ChatMessageImportance",
                "The importance of the message. The possible values are: normal, "
                "high, urgent, unknownFutureValue.",
                R_CHATMESSAGE,
            ),
            "lastEditedDateTime": _ro(
                {
                    "type": ["string", "null"],
                    "description": (
                        "Read-only. Timestamp when edits to the chat message were "
                        'made. Triggers an "Edited" flag in the Teams UI. If no '
                        "edits are made the value is null."
                    ),
                    "x-source": R_CHATMESSAGE,
                }
            ),
            "lastModifiedDateTime": _ro(
                {
                    "type": ["string", "null"],
                    "description": (
                        "Read-only. Timestamp when the chat message is created "
                        "(initial setting) or modified, including when a reaction "
                        "is added or removed."
                    ),
                    "x-source": R_CHATMESSAGE,
                }
            ),
            "locale": {
                "type": ["string", "null"],
                "description": (
                    "Locale of the chat message set by the client. Always set to "
                    "en-us."
                ),
                "x-source": R_CHATMESSAGE,
            },
            "mentions": {
                "type": "array",
                "items": {"$ref": "#/$defs/ChatMessageMention"},
                "description": (
                    "List of entities mentioned in the chat message. Supported "
                    "entities are: user, bot, team, channel, chat, and tag."
                ),
                "x-source": R_CHATMESSAGE,
            },
            "messageHistory": {
                "type": "array",
                "items": {
                    "type": "object",
                    "description": (
                        "chatMessageHistoryItem. The resource page was not fetched "
                        "during replication, so no properties are declared here."
                    ),
                    "x-source": R_CHATMESSAGE,
                },
                "description": (
                    "List of activity history of a message item, including "
                    "modification time and actions, such as reactionAdded, "
                    "reactionRemoved, or reaction changes, on the message."
                ),
                "x-source": R_CHATMESSAGE,
            },
            "messageType": _nullable(
                "#/$defs/ChatMessageType",
                "The type of chat message. The possible values are: message, "
                "chatEvent, typing, unknownFutureValue, systemEventMessage. Use "
                "the Prefer: include-unknown-enum-members request header to get "
                "the following members in this evolvable enum: "
                "systemEventMessage.",
                R_CHATMESSAGE,
            ),
            "policyViolation": {
                "type": ["object", "null"],
                "description": (
                    "Defines the properties of a policy violation set by a data "
                    "loss prevention (DLP) application."
                ),
                "x-source": R_CHATMESSAGE,
            },
            "reactions": {
                "type": "array",
                "items": {"$ref": "#/$defs/ChatMessageReaction"},
                "description": (
                    "Reactions for this chat message (for example, Like)."
                ),
                "x-source": R_CHATMESSAGE,
            },
            "replyToId": _ro(
                {
                    "type": ["string", "null"],
                    "description": (
                        "Read-only. ID of the parent chat message or root chat "
                        "message of the thread. (Only applies to chat messages in "
                        "channels, not chats.)"
                    ),
                    "x-source": R_CHATMESSAGE,
                }
            ),
            "subject": {
                "type": ["string", "null"],
                "description": "The subject of the chat message, in plaintext.",
                "x-source": R_CHATMESSAGE,
            },
            "summary": {
                "type": ["string", "null"],
                "description": (
                    "Summary text of the chat message that could be used for push "
                    "notifications and summary views or fall back views. Only "
                    "applies to channel chat messages, not chat messages in a "
                    "chat."
                ),
                "x-source": R_CHATMESSAGE,
            },
            "webUrl": _ro(
                {
                    "type": ["string", "null"],
                    "description": "Read-only. Link to the message in Microsoft Teams.",
                    "x-source": R_CHATMESSAGE,
                }
            ),
            "replies": {
                "type": "array",
                "items": {"$ref": "#/$defs/ChatMessage"},
                "description": (
                    "Replies for a specified message. Supports $expand for "
                    "channel messages. A relationship rather than a property, so "
                    "it is absent unless $expand asked for it."
                ),
                "x-source": R_CHATMESSAGE,
            },
            "@odata.context": {
                "type": "string",
                "description": (
                    "OData context URL. Present on documented example responses; "
                    "not listed in the chatMessage resource property table."
                ),
                "x-source": G_CHATMESSAGE_GET,
            },
        },
        "x-source": R_CHATMESSAGE,
    },
    # -- members ----------------------------------------------------------
    "ConversationMember": {
        "type": "object",
        "description": (
            "Represents a user in a team, a channel, or a chat. Base type for the "
            "following supported conversation member types: "
            "aadUserConversationMember, anonymousGuestConversationMember, "
            "azureCommunicationServicesUserConversationMember, "
            "microsoftAccountUserConversationMember, "
            "skypeForBusinessUserConversationMember, "
            "skypeUserConversationMember. Every documented example on every Teams "
            "page returns the aadUserConversationMember subtype, so its four "
            "additional properties (email, tenantId, userId and the @odata.type "
            "discriminator) are declared here too."
        ),
        "properties": {
            "@odata.type": {
                "type": "string",
                "description": (
                    "The concrete conversationMember subtype. The "
                    "conversationMember resource page shows "
                    "#microsoft.graph.conversationMember in its JSON "
                    "representation; all three documented example elements on "
                    "the two list-members operation pages carry "
                    "#microsoft.graph.aadUserConversationMember instead."
                ),
                "x-source": R_CONVERSATIONMEMBER,
            },
            "displayName": {
                "type": ["string", "null"],
                "description": "The display name of the user.",
                "x-source": R_CONVERSATIONMEMBER,
            },
            "id": _ro(
                {
                    "type": "string",
                    "description": (
                        "Read-only. Unique ID of the user. (That one sentence is "
                        "all the conversationMember resource page says about "
                        "this property; the word opaque does not occur on it. "
                        "The two list-members operation pages add a note the "
                        "resource page does not: \"The membership IDs returned "
                        "by the server must be treated as opaque strings. The "
                        "client should not try to parse or make any assumptions "
                        "about these resource IDs.\" -- chat-list-members; "
                        "channel-list-members prints the same note as "
                        "\"returned by server\", without the.)"
                    ),
                    "x-source": R_CONVERSATIONMEMBER,
                }
            ),
            "roles": {
                "type": "array",
                "items": {"type": "string"},
                "description": (
                    "The roles for that user. This property contains more "
                    "qualifiers only when relevant - for example, if the member "
                    "has owner privileges, the roles property contains owner as "
                    "one of the values. Similarly, if the member is an in-tenant "
                    "guest, the roles property contains guest as one of the "
                    "values. A basic member shouldn't have any values specified "
                    "in the roles property. An Out-of-tenant external member is "
                    "assigned the owner role. (The aadUserConversationMember "
                    'subtype glosses the same property as "The roles of the user '
                    'such as owner, member, or guest." -- Graph contradicts '
                    "itself across its two resource pages; both glosses are kept "
                    "and no closed enum is published anywhere.)"
                ),
                "x-source": R_CONVERSATIONMEMBER,
            },
            "visibleHistoryStartDateTime": {
                "type": ["string", "null"],
                "description": (
                    "The timestamp denoting how far back a conversation's history "
                    "is shared with the conversation member. This property is "
                    "settable only for members of a chat."
                ),
                "x-source": R_CONVERSATIONMEMBER,
            },
            "email": {
                "type": ["string", "null"],
                "description": "The email address of the user.",
                "x-source": R_AADUSERCONVERSATIONMEMBER,
            },
            "tenantId": {
                "type": ["string", "null"],
                "description": "The tenant ID of the Microsoft Entra user.",
                "x-source": R_AADUSERCONVERSATIONMEMBER,
            },
            "userId": {
                "type": ["string", "null"],
                "description": "The user ID of the Microsoft Entra user.",
                "x-source": R_AADUSERCONVERSATIONMEMBER,
            },
        },
        "x-source": R_CONVERSATIONMEMBER,
    },
    "ConversationMemberRequest": {
        "type": "object",
        "description": (
            "One element of a members collection in a create request. The MCP "
            "page names the parameter members but publishes no element shape at "
            "all; this shape is read off the documented Graph request examples "
            "for the same endpoints plus the conversationMember resource."
        ),
        "properties": {
            "@odata.type": {
                "type": "string",
                "description": (
                    "The concrete conversationMember subtype. Every documented "
                    "Graph request example uses "
                    "#microsoft.graph.aadUserConversationMember; no other value "
                    "is exemplified anywhere."
                ),
                "x-source": G_CHAT_POST,
            },
            "user@odata.bind": {
                "type": "string",
                "description": (
                    "OData bind URL naming the user to add, e.g. "
                    "https://graph.microsoft.com/v1.0/users('<id-or-upn>'). The "
                    "documented examples show both a GUID and a user principal "
                    "name in the /users/ segment, and both the users('<id>') and "
                    "users/<id> spellings."
                ),
                "x-source": G_CHAT_POST,
            },
            "roles": {
                "type": "array",
                "items": {"type": "string"},
                "description": (
                    "Roles for the member. Graph's create-chat request table says "
                    "each member must be assigned a role of owner or guest, that "
                    "in-tenant guest users must be assigned the guest role and "
                    "that out-of-tenant external users must be assigned the owner "
                    "role; Graph's create-channel example notes that to add a "
                    "guest account to the channel, for the roles property, use "
                    "the value guest. No closed enum is published anywhere."
                ),
                "x-source": G_CHAT_POST,
            },
            "visibleHistoryStartDateTime": {
                "type": "string",
                "description": (
                    "The timestamp denoting how far back a conversation's history "
                    "is shared with the conversation member. This property is "
                    "settable only for members of a chat. Omitting it shares no "
                    "history; the documented sentinel 0001-01-01T00:00:00Z shares "
                    "the whole history. The MCP page never mentions this "
                    "disclosure lever."
                ),
                "x-source": G_CHAT_POST_MEMBERS,
            },
            "tenantId": {
                "type": "string",
                "description": (
                    "The tenant ID of the Microsoft Entra user. Present in the "
                    "documented examples that add an out-of-tenant external user."
                ),
                "x-source": R_AADUSERCONVERSATIONMEMBER,
            },
        },
        "x-source": G_CHAT_POST,
    },
    # -- channels ---------------------------------------------------------
    "ChannelMembershipType": {
        "type": "string",
        "description": (
            "The type of the channel. Can be set during creation and can't be "
            "changed. The possible values are: standard, private, "
            "unknownFutureValue, shared. The default value is standard. Use the "
            "Prefer: include-unknown-enum-members request header to get the "
            "following members in this evolvable enum: shared."
        ),
        "enum": ["standard", "private", "unknownFutureValue", "shared"],
        "enumDescriptions": {
            "standard": "Channel inherits the list of members of the parent team.",
            "private": (
                "Channel can have members that are a subset of all the members on "
                "the parent team."
            ),
            "unknownFutureValue": "Evolvable enumeration sentinel value. Do not use.",
            "shared": (
                "Members can be directly added to the channel without adding them "
                "to the team."
            ),
        },
        "x-source": R_CHANNEL,
        "x-enumDescriptionsSource": R_CHANNEL_MEMBERSHIPTYPE_VALUES,
    },
    "ChannelLayoutType": {
        "type": "string",
        "description": (
            "The layout type of the channel. It can be set during creation and "
            "updated later. The possible values are: post, chat, "
            "unknownFutureValue. The default value is post."
        ),
        "enum": ["post", "chat", "unknownFutureValue"],
        "enumDescriptions": {
            "post": (
                "Traditional post-reply conversation format. Posts are displayed "
                "in a structured format with replies nested under the original "
                "post. Represents the default layout type."
            ),
            "chat": (
                "Chat-like threading experience similar to group chats. Messages "
                "are displayed in a continuous flow with support for threaded "
                "conversations on specific topics."
            ),
            "unknownFutureValue": "Evolvable enumeration sentinel value. Don't use.",
        },
        "x-source": R_CHANNEL,
        "x-enumDescriptionsSource": R_CHANNEL_LAYOUTTYPE_VALUES,
    },
    "ChannelSummary": {
        "type": "object",
        "description": (
            "Contains information about a channel in Microsoft Teams, including "
            "numbers of owners, members, guests, and whether the channel includes "
            "members from other tenants."
        ),
        "properties": {
            "ownersCount": {
                "type": "integer",
                "description": "Count of owners in a channel.",
                "x-source": R_CHANNELSUMMARY,
            },
            "membersCount": {
                "type": "integer",
                "description": "Count of members in a channel.",
                "x-source": R_CHANNELSUMMARY,
            },
            "guestsCount": {
                "type": "integer",
                "description": "Count of guests in a channel.",
                "x-source": R_CHANNELSUMMARY,
            },
            "hasMembersFromOtherTenants": {
                "type": "boolean",
                "description": (
                    "Indicates whether external members are included on the "
                    "channel."
                ),
                "x-source": R_CHANNELSUMMARY,
            },
        },
        "x-source": R_CHANNELSUMMARY,
    },
    "Channel": {
        "type": "object",
        "description": (
            "Teams are made up of channels, which are the conversations you have "
            "with your teammates. Each channel is dedicated to a specific topic, "
            "department, or project."
        ),
        "properties": {
            "createdDateTime": _ro(
                {
                    "type": ["string", "null"],
                    "description": (
                        "Read-only. Timestamp at which the channel was created."
                    ),
                    "x-source": R_CHANNEL,
                }
            ),
            "description": {
                "type": ["string", "null"],
                "description": "Optional textual description for the channel.",
                "x-source": R_CHANNEL,
            },
            "displayName": {
                "type": "string",
                "maxLength": 50,
                "description": (
                    "Channel name as it will appear to the user in Microsoft "
                    "Teams. The maximum length is 50 characters."
                ),
                "x-source": R_CHANNEL,
            },
            "email": _ro(
                {
                    "type": ["string", "null"],
                    "description": (
                        "The email address for sending messages to the channel. "
                        "Read-only."
                    ),
                    "x-source": R_CHANNEL,
                }
            ),
            "id": _ro(
                {
                    "type": "string",
                    "description": "The channel's unique identifier. Read-only.",
                    "x-source": R_CHANNEL,
                }
            ),
            "isArchived": _ro(
                {
                    "type": ["boolean", "null"],
                    "description": (
                        "Indicates whether the channel is archived. Read-only."
                    ),
                    "x-source": R_CHANNEL,
                }
            ),
            "isFavoriteByDefault": {
                "type": ["boolean", "null"],
                "description": (
                    "Indicates whether the channel should be marked as recommended "
                    "for all members of the team to show in their channel list. "
                    "Note: All recommended channels automatically show in the "
                    "channels list for education and frontline worker users. The "
                    "property can only be set programmatically via the Create team "
                    "method. The default value is false."
                ),
                "x-source": R_CHANNEL,
            },
            # Verbatim from the resources/channel property table.  The two
            # "post\u2011reply" / "chat\u2011like" hyphens are U+2011 NON-BREAKING
            # HYPHEN in the served HTML, not ASCII; they are not folded, for the
            # same reason postMessage's U+2014 em dash is not folded.  The
            # "returns null when listing channels" known issue is stated only on
            # team-list-allchannels and stays in listChannels' _meta graph.note,
            # cited to that page -- it is not this property's documentation.
            "layoutType": _nullable(
                "#/$defs/ChannelLayoutType",
                "The layout type of the channel. It can be set during creation "
                "and updated later. The possible values are: post, chat, "
                "unknownFutureValue. The default value is post. Channels with "
                "the post layout use a traditional post\u2011reply conversation "
                "format, and channels with the chat layout provide a "
                "chat\u2011like threading experience similar to group chats.",
                R_CHANNEL,
            ),
            "membershipType": _nullable(
                "#/$defs/ChannelMembershipType",
                "The type of the channel. Can be set during creation and can't be "
                "changed. The possible values are: standard, private, "
                "unknownFutureValue, shared. The default value is standard.",
                R_CHANNEL,
            ),
            "migrationMode": _nullable(
                "#/$defs/MigrationMode",
                "Indicates whether a channel is in migration mode. This value is "
                "null for channels that never entered migration mode. The "
                "possible values are: inProgress, completed, unknownFutureValue.",
                R_CHANNEL,
            ),
            "originalCreatedDateTime": {
                "type": ["string", "null"],
                "description": (
                    "Timestamp of the original creation time for the channel. The "
                    "value is null if the channel never entered migration mode."
                ),
                "x-source": R_CHANNEL,
            },
            "tenantId": {
                "type": ["string", "null"],
                "description": "The ID of the Microsoft Entra tenant.",
                "x-source": R_CHANNEL,
            },
            "webUrl": _ro(
                {
                    "type": ["string", "null"],
                    "description": (
                        "A hyperlink that will go to the channel in Microsoft "
                        "Teams. This is the URL that you get when you right-click "
                        "a channel in Microsoft Teams and select Get link to "
                        "channel. This URL should be treated as an opaque blob, "
                        "and not parsed. Read-only."
                    ),
                    "x-source": R_CHANNEL,
                }
            ),
            "summary": {
                "anyOf": [{"$ref": "#/$defs/ChannelSummary"}, {"type": "null"}],
                "description": (
                    "Contains summary information about the channel, including "
                    "number of owners, members, guests, and an indicator for "
                    "members from other tenants. The summary property will only "
                    "be returned if it is specified in the $select clause of the "
                    "Get channel method."
                ),
                "x-source": R_CHANNEL,
            },
            "@odata.id": {
                "type": "string",
                "description": (
                    "Present on List allChannels elements: a URL which can be "
                    "used to access the channel and run other operations on the "
                    "channel object. Not listed in the channel resource property "
                    "table."
                ),
                "x-source": G_TEAM_LIST_ALLCHANNELS,
            },
            "@odata.context": {
                "type": "string",
                "description": (
                    "OData context URL. Present on some documented example "
                    "responses and absent from others; the docs do not explain "
                    "the difference."
                ),
                "x-source": G_CHANNEL_GET,
            },
        },
        "x-source": R_CHANNEL,
    },
    # -- teams ------------------------------------------------------------
    "TeamVisibilityType": {
        "type": "string",
        "description": "Describes the visibility of a team.",
        "enum": ["private", "public", "hiddenMembership"],
        "enumDescriptions": {
            "private": (
                "Anyone can see the team but only the owner can add a user to the "
                "team."
            ),
            "public": "Anyone can join the team.",
            "hiddenMembership": (
                "Only the administrators (global, company, user, and helpdesk) "
                "can view the members of a team. Owner permissions are required "
                "to join a team."
            ),
        },
        "x-source": R_TEAMVISIBILITYTYPE,
        "x-enumDescriptionsSource": R_TEAMVISIBILITYTYPE,
    },
    "TeamSpecialization": {
        "type": "string",
        "description": (
            "Indicates whether the team is intended for a particular use case. "
            "Each team specialization has access to unique behaviors and "
            "experiences targeted to its use case. Default is none."
        ),
        "enum": [
            "none",
            "educationStandard",
            "educationClass",
            "educationProfessionalLearningCommunity",
            "educationStaff",
            "unknownFutureValue",
        ],
        "enumDescriptions": {
            "none": "Default type for a team that gives the standard team experience.",
            "educationStandard": (
                "Team created by an education user. All teams created by "
                "education user are of type Edu."
            ),
            "educationClass": (
                "Team experience optimized for a class. This enables segmentation "
                "of features across O365."
            ),
            "educationProfessionalLearningCommunity": (
                "Team experience optimized for a PLC. Learn more about PLC here."
            ),
            "educationStaff": (
                "Team type for an optimized experience for staff in an "
                "organization, where a staff leader, like a principal, is the "
                "admin and teachers are members in a team that comes with a "
                "specialized notebook."
            ),
            "unknownFutureValue": (
                "Sentinel value reserved as a placeholder for future expansion of "
                "the enum. (Graph's own table numbers this member 7 and does not "
                "document members 5 or 6.)"
            ),
        },
        "x-source": R_TEAMSPECIALIZATION,
        "x-enumDescriptionsSource": R_TEAMSPECIALIZATION,
    },
    "TeamSummary": {
        "type": "object",
        "description": (
            "Contains summary information about the team, including number of "
            "owners, members, and guests. The teamSummary resource page was not "
            "fetched during replication; the three counts below are the ones the "
            "Get team example response emits."
        ),
        "properties": {
            "ownersCount": {"type": "integer", "x-source": G_TEAM_GET},
            "membersCount": {"type": "integer", "x-source": G_TEAM_GET},
            "guestsCount": {"type": "integer", "x-source": G_TEAM_GET},
        },
        "x-source": R_TEAM,
    },
    "TeamMemberSettings": {
        "type": "object",
        "description": (
            "Settings to configure whether members can perform certain actions, "
            "for example, create channels and add bots, in the team. Property "
            "names from the Get team example response."
        ),
        "properties": {
            "allowCreateUpdateChannels": {"type": "boolean", "x-source": G_TEAM_GET},
            "allowDeleteChannels": {"type": "boolean", "x-source": G_TEAM_GET},
            "allowAddRemoveApps": {"type": "boolean", "x-source": G_TEAM_GET},
            "allowCreateUpdateRemoveTabs": {"type": "boolean", "x-source": G_TEAM_GET},
            "allowCreateUpdateRemoveConnectors": {
                "type": "boolean",
                "x-source": G_TEAM_GET,
            },
        },
        "x-source": R_TEAM,
    },
    "TeamGuestSettings": {
        "type": "object",
        "description": (
            "Settings to configure whether guests can create, update, or delete "
            "channels in the team. Property names from the Get team example "
            "response."
        ),
        "properties": {
            "allowCreateUpdateChannels": {"type": "boolean", "x-source": G_TEAM_GET},
            "allowDeleteChannels": {"type": "boolean", "x-source": G_TEAM_GET},
        },
        "x-source": R_TEAM,
    },
    "TeamMessagingSettings": {
        "type": "object",
        "description": (
            "Settings to configure messaging and mentions in the team. Property "
            "names from the Get team example response."
        ),
        "properties": {
            "allowUserEditMessages": {"type": "boolean", "x-source": G_TEAM_GET},
            "allowUserDeleteMessages": {"type": "boolean", "x-source": G_TEAM_GET},
            "allowOwnerDeleteMessages": {"type": "boolean", "x-source": G_TEAM_GET},
            "allowTeamMentions": {"type": "boolean", "x-source": G_TEAM_GET},
            "allowChannelMentions": {"type": "boolean", "x-source": G_TEAM_GET},
        },
        "x-source": R_TEAM,
    },
    "TeamFunSettings": {
        "type": "object",
        "description": (
            "Settings to configure use of Giphy, memes, and stickers in the team. "
            "Property names from the Get team example response."
        ),
        "properties": {
            "allowGiphy": {"type": "boolean", "x-source": G_TEAM_GET},
            "giphyContentRating": {"type": "string", "x-source": G_TEAM_GET},
            "allowStickersAndMemes": {"type": "boolean", "x-source": G_TEAM_GET},
            "allowCustomMemes": {"type": "boolean", "x-source": G_TEAM_GET},
        },
        "x-source": R_TEAM,
    },
    "Team": {
        "type": "object",
        "description": (
            "A team in Microsoft Teams is a collection of channel objects. Every "
            "team is associated with a Microsoft 365 group. The group has the "
            "same ID as the team."
        ),
        "properties": {
            "id": _ro(
                {
                    "type": "string",
                    "description": (
                        "The unique identifier of the team. The group has the same "
                        "ID as the team. This property is read-only, and is "
                        "inherited from the base entity type."
                    ),
                    "x-source": R_TEAM,
                }
            ),
            "classification": {
                "type": ["string", "null"],
                "description": (
                    "An optional label. Typically describes the data or business "
                    "sensitivity of the team. Must match one of a preconfigured "
                    "set in the tenant's directory."
                ),
                "x-source": R_TEAM,
            },
            "classSettings": {
                "type": ["object", "null"],
                "description": (
                    "Configure settings of a class. Available only when the team "
                    "represents a class. The teamClassSettings resource page was "
                    "not fetched during replication, so no properties are "
                    "declared here."
                ),
                "x-source": R_TEAM,
            },
            "createdDateTime": {
                "type": ["string", "null"],
                "description": "Timestamp at which the team was created.",
                "x-source": R_TEAM,
            },
            "description": {
                "type": ["string", "null"],
                "description": (
                    "An optional description for the team. Maximum length: 1,024 "
                    "characters."
                ),
                "x-source": R_TEAM,
            },
            "displayName": {
                "type": ["string", "null"],
                "description": "The name of the team.",
                "x-source": R_TEAM,
            },
            "firstChannelName": {
                "type": ["string", "null"],
                "description": (
                    "The name of the first channel in the team. This is an "
                    "optional property, only used during team creation and isn't "
                    "returned in methods to get and list teams. (It is "
                    "nevertheless present in Graph's own JSON representation "
                    "block for the team resource; both statements are kept.)"
                ),
                "x-source": R_TEAM,
            },
            "funSettings": {
                "anyOf": [{"$ref": "#/$defs/TeamFunSettings"}, {"type": "null"}],
                "description": (
                    "Settings to configure use of Giphy, memes, and stickers in "
                    "the team."
                ),
                "x-source": R_TEAM,
            },
            "guestSettings": {
                "anyOf": [{"$ref": "#/$defs/TeamGuestSettings"}, {"type": "null"}],
                "description": (
                    "Settings to configure whether guests can create, update, or "
                    "delete channels in the team."
                ),
                "x-source": R_TEAM,
            },
            "internalId": {
                "type": ["string", "null"],
                "description": (
                    "A unique ID for the team that was used in a few places such "
                    "as the audit log/Office 365 Management Activity API."
                ),
                "x-source": R_TEAM,
            },
            "isArchived": {
                "type": ["boolean", "null"],
                "description": "Whether this team is in read-only mode.",
                "x-source": R_TEAM,
            },
            "memberSettings": {
                "anyOf": [{"$ref": "#/$defs/TeamMemberSettings"}, {"type": "null"}],
                "description": (
                    "Settings to configure whether members can perform certain "
                    "actions, for example, create channels and add bots, in the "
                    "team."
                ),
                "x-source": R_TEAM,
            },
            "messagingSettings": {
                "anyOf": [{"$ref": "#/$defs/TeamMessagingSettings"}, {"type": "null"}],
                "description": (
                    "Settings to configure messaging and mentions in the team."
                ),
                "x-source": R_TEAM,
            },
            "specialization": _nullable(
                "#/$defs/TeamSpecialization",
                "Optional. Indicates whether the team is intended for a "
                "particular use case. Each team specialization has access to "
                "unique behaviors and experiences targeted to its use case.",
                R_TEAM,
            ),
            "summary": {
                "anyOf": [{"$ref": "#/$defs/TeamSummary"}, {"type": "null"}],
                "description": (
                    "Contains summary information about the team, including "
                    "number of owners, members, and guests."
                ),
                "x-source": R_TEAM,
            },
            "tenantId": {
                "type": ["string", "null"],
                "description": "The ID of the Microsoft Entra tenant.",
                "x-source": R_TEAM,
            },
            "visibility": _nullable(
                "#/$defs/TeamVisibilityType",
                "The visibility of the group and team. Defaults to Public.",
                R_TEAM,
            ),
            "webUrl": _ro(
                {
                    "type": ["string", "null"],
                    "description": (
                        "A hyperlink that goes to the team in the Microsoft Teams "
                        "client. You get this URL when you right-click a team in "
                        "the Microsoft Teams client and select Get link to team. "
                        "This URL should be treated as an opaque blob, and not "
                        "parsed. (Graph writes this property's type as "
                        '"string (readonly)".)'
                    ),
                    "x-source": R_TEAM,
                }
            ),
            # No @odata.context here.  Chat, ChatMessage and Channel each carry
            # one because their own single-entity GET page prints it inside the
            # entity; team does not.  Counted in the raw HTML on 2026-08-19:
            # team-get 0 occurrences of "odata.context", resources/team 0, and
            # user-list-joinedteams 1 -- on the collection envelope, outside
            # value[].  The envelope copy lives in _collection() instead.
        },
        "x-source": R_TEAM,
    },
}


# ---------------------------------------------------------------------------
# Reusable parameter builders.  A parameter whose NAME the MCP page publishes
# carries x-source "mcp-page" plus x-typeSource pointing at the Graph page the
# TYPE came from -- that pair is the two-layer seam.
# ---------------------------------------------------------------------------


def mcp_param(description: str, type_source: str, **extra: Any) -> dict[str, Any]:
    """A parameter the MCP page names (Layer 1) with a Graph-derived type."""
    node: dict[str, Any] = {"type": "string"}
    node.update(extra)
    node["description"] = description
    node["x-source"] = SRC_MCP
    node["x-typeSource"] = type_source
    return node


_ID_NOTE = (
    "The MCP page publishes this parameter's NAME only -- no type, no format and "
    "no per-parameter prose. Whether the wire argument is literally this "
    "path-segment spelling is not stated anywhere."
)


def chat_id(type_source: str) -> dict[str, Any]:
    return mcp_param(
        "Required. The chat to operate on, from the endpoint's {chat-id} path "
        "segment. " + _ID_NOTE + " Graph's documented examples show two id "
        "shapes: group chats read 19:<hex>@thread.v2 and one-on-one chats read "
        "19:<userA>_<userB>@unq.gbl.spaces.",
        type_source,
    )


def team_id(type_source: str) -> dict[str, Any]:
    return mcp_param(
        "Required. The team to operate on, from the endpoint's {team-id} path "
        "segment. " + _ID_NOTE + " Graph's documented examples show a GUID.",
        type_source,
    )


def channel_id(type_source: str) -> dict[str, Any]:
    return mcp_param(
        "Required. The channel to operate on, from the endpoint's {channel-id} "
        "path segment. " + _ID_NOTE + " Graph's documented examples show the "
        "Teams thread form, e.g. 19:<hex>@thread.tacv2, sometimes URL-encoded.",
        type_source,
    )


def message_id(type_source: str, *, spelling: str = "message-id") -> dict[str, Any]:
    return mcp_param(
        "Required. The message to operate on, from the endpoint's {"
        + spelling
        + "} path segment. "
        + _ID_NOTE
        + " Graph's documented examples show a decimal string that looks like a "
        "millisecond epoch, e.g. 1616990032035, and warn that message IDs are "
        "unique within a chat/channel/reply-to-message but might be duplicated "
        "in other chats/channels/reply-to-messages.",
        type_source,
    )


def odata_top(type_source: str, graph_note: str) -> dict[str, Any]:
    return mcp_param(
        "Optional. OData $top. The MCP page publishes the name only -- no type, "
        "no default and no maximum. " + graph_note,
        type_source,
        type="integer",
    )


def odata_string(name: str, type_source: str, graph_note: str) -> dict[str, Any]:
    return mcp_param(
        "Optional. OData "
        + name
        + ". The MCP page publishes the name only -- no grammar, no list of "
        "supported properties, and no statement of whether it is a "
        "comma-separated string or an array. " + graph_note,
        type_source,
    )


def body_param(type_source: str, extra: str) -> dict[str, Any]:
    return mcp_param(
        "Required. The message body. The MCP page names the parameter body while "
        "its own prose speaks of body.content; Graph's request body is a "
        "chatMessage whose body property is an itemBody "
        "{content, contentType}. " + extra,
        type_source,
        type="object",
        **{"$ref": "#/$defs/ItemBody"},
    )


def _collection(
    item_ref: str,
    source: str,
    note: str,
    *,
    context: bool = True,
    count: bool = True,
    next_link_source: str | None = None,
) -> dict[str, Any]:
    """The OData collection envelope Graph returns for every list operation.

    ``source`` is the tool's own Graph operation reference page.  It is only a
    truthful citation for the envelope properties that page actually prints, and
    the seven list pages do not all print the same three.  Counted in the raw
    HTML on 2026-08-19 (occurrences of the literal, case-insensitive):

    ==========================  =======  =====  ========
    page                        context  count  nextLink
    ==========================  =======  =====  ========
    chat-list                         5      5         4
    chat-list-messages                4      4         4
    chat-list-members                 1      1         0
    channel-list-messages             3      4         8
    channel-list-members              1      1         0
    team-list-allchannels             0      0         1
    user-list-joinedteams             1      0         0
    ==========================  =======  =====  ========

    So the keyword arguments record what the cited page supports:

    * ``context=False`` / ``count=False`` -- that page never shows the property,
      so it is omitted rather than published under a citation that does not
      support it.  (Real Graph almost certainly returns ``@odata.context`` on
      every response, but "almost certainly" is not a citation; see README open
      question 20.)
    * ``next_link_source`` -- the page to cite for ``@odata.nextLink``.  Three of
      the seven never mention a continuation link even though they document page
      sizes, so they cite Graph's general paging article instead.
    """
    properties: dict[str, Any] = {}
    if context:
        properties["@odata.context"] = {
            "type": "string",
            "description": "OData context URL.",
            "x-source": source,
        }
    if count:
        properties["@odata.count"] = {
            "type": "integer",
            "description": (
                "Item count reported by the service. In the documented "
                "examples it can exceed the page size; the docs never say "
                "whether it is the total."
            ),
            "x-source": source,
        }
    next_description = (
        "Absolute continuation URL carrying an opaque $skiptoken. The "
        "MCP surface exposes no parameter that accepts it back."
    )
    if next_link_source is not None:
        next_description += (
            " This operation's own Graph reference page never mentions a "
            "continuation link, so the property is cited to Graph's general "
            "paging article rather than to the operation page."
        )
    properties["@odata.nextLink"] = {
        "type": "string",
        "description": next_description,
        "x-source": next_link_source or source,
    }
    properties["value"] = {
        "type": "array",
        "items": {"$ref": item_ref},
        "description": "The page of results.",
        "x-source": source,
    }
    return {
        "type": "object",
        "description": note,
        "properties": properties,
        "x-source": source,
    }


def _no_body(note: str, source: str) -> dict[str, Any]:
    return {
        "type": "object",
        "description": (
            "The MCP page publishes no output schema for any tool. " + note
        ),
        "properties": {},
        "x-source": source,
    }


# ---------------------------------------------------------------------------
# The 25 tools, in page order: "Chat tools" (12) then "Channel and Team tools" (13).
# ---------------------------------------------------------------------------

CHAT = "Chat tools"
TEAMS = "Channel and Team tools"

TOOLS: list[dict[str, Any]] = [
    # -- 1 -----------------------------------------------------------------
    {
        "name": "mcp_graph_chat_addChatMember",
        "section": CHAT,
        "endpoint": "POST /v1.0/chats/{chat-id}/members",
        "description": (
            "Adds a member to a chat by using user@odata.bind, @odata.type, and "
            "optional roles (member, owner). Returns a 409 error code if the "
            "member is already present, a 400 error code for invalid user "
            "references, or a 403 error code if policies restrict adding."
        ),
        "requiredParameters": ["chat-id", "@odata.type", "user@odata.bind", "roles"],
        "optionalParameters": [],
        "hasOptionalParametersLine": False,
        "documentedErrors": [
            {"code": 409, "condition": "the member is already present"},
            {"code": 400, "condition": "invalid user references"},
            {"code": 403, "condition": "policies restrict adding"},
        ],
        "scopeNamedInDescription": None,
        "graph": {
            "operation": G_CHAT_POST_MEMBERS,
            "requestType": "conversationMember",
            "responseType": None,
            "successResponse": (
                "201 Created and a Location header that provides a URL path to "
                "the newly created member object."
            ),
            "permissions": {
                "delegatedWorkOrSchool": {
                    "least": ["ChatMember.ReadWrite"],
                    "higher": ["Chat.ReadWrite"],
                },
                "application": {
                    "least": ["Chat.Manage.Chat"],
                    "higher": ["Chat.ReadWrite.All", "ChatMember.ReadWrite.All"],
                },
            },
        },
        "derivedBehaviour": {
            "mutates": True,
            "readOnly": False,
            "repeatSafe": False,
            "note": (
                "Not documented. Our reading of the prose: the call mutates state "
                "and a repeat is an error (409 if the member is already present), "
                "so it is not safely retryable."
            ),
        },
        "input": {
            "type": "object",
            "properties": {
                "chat-id": chat_id(G_CHAT_POST_MEMBERS),
                "@odata.type": mcp_param(
                    "Required. The concrete conversationMember subtype "
                    "discriminator. The MCP page names this OData annotation as a "
                    "parameter but never says which values are legal; every "
                    "documented Graph example uses "
                    "#microsoft.graph.aadUserConversationMember.",
                    G_CHAT_POST_MEMBERS,
                ),
                "user@odata.bind": mcp_param(
                    "Required. OData bind URL naming the user to add, e.g. "
                    "https://graph.microsoft.com/v1.0/users/<id-or-upn>. The "
                    "documented Graph examples accept either a GUID or a user "
                    "principal name in the /users/ segment.",
                    G_CHAT_POST_MEMBERS,
                ),
                "roles": mcp_param(
                    "Listed on the Required parameters line, while the same "
                    'entry\'s description calls it "optional roles (member, '
                    'owner)" -- the contradiction is Microsoft\'s and is '
                    "preserved. No closed enum is published anywhere: the MCP "
                    "gloss says (member, owner), Graph's examples use owner and "
                    "guest, and the conversationMember resource says a basic "
                    "member shouldn't have any values specified.",
                    G_CHAT_POST_MEMBERS,
                    type="array",
                    items={"type": "string"},
                ),
            },
            "required": ["chat-id", "@odata.type", "user@odata.bind", "roles"],
        },
        "output": _no_body(
            "Graph returns 201 Created plus a Location header and no body, so "
            "there is no documented result payload for this tool.",
            G_CHAT_POST_MEMBERS,
        ),
    },
    # -- 2 -----------------------------------------------------------------
    {
        "name": "mcp_graph_chat_createChat",
        "section": CHAT,
        "endpoint": "POST /v1.0/chats",
        "description": (
            "Creates a new Teams chat with chatType (oneOnOne requires exactly "
            "two participants, group requires more than two) and members. Returns "
            "a 400 if oneOnOne has the wrong member count, 409 if the same "
            "participants already have a chat, or 403 if the caller lacks rights."
        ),
        "requiredParameters": ["chatType", "members"],
        "optionalParameters": [],
        "hasOptionalParametersLine": False,
        "documentedErrors": [
            {"code": 400, "condition": "oneOnOne has the wrong member count"},
            {"code": 409, "condition": "the same participants already have a chat"},
            {"code": 403, "condition": "the caller lacks rights"},
        ],
        "scopeNamedInDescription": None,
        "graph": {
            "operation": G_CHAT_POST,
            "requestType": "chat",
            "responseType": "chat",
            "successResponse": (
                "201 Created and the newly created chat resource in the response "
                "body. (Creating with installedApps instead returns 202 Accepted "
                "and an operations Location; the MCP page exposes no installedApps "
                "parameter.)"
            ),
            "permissions": {
                "delegatedWorkOrSchool": {
                    "least": ["Chat.Create"],
                    "higher": ["Chat.ReadWrite"],
                },
                "application": {"least": ["Chat.Create"], "higher": []},
            },
            "contradiction": (
                "The MCP page says a duplicate one-on-one chat returns 409; the "
                "Graph page for the same endpoint says verbatim \"If a one-on-one "
                "chat already exists, this operation returns the existing chat and "
                'doesn\'t create a new one." Both are kept; neither is resolved.'
            ),
        },
        "derivedBehaviour": {
            "mutates": True,
            "readOnly": False,
            "repeatSafe": None,
            "note": (
                "Not documented, and genuinely contested: the MCP page makes a "
                "duplicate a 409 while Graph documents get-or-create."
            ),
        },
        "input": {
            "type": "object",
            "properties": {
                "chatType": mcp_param(
                    "Required. Specifies the type of chat. Graph's create-chat "
                    "request table says \"The possible values are: group and "
                    'oneOnOne."; the chat resource lists four values (group, '
                    "oneOnOne, meeting, unknownFutureValue) and the MCP prose "
                    "mentions only oneOnOne and group. The narrower "
                    "operation-level set is published here.",
                    G_CHAT_POST,
                    enum=["group", "oneOnOne"],
                ),
                "members": mcp_param(
                    "Required. List of conversation members that should be added. "
                    "Every user who will participate in the chat, including the "
                    "user who initiates the create request, must be specified in "
                    "this list. Each member must be assigned a role of owner or "
                    "guest. In-tenant guest users must be assigned the guest "
                    "role. Out-of-tenant external users must be assigned with "
                    "owner role. (That role rule is Graph's; the MCP entry says "
                    "nothing about member roles at creation.)",
                    G_CHAT_POST,
                    type="array",
                    items={"$ref": "#/$defs/ConversationMemberRequest"},
                ),
            },
            "required": ["chatType", "members"],
        },
        "output": {
            "$ref": "#/$defs/Chat",
            "description": (
                "The MCP page publishes no output schema. Graph returns the newly "
                "created chat resource."
            ),
            "x-source": G_CHAT_POST,
        },
    },
    # -- 3 -----------------------------------------------------------------
    {
        "name": "mcp_graph_chat_deleteChat",
        "section": CHAT,
        "endpoint": "DELETE /v1.0/chats/{chat-id}",
        "description": (
            "Soft-deletes a chat. Returns a 403 if permission is missing or a 404 "
            "if already deleted. Tenant retention policies govern this operation."
        ),
        "requiredParameters": ["chat-id"],
        "optionalParameters": [],
        "hasOptionalParametersLine": False,
        "documentedErrors": [
            {"code": 403, "condition": "permission is missing"},
            {"code": 404, "condition": "already deleted"},
        ],
        "scopeNamedInDescription": None,
        "graph": {
            "operation": G_CHAT_DELETE,
            "requestType": None,
            "responseType": None,
            "successResponse": "204 No Content.",
            "permissions": {
                "delegatedWorkOrSchool": {
                    "least": ["Chat.ManageDeletion.All"],
                    "higher": [],
                },
                "application": {
                    "least": ["Chat.ManageDeletion.Chat"],
                    "higher": ["Chat.ManageDeletion.All"],
                },
            },
            "constraintsNotOnTheMcpPage": [
                "This operation is not supported for non-admin users.",
                "Only tenant admins for the user who initiated the chat can delete "
                "the chat.",
                "This API deletes 1:1 chats, meeting chats, and group chat "
                "threads. It doesn't delete channel chat threads.",
                "After chats are deleted, tenant admins have seven days to restore "
                "them. Chats deleted for more than seven days can't be restored.",
                "One delete request per second per tenant is allowed.",
            ],
        },
        "derivedBehaviour": {
            "mutates": True,
            "readOnly": False,
            "repeatSafe": False,
            "note": (
                "Not documented. Our reading of the prose: a soft delete that "
                "mutates state, and a second delete is a 404 rather than a silent "
                "no-op. Reversibility is an open question -- the delete is soft "
                "and governed by tenant retention policies, no restore tool exists "
                "on this surface, and the chat resource has no deleted marker."
            ),
        },
        "input": {
            "type": "object",
            "properties": {"chat-id": chat_id(G_CHAT_DELETE)},
            "required": ["chat-id"],
        },
        "output": _no_body(
            "Graph returns 204 No Content, so there is no documented result "
            "payload for this tool.",
            G_CHAT_DELETE,
        ),
    },
    # -- 4 -----------------------------------------------------------------
    {
        "name": "mcp_graph_chat_deleteChatMessage",
        "section": CHAT,
        "endpoint": (
            "POST /v1.0/users/{user-id}/chats/{chat-id}/messages/{chatMessage-id}"
            "/softDelete"
        ),
        "description": (
            "Soft-deletes a chat message. Returns a 403 without Chat.ReadWrite, a "
            "404 for invalid IDs, and might still retain the message for "
            "compliance."
        ),
        "requiredParameters": ["user-id", "chat-id", "chatMessage-id"],
        "optionalParameters": [],
        "hasOptionalParametersLine": False,
        "documentedErrors": [
            {"code": 403, "condition": "without Chat.ReadWrite"},
            {"code": 404, "condition": "invalid IDs"},
        ],
        "scopeNamedInDescription": "Chat.ReadWrite",
        "graph": {
            "operation": G_CHATMESSAGE_SOFTDELETE,
            "requestType": None,
            "responseType": None,
            "successResponse": "204 No Content.",
            "permissions": {
                "delegatedWorkOrSchool": {"least": ["Chat.ReadWrite"], "higher": []},
                "application": {"least": [], "higher": []},
            },
            "note": (
                "Graph writes the same path segments as {userId} / {chatsId} / "
                "{chatMessageId}; the MCP page writes {user-id} / {chat-id} / "
                "{chatMessage-id}. Both spellings are kept. Graph also documents "
                "an undoSoftDelete action on the same resource, which is NOT one "
                "of the 25 MCP tools -- this surface can soft-delete a message and "
                "cannot undo it."
            ),
        },
        "derivedBehaviour": {
            "mutates": True,
            "readOnly": False,
            "repeatSafe": None,
            "note": (
                "Not documented. Our reading: a soft delete that mutates state. "
                "Repeat behaviour is not published for this tool (contrast "
                "deleteChat, which publishes 404 on a second delete), and the "
                "message might still be retained for compliance."
            ),
        },
        "input": {
            "type": "object",
            "properties": {
                "user-id": mcp_param(
                    "Required. The user whose view the message is soft-deleted "
                    "from, from the endpoint's {user-id} path segment. This is the "
                    "only chat tool rooted at /users/{user-id}/...; neither layer "
                    "states whether the id must be the caller, nor whether the "
                    "delete is per-user or chat-wide. " + _ID_NOTE,
                    G_CHATMESSAGE_SOFTDELETE,
                ),
                "chat-id": chat_id(G_CHATMESSAGE_SOFTDELETE),
                "chatMessage-id": message_id(
                    G_CHATMESSAGE_SOFTDELETE, spelling="chatMessage-id"
                ),
            },
            "required": ["user-id", "chat-id", "chatMessage-id"],
        },
        "output": _no_body(
            "Graph returns 204 No Content, so there is no documented result "
            "payload for this tool. The only documented observable of a soft "
            "delete anywhere on this surface is chatMessage.deletedDateTime.",
            G_CHATMESSAGE_SOFTDELETE,
        ),
    },
    # -- 5 -----------------------------------------------------------------
    {
        "name": "mcp_graph_chat_getChat",
        "section": CHAT,
        "endpoint": "GET /v1.0/chats/{chat-id}",
        "description": (
            "Retrieves a chat by ID. Returns metadata like type and topic. "
            "Returns a 404 if the chat doesn't exist or isn't visible, or a 403 "
            "if permissions are denied."
        ),
        "requiredParameters": ["chat-id"],
        "optionalParameters": [],
        "hasOptionalParametersLine": False,
        "documentedErrors": [
            {"code": 404, "condition": "the chat doesn't exist or isn't visible"},
            {"code": 403, "condition": "permissions are denied"},
        ],
        "scopeNamedInDescription": None,
        "graph": {
            "operation": G_CHAT_GET,
            "requestType": None,
            "responseType": "chat",
            "successResponse": (
                "200 OK and a collection of chat objects in the response body. "
                "(Graph's own wording says \"a collection of\" for a "
                "single-entity GET; its examples return a single object.)"
            ),
            "permissions": {
                "delegatedWorkOrSchool": {
                    "least": ["Chat.ReadBasic"],
                    "higher": ["Chat.Read", "Chat.ReadWrite"],
                },
                "application": {
                    "least": ["Chat.ReadBasic.WhereInstalled"],
                    "higher": [
                        "Chat.Manage.Chat",
                        "Chat.Read.All",
                        "Chat.ReadBasic.All",
                        "Chat.ReadWrite.All",
                        "ChatSettings.Read.Chat",
                        "ChatSettings.ReadWrite.Chat",
                    ],
                },
            },
        },
        "derivedBehaviour": {
            "mutates": False,
            "readOnly": True,
            "repeatSafe": True,
            "note": (
                "Not documented. Our reading of the verb and prose: a read. "
                "Microsoft publishes no readOnlyHint for this or any tool."
            ),
        },
        "input": {
            "type": "object",
            "properties": {"chat-id": chat_id(G_CHAT_GET)},
            "required": ["chat-id"],
        },
        "output": {
            "$ref": "#/$defs/Chat",
            "description": (
                "The MCP page's entire commitment about the response is \"Returns "
                "metadata like type and topic\"; the shape below is Graph's chat "
                "resource."
            ),
            "x-source": G_CHAT_GET,
        },
    },
    # -- 6 -----------------------------------------------------------------
    {
        "name": "mcp_graph_chat_getChatMessage",
        "section": CHAT,
        "endpoint": "GET /v1.0/chats/{chat-id}/messages/{message-id}",
        "description": (
            "Retrieves a chat message by ID. Returns a 404 if the message doesn't "
            "exist or is hidden, or a 403 without proper rights."
        ),
        "requiredParameters": ["chat-id", "message-id"],
        "optionalParameters": [],
        "hasOptionalParametersLine": False,
        "documentedErrors": [
            {"code": 404, "condition": "the message doesn't exist or is hidden"},
            {"code": 403, "condition": "without proper rights"},
        ],
        "scopeNamedInDescription": None,
        "graph": {
            "operation": G_CHATMESSAGE_GET,
            "requestType": None,
            "responseType": "chatMessage",
            "successResponse": (
                "200 OK and a chatmessage object in the response body."
            ),
            "permissions": {
                "delegatedWorkOrSchool": {
                    "least": ["Chat.Read"],
                    "higher": ["Chat.ReadWrite"],
                },
                "application": {
                    "least": ["Chat.Read.All"],
                    "higher": ["Chat.ReadWrite.All"],
                },
            },
            "note": (
                "Graph: \"This method doesn't support the OData query parameters "
                'to customize the response." -- which agrees with the MCP page '
                "publishing no optional parameters here."
            ),
        },
        "derivedBehaviour": {
            "mutates": False,
            "readOnly": True,
            "repeatSafe": True,
            "note": "Not documented. Our reading of the verb and prose: a read.",
        },
        "input": {
            "type": "object",
            "properties": {
                "chat-id": chat_id(G_CHATMESSAGE_GET),
                "message-id": message_id(G_CHATMESSAGE_GET),
            },
            "required": ["chat-id", "message-id"],
        },
        "output": {
            "$ref": "#/$defs/ChatMessage",
            "description": (
                "The MCP page says nothing at all about what a message contains; "
                "the shape below is Graph's chatMessage resource."
            ),
            "x-source": G_CHATMESSAGE_GET,
        },
    },
    # -- 7 -----------------------------------------------------------------
    {
        "name": "mcp_graph_chat_listChatMembers",
        "section": CHAT,
        "endpoint": "GET /v1.0/chats/{chat-id}/members",
        "description": (
            "Lists chat participants. Returns roles (member, owner, or guest). "
            "Returns a 403 without read permissions or a 404 if chat not found."
        ),
        "requiredParameters": ["chat-id"],
        "optionalParameters": [],
        "hasOptionalParametersLine": False,
        "documentedErrors": [
            {"code": 403, "condition": "without read permissions"},
            {"code": 404, "condition": "chat not found"},
        ],
        "scopeNamedInDescription": None,
        "graph": {
            "operation": G_CHAT_LIST_MEMBERS,
            "requestType": None,
            "responseType": "conversationMember collection",
            "successResponse": (
                "200 OK and a list of conversationMember objects in the response "
                "body."
            ),
            "permissions": {
                "delegatedWorkOrSchool": {
                    "least": ["Chat.ReadBasic"],
                    "higher": [
                        "ChatMember.ReadWrite",
                        "Chat.Read",
                        "Chat.ReadWrite",
                        "ChatMember.Read",
                    ],
                },
                "application": {
                    "least": ["ChatMember.Read.All"],
                    "higher": [
                        "Chat.Manage.Chat",
                        "Chat.Read.All",
                        "Chat.ReadBasic.All",
                        "Chat.ReadWrite.All",
                        "ChatMember.Read.Chat",
                        "ChatMember.ReadWrite.All",
                    ],
                },
            },
            "note": (
                "Graph: \"This operation doesn't support the OData query "
                'parameters to customize the response." So this list tool has no '
                "documented paging control at all, unlike its channel-side twin "
                "listChannelMembers."
            ),
        },
        "derivedBehaviour": {
            "mutates": False,
            "readOnly": True,
            "repeatSafe": True,
            "note": "Not documented. Our reading of the verb and prose: a read.",
        },
        "input": {
            "type": "object",
            "properties": {"chat-id": chat_id(G_CHAT_LIST_MEMBERS)},
            "required": ["chat-id"],
        },
        "output": _collection(
            "#/$defs/ConversationMember",
            G_CHAT_LIST_MEMBERS,
            "The MCP page's only output commitment is \"Returns roles (member, "
            "owner, or guest)\" -- the only place on the whole 25-tool page where "
            "guest appears. The envelope and element shape below are Graph's. No "
            "@odata.nextLink appears in the documented example for this operation.",
            next_link_source=G_PAGING,
        ),
    },
    # -- 8 -----------------------------------------------------------------
    {
        "name": "mcp_graph_chat_listChatMessages",
        "section": CHAT,
        "endpoint": "GET /v1.0/chats/{chat-id}/messages",
        "description": (
            "Lists messages in a chat with optional $top, $filter, and $orderby. "
            "Returns paged results. Compliance might hide content. Errors include "
            "a 400 for bad queries and a 429 for throttling."
        ),
        "requiredParameters": ["chat-id"],
        "optionalParameters": ["$top", "$filter", "$orderby"],
        "hasOptionalParametersLine": True,
        "documentedErrors": [
            {"code": 400, "condition": "bad queries"},
            {"code": 429, "condition": "throttling"},
        ],
        "scopeNamedInDescription": None,
        "graph": {
            "operation": G_CHAT_LIST_MESSAGES,
            "requestType": None,
            "responseType": "chatMessage collection",
            "successResponse": (
                "200 OK and a collection of chatMessage objects in the response "
                "body."
            ),
            "permissions": {
                "delegatedWorkOrSchool": {
                    "least": ["Chat.Read"],
                    "higher": ["Chat.ReadWrite"],
                },
                "application": {
                    "least": ["ChatMessage.Read.Chat"],
                    "higher": ["Chat.Read.All", "Chat.ReadWrite.All"],
                },
            },
        },
        "derivedBehaviour": {
            "mutates": False,
            "readOnly": True,
            "repeatSafe": True,
            "note": (
                "Not documented. Our reading of the verb and prose: a read. Note "
                'the description warns "Compliance might hide content", so a '
                "listing is explicitly not guaranteed complete."
            ),
        },
        "input": {
            "type": "object",
            "properties": {
                "chat-id": chat_id(G_CHAT_LIST_MESSAGES),
                "$top": odata_top(
                    G_CHAT_LIST_MESSAGES,
                    "Graph: \"Controls the number of items per response. Maximum "
                    'allowed $top value is 50."',
                ),
                "$filter": odata_string(
                    "$filter",
                    G_CHAT_LIST_MESSAGES,
                    "Graph: \"Sets the date range filter for the "
                    "lastModifiedDateTime and createdDateTime properties. The "
                    "lastModifiedDateTime property supports the gt and lt "
                    "operators. The createdDateTime property supports the lt "
                    "operator. You can only filter results if the request URL "
                    "contains the $orderby and $filter query parameters "
                    "configured for the same property; otherwise, the $filter "
                    'query option is ignored." The one documented example uses '
                    "bare (unquoted) ISO-8601 UTC instants joined by and.",
                ),
                "$orderby": odata_string(
                    "$orderby",
                    G_CHAT_LIST_MESSAGES,
                    "Graph: \"Currently supports the lastModifiedDateTime "
                    "(default) and createdDateTime properties in descending "
                    'order. The ascending order is currently not supported."',
                ),
            },
            "required": ["chat-id"],
        },
        "output": _collection(
            "#/$defs/ChatMessage",
            G_CHAT_LIST_MESSAGES,
            'The MCP page says only "Returns paged results" and never names the '
            "continuation mechanism for this tool. The envelope below is Graph's; "
            "its @odata.nextLink is an absolute graph.microsoft.com URL carrying "
            "an opaque $skiptoken, and the MCP surface exposes no parameter that "
            "accepts it back.",
        ),
    },
    # -- 9 -----------------------------------------------------------------
    {
        "name": "mcp_graph_chat_listChats",
        "section": CHAT,
        "endpoint": "GET /v1.0/chats",
        "description": (
            "Lists chats for the caller with optional $top, $filter, $expand, and "
            "$orderby. Returns only visible chats; hidden or system chats might be "
            "excluded. Returns a 400 for invalid sort expressions."
        ),
        "requiredParameters": [],
        "optionalParameters": ["$top", "$orderby", "$expand", "$filter"],
        "hasOptionalParametersLine": True,
        "documentedErrors": [{"code": 400, "condition": "invalid sort expressions"}],
        "scopeNamedInDescription": None,
        "graph": {
            "operation": G_CHAT_LIST,
            "requestType": None,
            "responseType": "chat collection",
            "successResponse": (
                "200 OK and a collection of chat objects in the response body."
            ),
            "permissions": {
                "delegatedWorkOrSchool": {
                    "least": ["Chat.ReadBasic"],
                    "higher": ["Chat.Read", "Chat.ReadWrite"],
                },
                "application": {
                    "least": ["Chat.ReadBasic.All"],
                    "higher": ["Chat.Read.All", "Chat.ReadWrite.All"],
                },
            },
            "note": (
                "This is the only tool with no Required parameters line at all. "
                "Note also that the four OData names appear in one order in the "
                "description ($top, $filter, $expand, $orderby) and a different "
                "order on the Optional Parameters line ($top, $orderby, $expand, "
                "$filter); both orders are preserved, the parameter list follows "
                "the Optional Parameters line."
            ),
        },
        "derivedBehaviour": {
            "mutates": False,
            "readOnly": True,
            "repeatSafe": True,
            "note": (
                "Not documented. Our reading of the verb and prose: a read whose "
                "result is explicitly not exhaustive -- hidden or system chats "
                "might be excluded."
            ),
        },
        "input": {
            "type": "object",
            "properties": {
                "$top": odata_top(
                    G_CHAT_LIST,
                    "Graph: \"Controls the number of items per response. Maximum "
                    'allowed $top value is 50." Graph also warns that with '
                    "$expand=members the response returns a maximum of 25 member "
                    "items even if a larger $top value is specified.",
                ),
                "$orderby": odata_string(
                    "$orderby",
                    G_CHAT_LIST,
                    "Graph: \"Currently supports lastMessagePreview/"
                    "createdDateTime in descending order. Ascending order is "
                    'currently not supported."',
                ),
                "$expand": odata_string(
                    "$expand",
                    G_CHAT_LIST,
                    "Graph: \"Currently supports members and lastMessagePreview "
                    'properties."',
                ),
                "$filter": odata_string(
                    "$filter",
                    G_CHAT_LIST,
                    'Graph says only "Filters results." and does not enumerate '
                    "the filterable properties.",
                ),
            },
            "required": [],
        },
        "output": _collection(
            "#/$defs/Chat",
            G_CHAT_LIST,
            "The MCP page publishes no output schema. Graph returns an OData "
            "collection of chat objects and documents @odata.nextLink "
            "continuation for this operation.",
        ),
    },
    # -- 10 ----------------------------------------------------------------
    {
        "name": "mcp_graph_chat_postMessage",
        "section": CHAT,
        "endpoint": "POST /v1.0/chats/{chat-id}/messages",
        "description": (
            "Posts a new plain-text message in a chat. Needs chat-id and nonempty "
            "body.content; only text supported. Might return a 429 for throttling, "
            "a 403 if permissions are missing, or a 404 if chat is invalid. Not "
            "idempotent—avoid blind retries."
        ),
        "requiredParameters": ["chat-id", "body"],
        "optionalParameters": [],
        "hasOptionalParametersLine": False,
        "documentedErrors": [
            {"code": 429, "condition": "throttling"},
            {"code": 403, "condition": "permissions are missing"},
            {"code": 404, "condition": "chat is invalid"},
        ],
        "scopeNamedInDescription": None,
        "graph": {
            "operation": G_CHAT_POST_MESSAGES,
            "requestType": "chatMessage",
            "responseType": "chatMessage",
            "successResponse": (
                "201 Created and a new chatMessage object in the response body."
            ),
            "permissions": {
                "delegatedWorkOrSchool": {
                    "least": ["ChatMessage.Send"],
                    "higher": ["Chat.ReadWrite", "Group.ReadWrite.All"],
                },
                "application": {"least": ["Teamwork.Migrate.All"], "higher": []},
            },
            "usePolicy": (
                "It's a violation of the terms of use to use Microsoft Teams as a "
                "log file. Only send messages that people will read."
            ),
        },
        "derivedBehaviour": {
            "mutates": True,
            "readOnly": False,
            "repeatSafe": False,
            "note": (
                "The one annotation-shaped statement anywhere on the page lives "
                "inside this tool's own description: \"Not idempotent—avoid "
                'blind retries." It is kept there verbatim and is deliberately '
                "NOT promoted into a fabricated annotations block, because the "
                "page publishes no annotations object for any of the 25 tools."
            ),
        },
        "input": {
            "type": "object",
            "properties": {
                "chat-id": chat_id(G_CHAT_POST_MESSAGES),
                "body": body_param(
                    G_CHAT_POST_MESSAGES,
                    "The MCP entry requires a nonempty body.content and says only "
                    "text is supported, while Graph's itemBody.contentType accepts "
                    "text and html; whether the server rejects html, downgrades it "
                    "or does not expose contentType at all is unstated.",
                ),
            },
            "required": ["chat-id", "body"],
        },
        "output": {
            "$ref": "#/$defs/ChatMessage",
            "description": (
                "The MCP page publishes no output schema. Graph returns the new "
                "chatMessage."
            ),
            "x-source": G_CHAT_POST_MESSAGES,
        },
    },
    # -- 11 ----------------------------------------------------------------
    {
        "name": "mcp_graph_chat_updateChat",
        "section": CHAT,
        "endpoint": "PATCH /v1.0/chats/{chat-id}",
        "description": (
            "Updates chat properties, such as the topic for group chats only. "
            "Fails with 400 if used on a one-on-one chat, 403 without rights, or "
            "404 if chat not found."
        ),
        "requiredParameters": ["chat-id", "topic"],
        "optionalParameters": [],
        "hasOptionalParametersLine": False,
        "documentedErrors": [
            {"code": 400, "condition": "used on a one-on-one chat"},
            {"code": 403, "condition": "without rights"},
            {"code": 404, "condition": "chat not found"},
        ],
        "scopeNamedInDescription": None,
        "graph": {
            "operation": G_CHAT_PATCH,
            "requestType": "chat",
            "responseType": "chat",
            "successResponse": (
                "200 OK and the updated chat resource in the response body."
            ),
            "permissions": {
                "delegatedWorkOrSchool": {"least": ["Chat.ReadWrite"], "higher": []},
                "application": {
                    "least": ["ChatSettings.ReadWrite.Chat"],
                    "higher": ["Chat.ReadWrite.All"],
                },
            },
        },
        "derivedBehaviour": {
            "mutates": True,
            "readOnly": False,
            "repeatSafe": None,
            "note": (
                "Not documented. Do NOT infer idempotence from the PATCH verb -- "
                "the page states an idempotency fact for exactly one tool "
                "(postMessage) and says nothing here."
            ),
        },
        "input": {
            "type": "object",
            "properties": {
                "chat-id": chat_id(G_CHAT_PATCH),
                "topic": mcp_param(
                    "Required. The title of the chat. This can only be set for a "
                    "chat with a chatType value of group. Maximum length is 250 "
                    "characters. Use of ':' is not allowed. (The length limit and "
                    "the colon ban are Graph's; neither appears on the MCP page, "
                    "and no error code is documented for violating either.)",
                    G_CHAT_PATCH,
                    maxLength=250,
                ),
            },
            "required": ["chat-id", "topic"],
        },
        "output": {
            "$ref": "#/$defs/Chat",
            "description": (
                "The MCP page publishes no output schema. Graph returns the "
                "updated chat resource; its own example response is a partial "
                "chat, and the docs do not say whether that is an abbreviation or "
                "the real projection."
            ),
            "x-source": G_CHAT_PATCH,
        },
    },
    # -- 12 ----------------------------------------------------------------
    {
        "name": "mcp_graph_chat_updateChatMessage",
        "section": CHAT,
        "endpoint": "PATCH /v1.0/chats/{chat-id}/messages/{message-id}",
        "description": (
            "Updates a chat message with new plain-text content. Some system or "
            "compliance messages block editing. The operation returns a 403 or "
            "400 if editing is disallowed, or a 409 for conflicts."
        ),
        "requiredParameters": ["chat-id", "message-id"],
        "optionalParameters": [],
        "hasOptionalParametersLine": False,
        "documentedErrors": [
            {"code": 403, "condition": "editing is disallowed"},
            {"code": 400, "condition": "editing is disallowed"},
            {"code": 409, "condition": "conflicts"},
        ],
        "scopeNamedInDescription": None,
        "graph": {
            "operation": G_CHATMESSAGE_UPDATE,
            "requestType": "chatMessage",
            "responseType": None,
            "successResponse": (
                "For applications that use delegated permissions: 204 No Content. "
                "For applications that use application permissions: 200 OK. Graph "
                "additionally documents a 402 Payment Required which the MCP page "
                "does not list, while the MCP page documents a 409 which Graph "
                "does not."
            ),
            "permissions": {
                "delegatedWorkOrSchool": {"least": ["Chat.ReadWrite"], "higher": []},
                "application": {
                    "least": ["Chat.UpdatePolicyViolation.All"],
                    "higher": ["Chat.ReadWrite.All"],
                },
            },
        },
        "derivedBehaviour": {
            "mutates": True,
            "readOnly": False,
            "repeatSafe": None,
            "note": (
                "Not documented. A successful edit sets lastEditedDateTime and "
                'surfaces an "Edited" flag to every human in the chat, per the '
                "chatMessage resource."
            ),
        },
        "input": {
            "type": "object",
            "properties": {
                "chat-id": chat_id(G_CHATMESSAGE_UPDATE),
                "message-id": message_id(G_CHATMESSAGE_UPDATE),
                "body": {
                    "$ref": "#/$defs/ItemBody",
                    "description": (
                        "NOT DOCUMENTED AT LAYER 1. The MCP entry's Required "
                        "parameters line is only \"chat-id, message-id\" and there "
                        "is no Optional Parameters line, yet the same entry says "
                        "the tool \"Updates a chat message with new plain-text "
                        'content." No parameter for that content is published '
                        "anywhere. Graph's request body is a chatMessage whose "
                        "body property is an itemBody, so the type is derived; the "
                        "NAME is a transfer from the sibling post tools, not a "
                        "documented fact. It is therefore published as optional -- "
                        "the required set stays exactly as the page prints it -- "
                        "and recorded as an open question."
                    ),
                    "x-source": "derived:mcp-page-description-names-no-parameter",
                    "x-typeSource": G_CHATMESSAGE_UPDATE,
                },
            },
            "required": ["chat-id", "message-id"],
        },
        "output": _no_body(
            "Graph's delegated path returns 204 No Content -- a caller cannot read "
            "back what it wrote in the same call -- while its application path "
            "returns 200 OK. Which the MCP server uses is unstated.",
            G_CHATMESSAGE_UPDATE,
        ),
    },
    # -- 13 ----------------------------------------------------------------
    {
        "name": "mcp_graph_teams_addChannelMember",
        "section": TEAMS,
        "endpoint": "POST /v1.0/teams/{team-id}/channels/{channel-id}/members",
        "description": (
            "Adds a member to a private or shared channel by using "
            "user@odata.bind, @odata.type, and optional roles (owner or empty). "
            "Fails on standard channels. Returns a 409 if the member is already "
            "present, and a 403 if lacking permissions."
        ),
        "requiredParameters": [
            "team-id",
            "channel-id",
            "displayName",
            "roles",
            "user@odata.bind",
            "@odata.type",
        ],
        "optionalParameters": [],
        "hasOptionalParametersLine": False,
        "documentedErrors": [
            {"code": 409, "condition": "the member is already present"},
            {"code": 403, "condition": "lacking permissions"},
        ],
        "scopeNamedInDescription": None,
        "graph": {
            "operation": G_CHANNEL_POST_MEMBERS,
            "requestType": "conversationMember",
            "responseType": "conversationMember",
            "successResponse": (
                "201 Created and a conversationMember object in the response body. "
                "Graph also notes: \"The response code 404 Not Found is returned "
                'when you attempt to add a disabled/blocked user."'
            ),
            "permissions": {
                "delegatedWorkOrSchool": {
                    "least": ["ChannelMember.ReadWrite.All"],
                    "higher": [],
                },
                "application": {
                    "least": ["ChannelMember.ReadWrite.Group"],
                    "higher": ["ChannelMember.ReadWrite.All"],
                },
            },
            "note": (
                "Graph's request-body table for this endpoint lists only roles and "
                "user; displayName appears only in Graph RESPONSES and in none of "
                "the six documented request bodies, yet the MCP page lists it as a "
                "required parameter. Graph's operation page allows private or "
                "shared channels while the conversationMember resource page's "
                "Methods table says private only."
            ),
        },
        "derivedBehaviour": {
            "mutates": True,
            "readOnly": False,
            "repeatSafe": False,
            "note": (
                "Not documented. Our reading of the prose: mutating, and a repeat "
                "is a 409 rather than a no-op."
            ),
        },
        "input": {
            "type": "object",
            "properties": {
                "team-id": team_id(G_CHANNEL_POST_MEMBERS),
                "channel-id": channel_id(G_CHANNEL_POST_MEMBERS),
                "displayName": mcp_param(
                    "Listed on the Required parameters line. Unusual for adding an "
                    "existing directory user: Graph's request-body table for this "
                    "endpoint does not contain displayName and none of its six "
                    "documented request examples sends it -- it appears only in "
                    "responses. What the tool does with it on input is unstated.",
                    G_CHANNEL_POST_MEMBERS,
                ),
                "roles": mcp_param(
                    "Listed on the Required parameters line, while the same "
                    'entry\'s description calls it "optional roles (owner or '
                    'empty)" -- the contradiction is Microsoft\'s and is '
                    "preserved. Graph's request-body table says \"The role for the "
                    'user. Must be owner or empty."',
                    G_CHANNEL_POST_MEMBERS,
                    type="array",
                    items={"type": "string"},
                ),
                "user@odata.bind": mcp_param(
                    "Required. OData bind URL naming the user to add, e.g. "
                    "https://graph.microsoft.com/v1.0/users('<id-or-upn>'). The "
                    "documented Graph examples accept a GUID or a user principal "
                    "name, and show both the users('<id>') and users/<id> "
                    "spellings.",
                    G_CHANNEL_POST_MEMBERS,
                ),
                "@odata.type": mcp_param(
                    "Required. The concrete conversationMember subtype "
                    "discriminator. The MCP page never says which values are "
                    "legal; every documented Graph example uses "
                    "#microsoft.graph.aadUserConversationMember.",
                    G_CHANNEL_POST_MEMBERS,
                ),
            },
            "required": [
                "team-id",
                "channel-id",
                "displayName",
                "roles",
                "user@odata.bind",
                "@odata.type",
            ],
        },
        "output": {
            "$ref": "#/$defs/ConversationMember",
            "description": (
                "The MCP page publishes no output schema. Graph returns the "
                "created conversationMember."
            ),
            "x-source": G_CHANNEL_POST_MEMBERS,
        },
    },
    # -- 14 ----------------------------------------------------------------
    {
        "name": "mcp_graph_teams_createChannel",
        "section": TEAMS,
        "endpoint": "POST /v1.0/teams/{team-id}/channels",
        "description": (
            "Creates a channel in a team with displayName, optional description, "
            "membershipType (standard, private, shared), and optional members. "
            "Private or shared channels require explicit members. Duplicates or "
            "invalid membership cause a 400 or 409."
        ),
        "requiredParameters": ["team-id", "displayName"],
        "optionalParameters": ["description", "membershipType", "members"],
        "hasOptionalParametersLine": True,
        "documentedErrors": [
            {"code": 400, "condition": "Duplicates or invalid membership"},
            {"code": 409, "condition": "Duplicates or invalid membership"},
        ],
        "scopeNamedInDescription": None,
        "graph": {
            "operation": G_CHANNEL_POST,
            "requestType": "channel",
            "responseType": "channel",
            "successResponse": (
                "201 Created and a channel object in the response body for a "
                "channel with a membershipType value of standard or private. For a "
                "channel with a membershipType value of shared, this method "
                "returns a 202 Accepted response code and a link to the "
                "teamsAsyncOperation."
            ),
            "permissions": {
                "delegatedWorkOrSchool": {
                    "least": ["Channel.Create"],
                    "higher": ["Directory.ReadWrite.All", "Group.ReadWrite.All"],
                },
                "application": {
                    "least": ["Channel.Create.Group"],
                    "higher": [
                        "Channel.Create",
                        "Directory.ReadWrite.All",
                        "Group.ReadWrite.All",
                        "Teamwork.Migrate.All",
                    ],
                },
            },
            "constraintsNotOnTheMcpPage": [
                "When you create a channel, the maximum length of the channel's "
                "displayName is 50 characters.",
                "If you're creating a private channel, you can add a maximum of "
                "200 members.",
                "You can create shared channels with only one owner initially. "
                "Adding multiple owners results in a 400 Bad Request error code.",
                "Shared channel creation isn't supported in Microsoft Graph China "
                "(21Vianet).",
            ],
            "contradiction": (
                "This tool and mcp_graph_teams_createPrivateChannel publish the "
                "SAME endpoint, POST /v1.0/teams/{team-id}/channels, with "
                "different required sets. Both are kept; neither is merged."
            ),
        },
        "derivedBehaviour": {
            "mutates": True,
            "readOnly": False,
            "repeatSafe": False,
            "note": (
                "Not documented. Our reading of the prose: mutating, and "
                "retrying a create with the same displayName is not safe "
                '("Duplicates ... cause a 400 or 409").'
            ),
        },
        "input": {
            "type": "object",
            "properties": {
                "team-id": team_id(G_CHANNEL_POST),
                "displayName": mcp_param(
                    "Required. Channel name as it will appear to the user in "
                    "Microsoft Teams. The maximum length is 50 characters. (The "
                    "limit is Graph's; the MCP page states none.)",
                    G_CHANNEL_POST,
                    maxLength=50,
                ),
                "description": mcp_param(
                    "Optional textual description for the channel. No maximum "
                    "length is published for this property on either layer.",
                    R_CHANNEL,
                ),
                "membershipType": mcp_param(
                    "Optional. The type of the channel. Can be set during creation "
                    "and can't be changed. The MCP description enumerates "
                    "(standard, private, shared); Graph's channelMembershipType "
                    "additionally carries the unknownFutureValue sentinel and "
                    "requires the Prefer: include-unknown-enum-members header to "
                    "see shared. The narrower MCP set is published here.",
                    R_CHANNEL,
                    enum=["standard", "private", "shared"],
                ),
                "members": mcp_param(
                    "Optional. The members to add. Note the second-order "
                    "inconsistency inside this tool's own description: it says "
                    '"Private or shared channels require explicit members" while '
                    "members is listed under Optional Parameters. The element "
                    "shape is never published at the MCP layer and is read off "
                    "Graph's documented request examples.",
                    G_CHANNEL_POST,
                    type="array",
                    items={"$ref": "#/$defs/ConversationMemberRequest"},
                ),
            },
            "required": ["team-id", "displayName"],
        },
        "output": {
            "$ref": "#/$defs/Channel",
            "description": (
                "The MCP page publishes no output schema. Graph returns the "
                "created channel for standard and private channels; a shared "
                "channel instead yields 202 Accepted and a Content-Location "
                "pointing at a teamsAsyncOperation, with no body."
            ),
            "x-source": G_CHANNEL_POST,
        },
    },
    # -- 15 ----------------------------------------------------------------
    {
        "name": "mcp_graph_teams_createPrivateChannel",
        "section": TEAMS,
        "endpoint": "POST /v1.0/teams/{team-id}/channels",
        "description": (
            "Creates a private channel by setting membershipType to private. You "
            "must include members when you create the channel, and the members "
            "list must have at least one owner. Returns a 400 if the members are "
            "missing, a 409 for duplicate names, or a 403 if the caller doesn't "
            "have permissions."
        ),
        "requiredParameters": ["team-id", "displayName", "members"],
        "optionalParameters": [],
        "hasOptionalParametersLine": False,
        "documentedErrors": [
            {"code": 400, "condition": "the members are missing"},
            {"code": 409, "condition": "duplicate names"},
            {"code": 403, "condition": "the caller doesn't have permissions"},
        ],
        "scopeNamedInDescription": None,
        "graph": {
            "operation": G_CHANNEL_POST,
            "requestType": "channel",
            "responseType": "channel",
            "successResponse": (
                "For membershipType private the documented success code is 201 "
                "Created with a channel object in the response body."
            ),
            "permissions": {
                "delegatedWorkOrSchool": {
                    "least": ["Channel.Create"],
                    "higher": ["Directory.ReadWrite.All", "Group.ReadWrite.All"],
                },
                "application": {
                    "least": ["Channel.Create.Group"],
                    "higher": [
                        "Channel.Create",
                        "Directory.ReadWrite.All",
                        "Group.ReadWrite.All",
                        "Teamwork.Migrate.All",
                    ],
                },
            },
            "contradiction": (
                "Publishes the SAME endpoint as mcp_graph_teams_createChannel. It "
                "is a preset over that tool: it pins membershipType to private, "
                "promotes members from optional to required, adds the "
                '"at least one owner" rule, and publishes no description '
                "parameter even though the same endpoint accepts one."
            ),
        },
        "derivedBehaviour": {
            "mutates": True,
            "readOnly": False,
            "repeatSafe": False,
            "note": (
                "Not documented. Our reading of the prose: mutating, and a repeat "
                "with the same name is a 409. Graph notes membershipType \"Can be "
                'set during creation and can\'t be changed."'
            ),
        },
        "input": {
            "type": "object",
            "properties": {
                "team-id": team_id(G_CHANNEL_POST),
                "displayName": mcp_param(
                    "Required. Channel name as it will appear to the user in "
                    "Microsoft Teams. The maximum length is 50 characters. (The "
                    "limit is Graph's; the MCP page states none.)",
                    G_CHANNEL_POST,
                    maxLength=50,
                ),
                "members": mcp_param(
                    "Required. \"You must include members when you create the "
                    "channel, and the members list must have at least one owner.\" "
                    "The element shape is never published at the MCP layer and is "
                    "read off Graph's documented private-channel request examples.",
                    G_CHANNEL_POST,
                    type="array",
                    items={"$ref": "#/$defs/ConversationMemberRequest"},
                ),
            },
            "required": ["team-id", "displayName", "members"],
        },
        "output": {
            "$ref": "#/$defs/Channel",
            "description": (
                "The MCP page publishes no output schema. Graph returns the "
                "created channel."
            ),
            "x-source": G_CHANNEL_POST,
        },
    },
    # -- 16 ----------------------------------------------------------------
    {
        "name": "mcp_graph_teams_getChannel",
        "section": TEAMS,
        "endpoint": "GET /v1.0/teams/{team-id}/channels/{channel-id}",
        "description": (
            "Retrieves a channel with optional $select and $filter. Returns a 404 "
            "if the channel isn't found or the caller lacks access, a 403 if "
            "permissions are insufficient, or a 400 for unsupported filters."
        ),
        "requiredParameters": ["team-id", "channel-id"],
        "optionalParameters": ["$select", "$filter"],
        "hasOptionalParametersLine": True,
        "documentedErrors": [
            {
                "code": 404,
                "condition": "the channel isn't found or the caller lacks access",
            },
            {"code": 403, "condition": "permissions are insufficient"},
            {"code": 400, "condition": "unsupported filters"},
        ],
        "scopeNamedInDescription": None,
        "graph": {
            "operation": G_CHANNEL_GET,
            "requestType": None,
            "responseType": "channel",
            "successResponse": (
                "200 OK and a channel object in the response body."
            ),
            "permissions": {
                "delegatedWorkOrSchool": {
                    "least": ["Channel.ReadBasic.All"],
                    "higher": [
                        "ChannelSettings.ReadWrite.All",
                        "ChannelSettings.Read.All",
                        "Directory.Read.All",
                        "Directory.ReadWrite.All",
                        "Group.Read.All",
                        "Group.ReadWrite.All",
                    ],
                },
                "application": {
                    "least": ["ChannelSettings.Read.Group"],
                    "higher": [
                        "ChannelSettings.ReadWrite.Group",
                        "Channel.ReadBasic.All",
                        "ChannelSettings.Read.All",
                        "ChannelSettings.ReadWrite.All",
                        "Directory.Read.All",
                        "Directory.ReadWrite.All",
                        "Group.Read.All",
                        "Group.ReadWrite.All",
                    ],
                },
            },
            "note": (
                "$filter on a single-entity GET is odd, but the oddity originates "
                "upstream: Graph's own page says \"This method supports the "
                '$filter and $select OData query parameters". Graph also advises '
                "using $select to exclude the expensive email and summary "
                "properties, and says summary can only be retrieved via $select."
            ),
        },
        "derivedBehaviour": {
            "mutates": False,
            "readOnly": True,
            "repeatSafe": True,
            "note": "Not documented. Our reading of the verb and prose: a read.",
        },
        "input": {
            "type": "object",
            "properties": {
                "team-id": team_id(G_CHANNEL_GET),
                "channel-id": channel_id(G_CHANNEL_GET),
                "$select": odata_string(
                    "$select",
                    G_CHANNEL_GET,
                    "Graph: use $select to exclude the expensive email and summary "
                    "properties; the summary property can only be retrieved via "
                    "the select parameter.",
                ),
                "$filter": odata_string(
                    "$filter",
                    G_CHANNEL_GET,
                    "Graph documents $filter as supported on this single-entity "
                    "GET but never says which properties are filterable.",
                ),
            },
            "required": ["team-id", "channel-id"],
        },
        "output": {
            "$ref": "#/$defs/Channel",
            "description": (
                "The MCP page publishes no output schema. Graph returns the "
                "channel resource."
            ),
            "x-source": G_CHANNEL_GET,
        },
    },
    # -- 17 ----------------------------------------------------------------
    {
        "name": "mcp_graph_teams_getTeam",
        "section": TEAMS,
        "endpoint": "GET /v1.0/teams/{team-id}",
        "description": (
            "Retrieves team properties with optional $select and $expand. Returns "
            "a 403 or 404 if the team is inaccessible."
        ),
        "requiredParameters": ["team-id"],
        "optionalParameters": ["$select", "$expand"],
        "hasOptionalParametersLine": True,
        "documentedErrors": [
            {"code": 403, "condition": "the team is inaccessible"},
            {"code": 404, "condition": "the team is inaccessible"},
        ],
        "scopeNamedInDescription": None,
        "graph": {
            "operation": G_TEAM_GET,
            "requestType": None,
            "responseType": "team",
            "successResponse": "200 OK and a team object in the response body.",
            "permissions": {
                "delegatedWorkOrSchool": {
                    "least": ["Team.ReadBasic.All"],
                    "higher": [
                        "TeamSettings.ReadWrite.All",
                        "Directory.Read.All",
                        "Directory.ReadWrite.All",
                        "Group.Read.All",
                        "Group.ReadWrite.All",
                        "TeamSettings.Read.All",
                    ],
                },
                "application": {
                    "least": ["TeamSettings.Read.Group"],
                    "higher": [
                        "TeamSettings.ReadWrite.Group",
                        "Directory.Read.All",
                        "Directory.ReadWrite.All",
                        "Group.Read.All",
                        "Group.ReadWrite.All",
                        "Team.ReadBasic.All",
                        "TeamSettings.Read.All",
                        "TeamSettings.ReadWrite.All",
                    ],
                },
            },
            "note": (
                "Nothing on the MCP page tells an agent how to obtain a {team-id}: "
                "getTeam does not mention listTeams and listTeams does not mention "
                "getTeam."
            ),
        },
        "derivedBehaviour": {
            "mutates": False,
            "readOnly": True,
            "repeatSafe": True,
            "note": "Not documented. Our reading of the verb and prose: a read.",
        },
        "input": {
            "type": "object",
            "properties": {
                "team-id": team_id(G_TEAM_GET),
                "$select": odata_string(
                    "$select",
                    G_TEAM_GET,
                    "Graph: \"This method supports the $select and $expand OData "
                    'query parameters to help customize the response."',
                ),
                "$expand": odata_string(
                    "$expand",
                    G_TEAM_GET,
                    "Graph names $expand as supported but sets no limits; the team "
                    "resource's expandable relationships include allChannels, "
                    "channels, incomingChannels, installedApps, members, "
                    "operations, photo, primaryChannel, schedule, tags, template "
                    "and permissionGrants.",
                ),
            },
            "required": ["team-id"],
        },
        "output": {
            "$ref": "#/$defs/Team",
            "description": (
                "The MCP page publishes no output schema. Graph returns the team "
                "resource."
            ),
            "x-source": G_TEAM_GET,
        },
    },
    # -- 18 ----------------------------------------------------------------
    {
        "name": "mcp_graph_teams_listChannelMembers",
        "section": TEAMS,
        "endpoint": "GET /v1.0/teams/{team-id}/channels/{channel-id}/members",
        "description": (
            "Lists all members of a specific Microsoft Teams channel. Returns "
            "metadata about each member, such as identity, roles, and membership "
            "status. This information is useful for auditing channel "
            "participation, verifying membership before role updates, or ensuring "
            "compliance."
        ),
        "requiredParameters": ["team-id", "channel-id"],
        "optionalParameters": ["$top", "$expand"],
        "hasOptionalParametersLine": True,
        "documentedErrors": [],
        "scopeNamedInDescription": None,
        "graph": {
            "operation": G_CHANNEL_LIST_MEMBERS,
            "requestType": None,
            "responseType": "conversationMember collection",
            "successResponse": (
                "200 OK and a conversationMember object in the response body. "
                "(Graph's own wording says the singular for a list method; its "
                "sample response is an OData collection envelope.)"
            ),
            "permissions": {
                "delegatedWorkOrSchool": {
                    "least": ["ChannelMember.Read.All"],
                    "higher": ["ChannelMember.ReadWrite.All", "Group.Read.All"],
                },
                "application": {
                    "least": ["ChannelMember.Read.Group"],
                    "higher": [
                        "ChannelMember.Read.All",
                        "ChannelMember.ReadWrite.All",
                        "ChannelMember.ReadWrite.Group",
                    ],
                },
            },
            "contradiction": (
                "The MCP page offers $top and $expand; Graph documents $filter, "
                "$select and $top for this method and NOT $expand. So the tool "
                "advertises an option Graph does not document and omits two that "
                "it does. Graph is also the only source for the page-size numbers: "
                "\"The default and maximum page sizes are 100 and 999 objects "
                'respectively."'
            ),
            "note": (
                'The description promises "membership status", which has no '
                "counterpart on Graph's conversationMember or "
                "aadUserConversationMember. No status field is invented here."
            ),
        },
        "derivedBehaviour": {
            "mutates": False,
            "readOnly": True,
            "repeatSafe": True,
            "note": (
                "Not documented; this tool's description names no HTTP status code "
                "at all, unlike its siblings. Our reading of the verb and prose: a "
                "read."
            ),
        },
        "input": {
            "type": "object",
            "properties": {
                "team-id": team_id(G_CHANNEL_LIST_MEMBERS),
                "channel-id": channel_id(G_CHANNEL_LIST_MEMBERS),
                "$top": odata_top(
                    G_CHANNEL_LIST_MEMBERS,
                    "Graph: \"The default and maximum page sizes are 100 and 999 "
                    'objects respectively."',
                ),
                "$expand": odata_string(
                    "$expand",
                    G_CHANNEL_LIST_MEMBERS,
                    "Graph does not document $expand for this method at all, and "
                    "conversationMember has no relationships, so what it would "
                    "expand is unstated.",
                ),
            },
            "required": ["team-id", "channel-id"],
        },
        "output": _collection(
            "#/$defs/ConversationMember",
            G_CHANNEL_LIST_MEMBERS,
            "The MCP page publishes no output schema. Graph returns an OData "
            "collection of conversationMember objects; this endpoint returns "
            "DIRECT members only, and the separate List allMembers API that also "
            "returns indirect members of shared channels is not exposed as a tool "
            "on this surface. Nothing on this operation page mentions "
            "@odata.nextLink, though it documents a default page size of 100 and "
            "a maximum of 999.",
            next_link_source=G_PAGING,
        ),
    },
    # -- 19 ----------------------------------------------------------------
    {
        "name": "mcp_graph_teams_listChannelMessages",
        "section": TEAMS,
        "endpoint": "GET /v1.0/teams/{team-id}/channels/{channel-id}/messages",
        "description": (
            "Lists messages in a channel. Use the optional $top and $expand "
            "parameters to customize the results. For example, use $expand to "
            "include replies. Pagination is handled through @odata.nextLink. "
            "Returns a 403 without read permission or 400 for invalid query "
            "options."
        ),
        "requiredParameters": ["team-id", "channel-id"],
        "optionalParameters": ["$top", "$expand"],
        "hasOptionalParametersLine": True,
        "documentedErrors": [
            {"code": 403, "condition": "without read permission"},
            {"code": 400, "condition": "invalid query options"},
        ],
        "scopeNamedInDescription": None,
        "graph": {
            "operation": G_CHANNEL_LIST_MESSAGES,
            "requestType": None,
            "responseType": "chatMessage collection",
            "successResponse": (
                "200 OK and a collection of chatMessage objects in the response "
                "body. The channel messages in the response are sorted by the last "
                "modified date of the entire reply chain, including both the root "
                "channel message and its replies."
            ),
            "permissions": {
                "delegatedWorkOrSchool": {
                    "least": ["ChannelMessage.Read.All"],
                    "higher": ["Group.Read.All", "Group.ReadWrite.All"],
                },
                "application": {
                    "least": ["ChannelMessage.Read.Group"],
                    "higher": [
                        "ChannelMessage.Read.All",
                        "Group.Read.All",
                        "Group.ReadWrite.All",
                    ],
                },
            },
            "note": (
                'The MCP description says "Lists messages in a channel"; Graph '
                'says "Retrieve the list of messages (without the replies) in a '
                'channel of a team." The MCP wording drops the qualifier.'
            ),
        },
        "derivedBehaviour": {
            "mutates": False,
            "readOnly": True,
            "repeatSafe": True,
            "note": "Not documented. Our reading of the verb and prose: a read.",
        },
        "input": {
            "type": "object",
            "properties": {
                "team-id": team_id(G_CHANNEL_LIST_MESSAGES),
                "channel-id": channel_id(G_CHANNEL_LIST_MESSAGES),
                "$top": odata_top(
                    G_CHANNEL_LIST_MESSAGES,
                    "Graph: \"Apply $top to specify the number of channel messages "
                    "returned per page in the response. The default page size is "
                    '20 messages. You can extend up to 50 channel messages per '
                    'page."',
                ),
                "$expand": odata_string(
                    "$expand",
                    G_CHANNEL_LIST_MESSAGES,
                    "Graph: \"Apply $expand to get the properties of channel "
                    "messages that are replies. By default, a response can include "
                    "up to 200 replies. For an operation that expands channel "
                    "messages with more than 200 replies, use the request URL "
                    'returned in replies@odata.nextLink to get the next page of '
                    'replies." replies is the only relationship documented as '
                    "expandable here.",
                ),
            },
            "required": ["team-id", "channel-id"],
        },
        "output": _collection(
            "#/$defs/ChatMessage",
            G_CHANNEL_LIST_MESSAGES,
            'Pagination is the one thing the MCP page does state here: "Pagination '
            'is handled through @odata.nextLink." It does not, however, list any '
            "parameter that accepts that URL back.",
        ),
    },
    # -- 20 ----------------------------------------------------------------
    {
        "name": "mcp_graph_teams_listChannels",
        "section": TEAMS,
        "endpoint": "GET /v1.0/teams/{team-id}/allChannels",
        "description": (
            "Lists channels in a team. Use the optional $select or $filter "
            "parameters to customize the results. Returns private and shared "
            "channels only if the caller is a member. Fails with a 403 if the "
            "caller lacks read rights or a 400 on invalid OData queries."
        ),
        "requiredParameters": ["team-id"],
        "optionalParameters": ["$select", "$filter"],
        "hasOptionalParametersLine": True,
        "documentedErrors": [
            {"code": 403, "condition": "the caller lacks read rights"},
            {"code": 400, "condition": "invalid OData queries"},
        ],
        "scopeNamedInDescription": None,
        "graph": {
            "operation": G_TEAM_LIST_ALLCHANNELS,
            "requestType": None,
            "responseType": "channel collection",
            "successResponse": (
                "200 OK and a collection of channel objects in the response body. "
                "The response also includes the @odata.id property which can be "
                "used to access the channel and run other operations on the "
                "channel object. When the result set spans multiple pages, the "
                "response includes an @odata.nextLink property."
            ),
            "permissions": {
                "delegatedWorkOrSchool": {
                    "least": ["Channel.ReadBasic.All"],
                    "higher": [
                        "ChannelSettings.Read.All",
                        "ChannelSettings.ReadWrite.All",
                    ],
                },
                "application": {
                    "least": ["Channel.ReadBasic.All"],
                    "higher": [
                        "ChannelSettings.Read.All",
                        "ChannelSettings.ReadWrite.All",
                    ],
                },
            },
            "note": (
                "The tool is named listChannels but the endpoint is /allChannels, "
                "which Graph defines as \"the list of channels either in this team "
                'or shared with this team (incoming channels)" -- so the result '
                "includes cross-tenant incoming shared channels. Graph also "
                "documents a known issue: the layoutType property returns null "
                "when listing channels."
            ),
        },
        "derivedBehaviour": {
            "mutates": False,
            "readOnly": True,
            "repeatSafe": True,
            "note": (
                "Not documented. Our reading of the verb and prose: a read with a "
                "documented per-caller visibility rule -- private and shared "
                "channels are returned only if the caller is a member, and the "
                "filtering is silent (a shorter 200, not a 403)."
            ),
        },
        "input": {
            "type": "object",
            "properties": {
                "team-id": team_id(G_TEAM_LIST_ALLCHANNELS),
                "$select": odata_string(
                    "$select",
                    G_TEAM_LIST_ALLCHANNELS,
                    "Graph advises using $select to exclude the expensive email "
                    "and moderationSettings properties.",
                ),
                "$filter": odata_string(
                    "$filter",
                    G_TEAM_LIST_ALLCHANNELS,
                    "Graph documents $filter as supported and demonstrates exactly "
                    "one expression: membershipType eq 'shared'.",
                ),
            },
            "required": ["team-id"],
        },
        "output": _collection(
            "#/$defs/Channel",
            G_TEAM_LIST_ALLCHANNELS,
            "The MCP page publishes no output schema and mentions no pagination "
            "for this tool, though Graph documents @odata.nextLink for the same "
            "endpoint. Graph's own sample envelope for this operation carries "
            "neither @odata.context nor @odata.count -- only value[], so neither "
            "is published here.",
            context=False,
            count=False,
        ),
    },
    # -- 21 ----------------------------------------------------------------
    {
        "name": "mcp_graph_teams_listTeams",
        "section": TEAMS,
        "endpoint": "GET /v1.0/users/{user-id}/joinedTeams",
        "description": (
            "Lists the joined teams of a specific user. Returns only memberships "
            "of that user, not all tenant teams. Returns a 403 if the caller can't "
            "query the user or a 404 if the ID is invalid."
        ),
        "requiredParameters": ["user-id"],
        "optionalParameters": [],
        "hasOptionalParametersLine": False,
        "documentedErrors": [
            {"code": 403, "condition": "the caller can't query the user"},
            {"code": 404, "condition": "the ID is invalid"},
        ],
        "scopeNamedInDescription": None,
        "graph": {
            "operation": G_USER_LIST_JOINEDTEAMS,
            "requestType": None,
            "responseType": "team collection",
            "successResponse": (
                "200 OK and a collection of team objects in the response body. "
                "Graph adds: \"Currently, this API call returns all properties of "
                "a team object, but only the id, displayName, description, "
                "isArchived, and tenantId properties are populated. All other "
                'properties are returned as null."'
            ),
            "permissions": {
                "delegatedWorkOrSchool": {
                    "least": ["Team.ReadBasic.All"],
                    "higher": [
                        "AgentIdUser.ReadWrite.All",
                        "AgentIdUser.ReadWrite.IdentityParentedBy",
                        "Directory.Read.All",
                        "Directory.ReadWrite.All",
                        "TeamSettings.Read.All",
                        "TeamSettings.ReadWrite.All",
                        "User.Read.All",
                        "User.ReadWrite.All",
                    ],
                },
                "application": {
                    "least": ["Team.ReadBasic.All"],
                    "higher": ["TeamSettings.Read.All", "TeamSettings.ReadWrite.All"],
                },
            },
            "note": (
                "Graph: \"This method doesn't currently support the OData query "
                'parameters to customize the response." That agrees with the MCP '
                "page, which gives this tool no Optional Parameters line -- and "
                "sits against the page-level Key features claim of \"OData query "
                'support for filtering and pagination". Graph also writes the '
                "path segment as {id | user-principal-name}, so the single MCP "
                "name user-id covers both spellings; the MCP page never says so. "
                "There is no tenant-wide team enumeration anywhere on this surface."
            ),
        },
        "derivedBehaviour": {
            "mutates": False,
            "readOnly": True,
            "repeatSafe": True,
            "note": "Not documented. Our reading of the verb and prose: a read.",
        },
        "input": {
            "type": "object",
            "properties": {
                "user-id": mcp_param(
                    "Required. The user whose joined teams are listed, from the "
                    "endpoint's {user-id} path segment. " + _ID_NOTE + " Graph "
                    "writes the same segment as {id | user-principal-name}, so "
                    "both an object id and a UPN are accepted at the Graph layer.",
                    G_USER_LIST_JOINEDTEAMS,
                )
            },
            "required": ["user-id"],
        },
        "output": _collection(
            "#/$defs/Team",
            G_USER_LIST_JOINEDTEAMS,
            "The MCP page publishes no output schema. Graph returns an OData "
            "collection of team objects in which every property outside id, "
            "displayName, description, isArchived and tenantId is explicitly null "
            "rather than omitted. Its sample envelope carries @odata.context but "
            "no @odata.count and no @odata.nextLink.",
            count=False,
            next_link_source=G_PAGING,
        ),
    },
    # -- 22 ----------------------------------------------------------------
    {
        "name": "mcp_graph_teams_postChannelMessage",
        "section": TEAMS,
        "endpoint": "POST /v1.0/teams/{team-id}/channels/{channel-id}/messages",
        "description": (
            "Posts a plain-text message to a channel. Requires team-id, "
            "channel-id, and body.content. Returns a 403 without "
            "ChannelMessage.Send, a 404 if channel not found, or a 400 if content "
            "is missing."
        ),
        "requiredParameters": ["team-id", "channel-id", "body"],
        "optionalParameters": [],
        "hasOptionalParametersLine": False,
        "documentedErrors": [
            {"code": 403, "condition": "without ChannelMessage.Send"},
            {"code": 404, "condition": "channel not found"},
            {"code": 400, "condition": "content is missing"},
        ],
        "scopeNamedInDescription": "ChannelMessage.Send",
        "graph": {
            "operation": G_CHANNEL_POST_MESSAGES,
            "requestType": "chatMessage",
            "responseType": "chatMessage",
            "successResponse": (
                "201 Created and a new chatMessage object in the response body."
            ),
            "permissions": {
                "delegatedWorkOrSchool": {
                    "least": ["ChannelMessage.Send"],
                    "higher": ["Group.ReadWrite.All"],
                },
                "application": {"least": ["Teamwork.Migrate.All"], "higher": []},
            },
            "usePolicy": (
                "It's a violation of the terms of use to use Microsoft Teams as a "
                "log file. Only send messages that people will read."
            ),
        },
        "derivedBehaviour": {
            "mutates": True,
            "readOnly": False,
            "repeatSafe": None,
            "note": (
                "Not documented for this tool. The chat twin "
                "mcp_graph_chat_postMessage says \"Not idempotent—avoid blind "
                'retries."; that sentence belongs to that tool and is not copied '
                "here."
            ),
        },
        "input": {
            "type": "object",
            "properties": {
                "team-id": team_id(G_CHANNEL_POST_MESSAGES),
                "channel-id": channel_id(G_CHANNEL_POST_MESSAGES),
                "body": body_param(
                    G_CHANNEL_POST_MESSAGES,
                    "Graph: \"In the request body, supply a JSON representation of "
                    "a chatMessage object. Only the body property is mandatory. "
                    'All other properties are optional." Its minimal example omits '
                    "contentType and gets \"text\" back; no page states a default, "
                    "and no page says what this tool does with contentType html.",
                ),
            },
            "required": ["team-id", "channel-id", "body"],
        },
        "output": {
            "$ref": "#/$defs/ChatMessage",
            "description": (
                "The MCP page publishes no output schema. Graph returns the new "
                "chatMessage."
            ),
            "x-source": G_CHANNEL_POST_MESSAGES,
        },
    },
    # -- 23 ----------------------------------------------------------------
    {
        "name": "mcp_graph_teams_replyToChannelMessage",
        "section": TEAMS,
        "endpoint": (
            "POST /v1.0/teams/{team-id}/channels/{channel-id}/messages/"
            "{message-id}/replies"
        ),
        "description": (
            "Replies to a message in a channel by using body.content. Only plain "
            "text is supported. Returns a 404 if the parent message isn't found, a "
            "403 without rights, or a 400 for invalid content."
        ),
        "requiredParameters": ["team-id", "channel-id", "message-id", "body"],
        "optionalParameters": [],
        "hasOptionalParametersLine": False,
        "documentedErrors": [
            {"code": 404, "condition": "the parent message isn't found"},
            {"code": 403, "condition": "without rights"},
            {"code": 400, "condition": "invalid content"},
        ],
        "scopeNamedInDescription": None,
        "graph": {
            "operation": G_CHATMESSAGE_POST_REPLIES,
            "requestType": "chatMessage",
            "responseType": "chatMessage",
            "successResponse": (
                "201 Created response code with the message that was created."
            ),
            "permissions": {
                "delegatedWorkOrSchool": {
                    "least": ["ChannelMessage.Send"],
                    "higher": ["Group.ReadWrite.All"],
                },
                "application": {"least": ["Teamwork.Migrate.All"], "higher": []},
            },
            "note": (
                "The tool says \"Only plain text is supported\" while Graph's own "
                'example for this exact endpoint POSTs "contentType": "html" and '
                'gets "contentType": "text" back. Recorded, not resolved. There is '
                "no tool for replying to a reply and no tool for listing replies; "
                "$expand on listChannelMessages is the only documented route to "
                "reply content."
            ),
        },
        "derivedBehaviour": {
            "mutates": True,
            "readOnly": False,
            "repeatSafe": None,
            "note": "Not documented for this tool.",
        },
        "input": {
            "type": "object",
            "properties": {
                "team-id": team_id(G_CHATMESSAGE_POST_REPLIES),
                "channel-id": channel_id(G_CHATMESSAGE_POST_REPLIES),
                "message-id": message_id(G_CHATMESSAGE_POST_REPLIES),
                "body": body_param(
                    G_CHATMESSAGE_POST_REPLIES,
                    "Graph: \"In the request body, supply a JSON representation of "
                    "a message object. Only the body property is mandatory. Other "
                    'properties are optional." The thread is selected by the '
                    "{message-id} path segment; chatMessage.replyToId is read-only "
                    "and is echoed back as the parent id.",
                ),
            },
            "required": ["team-id", "channel-id", "message-id", "body"],
        },
        "output": {
            "$ref": "#/$defs/ChatMessage",
            "description": (
                "The MCP page publishes no output schema. Graph returns the "
                "created reply, whose replyToId is the parent {message-id}."
            ),
            "x-source": G_CHATMESSAGE_POST_REPLIES,
        },
    },
    # -- 24 ----------------------------------------------------------------
    {
        "name": "mcp_graph_teams_updateChannel",
        "section": TEAMS,
        # Verbatim: this endpoint omits the /v1.0 prefix that 23 of the 25 carry.
        "endpoint": "PATCH /teams/{team-id}/channels/{channel-id}",
        "description": (
            "Updates a channel with a new displayName or description. "
            "Restrictions might apply to special channels like General. Returns a "
            "403 without rights, a 409 on duplicate names, or a 400 for invalid "
            "input."
        ),
        "requiredParameters": ["team-id", "channel-id"],
        "optionalParameters": ["displayName", "description"],
        "hasOptionalParametersLine": True,
        "documentedErrors": [
            {"code": 403, "condition": "without rights"},
            {"code": 409, "condition": "duplicate names"},
            {"code": 400, "condition": "invalid input"},
        ],
        "scopeNamedInDescription": None,
        "graph": {
            "operation": G_CHANNEL_PATCH,
            "requestType": "channel",
            "responseType": None,
            "successResponse": (
                "204 No Content. (The channel resource's own Methods table instead "
                "says Update channel returns channel; Microsoft contradicts "
                "itself.)"
            ),
            "permissions": {
                "delegatedWorkOrSchool": {
                    "least": ["ChannelSettings.ReadWrite.All"],
                    "higher": ["Directory.ReadWrite.All", "Group.ReadWrite.All"],
                },
                "application": {
                    "least": ["ChannelSettings.ReadWrite.Group"],
                    "higher": [
                        "ChannelSettings.ReadWrite.All",
                        "Directory.ReadWrite.All",
                        "Group.ReadWrite.All",
                    ],
                },
            },
            "note": (
                "ENDPOINT PREFIX ANOMALY, copied exactly: this is one of only two "
                "tools whose Endpoint line omits /v1.0. Graph also notes \"You "
                'cannot update the membershipType value for an existing channel.", '
                "and all three of its worked examples patch layoutType, which this "
                "tool does not expose. There is no deleteChannel tool anywhere on "
                "this surface."
            ),
        },
        "derivedBehaviour": {
            "mutates": True,
            "readOnly": False,
            "repeatSafe": None,
            "note": (
                "Not documented. Both mutable parameters are optional, so a call "
                "with neither is, as written, a legal no-op."
            ),
        },
        "input": {
            "type": "object",
            "properties": {
                "team-id": team_id(G_CHANNEL_PATCH),
                "channel-id": channel_id(G_CHANNEL_PATCH),
                "displayName": mcp_param(
                    "Optional. Channel name as it will appear to the user in "
                    "Microsoft Teams. The maximum length is 50 characters. (The "
                    "limit is Graph's; the MCP page states none.)",
                    R_CHANNEL,
                    maxLength=50,
                ),
                "description": mcp_param(
                    "Optional textual description for the channel. No maximum "
                    "length is published for this property on either layer.",
                    R_CHANNEL,
                ),
            },
            "required": ["team-id", "channel-id"],
        },
        "output": _no_body(
            "Graph returns 204 No Content for this operation, while the channel "
            "resource's Methods table says the update returns a channel. What the "
            "tool hands back is therefore undefined.",
            G_CHANNEL_PATCH,
        ),
    },
    # -- 25 ----------------------------------------------------------------
    {
        "name": "mcp_graph_teams_updateChannelMember",
        "section": TEAMS,
        # Verbatim: this endpoint omits the /v1.0 prefix that 23 of the 25 carry.
        "endpoint": (
            "PATCH /teams/{team-id}/channels/{channel-id}/members/{membership-id}"
        ),
        "description": (
            "Updates a member's role in a private or shared channel by changing "
            "roles. Standard channels inherit roles from the team and usually "
            "reject updates. Returns a 400 if attempted on standard channels, a "
            "403 if unauthorized, or a 404 if member not found."
        ),
        "requiredParameters": ["team-id", "channel-id", "membership-id", "roles"],
        "optionalParameters": [],
        "hasOptionalParametersLine": False,
        "documentedErrors": [
            {"code": 400, "condition": "attempted on standard channels"},
            {"code": 403, "condition": "unauthorized"},
            {"code": 404, "condition": "member not found"},
        ],
        "scopeNamedInDescription": None,
        "graph": {
            "operation": G_CHANNEL_UPDATE_MEMBERS,
            "requestType": "conversationMember",
            "responseType": "conversationMember",
            "successResponse": (
                "200 OK and an updated conversationMember object in the response "
                "body."
            ),
            "permissions": {
                "delegatedWorkOrSchool": {
                    "least": ["ChannelMember.ReadWrite.All"],
                    "higher": ["Directory.ReadWrite.All", "Group.ReadWrite.All"],
                },
                "application": {
                    "least": ["ChannelMember.ReadWrite.Group"],
                    "higher": [
                        "ChannelMember.ReadWrite.All",
                        "Directory.ReadWrite.All",
                        "Group.ReadWrite.All",
                    ],
                },
            },
            "note": (
                "ENDPOINT PREFIX ANOMALY, copied exactly: this is the second of "
                "the two tools whose Endpoint line omits /v1.0. Graph's SDK "
                "snippets on the same page call {membership-id} "
                "conversationMember-id; both spellings are upstream. Graph's "
                "example request also carries an @odata.type discriminator, which "
                "the MCP page does not list as a parameter."
            ),
        },
        "derivedBehaviour": {
            "mutates": True,
            "readOnly": False,
            "repeatSafe": None,
            "note": (
                "Not documented. What a no-op update (setting roles to the value "
                "already held) returns is unstated on both layers."
            ),
        },
        "input": {
            "type": "object",
            "properties": {
                "team-id": team_id(G_CHANNEL_UPDATE_MEMBERS),
                "channel-id": channel_id(G_CHANNEL_UPDATE_MEMBERS),
                "membership-id": mcp_param(
                    "Required. The membership record to update, from the "
                    "endpoint's {membership-id} path segment. " + _ID_NOTE + " "
                    "This is the opaque id that listChannelMembers returns as "
                    "conversationMember.id -- distinct from the member's Entra "
                    "userId.",
                    G_CHANNEL_UPDATE_MEMBERS,
                ),
                "roles": mcp_param(
                    "Required. Graph's request-body table for this operation is a "
                    "single row: \"The role for the user. Must be owner or empty. "
                    "Guest users are automatically stamped with guest role and "
                    'this value cannot be updated." So the two documented values '
                    "are [\"owner\"] and []; there is no documented member value "
                    "for this operation. No closed enum is published at either "
                    "layer.",
                    G_CHANNEL_UPDATE_MEMBERS,
                    type="array",
                    items={"type": "string"},
                ),
            },
            "required": ["team-id", "channel-id", "membership-id", "roles"],
        },
        "output": {
            "$ref": "#/$defs/ConversationMember",
            "description": (
                "The MCP page publishes no output schema. Graph returns the "
                "updated conversationMember."
            ),
            "x-source": G_CHANNEL_UPDATE_MEMBERS,
        },
    },
]


# ---------------------------------------------------------------------------
# Assembly helpers
# ---------------------------------------------------------------------------

_JSON_SCHEMA_DIALECT = "https://json-schema.org/draft/2020-12/schema"

# Keywords that are ours, not JSON Schema's.  They are legal (unknown keywords
# are annotations, not errors) but are stripped from the two model-facing
# artifacts, which go to tool-calling APIs that may run in strict mode.
PROVENANCE_KEYS = ("x-source", "x-typeSource", "x-enumDescriptionsSource")


def _collect_refs(node: Any, found: set[str]) -> None:
    """Transitively collect ``#/$defs/<Name>`` references under ``node``."""
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/$defs/"):
            name = ref.split("/")[-1]
            if name not in found:
                found.add(name)
                _collect_refs(DEFS[name], found)
        for value in node.values():
            _collect_refs(value, found)
    elif isinstance(node, list):
        for item in node:
            _collect_refs(item, found)


def defs_for(*nodes: Any) -> dict[str, Any]:
    """Return the minimal ``$defs`` block needed by ``nodes``."""
    found: set[str] = set()
    for node in nodes:
        _collect_refs(node, found)
    return {name: DEFS[name] for name in sorted(found)}


def _inline_enum_descriptions(node: Any) -> Any:
    """Fold the non-standard ``enumDescriptions`` map into ``description``.

    Microsoft documents a per-value gloss for most enums. Keeping it as a custom
    keyword would make the emitted schema less portable; dropping it would lose
    information the agent needs, so it is appended to the description text.
    """
    if isinstance(node, list):
        return [_inline_enum_descriptions(item) for item in node]
    if not isinstance(node, dict):
        return node
    out = {k: _inline_enum_descriptions(v) for k, v in node.items()}
    glosses = out.pop("enumDescriptions", None)
    if glosses:
        rendered = " ".join(f"{name} - {text}" for name, text in glosses.items())
        base = out.get("description", "")
        out["description"] = f"{base} Value meanings: {rendered}".strip()
    return out


def _strip_provenance(node: Any) -> Any:
    """Remove the ``x-source`` / ``x-typeSource`` markers."""
    if isinstance(node, list):
        return [_strip_provenance(item) for item in node]
    if not isinstance(node, dict):
        return node
    return {
        key: _strip_provenance(value)
        for key, value in node.items()
        if key not in PROVENANCE_KEYS
    }


def _schema(
    node: dict[str, Any], *, standalone: bool, provenance: bool = True
) -> dict[str, Any]:
    """Attach the dialect and a pruned ``$defs`` block to a schema node."""
    out: dict[str, Any] = {}
    if standalone:
        out["$schema"] = _JSON_SCHEMA_DIALECT
    body = _inline_enum_descriptions(node)
    local_defs = _inline_enum_descriptions(defs_for(node))
    if not provenance:
        body = _strip_provenance(body)
        local_defs = _strip_provenance(local_defs)
    out.update(body)
    if local_defs:
        out["$defs"] = local_defs
    return out


def _meta(tool: dict[str, Any]) -> dict[str, Any]:
    """The ``_meta`` block: Layer-1 facts, then cited Layer-2 facts."""
    graph = tool["graph"]
    meta: dict[str, Any] = {
        # ---- Layer 1: replicated verbatim from the MCP page ----------------
        "microsoft.docs": MCP_PAGE,
        "microsoft.section": tool["section"],
        "microsoft.endpoint": tool["endpoint"],
        "microsoft.requiredParameters": list(tool["requiredParameters"]),
        "microsoft.optionalParameters": list(tool["optionalParameters"]),
        "microsoft.hasOptionalParametersLine": tool["hasOptionalParametersLine"],
        "microsoft.documentedErrors": [dict(e) for e in tool["documentedErrors"]],
        "microsoft.oauthScopes": [SERVER["scope"]],
        "microsoft.previewWarning": PREVIEW_WARNING,
        # ---- the seam ------------------------------------------------------
        "teams.sourceLayers": {
            "names": SRC_MCP,
            "types": graph["operation"],
        },
        "teams.annotationsPublished": False,
        "teams.derivedBehaviour": dict(tool["derivedBehaviour"]),
        # ---- Layer 2: derived, cited ---------------------------------------
        "graph.operationDocs": graph["operation"],
        "graph.requestType": graph["requestType"],
        "graph.responseType": graph["responseType"],
        "graph.successResponse": graph["successResponse"],
        "graph.permissions": graph["permissions"],
    }
    if tool["scopeNamedInDescription"]:
        meta["microsoft.scopeNamedInDescription"] = tool["scopeNamedInDescription"]
    for key in ("note", "contradiction", "usePolicy", "constraintsNotOnTheMcpPage"):
        if key in graph:
            meta["graph." + key] = graph[key]
    return meta


def mcp_tools(*, standalone_defs: bool = True) -> list[dict[str, Any]]:
    """Build the ``tools/list`` payload of the replicated Teams MCP server.

    No ``annotations`` key is emitted, because the real server publishes none.
    """
    tools = []
    for tool in TOOLS:
        tools.append(
            {
                "name": tool["name"],
                "description": tool["description"],
                "inputSchema": _schema(tool["input"], standalone=standalone_defs),
                "outputSchema": _schema(tool["output"], standalone=standalone_defs),
                "_meta": _meta(tool),
            }
        )
    return tools


def anthropic_tools() -> list[dict[str, Any]]:
    """Same tools in Claude API (Messages ``tools=[...]``) form."""
    return [
        {
            "name": tool["name"],
            "description": tool["description"],
            "input_schema": _schema(
                tool["input"], standalone=False, provenance=False
            ),
        }
        for tool in TOOLS
    ]


def openai_tools() -> list[dict[str, Any]]:
    """Same tools in OpenAI function-calling form (for cross-model baselines)."""
    return [
        {
            "type": "function",
            "function": {
                "name": tool["name"],
                "description": tool["description"],
                "parameters": _schema(
                    tool["input"], standalone=False, provenance=False
                ),
            },
        }
        for tool in TOOLS
    ]
