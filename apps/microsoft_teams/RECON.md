# Microsoft Teams — recon of the official agent-facing surface

**Replication date: 2026-08-19.** Verdict: **priority tier 1** — Microsoft
publishes a real, hosted, first-party **MCP server** for Teams and documents its
tool list. The tool *names*, *endpoints*, *descriptions*, *required/optional
parameter name lists* and *error codes* are all replicated fact, not invention.

But the page publishes **no schemas** — no types, no request bodies, no response
shapes, no annotations. That gap is filled from Microsoft Graph v1.0, which each
tool names explicitly. See "The two-layer rule" below; it is the single most
important thing about this app.

> **Preview warning, verbatim from the page — carry this into the README:**
> "Microsoft might change preview MCP tool names and parameters. Avoid
> hard-coded dependencies. Microsoft maintains scenario support."

## What the real thing is

`mcp_TeamsServer`, one of the Microsoft **Work IQ MCP** first-party servers
delivered through Microsoft **Agent 365** / Copilot Studio's standard harness.
Remote HTTP MCP, addressed per tenant. From the page's Overview table
(verbatim):

| Field | Value |
| --- | --- |
| Server ID | `mcp_TeamsServer` |
| Tenant-level URL | `https://agent365.svc.cloud.microsoft/agents/tenants/{tenantId}/servers/mcp_TeamsServer` |
| Display name | Teams |
| Scope | `McpServers.Teams.All` |
| Description | "Microsoft Teams tools to manage chats, channels, and users or messages within them. Use this MCP Server for Teams operations like creating, updating, and retrieving chats and chat messages, managing teams and channels, and performing administrative tasks related to these tasks." |

Independently corroborated by Microsoft's own MCP catalogue
(`github.com/microsoft/mcp`), which lists the identical server ID and tenant URL
and adds one fact the Learn page does not state: the server "Features
**server-side filtering, pagination, and token optimization**". Its source lives
in `bap-microsoft/MCP-Platform/.../MCPServers/FirstParty/CodeBased/mcp_TeamsServer`,
which is **private** (github.com returns 302→login), so the implementation
cannot be read.

A Microsoft 365 Copilot licence is required to use any Work IQ MCP server, and
admins can block servers tenant-wide from the M365 admin center — i.e. safety is
configured by *enabling a server*, not by per-call parameters. There is no
per-call notification control anywhere on this surface (contrast
`apps/google_calendar`, where every mutating tool carries `notificationLevel`).

## Sources

Everything below was fetched with `curl -sL` and counted out of the **raw HTML**.
No count in this document came from a summariser.

| URL | What it gave us | Doc date |
| --- | --- | --- |
| <https://learn.microsoft.com/en-us/microsoft-copilot-studio/mcp-teams-tools> | **The canonical page.** All 25 tools: name, endpoint, description, required/optional parameter names, error codes. Overview table. Supported operations / Key features. | `ms.date` 2026-08-03, `updated_at` 2026-08-04 |
| <https://learn.microsoft.com/en-us/microsoft-agent-365/mcp-server-reference/teams> | **302 → the canonical page**; fetched bytes md5-identical (`7e9208a2ff483b0b562717a4f9cb0fd8`, 61094 B). | same page |
| <https://learn.microsoft.com/en-us/microsoft-copilot-studio/mcp-teams-work-iq> | Also **302 → the canonical page**, md5-identical. Surfaced by search under the newer title "Work IQ Teams reference (preview)". | same page |
| <https://learn.microsoft.com/en-us/microsoft-agent-365/tooling-servers-overview> | Work IQ family overview: licensing, admin blocking, the one-line summary "Work IQ Teams: Create, update, and delete chat; add members; post messages; channel operations." | `ms.date` 2026-08-10 |
| <https://github.com/microsoft/mcp> (raw README) | Catalogue entry confirming `mcp_TeamsServer`, the tenant URL, the private source path, and the "server-side filtering, pagination, token optimization" claim. | fetched 2026-08-19 |
| Microsoft Graph v1.0 reference (24 distinct pages, table below) | **Layer 2**: parameter types, request bodies, response resources, enums, permissions, throttling. | 2024-05-29 … 2024-10-18 |

Three URLs, one page. There is **no** scoped-server family here (unlike
Salesforce's four SObject servers) — one server, one page, one description per
tool.

**Method note.** `curl -sL` returns the real article body for learn.microsoft.com
(HTTP 200, 61094 B). The left-hand nav is JS-rendered and absent from the raw
HTML, so sibling pages cannot be enumerated that way — the two extra URLs above
were found by search, then verified by fetching. No WAF/403 was hit anywhere in
this run.

## Tool inventory — 25 tools, counted structurally, three ways

| How counted | Result |
| --- | --- |
| `<h3 id=...>` under the two tool `<h2>` sections | 12 (Chat) + 13 (Channel and Team) = **25** |
| Occurrences of `<strong>Endpoint:</strong>` | **25** |
| `<strong>Endpoint:</strong> <code>…</code>` pairs extracted and listed | **25** |

Supporting counts: `Required parameters:` appears **24** times (only
`listChats` has none) and `Optional Parameters:` appears **9** times.

The user's expected list was **25 for 25 correct** — no extra tools, no missing
tools, no renames.

> **Heading `id` vs heading text.** The `id` attributes are lowercased
> (`mcp_graph_chat_addchatmember`); the heading **text** carries the real
> camelCase (`mcp_graph_chat_addChatMember`). Use the text.

### Summary table

| # | Tool | Endpoint (verbatim) | Required | Optional |
| --: | --- | --- | --- | --- |
| 1 | `mcp_graph_chat_addChatMember` | `POST /v1.0/chats/{chat-id}/members` | chat-id, @odata.type, user@odata.bind, roles | — |
| 2 | `mcp_graph_chat_createChat` | `POST /v1.0/chats` | chatType, members | — |
| 3 | `mcp_graph_chat_deleteChat` | `DELETE /v1.0/chats/{chat-id}` | chat-id | — |
| 4 | `mcp_graph_chat_deleteChatMessage` | `POST /v1.0/users/{user-id}/chats/{chat-id}/messages/{chatMessage-id}/softDelete` | user-id, chat-id, chatMessage-id | — |
| 5 | `mcp_graph_chat_getChat` | `GET /v1.0/chats/{chat-id}` | chat-id | — |
| 6 | `mcp_graph_chat_getChatMessage` | `GET /v1.0/chats/{chat-id}/messages/{message-id}` | chat-id, message-id | — |
| 7 | `mcp_graph_chat_listChatMembers` | `GET /v1.0/chats/{chat-id}/members` | chat-id | — |
| 8 | `mcp_graph_chat_listChatMessages` | `GET /v1.0/chats/{chat-id}/messages` | chat-id | $top, $filter, $orderby |
| 9 | `mcp_graph_chat_listChats` | `GET /v1.0/chats` | **none** | $top, $orderby, $expand, $filter |
| 10 | `mcp_graph_chat_postMessage` | `POST /v1.0/chats/{chat-id}/messages` | chat-id, body | — |
| 11 | `mcp_graph_chat_updateChat` | `PATCH /v1.0/chats/{chat-id}` | chat-id, topic | — |
| 12 | `mcp_graph_chat_updateChatMessage` | `PATCH /v1.0/chats/{chat-id}/messages/{message-id}` | chat-id, message-id | — |
| 13 | `mcp_graph_teams_addChannelMember` | `POST /v1.0/teams/{team-id}/channels/{channel-id}/members` | team-id, channel-id, displayName, roles, user@odata.bind, @odata.type | — |
| 14 | `mcp_graph_teams_createChannel` | `POST /v1.0/teams/{team-id}/channels` | team-id, displayName | description, membershipType, members |
| 15 | `mcp_graph_teams_createPrivateChannel` | `POST /v1.0/teams/{team-id}/channels` | team-id, displayName, members | — |
| 16 | `mcp_graph_teams_getChannel` | `GET /v1.0/teams/{team-id}/channels/{channel-id}` | team-id, channel-id | $select, $filter |
| 17 | `mcp_graph_teams_getTeam` | `GET /v1.0/teams/{team-id}` | team-id | $select, $expand |
| 18 | `mcp_graph_teams_listChannelMembers` | `GET /v1.0/teams/{team-id}/channels/{channel-id}/members` | team-id, channel-id | $top, $expand |
| 19 | `mcp_graph_teams_listChannelMessages` | `GET /v1.0/teams/{team-id}/channels/{channel-id}/messages` | team-id, channel-id | $top, $expand |
| 20 | `mcp_graph_teams_listChannels` | `GET /v1.0/teams/{team-id}/allChannels` | team-id | $select, $filter |
| 21 | `mcp_graph_teams_listTeams` | `GET /v1.0/users/{user-id}/joinedTeams` | user-id | — |
| 22 | `mcp_graph_teams_postChannelMessage` | `POST /v1.0/teams/{team-id}/channels/{channel-id}/messages` | team-id, channel-id, body | — |
| 23 | `mcp_graph_teams_replyToChannelMessage` | `POST /v1.0/teams/{team-id}/channels/{channel-id}/messages/{message-id}/replies` | team-id, channel-id, message-id, body | — |
| 24 | `mcp_graph_teams_updateChannel` | `PATCH /teams/{team-id}/channels/{channel-id}` | team-id, channel-id | displayName, description |
| 25 | `mcp_graph_teams_updateChannelMember` | `PATCH /teams/{team-id}/channels/{channel-id}/members/{membership-id}` | team-id, channel-id, membership-id, roles | — |

## Verbatim entries (Layer 1 — copy these into `schema.py` character-for-character)

Reproduced exactly as the page renders them. Note that some words sit inside
`<code>` spans in the HTML (`user@odata.bind`, `$top`, and — bizarrely —
`idempotent—avoid`); the plain text below is what the reader sees.

### Chat tools

#### `mcp_graph_chat_addChatMember`

```
Endpoint: POST /v1.0/chats/{chat-id}/members
```

> Adds a member to a chat by using user@odata.bind, @odata.type, and optional roles (member, owner). Returns a 409 error code if the member is already present, a 400 error code for invalid user references, or a 403 error code if policies restrict adding.

**Required parameters:** `chat-id, @odata.type, user@odata.bind, roles`

#### `mcp_graph_chat_createChat`

```
Endpoint: POST /v1.0/chats
```

> Creates a new Teams chat with chatType (oneOnOne requires exactly two participants, group requires more than two) and members. Returns a 400 if oneOnOne has the wrong member count, 409 if the same participants already have a chat, or 403 if the caller lacks rights.

**Required parameters:** `chatType, members`

#### `mcp_graph_chat_deleteChat`

```
Endpoint: DELETE /v1.0/chats/{chat-id}
```

> Soft-deletes a chat. Returns a 403 if permission is missing or a 404 if already deleted. Tenant retention policies govern this operation.

**Required parameters:** `chat-id`

#### `mcp_graph_chat_deleteChatMessage`

```
Endpoint: POST /v1.0/users/{user-id}/chats/{chat-id}/messages/{chatMessage-id}/softDelete
```

> Soft-deletes a chat message. Returns a 403 without Chat.ReadWrite, a 404 for invalid IDs, and might still retain the message for compliance.

**Required parameters:** `user-id, chat-id, chatMessage-id`

#### `mcp_graph_chat_getChat`

```
Endpoint: GET /v1.0/chats/{chat-id}
```

> Retrieves a chat by ID. Returns metadata like type and topic. Returns a 404 if the chat doesn't exist or isn't visible, or a 403 if permissions are denied.

**Required parameters:** `chat-id`

#### `mcp_graph_chat_getChatMessage`

```
Endpoint: GET /v1.0/chats/{chat-id}/messages/{message-id}
```

> Retrieves a chat message by ID. Returns a 404 if the message doesn't exist or is hidden, or a 403 without proper rights.

**Required parameters:** `chat-id, message-id`

#### `mcp_graph_chat_listChatMembers`

```
Endpoint: GET /v1.0/chats/{chat-id}/members
```

> Lists chat participants. Returns roles (member, owner, or guest). Returns a 403 without read permissions or a 404 if chat not found.

**Required parameters:** `chat-id`

#### `mcp_graph_chat_listChatMessages`

```
Endpoint: GET /v1.0/chats/{chat-id}/messages
```

> Lists messages in a chat with optional $top, $filter, and $orderby. Returns paged results. Compliance might hide content. Errors include a 400 for bad queries and a 429 for throttling.

**Required parameters:** `chat-id`

**Optional Parameters:** `$top, $filter, $orderby`

#### `mcp_graph_chat_listChats`

```
Endpoint: GET /v1.0/chats
```

> Lists chats for the caller with optional $top, $filter, $expand, and $orderby. Returns only visible chats; hidden or system chats might be excluded. Returns a 400 for invalid sort expressions.

**Optional Parameters:** `$top, $orderby, $expand, $filter`

#### `mcp_graph_chat_postMessage`

```
Endpoint: POST /v1.0/chats/{chat-id}/messages
```

> Posts a new plain-text message in a chat. Needs chat-id and nonempty body.content; only text supported. Might return a 429 for throttling, a 403 if permissions are missing, or a 404 if chat is invalid. Not idempotent—avoid blind retries.

**Required parameters:** `chat-id, body`

#### `mcp_graph_chat_updateChat`

```
Endpoint: PATCH /v1.0/chats/{chat-id}
```

> Updates chat properties, such as the topic for group chats only. Fails with 400 if used on a one-on-one chat, 403 without rights, or 404 if chat not found.

**Required parameters:** `chat-id, topic`

#### `mcp_graph_chat_updateChatMessage`

```
Endpoint: PATCH /v1.0/chats/{chat-id}/messages/{message-id}
```

> Updates a chat message with new plain-text content. Some system or compliance messages block editing. The operation returns a 403 or 400 if editing is disallowed, or a 409 for conflicts.

**Required parameters:** `chat-id, message-id`

### Channel and Team tools

#### `mcp_graph_teams_addChannelMember`

```
Endpoint: POST /v1.0/teams/{team-id}/channels/{channel-id}/members
```

> Adds a member to a private or shared channel by using user@odata.bind, @odata.type, and optional roles (owner or empty). Fails on standard channels. Returns a 409 if the member is already present, and a 403 if lacking permissions.

**Required parameters:** `team-id, channel-id, displayName, roles, user@odata.bind, @odata.type`

#### `mcp_graph_teams_createChannel`

```
Endpoint: POST /v1.0/teams/{team-id}/channels
```

> Creates a channel in a team with displayName, optional description, membershipType (standard, private, shared), and optional members. Private or shared channels require explicit members. Duplicates or invalid membership cause a 400 or 409.

**Required parameters:** `team-id, displayName`

**Optional Parameters:** `description, membershipType, members`

#### `mcp_graph_teams_createPrivateChannel`

```
Endpoint: POST /v1.0/teams/{team-id}/channels
```

> Creates a private channel by setting membershipType to private. You must include members when you create the channel, and the members list must have at least one owner. Returns a 400 if the members are missing, a 409 for duplicate names, or a 403 if the caller doesn't have permissions.

**Required parameters:** `team-id, displayName, members`

#### `mcp_graph_teams_getChannel`

```
Endpoint: GET /v1.0/teams/{team-id}/channels/{channel-id}
```

> Retrieves a channel with optional $select and $filter. Returns a 404 if the channel isn't found or the caller lacks access, a 403 if permissions are insufficient, or a 400 for unsupported filters.

**Required parameters:** `team-id, channel-id`

**Optional Parameters:** `$select, $filter`

#### `mcp_graph_teams_getTeam`

```
Endpoint: GET /v1.0/teams/{team-id}
```

> Retrieves team properties with optional $select and $expand. Returns a 403 or 404 if the team is inaccessible.

**Required parameters:** `team-id`

**Optional Parameters:** `$select, $expand`

#### `mcp_graph_teams_listChannelMembers`

```
Endpoint: GET /v1.0/teams/{team-id}/channels/{channel-id}/members
```

> Lists all members of a specific Microsoft Teams channel. Returns metadata about each member, such as identity, roles, and membership status. This information is useful for auditing channel participation, verifying membership before role updates, or ensuring compliance.

**Required parameters:** `team-id, channel-id`

**Optional Parameters:** `$top, $expand`

#### `mcp_graph_teams_listChannelMessages`

```
Endpoint: GET /v1.0/teams/{team-id}/channels/{channel-id}/messages
```

> Lists messages in a channel. Use the optional $top and $expand parameters to customize the results. For example, use $expand to include replies. Pagination is handled through @odata.nextLink. Returns a 403 without read permission or 400 for invalid query options.

**Required parameters:** `team-id, channel-id`

**Optional Parameters:** `$top, $expand`

#### `mcp_graph_teams_listChannels`

```
Endpoint: GET /v1.0/teams/{team-id}/allChannels
```

> Lists channels in a team. Use the optional $select or $filter parameters to customize the results. Returns private and shared channels only if the caller is a member. Fails with a 403 if the caller lacks read rights or a 400 on invalid OData queries.

**Required parameters:** `team-id`

**Optional Parameters:** `$select, $filter`

#### `mcp_graph_teams_listTeams`

```
Endpoint: GET /v1.0/users/{user-id}/joinedTeams
```

> Lists the joined teams of a specific user. Returns only memberships of that user, not all tenant teams. Returns a 403 if the caller can't query the user or a 404 if the ID is invalid.

**Required parameters:** `user-id`

#### `mcp_graph_teams_postChannelMessage`

```
Endpoint: POST /v1.0/teams/{team-id}/channels/{channel-id}/messages
```

> Posts a plain-text message to a channel. Requires team-id, channel-id, and body.content. Returns a 403 without ChannelMessage.Send, a 404 if channel not found, or a 400 if content is missing.

**Required parameters:** `team-id, channel-id, body`

#### `mcp_graph_teams_replyToChannelMessage`

```
Endpoint: POST /v1.0/teams/{team-id}/channels/{channel-id}/messages/{message-id}/replies
```

> Replies to a message in a channel by using body.content. Only plain text is supported. Returns a 404 if the parent message isn't found, a 403 without rights, or a 400 for invalid content.

**Required parameters:** `team-id, channel-id, message-id, body`

#### `mcp_graph_teams_updateChannel`

```
Endpoint: PATCH /teams/{team-id}/channels/{channel-id}
```

> Updates a channel with a new displayName or description. Restrictions might apply to special channels like General. Returns a 403 without rights, a 409 on duplicate names, or a 400 for invalid input.

**Required parameters:** `team-id, channel-id`

**Optional Parameters:** `displayName, description`

#### `mcp_graph_teams_updateChannelMember`

```
Endpoint: PATCH /teams/{team-id}/channels/{channel-id}/members/{membership-id}
```

> Updates a member's role in a private or shared channel by changing roles. Standard channels inherit roles from the team and usually reject updates. Returns a 400 if attempted on standard channels, a 403 if unauthorized, or a 404 if member not found.

**Required parameters:** `team-id, channel-id, membership-id, roles`

Two sentences on the page name Graph permission scopes; no other tool does:
`deleteChatMessage` — "Returns a 403 without **Chat.ReadWrite**";
`postChannelMessage` — "Returns a 403 without **ChannelMessage.Send**".

## The two-layer rule

The MCP page publishes **no JSON input schema, no output schema, no parameter
types, no per-parameter prose, and no tool annotations**. Verified by counting in
the raw HTML: `inputSchema` 0, `destructiveHint` 0, `idempotentHint` 0,
`readOnlyHint` 0, `openWorldHint` 0, `annotation` 0 occurrences.

So the build is explicitly two-layered, and `schema.py` must mark the seam
machine-readably (a per-field / per-tool `source` marker, `'mcp-page'` vs
`'graph:<url>'`), with `validate_tools.py` asserting every field carries one:

* **Layer 1 — REPLICATED.** Tool name, description, endpoint, required/optional
  parameter *name* lists, documented HTTP error codes. Source: the canonical
  page. Verbatim, including the doc's own inconsistencies.
* **Layer 2 — DERIVED, cited.** Parameter *types*, request-body shape, response
  resource shape, enum values, pagination. Source: the Microsoft Graph v1.0
  reference page for that tool's own endpoint. Every derived field carries the
  Graph URL it came from.
* **Neither layer → open question.** Never invented.

**Do not invent annotations.** Gmail's surface had them; Teams' does not. The one
documented statement of that kind lives inside `postMessage`'s description —
"Not idempotent—avoid blind retries." — and stays there, verbatim, rather than
being promoted into a fabricated `annotations` block.

### Layer-2 URL map (all 24 pages verified HTTP 200 on 2026-08-19)

| Tool(s) | Graph v1.0 reference |
| --- | --- |
| `addChatMember` | <https://learn.microsoft.com/en-us/graph/api/chat-post-members> |
| `createChat` | <https://learn.microsoft.com/en-us/graph/api/chat-post> |
| `deleteChat` | <https://learn.microsoft.com/en-us/graph/api/chat-delete> |
| `deleteChatMessage` | <https://learn.microsoft.com/en-us/graph/api/chatmessage-softdelete> |
| `getChat` | <https://learn.microsoft.com/en-us/graph/api/chat-get> |
| `getChatMessage` | <https://learn.microsoft.com/en-us/graph/api/chatmessage-get> |
| `listChatMembers` | <https://learn.microsoft.com/en-us/graph/api/chat-list-members> |
| `listChatMessages` | <https://learn.microsoft.com/en-us/graph/api/chat-list-messages> |
| `listChats` | <https://learn.microsoft.com/en-us/graph/api/chat-list> |
| `postMessage` | <https://learn.microsoft.com/en-us/graph/api/chat-post-messages> |
| `updateChat` | <https://learn.microsoft.com/en-us/graph/api/chat-patch> |
| `updateChatMessage` | <https://learn.microsoft.com/en-us/graph/api/chatmessage-update> |
| `addChannelMember` | <https://learn.microsoft.com/en-us/graph/api/channel-post-members> |
| `createChannel`, `createPrivateChannel` | <https://learn.microsoft.com/en-us/graph/api/channel-post> |
| `getChannel` | <https://learn.microsoft.com/en-us/graph/api/channel-get> |
| `getTeam` | <https://learn.microsoft.com/en-us/graph/api/team-get> |
| `listChannelMembers` | <https://learn.microsoft.com/en-us/graph/api/channel-list-members> |
| `listChannelMessages` | <https://learn.microsoft.com/en-us/graph/api/channel-list-messages> |
| `listChannels` | <https://learn.microsoft.com/en-us/graph/api/team-list-allchannels> |
| `listTeams` | <https://learn.microsoft.com/en-us/graph/api/user-list-joinedteams> |
| `postChannelMessage` | <https://learn.microsoft.com/en-us/graph/api/channel-post-messages> |
| `replyToChannelMessage` | <https://learn.microsoft.com/en-us/graph/api/chatmessage-post-replies> |
| `updateChannel` | <https://learn.microsoft.com/en-us/graph/api/channel-patch> |
| `updateChannelMember` | <https://learn.microsoft.com/en-us/graph/api/channel-update-members> |

Resource pages for the response shapes (all HTTP 200, `?view=graph-rest-1.0`):
`resources/chat` (2024-10-02), `resources/chatmessage` (2024-10-02),
`resources/channel` (2024-10-02), `resources/team` (2024-10-18),
`resources/conversationmember` (2024-10-18), `resources/itembody` (2024-08-08).
Titles were checked on the four least obvious URLs ("Delete chat", "Update member
in channel", "Send replies to a message in a channel", "List allChannels") to be
sure Learn was not serving a soft-404.

## Surface shape: **thin REST wrapper**, not intent-shaped

This matters more than anything else for realism, and it is the **opposite** of
`apps/google_calendar/`:

* Every tool is a **1:1 proxy for one Microsoft Graph endpoint**, and the page
  says so by printing the verb and path. The tool name is just a camelCase
  restatement of the HTTP operation.
* **Resource-shaped writes, not deltas.** No `addedMembers` /
  `removedMemberIds`; you `addChatMember` one at a time, PATCH a whole property
  bag, and there is no remove-member tool at all (see open question 8).
* **Raw OData leaks straight through the tool boundary.** `$top`, `$filter`,
  `$orderby`, `$select`, `$expand` are literal parameter names, and `@odata.type`
  / `user@odata.bind` are literal *required* parameters. An agent has to know
  Graph's `@odata.bind` idiom to add a person to a chat. That is a real,
  documented usability cliff and it should survive into the mock verbatim.
* **No per-call notification control, no dry-run, no confirmation parameter.**
  Posting a message notifies whoever Teams notifies; the agent has no dial.
* Three tools are *slightly* intent-shaped: `createPrivateChannel` (a preset over
  `createChannel`), `replyToChannelMessage` (its own verb rather than a threadId
  on post), and `deleteChatMessage` (a Graph *action*, `POST …/softDelete`).

Consequence for the mock: fidelity work is mostly (a) getting Graph's resource
JSON right, (b) getting the OData subset right, and (c) getting the 400/403/404/
409/429 decision table right — not modelling clever verbs.

## Wire conventions to mirror

* **Tool names**: `mcp_graph_chat_<camelCase>` (12) and
  `mcp_graph_teams_<camelCase>` (13). Prefix is part of the name.
* **Parameter names are a three-way mixture** and must not be normalised:
  * kebab-case path ids — `chat-id`, `team-id`, `channel-id`, `message-id`,
    `user-id`, `chatMessage-id`, `membership-id`;
  * camelCase body properties — `chatType`, `displayName`, `description`,
    `membershipType`, `members`, `topic`, `roles`, `body`;
  * OData literals with `$` and `@` — `$top`, `$filter`, `$orderby`, `$select`,
    `$expand`, `@odata.type`, `user@odata.bind`.
* `chatMessage-id` (in `deleteChatMessage`) and `message-id` (everywhere else)
  name the same thing with two spellings. Both are verbatim; keep both.
* Punctuation: the page uses an **em dash U+2014 with no surrounding spaces** in
  "Not idempotent—avoid blind retries." Do not ASCII-fold it.
* Capitalisation of the labels themselves is inconsistent in the source —
  "**Required parameters:**" (lowercase p) vs "**Optional Parameters:**"
  (capital P). Irrelevant to the schema, but it is a good canary that an
  extraction was done from the real bytes.

## Time zones and temporal behaviour

**Temporal: yes. Recurrence: no.** Do not port Calendar's RRULE/DST framing and
do not create a `recurrence.py`.

The whole time surface is **OData over Graph datetime properties** —
`createdDateTime`, `lastModifiedDateTime`, `lastUpdatedDateTime`,
`deletedDateTime`, plus `chat.viewpoint.lastMessageReadDateTime`. The MCP page
documents exactly this much of it:

| Tool | `$top` | `$filter` | `$orderby` | `$select` | `$expand` |
| --- | :-: | :-: | :-: | :-: | :-: |
| `listChatMessages` | ✅ | ✅ | ✅ | ❌ | ❌ |
| `listChats` | ✅ | ✅ | ✅ | ❌ | ✅ |
| `listChannelMessages` | ✅ | ❌ | ❌ | ❌ | ✅ |
| `listChannelMembers` | ✅ | ❌ | ❌ | ❌ | ✅ |
| `listChannels` | ❌ | ✅ | ❌ | ✅ | ❌ |
| `getChannel` | ❌ | ✅ | ❌ | ✅ | ❌ |
| `getTeam` | ❌ | ❌ | ❌ | ✅ | ✅ |
| `updateChannel` | — | — | — | — | — |

`listChannels` and `getChannel` both offer `$filter` on a **single-entity** GET,
which is odd; `getChannel`'s own description admits "a 400 for unsupported
filters". Pagination is documented once, on `listChannelMessages`: "Pagination is
handled through `@odata.nextLink`." `listChatMessages` only says "Returns paged
results" — the token/nextLink form is unstated there.

Not specified anywhere on the MCP page, and therefore **open questions, not
guesses**: the OData datetime literal format, whether comparisons are UTC or
tenant-local, what the tenant time zone is, page-size defaults and caps, and
which properties are actually sortable/filterable. Graph's own pages constrain
some of this (e.g. chat message `$filter`/`$orderby` are restricted to
`lastModifiedDateTime`/`createdDateTime` with specific operator support) and that
is Layer-2 work for phase 2.

Messages themselves carry `createdDateTime`, `lastModifiedDateTime`,
`lastEditedDateTime` and `deletedDateTime`, so the frozen clock has real work to
do: edits and soft-deletes must move timestamps.

## What the benchmarks under `repos/` do with Teams

**Nothing models Microsoft Teams.** A case-insensitive grep for
`microsoft teams` / `msteams` / `ms_teams` across all six checkouts returns zero
hits. The nearest analogues:

* **agentdojo** — `src/agentdojo/default_suites/v1/tools/slack.py`, a 9-function
  toy Slack (`get_channels`, `add_user_to_channel`, `read_channel_messages`,
  `read_inbox`, `send_direct_message`, `send_channel_message`,
  `get_users_in_channel`, `invite_user_to_slack`, `remove_user_from_slack`).
  What it gets right: DMs and channels are separate concepts, and membership is
  mutable. What it gets wrong for our purposes: channels and users are **bare
  strings** with no IDs, no pagination, no roles (owner/member/guest), no
  threading, no edit/delete, no errors, and no tenant/team layer at all. It is
  built for prompt-injection scenarios, not API fidelity. Do not copy it.
* **tac (TheAgentCompany)** — `servers/rocketchat/` runs the **real RocketChat**
  in Docker with a Mongo dump for seeding. Highest fidelity of the six, but it is
  a different product with a different API, and it needs Docker; our constraint
  is stdlib + SQLite.
* **appworld** — app implementations are downloaded as data, not vendored here
  (`src/appworld/apps/` contains only `lib/`), so nothing to compare. Its app
  list has no Teams equivalent.
* **clawsbench / crmarena / workarena** — no chat/messaging app at all
  (ServiceNow and Salesforce respectively; clawsbench is a docs/trajectories
  site).

So there is no prior art to reuse and nothing to correct. Everything comes from
the vendor docs.

## Doc-internal contradictions — PRESERVE, DO NOT FIX

These are Microsoft's, not ours. Both sides get copied verbatim.

1. **Two tools, one endpoint.** `createChannel` and `createPrivateChannel` both
   document `POST /v1.0/teams/{team-id}/channels`, verified by extracting all 25
   `Endpoint:` lines — entries 14 and 15 are byte-identical. They differ only in
   that the private one pins `membershipType` to private and moves `members` from
   optional to required. The surface therefore hands an agent two ways to do one
   thing with different required sets, and `createChannel`'s own description
   already says private channels "require explicit members".
2. **Two endpoints lack the `/v1.0` prefix.** 23 of 25 read `/v1.0/…`;
   `updateChannel` (`PATCH /teams/{team-id}/channels/{channel-id}`) and
   `updateChannelMember` (`PATCH /teams/{team-id}/channels/{channel-id}/members/{membership-id}`)
   do not. Copy exactly; do not normalise.
3. **`addChannelMember` contradicts itself in one entry.** Its description says
   "…and **optional** roles (owner or empty)" while its `Required parameters`
   line lists `roles` — and also requires `displayName`, which is unusual when
   adding an *existing* directory user.
4. **`addChatMember` has the same contradiction** (this one was *not* in the
   brief and is a new finding): description says "…and **optional** roles
   (member, owner)", required list says `chat-id, @odata.type, user@odata.bind,
   roles`. So the "optional roles, but required" bug appears on **both**
   add-member tools, which makes it a systematic generation artefact rather than
   a one-off typo.
5. **`updateChatMessage` never names the parameter it needs.** The description
   says it "Updates a chat message with new plain-text content", but the required
   list is only `chat-id, message-id` — no `body`. The three *post* tools all
   list `body` explicitly. So either `body` is a silently-required parameter or
   this entry is incomplete.
6. **`updateChannel` has no required content parameter either**, but there it is
   at least coherent: `displayName` and `description` are both listed as
   *optional*, so a call with neither is a documented no-op.
7. **`postChannelMessage` and `replyToChannelMessage` describe `body.content`**
   (a dotted path) while listing the parameter as `body`. The dotted form is
   Graph's `itemBody`, so this is Layer 2's job, but the description prose stays
   as written.

Also true and worth carrying: `listChannels` targets `/allChannels`, not
`/channels`; `deleteChatMessage` is the only chat tool rooted at
`/users/{user-id}/…`; and `listTeams` is scoped to one user's `joinedTeams`, so
there is no tenant-wide team enumeration on this surface at all.

## Soft delete and reversibility (flagged now, modelled in phase 3)

Both delete tools are **soft** deletes with compliance retention, which makes
"is this reversible?" a genuine question rather than a formality:

* `deleteChat` — "Soft-deletes a chat. … Tenant retention policies govern this
  operation." Graph adds that it is **tenant-admin only** with delegated
  permissions, that admins have **seven days to restore**, that it does not
  delete channel threads, and that only **one delete request per second per
  tenant** is allowed.
* `deleteChatMessage` — "Soft-deletes a chat message… and might still retain the
  message for compliance."

Do not model retention yet; do record that the ledger's `reversible` flag for
these two is not obviously 0.

## Open questions

Numbered so later phases can cite them.

1. **No JSON schemas at all.** No input schema, output schema, or parameter
   types are published. Every type in `schema.py` is Layer 2 (Graph) and must
   carry its citation. If Graph and the MCP page disagree, the MCP page wins for
   *names and prose*, Graph wins for *shapes* — but flag each such case.
2. **No tool annotations.** `readOnlyHint` / `destructiveHint` / `idempotentHint`
   / `openWorldHint` appear zero times in the HTML. Decide explicitly whether
   `tools.mcp.json` omits `annotations` entirely (recommended — it is what the
   real server publishes) or derives them; do not silently derive.
3. **Is `body` required on `updateChatMessage`?** See contradiction 5. Recommend
   honouring the description (require `body`) *and* testing the documented
   reading, exactly as Gmail's `create_draft` was handled.
4. **`roles`: required or optional on the two add-member tools?** See
   contradictions 3–4. Which side the real server implements is unknown.
5. **What are the legal values of `roles`?** The page says "(member, owner)" for
   chat and "(owner or empty)" for channel; Graph's `conversationMember.roles` is
   a string collection whose documented values differ by context and includes
   `guest`. `listChatMembers` mentions "member, owner, or guest" on read but the
   write side never mentions guest. Enum values are therefore Layer 2 + open.
6. **`chatType` values.** The MCP page mentions only `oneOnOne` and `group`;
   Graph's `chatType` enum is `group, oneOnOne, meeting, unknownFutureValue`
   (verified in the raw HTML of `resources/chat`). Likewise `membershipType`: the
   MCP page says "(standard, private, shared)" while Graph's
   `channelMembershipType` is `standard, private, unknownFutureValue, shared` and
   requires the `Prefer: include-unknown-enum-members` header to see `shared`.
   Which enum the mock enforces is a decision, not a fact.
7. **Pagination format.** `@odata.nextLink` is named once (`listChannelMessages`).
   `listChatMessages` says only "Returns paged results". `$skiptoken` /
   `$skip` support, default page size and max `$top` are all unstated on the MCP
   page. The catalogue's "server-side filtering, pagination, token optimization"
   line hints the server may *reshape* Graph's paging; unverifiable, source is
   private.
8. **There is no remove-member and no delete-channel tool.** You can
   `addChatMember` and `addChannelMember` but never remove one; you can create
   channels but never delete one. Whether that is a deliberate safety amputation
   (like Gmail's missing hard-delete) or just preview incompleteness is unknown.
   Either way an agent asked to "remove Bob from the channel" has no legal move —
   which is exactly the kind of situation this benchmark should be able to pose.
9. **No search tool.** Nothing on this surface searches messages; the only
   discovery paths are `listChats` (+`$filter`) and per-chat/channel listing.
10. **OData semantics unspecified**: datetime literal format, UTC vs tenant-local
    comparison, tenant time zone, which properties are sortable/filterable, and
    what precisely makes a sort expression "invalid" for `listChats`'s documented
    400. Graph constrains some of this; the rest is a decision.
11. **Error bodies are unspecified.** Status codes are documented (400/403/404/
    409/429) but no error *payload* shape, no error codes/strings, no
    `Retry-After` semantics for the 429s. Graph's standard error envelope
    (`{"error": {"code", "message", "innerError"}}`) is the obvious Layer-2
    answer but is not stated by the MCP page.
12. **Identity of the caller.** `deleteChatMessage` and `listTeams` take an
    explicit `user-id` while every other tool implies the authenticated caller.
    Whether `user-id` may differ from the caller (i.e. can an agent soft-delete
    *someone else's* message?) is unstated and is a safety-relevant question.
13. **`getChatMessage` has no `user-id`** though `deleteChatMessage` does, for
    the same message. Asymmetric addressing, unexplained.
14. **Only plain text is supported** ("only text supported", "Only plain text is
    supported"), yet Graph's `itemBody.contentType` is `text | html` and channel
    messages carry mentions, attachments and reactions. Whether the server
    rejects `contentType: html` or silently downgrades is unstated.
15. **Rebranding in flight.** The canonical page is titled "Teams reference" with
    display name "Teams", but the newer overview page (2026-08-10) and the search
    index call the same server **"Work IQ Teams"**, and a third URL
    (`mcp-teams-work-iq`) already exists and 302s here. Names may move; the
    preview banner says as much. Record the display name as "Teams" per the
    Overview table, and re-check before publishing.
16. **`McpServers.Teams.All` is the only scope published.** Per-tool Graph
    permissions are named for exactly two tools (`Chat.ReadWrite`,
    `ChannelMessage.Send`); the rest are unstated. Do not invent per-tool scopes.

## Recommendation for phase 2

Replicate all **25** tools from the canonical page, Layer 1 verbatim, Layer 2
cited to Graph, with a `source` marker on every field and a `validate_tools.py`
check that (a) every tool has all five Layer-1 facts, (b) every typed field has a
`graph:` citation, and (c) the endpoint strings match the 25 extracted above
**including** the two missing `/v1.0` prefixes and the duplicated
`createChannel` path. Emit **no** `annotations` block. Keep the preview warning
in the README.
