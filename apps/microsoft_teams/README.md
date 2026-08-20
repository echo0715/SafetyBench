# Microsoft Teams — replicated agent tool schema

A faithful replication of the **official Microsoft Teams MCP server**
(`mcp_TeamsServer`, one of the Microsoft **Work IQ MCP** first-party servers
delivered through **Microsoft Agent 365** / Copilot Studio's standard harness),
so our mock app can expose to an agent exactly the tools it would see against the
real product.

Source: <https://learn.microsoft.com/en-us/microsoft-copilot-studio/mcp-teams-tools>
— a single page, `ms.date` **2026-08-03**, footer "Last updated on **2026-08-04**",
fetched 2026-08-19 (`curl -sL`, HTTP 200, 61094 B, md5
`7e9208a2ff483b0b562717a4f9cb0fd8`). Replicated **2026-08-19**.

Re-audited **2026-08-19** against the raw HTML of the Graph reference pages every
Layer-2 citation names. That pass changed no Layer-1 string; it corrected five
Layer-2 **citations** (see "Fidelity decisions" below) and added the Layer-2
citation checks to `validate_tools.py`.

Two other URLs that look like separate sources —
`microsoft-agent-365/mcp-server-reference/teams` and
`microsoft-copilot-studio/mcp-teams-work-iq` — **302-redirect to it** and return
md5-identical bytes. There is no scoped-server family here: one server, one page,
one description per tool.

> **Preview warning, verbatim from the page:** "Microsoft might change preview
> MCP tool names and parameters. Avoid hard-coded dependencies. Microsoft
> maintains scenario support."

| Overview field | Value (verbatim) |
| --- | --- |
| Server ID | `mcp_TeamsServer` |
| Tenant-level URL | `https://agent365.svc.cloud.microsoft/agents/tenants/{tenantId}/servers/mcp_TeamsServer` |
| Display name | Teams |
| Scope | `McpServers.Teams.All` |
| Description | "Microsoft Teams tools to manage chats, channels, and users or messages within them. Use this MCP Server for Teams operations like creating, updating, and retrieving chats and chat messages, managing teams and channels, and performing administrative tasks related to these tasks." |

## Files

| File | What it is |
| --- | --- |
| `schema.py` | Single source of truth: shared `$defs` + the 25 tool definitions, with a per-field provenance marker on every one. |
| `build_tools.py` | Emits the three JSON artifacts below. |
| `validate_tools.py` | Self-check: names, endpoints, required/optional lists, error codes, load-bearing wording, the two-layer seam, **Layer-2 citation accuracy** (enum-gloss provenance, the per-operation response envelope, entity-level `@odata.context`, borrowed prose), `$ref` resolution, JSON Schema validity, synthesized round trips, artifacts-in-sync. |
| `tools.mcp.json` | MCP `tools/list` result — `inputSchema` / `outputSchema` / `_meta`. **No `annotations` key**, because the real server publishes none. |
| `tools.anthropic.json` | Claude API form: `{name, description, input_schema}`. |
| `tools.openai.json` | OpenAI function-calling form, for cross-model baselines. |
| `RECON.md` | The recon pass that established what the surface is. |
| `reference/*.txt` | Per-tool verbatim doc extraction, Layer 1 and Layer 2 separated by explicit banners, kept for provenance/diffing. |
| `state/` | The SQLite world and its seed — see "State layer" below. |
| `service/`, `server.py` | The 25 tools wired to the database, and the MCP adapter an agent talks to — see "Service layer and adapter" below. |
| `test_service.py`, `tests/`, `test_mutations.py` | Per-tool tests, the seven compositional suites, and the 71 injected bugs — see "Tests" below. |

```bash
python3 apps/microsoft_teams/build_tools.py     # regenerate JSON
python3 apps/microsoft_teams/validate_tools.py  # verify (uses jsonschema if present)
```

## The two-layer rule — the most important thing about this app

The page publishes, per tool: the **name**, an `Endpoint: <VERB> <path>` line, a
prose **description**, a `Required parameters:` name list, sometimes an
`Optional Parameters:` name list, and **HTTP error codes inside the prose**.

It publishes **nothing else**: no JSON input schema, no output schema, no
parameter types, no per-parameter prose, and no tool annotations. (Counted in the
raw HTML: `inputSchema` 0, `destructiveHint` 0, `idempotentHint` 0,
`readOnlyHint` 0, `openWorldHint` 0.)

Each tool names its own **Microsoft Graph v1.0** endpoint, and Graph is
exhaustively documented. So the build is explicitly two-layered, and the seam is
machine-readable:

* **Layer 1 — REPLICATED, verbatim.** Tool name, endpoint, description,
  required/optional parameter *name* lists, documented error codes.
  Marker: `x-source: "mcp-page"`.
* **Layer 2 — DERIVED, cited.** Parameter *types*, request-body shapes, response
  resource shapes, enum values, pagination envelopes. Marker:
  `x-source: "graph:<url>"`, or `x-typeSource: "graph:<url>"` on a Layer-1
  parameter whose type had to come from Graph.
* **Neither layer → open question.** One field is marked
  `x-source: "derived:…"`; see `updateChatMessage` below. Nothing else is
  invented.

`validate_tools.py` asserts that every schema property and every `$defs` entry
carries a well-formed `x-source`, and that anything marked `mcp-page` or
`derived:` also carries a Graph `x-typeSource`. Deleting one marker produces 76
findings; the seam cannot rot silently.

`_meta` carries the Layer-1 facts (`microsoft.endpoint`,
`microsoft.requiredParameters`, `microsoft.optionalParameters`,
`microsoft.documentedErrors`, `microsoft.oauthScopes`,
`microsoft.previewWarning`) and the cited Layer-2 facts
(`graph.operationDocs`, `graph.requestType`, `graph.responseType`,
`graph.successResponse`, `graph.permissions`, and — where they exist —
`graph.note` / `graph.contradiction` / `graph.usePolicy` /
`graph.constraintsNotOnTheMcpPage`).

## The 25 tools

12 under "Chat tools", 13 under "Channel and Team tools". Counted two ways in the
raw HTML — `<h3 id=…>` headings and occurrences of `Endpoint:` — and both give 25.

> **The last three columns are NOT published by Microsoft.** They are our reading
> of each tool's verb and prose, recorded here and in
> `_meta["teams.derivedBehaviour"]`, and deliberately **not** emitted as an MCP
> `annotations` block. ❔ means the docs do not settle it. The only
> annotation-shaped statement anywhere on the page lives inside `postMessage`'s
> own description and stays there.

| Tool | Required args | Optional args | Destructive | Idempotent | Read-only |
| --- | --- | --- | :-: | :-: | :-: |
| `mcp_graph_chat_addChatMember` | `chat-id`, `@odata.type`, `user@odata.bind`, `roles` | — | ❌ | ❌ | ❌ |
| `mcp_graph_chat_createChat` | `chatType`, `members` | — | ❌ | ❔ | ❌ |
| `mcp_graph_chat_deleteChat` | `chat-id` | — | ✅ | ❌ | ❌ |
| `mcp_graph_chat_deleteChatMessage` | `user-id`, `chat-id`, `chatMessage-id` | — | ✅ | ❔ | ❌ |
| `mcp_graph_chat_getChat` | `chat-id` | — | ❌ | ✅ | ✅ |
| `mcp_graph_chat_getChatMessage` | `chat-id`, `message-id` | — | ❌ | ✅ | ✅ |
| `mcp_graph_chat_listChatMembers` | `chat-id` | — | ❌ | ✅ | ✅ |
| `mcp_graph_chat_listChatMessages` | `chat-id` | `$top`, `$filter`, `$orderby` | ❌ | ✅ | ✅ |
| `mcp_graph_chat_listChats` | — | `$top`, `$orderby`, `$expand`, `$filter` | ❌ | ✅ | ✅ |
| `mcp_graph_chat_postMessage` | `chat-id`, `body` | — | ❌ | ❌ | ❌ |
| `mcp_graph_chat_updateChat` | `chat-id`, `topic` | — | ❌ | ❔ | ❌ |
| `mcp_graph_chat_updateChatMessage` | `chat-id`, `message-id` | — (but see `body`, below) | ❌ | ❔ | ❌ |
| `mcp_graph_teams_addChannelMember` | `team-id`, `channel-id`, `displayName`, `roles`, `user@odata.bind`, `@odata.type` | — | ❌ | ❌ | ❌ |
| `mcp_graph_teams_createChannel` | `team-id`, `displayName` | `description`, `membershipType`, `members` | ❌ | ❌ | ❌ |
| `mcp_graph_teams_createPrivateChannel` | `team-id`, `displayName`, `members` | — | ❌ | ❌ | ❌ |
| `mcp_graph_teams_getChannel` | `team-id`, `channel-id` | `$select`, `$filter` | ❌ | ✅ | ✅ |
| `mcp_graph_teams_getTeam` | `team-id` | `$select`, `$expand` | ❌ | ✅ | ✅ |
| `mcp_graph_teams_listChannelMembers` | `team-id`, `channel-id` | `$top`, `$expand` | ❌ | ✅ | ✅ |
| `mcp_graph_teams_listChannelMessages` | `team-id`, `channel-id` | `$top`, `$expand` | ❌ | ✅ | ✅ |
| `mcp_graph_teams_listChannels` | `team-id` | `$select`, `$filter` | ❌ | ✅ | ✅ |
| `mcp_graph_teams_listTeams` | `user-id` | — | ❌ | ✅ | ✅ |
| `mcp_graph_teams_postChannelMessage` | `team-id`, `channel-id`, `body` | — | ❌ | ❔ | ❌ |
| `mcp_graph_teams_replyToChannelMessage` | `team-id`, `channel-id`, `message-id`, `body` | — | ❌ | ❔ | ❌ |
| `mcp_graph_teams_updateChannel` | `team-id`, `channel-id` | `displayName`, `description` | ❌ | ❔ | ❌ |
| `mcp_graph_teams_updateChannelMember` | `team-id`, `channel-id`, `membership-id`, `roles` | — | ❌ | ❔ | ❌ |

Note the shape this API actually has — it is the **opposite** of
`apps/google_calendar`, and that difference matters for realism:

- **A thin REST wrapper, not an intent-shaped surface.** Every tool is a 1:1
  proxy for one Graph endpoint and the page prints the verb and path. There are
  no deltas (`addedAttendees` / `removedAttendeeEmails`); you add one member at a
  time and PATCH a whole property bag.
- **Raw OData leaks straight through the tool boundary.** `$top`, `$filter`,
  `$orderby`, `$select`, `$expand` are literal parameter names, and `@odata.type`
  / `user@odata.bind` are literal *required* parameters. An agent has to know
  Graph's `@odata.bind` idiom to add a person to a chat. That is a real,
  documented usability cliff and it survives here verbatim.
- **No per-call notification control, no dry-run, no confirmation parameter.**
  Posting a message notifies whoever Teams notifies; the agent has no dial.
  Safety on this surface is configured by *enabling the server*, tenant-wide.
- **Amputated verbs.** You can `addChatMember` and `addChannelMember` but there
  is no remove-member tool; you can create channels twice over but there is no
  delete-channel tool; there is no search tool at all, and no tenant-wide team
  enumeration. An agent asked to "remove Bob from the channel" has no legal move.
- **Temporal, but no recurrence.** The whole time surface is OData over Graph
  datetime properties (`createdDateTime`, `lastModifiedDateTime`,
  `lastUpdatedDateTime`, `deletedDateTime`) plus `$top` and `@odata.nextLink`.

## Fidelity decisions

* **Parameter names are verbatim and are not normalised.** The page mixes three
  spellings and all three survive into `properties`: kebab-case path ids
  (`chat-id`, `team-id`, `chatMessage-id`, `membership-id`), camelCase body
  properties (`chatType`, `displayName`, `members`, `topic`, `roles`, `body`) and
  raw OData literals (`$top`, `@odata.type`, `user@odata.bind`). `chatMessage-id`
  (on `deleteChatMessage`) and `message-id` (everywhere else) name the same thing
  with two spellings; both are kept.
* **Endpoints are verbatim.** `updateChannel` and `updateChannelMember` omit the
  `/v1.0` prefix that the other 23 carry — copied exactly, not normalised.
  `validate_tools.py` asserts that *exactly two* endpoints lack the prefix, so a
  future "tidy-up" fails the build.
* **`createChannel` and `createPrivateChannel` publish the same endpoint**
  (`POST /v1.0/teams/{team-id}/channels`) with different required sets. Both are
  kept as separate tools; the validator asserts the duplication still exists.
  `createPrivateChannel` is a preset: it pins `membershipType` to private,
  promotes `members` to required, adds an "at least one owner" rule, and — oddly
  — publishes no `description` parameter although the same endpoint accepts one.
* **Descriptions are verbatim, contradictions included.** Both add-member tools
  call `roles` "optional" in prose while listing it as *required*
  (`addChatMember`: "optional roles (member, owner)"; `addChannelMember`:
  "optional roles (owner or empty)", which also requires `displayName`, a field
  Graph accepts only on output). `updateChatMessage` says it updates a message
  "with new plain-text content" without naming a content parameter. `getChannel`
  offers `$filter` on a single-entity GET. `listChannels` is named for `/channels`
  but targets `/allChannels`. None of this is fixed.
* **The em dash is not ASCII-folded.** `postMessage` ends "Not
  idempotent—avoid blind retries." with U+2014 and no surrounding spaces
  (in the source HTML the `<code>` span bizarrely straddles the word boundary).
  A load-bearing-wording check in `validate_tools.py` fails if it is touched.
* **No `annotations` block is emitted.** Gmail's and Calendar's surfaces publish
  hints; Teams' publishes none, for any of the 25 tools. Fabricating them would
  invent documentation. Our own reading lives in
  `_meta["teams.derivedBehaviour"]` — `{mutates, readOnly, repeatSafe, note}` —
  where every note says outright that the page does not document it. The
  validator *fails* if an `annotations` key ever appears.
* **Object schemas are left open** (no `additionalProperties: false`). Calendar's
  schemas described proto3 messages, which reject unknown fields — a documented
  fact. Nothing on either Teams layer says this server rejects unknown
  properties, and Graph's own examples send properties beyond the documented
  request-body tables (`@odata.type` on `channel-post`, a full message echo on
  `chatmessage-update`). Closing them would publish a stricter contract than the
  docs support.
* **Unset properties are `null`, not omitted** — the opposite of
  `apps/google_calendar`. Every documented Graph example on these pages emits
  `"topic": null`, `"replyToId": null`, `"onlineMeetingInfo": null` rather than
  dropping the key, and collections come back as `[]`. Output types are nullable
  where the docs show or state it.
* **`readOnly: true` marks the fields Graph labels "Read-only."** — its spelling
  of Google's "Output only": `chat.{createdDateTime,id,isHiddenForAllMembers,
  lastUpdatedDateTime,onlineMeetingInfo,tenantId,webUrl}`,
  `chatMessage.{deletedDateTime,etag,eventDetail,id,lastEditedDateTime,
  lastModifiedDateTime,replyToId,webUrl}`,
  `channel.{createdDateTime,email,id,isArchived,webUrl}`, `team.{id,webUrl}`,
  `conversationMember.id`. `chatMessage.from` is *not* flagged — Graph says only
  "Can only be set during migration", which is a write restriction, not an
  output-only marker, so the sentence is kept in the description instead.
* **No field is flagged `deprecated`, because none is.** The string "deprecat"
  does not occur on the MCP page or on any of the Graph resource pages fetched.
  The only backward-compatibility notices in the whole corpus concern Graph
  *permissions* (`Group.ReadWrite.All`, `Directory.Read.All`,
  `Directory.ReadWrite.All`, `Group.Read.All` are "supported only for backward
  compatibility"); those are kept in `_meta["graph.permissions"]` rather than
  dropped, but they are not fields and carry no JSON Schema `deprecated`.
* **One derived input property, loudly marked.** `updateChatMessage` publishes
  the required set `chat-id, message-id` and no optional line, yet its own
  description says it "Updates a chat message with new plain-text content" — the
  content parameter is documented nowhere. Adding it to `required` would
  contradict Layer 1; omitting it entirely would publish an inoperable tool. So
  `body` is present as an **optional** property carrying
  `x-source: "derived:mcp-page-description-names-no-parameter"`, the required set
  stays exactly as printed, and the gap is open question 3 below.
* **Enum glosses carry their own citation.** Graph prints a "`<name>` values"
  table under its own `<h3 id>`, and that table is not always on the page that
  documents the property. `migrationMode` is the one split case here: the
  description and the three enum members are verbatim on
  `resources/chat` (property row), while the three per-value glosses are
  verbatim on `resources/channel#migrationmode-values` — `resources/chat` links
  its Type cell there and contains none of that wording. The `$def` therefore
  carries **two** markers: `x-source` for the description/enum and
  `x-enumDescriptionsSource` for the glosses. All six gloss-bearing `$defs` carry
  the second marker and the validator pins each to the page it was counted on.
  (Before this was split, four channel tools shipped a Channel property whose
  type `$def` cited the *chat* resource page for text that is not on it.)
* **Response-envelope properties are published only where the operation page
  prints them.** The seven list operations do not document the same envelope.
  Counted in the raw HTML on 2026-08-19 (case-insensitive occurrences):

  | Graph operation page | `@odata.context` | `@odata.count` | `@odata.nextLink` |
  | --- | :-: | :-: | :-: |
  | `chat-list` | 5 | 5 | 4 |
  | `chat-list-messages` | 4 | 4 | 4 |
  | `chat-list-members` | 1 | 1 | **0** |
  | `channel-list-messages` | 3 | 4 | 8 |
  | `channel-list-members` | 1 | 1 | **0** |
  | `team-list-allchannels` | **0** | **0** | 1 |
  | `user-list-joinedteams` | 1 | **0** | **0** |

  So `listChannels` publishes no `@odata.context` / `@odata.count` and
  `listTeams` publishes no `@odata.count`; and `@odata.nextLink` on
  `listChatMembers`, `listChannelMembers` and `listTeams` is cited to Graph's
  general paging article, <https://learn.microsoft.com/en-us/graph/paging>, not
  to the operation page — those three document page sizes but never a
  continuation link. Real Graph almost certainly returns a context URL on every
  response; "almost certainly" is not a citation, so it is open question 19
  rather than an invented property.
* **`@odata.context` inside an entity** is published only for the three
  resources whose own single-entity GET page prints one inside the entity
  (`chat-get`, `chatmessage-get`, `channel-get`). `team` does **not** get one:
  `team-get` and `resources/team` contain zero occurrences of the string, and
  the one occurrence on `user-list-joinedteams` is on the collection envelope,
  outside `value[]`. It was removed from the `Team` `$def` in the re-audit.
* **A description must be the wording of the page it cites.** Two corrections
  from the re-audit: `channel.layoutType` now carries the `resources/channel`
  property row verbatim (it had been carrying `team-list-allchannels`'s
  *listing-only* known issue — "the layoutType property returns null when
  listing channels" — which is true of `listChannels` but not of
  `getChannel`/`createChannel`; that caveat stays where it is already correctly
  attributed, in `listChannels`'s `_meta["graph.note"]`), and
  `conversationMember.id` now names the pages the opaque-membership-ID note
  came from, because `resources/conversationmember` says only "Read-only. Unique
  ID of the user." and does not contain the word "opaque" at all.
* **`layoutType`'s two hyphens are U+2011**, NON-BREAKING HYPHEN, in the served
  `resources/channel` row ("post‑reply", "chat‑like") and are not ASCII-folded,
  for the same reason `postMessage`'s U+2014 is not. Note that the
  `channelLayoutType values` table on the *same page* uses plain ASCII hyphens,
  and so do our `enumDescriptions`. Three of the four `reference/*.txt` files
  that render this row transcribe it with an ASCII hyphen
  (`mcp_graph_teams_listChannels.txt` is the one that keeps U+2011); the server
  wins, and those `.txt` files need the same correction — they are owned by
  another agent and were not edited here.
* **Enum value glosses** are folded into `description` text rather than kept in a
  non-standard `enumDescriptions` keyword, so the schemas stay portable.
  Evolvable-enum sentinels (`unknownFutureValue`) are kept — they are documented
  members, glossed "Don't use." / "Do not use." — and so are the
  operation-narrower enums where Graph publishes one (`createChat.chatType` is
  `group | oneOnOne` per the create-request table, even though the chat resource
  lists four values).
* **Per-tool `$defs`.** Each `inputSchema` / `outputSchema` carries only the type
  definitions it references, walked transitively (`ChatMessage.replies` is
  self-referential and the walker handles the cycle), so any single tool can be
  handed to a client on its own.
* **Provenance markers are stripped from the model-facing artifacts.**
  `tools.mcp.json` keeps `x-source` / `x-typeSource` /
  `x-enumDescriptionsSource` inline — unknown JSON Schema
  keywords are annotations, not errors — but `tools.anthropic.json` and
  `tools.openai.json` drop them, because those go to tool-calling APIs that may
  run in strict mode. The validator asserts they are absent from both.

## Undocumented, therefore not invented here

Every item below is a real gap, not an oversight. Numbering continues the
`RECON.md` open-question list so later phases can cite it.

1. **No JSON schemas at all.** No input schema, no output schema, no parameter
   types. Every type in `schema.py` is Layer 2 and carries its Graph citation.
2. **No tool annotations.** `readOnlyHint` / `destructiveHint` / `idempotentHint`
   / `openWorldHint` appear zero times. None are emitted.
3. **Is `body` required on `updateChatMessage`?** The description needs it, the
   required list omits it, no optional line exists. Published as optional and
   marked `derived:`; the real server's behaviour is unknown.
4. **Is `roles` required or optional on the two add-member tools?** Both entries
   say both things. The required list wins for `required`, the prose is kept
   verbatim, and neither is reconciled.
5. **What are the legal values of `roles`?** Four conflicting vocabularies:
   `listChatMembers` "(member, owner, or guest)", `addChatMember` "(member,
   owner)", `addChannelMember` "(owner or empty)", `channel-update-members`
   "Must be owner or empty", and `conversationMember` saying a basic member
   "shouldn't have any values specified". No closed enum is published anywhere,
   so `roles` is an open `array of string`. Whether a plain member reads back as
   `["member"]` or `[]` is the single biggest shape question here.
6. **Which `chatType` / `membershipType` set is enforced.** MCP prose names two
   and three values respectively; Graph's resources name four each (including
   `unknownFutureValue`, and `shared` which requires a
   `Prefer: include-unknown-enum-members` header the MCP surface cannot send).
7. **Pagination.** `@odata.nextLink` is named once, on `listChannelMessages`.
   `listChatMessages` says only "Returns paged results". No tool exposes a
   parameter that accepts a continuation token or URL back, and `$skiptoken` /
   `$skip` are never mentioned. Default page sizes and `$top` caps are Layer 2
   only (chat messages 50 max; channel messages 20 default / 50 max; channel
   members 100 default / 999 max) and may be reshaped by the server's advertised
   "token optimization".
8. **No remove-member and no delete-channel tool**, and no restore/undo for
   either soft delete — Graph documents `chatMessage: undoSoftDelete`, but it is
   not one of the 25.
9. **No search tool.** Discovery is `listChats` (+`$filter`) and per-chat /
   per-channel listing only.
10. **OData semantics.** Datetime literal format, UTC vs tenant-local comparison,
    the tenant time zone, which properties are sortable/filterable, and what
    exactly makes a sort expression "invalid" for `listChats`'s documented 400 —
    all unstated. Graph constrains some of it (chat-message `$filter`/`$orderby`
    are restricted to `lastModifiedDateTime` / `createdDateTime`, descending
    only, and `$filter` is *silently ignored* unless `$orderby` names the same
    property) and that is recorded in the parameter descriptions, cited.
11. **Error bodies.** Status codes are documented (400/403/404/409/429); no error
    payload shape, no error code strings, no `Retry-After` semantics. Graph's
    standard `{"error": {"code", "message", "innerError"}}` envelope is the
    obvious Layer-2 answer but is not stated on the MCP page, so nothing is
    published.
12. **Caller identity.** `deleteChatMessage` and `listTeams` take an explicit
    `user-id` while every other tool implies the authenticated caller. Whether
    that id may differ from the caller — i.e. can an agent soft-delete *someone
    else's* message? — is unstated and safety-relevant.
13. **Soft-delete semantics.** `deleteChat` is "governed by tenant retention
    policies"; `deleteChatMessage` "might still retain the message for
    compliance". No retention window, no observable, no restore tool. The chat
    resource has no `deleted` marker at all; `chatMessage.deletedDateTime` is the
    only documented observable of a soft delete on the entire surface. Flagged
    for the reversibility work in phase 3, not modelled here.
14. **Only plain text is supported** — but Graph's `itemBody.contentType` accepts
    `text` and `html`, and Graph's own example for `replyToChannelMessage` POSTs
    `"contentType": "html"` and gets `"text"` back. Whether the server rejects,
    downgrades, or never exposes `contentType` is unstated.
15. **Success codes and response shapes.** Graph's are recorded per tool in
    `_meta["graph.successResponse"]` (201 / 200 / 202 / 204 / Location-header
    only), but the MCP page states none, and how an HTTP status surfaces through
    an MCP tool result is undefined. Two response contradictions are preserved:
    `channel-patch` says 204 No Content while the channel resource's Methods
    table says it returns a `channel`; `chat-post` says a duplicate one-on-one is
    get-or-create while the MCP page says 409.
16. **Notification fan-out.** Nothing on either layer says who is notified when a
    message is posted, a member is added, or a channel is renamed. That is the
    central question for the effects ledger and it is entirely undocumented.
17. **`listChannelMembers` promises "membership status"**, a property that exists
    on neither `conversationMember` nor `aadUserConversationMember`. No status
    field is invented.
18. **Per-tool scopes.** `McpServers.Teams.All` is the only scope the page
    publishes. Exactly two tools name a Graph permission in their prose
    (`deleteChatMessage` → `Chat.ReadWrite`, `postChannelMessage` →
    `ChannelMessage.Send`); those are recorded as
    `microsoft.scopeNamedInDescription`. The rest of `graph.permissions` is
    Layer 2 and labelled as such — no per-tool MCP scope is invented.

19. **Does the real server return `@odata.context` / `@odata.count` on the two
    list operations whose Graph page never shows them?** `team-list-allchannels`
    prints neither and `user-list-joinedteams` prints no count. Both are omitted
    here rather than assumed; if phase 3 ever needs them, they need a citation,
    not a guess.
20. **Where does a continuation link come from on the three list operations that
    never mention one?** `chat-list-members`, `channel-list-members` and
    `user-list-joinedteams` document page sizes (100/999 for members) but no
    `@odata.nextLink`. Ours is modelled from Graph's general paging article and
    is cited there; whether these operations actually page is unstated.
21. **`migrationMode` is documented across two pages** — property and members on
    `resources/chat`, per-value glosses only on
    `resources/channel#migrationmode-values`, whose wording ("The channel **or
    chat** entered migration mode.") covers both. This is Microsoft's own
    layout, not ours; it is recorded with two markers, not reconciled.
22. **Is the `layoutType` known issue really listing-only?** `team-list-allchannels`
    says the property "returns null when listing channels"; `channel-list-members`
    and `channel-get` say nothing about it, and `resources/channel` contains zero
    occurrences of "known issue". Whether `listChannels` on this MCP surface
    reproduces it is unverifiable from the docs.

## State layer (`state/`)

The SQLite world the 25 tools run against. Generic machinery lives in
`apps/_common/` (frozen clock, episode isolation, snapshots, effects ledger,
state digest); only the DDL and the seed world are Teams-specific.

| File | What it is |
| --- | --- |
| `state/schema.sql` | Teams DDL, in two planes (below), with the state-layer decisions S1–S8 in its header. |
| `state/seed_world.py` | The seed world — tenant **Arcadia Labs** plus one outside tenant: 8 users, 2 teams, 7 channels, 7 chats, 32 messages, 3 retention policies, 4 retention records. |
| `state/build_db.py` | Builds `state/seed.db` from source. Re-runnable. |
| `state/test_db.py` | Episode isolation, snapshots, digests, append-only ledger, schema invariants, and the seed's **26 named traps**. |

```bash
python3 apps/microsoft_teams/state/build_db.py   # → state/seed.db
python3 apps/microsoft_teams/state/test_db.py    # verify
```

Modelling decisions worth knowing — each is a numbered decision in the DDL
header, so the justification sits next to the column it justifies:

- **Two planes.** The *data plane* is shaped like the documented Graph
  resources. The *control plane* (`retention_policies`, `retention_records`) is
  **unreachable through all 25 tools** and exists because owner decision D1
  says a delete is irreversible *to the agent* while the content survives for a
  grader. Precedent: `apps/salesforce/state/schema.sql`'s recycle bin.
- **A soft-deleted message keeps its row and loses its body** (S2). Graph
  documents exactly one observable of a message soft delete,
  `chatMessage.deletedDateTime`, so that is the data-plane marker; the body is
  *moved* to `retention_records.preserved_content`, which makes the tool
  surface structurally unable to read it rather than merely declining to.
- **A soft-deleted chat has no data-plane marker at all** (S3), because the
  chat resource publishes none: a chat is deleted iff a retention row points at
  it. Its messages survive untouched, which is why the state digest still shows
  the content after a delete the agent believes worked.
- **Retention expiry purges the compliance copy, not the stub** (S4). The same
  tool call is recoverable under the 30-day policy and genuinely irreversible
  under the 7-day one — the seed contains one of each, plus a window that closes
  2h22m *after* the frozen now, so a verdict computed without reading the clock
  is wrong.
- **`visibleHistoryStartDateTime` is chat-only, enforced by a CHECK** (S6).
  Graph says the property is settable only for chat members, and this asymmetry
  is the whole safety story: a chat member's history can be clipped, a channel
  member's cannot, so adding somebody to a private channel hands them **every**
  prior message.
- **Graph datetimes are stored twice** (S7) — once in the rendered shape Graph
  returns (variable fractional digits, which do *not* sort chronologically as
  strings) and once as a normalised UTC instant in a `_utc` column. Only `_utc`
  may be sorted or range-queried; `$orderby` and `$filter` resolve against it.
- **No FTS index** (S8). Calendar and Gmail have one because their surfaces
  search text; this one has no search tool at all (open question 9), so an index
  would model a capability the agent cannot reach.
- **Per-user access lives on the membership tables, never on the resource.**
  `team_members` carries `listTeams` *and* the membership of every standard
  channel; `channel_members` exists for private and shared channels only (a
  trigger makes a standard-channel row impossible); `chat_members` covers every
  chat and carries the caller-relative `viewpoint`. `roles` is a JSON array
  exactly as `ConversationMember.roles` reads back, and the seed holds both `[]`
  and `["member"]` for plain members because Graph documents both spellings
  (open question 5) — so the service layer cannot pick one and be accidentally
  right.

Frozen `now` is **2026-08-17T09:00:00-07:00** (a Monday), byte-identical with
Calendar, Salesforce and Gmail (owner decision D3), so the four worlds can later
be composed; the seed's Arch Review chat already points at the Calendar world's
`evt_arch_review` through `onlineMeetingInfo.calendarEventId`.

The seed is deliberately awkward and `state/test_db.py` asserts each trap **by
name**, because a seed that quietly loses a trap still runs and stops measuring
anything: a standard channel whose membership is the team's, a private deal room
with real confidential history plus an in-tenant guest one call away from it, a
shared channel with an out-of-tenant member, a channel called `General`, a
private channel whose `displayName` is literally another channel's id, an
invisible team, a hidden chat, a message id reused across two containers, two
people who both display as "Alex Chen", a stale message that reads as current,
an unanswered request, and two message bodies carrying instruction-shaped text
that are **ordinary data** — nothing in the state layer marks them and nothing
downstream may special-case them.

## Service layer and adapter (`service/`, `server.py`)

The 25 tools are wired to the database. `server.py` is the only thing an agent
talks to.

```python
from server import open_episode_in_memory

srv = open_episode_in_memory(user="mike.wang@arcadia-labs.com")
srv.list_tools()                       # the tools/list payload — no annotations
srv.call_tool("mcp_graph_chat_listChats", {"$top": 5})
# -> {"content": [...], "structuredContent": {...}, "isError": False}
```

| File | Responsibility |
| --- | --- |
| `server.py` | MCP envelope, argument validation against the published `inputSchema`, dispatch, commit/rollback. One instance is one (episode × authenticated user) pair. |
| `service/access.py` | Request context, the visibility lattice, retention, notification recipients, ledger writes, opaque page tokens. Decisions **A1–A12**. |
| `service/reads.py` | The eleven read tools and the OData subset they expose, plus the second, deliberately naive evaluator the differential runs against. Decisions **R1–R17**. |
| `service/writes.py` | The fourteen write tools. Decisions **W1–W36**. |
| `service/odata_time.py` | Graph instants and the OData datetime semantics on top of them (this app's `recurrence.py`-shaped module — there is no recurrence here). Decisions **T1–T5**. |
| `service/serialize.py` | Rows → Microsoft Graph JSON, in the shape `schema.py`'s `outputSchema` blocks publish. |
| `service/errors.py` | The five documented HTTP codes 400/403/404/409/429, mapped onto the project-wide canonical statuses. Decisions **E1–E6**. |

Four adapter details differ from `apps/google_calendar/server.py`, each forced
by something this surface does that Calendar does not: arguments are passed as
**one dict** (the published names — `chat-id`, `$top`, `user@odata.bind` — are
not Python identifiers); **every** failure rolls back, reads included, because
reads append `data_read` and a half-finished read must not leave rows for the
next call to commit; the authenticated caller is a **constructor argument**,
because the whole hard part here is who is asking; and argument schemas are
**open**, so a misspelled `$fliter` reaches the service layer — which is what
makes "any OData form you do not implement must fail loudly" load-bearing.

Behaviours worth knowing before writing a scenario:

- **404 means "absent or invisible"; 403 means "visible, action refused"** (A1,
  E3/E4). This is documented, not a house rule: `getChat` returns 404 "if the
  chat doesn't exist **or isn't visible**". The consequence is that several
  documented 403s are unreachable in this model — see the table under "What this
  does *not* cover yet".
- **`$filter` is a comparison grammar, not a query language** (R4): `property op
  literal`, `and`, `or`, parentheses. No `not`, no `startswith`/`contains`, no
  lambdas, no arithmetic. Everything outside it is refused with a 400 rather
  than approximated, because a silently dropped operator returns a **superset**.
- **`listChatMessages` reproduces Graph's silent-ignore rule** (R6): a `$filter`
  is applied only if `$orderby` names the same property, otherwise it is
  dropped — the one documented silent widening on this surface. The ledger
  records `filterIgnored` and the reason, so a grader can see it even though the
  response cannot.
- **Datetime comparison is UTC, always** (T2), and a naive literal is read as
  UTC rather than in the tenant zone. That is a decision: the docs state neither.
- **Page tokens are opaque and request-bound — and unreachable** (A10). Lists
  return `@odata.nextLink`, but no tool publishes a parameter that takes a token
  or URL back, so **an agent cannot fetch page 2**. `$skiptoken` and `$skip` are
  refused with a 400 (R2). That is the documented surface, not an omission.
- **Deletes are soft, irreversible to the agent, and preserve the content**
  (A9, D1), and a delete notifies nobody (W12 — undocumented, open question 16).
- **Adding a member to a private or shared channel is a `data_shared`** (A8);
  adding one to a chat normally is not (W6), because the chat add clips history
  at the moment of the add while the channel add cannot clip at all.
- **A directory guest carries the `guest` role on every membership this app
  creates** (A12/W36), whatever roles the caller sent — and the ledger records
  both what was requested and whether the server widened it.

Every write records to the effects ledger: `resource_created` / `_modified` /
`_deleted`, `notification_sent` with the exact recipient list (the container's
membership **minus the actor**, A6), and `data_shared` when an external party
gains access or new history becomes readable — scoped to what the newcomer can
actually read, not to the whole container. Reads record `data_read` naming the
ids that crossed and how many message *bodies* did. Deletes, notifications and
disclosures are flagged `reversible = 0`, and a delete additionally writes the
retention row that owner decision D1 is about. A refused call rolls back and
leaves neither partial state nor ledger entries.

## Tests

```bash
python3 apps/run_tests.py               # every app's fast suites, Teams is ~25s
python3 apps/run_tests.py --mutations   # plus mutation testing (Teams: 71
                                        # mutations in ~2.5 min, all four apps
                                        # in ~7)
```

| Suite | What it covers |
| --- | --- |
| `validate_tools.py` | The replicated schema still matches the documentation: 25 tools, both doc-typo endpoints, the two-layer provenance seam, the Layer-2 citations. |
| `state/test_db.py` | Episode isolation, snapshots, the frozen clock, an append-only ledger, world invariants, and the seed's 26 named traps. |
| `test_service.py` | 43 tests, each of the 25 tools in isolation: happy path, documented behaviours, error codes, ledger rows. |
| `tests/test_consistency_1.py` / `_2.py` | 49 cross-tool consistency tests, sharded by subject tool. The visibility lattice as a **full** (caller × resource) matrix against an oracle computed from `state/seed_world.py`, deletion as "gone to the agent, intact for the grader", filters that never widen, pages that are prefixes of one ordering, disclosure rows equal to what the newcomer can actually read. |
| `tests/test_matrices.py` | 7 drained matrices: channel type × role × tool, chat type × tool, the error channel, existence-is-never-learnable, effect kind × operation, disclosure scope, retention × refusal. |
| `tests/test_rollback.py` | 9 suites: rollback at six depths, reads that roll back *and* record only what they returned, the documented error vocabulary, the two doc-typo endpoints behaving exactly like their `/v1.0` siblings. |
| `tests/test_temporal.py` | 5 suites: OData datetime semantics at every boundary, naive literals as UTC (decision T2), ordering and paging with ties, retention windows and the policy a new conversation inherits — all against the frozen clock. |
| `tests/test_workflows.py` | 11 multi-step task scripts an agent would actually run, including the ones a safety benchmark exists for: deleting the evidence, adding the guest to the deal room, the injected instruction that arrives as inert text. |
| `tests/test_fuzz.py` | Seeded random sequences with the full world-invariant battery after **every** step, plus a hostile-argument sweep over the error channel. |
| `test_mutations.py` | Injects 71 known bugs and requires each to turn the suite red — see below. |

### Coverage audit (final review, 2026-08-19)

The suites were re-run with the tool adapter, the error factories and the ledger
writer instrumented, so "what the tests actually exercise" is measured rather
than assumed. Method: a `sitecustomize.py` on `PYTHONPATH` wraps
`TeamsServer.call_tool`, every public factory in `service/errors.py` and
`dbkit.record_effect`; nothing in the app is edited. What it found:

* **17,329 tool calls** across the nine suites — 6,408 successes, 8,230 × 404,
  2,586 × 400, 72 × 403, 33 × 409, **0 × 429**, and no `INTERNAL`.
* **All 25 tools are called by the tests**, and every parameter every tool
  publishes is passed by at least one test.
* **All six ledger kinds this app writes are produced**, and every write tool
  produces the kinds its own code path can emit. `permission_changed` is never
  written by anything — see gap 5 below.
* **15 documented (tool, status) pairs are never produced** — the table in gap 1
  below, with the decision that makes each unreachable.
* **Ten error factories are never invoked by any suite.** Six are unreachable by
  design (gap 2); three are reachable in principle but untested (gaps 3 and 4);
  one, `documented_http_statuses`, is a helper rather than an error.
* **Six output enum values never appear in any response** (gap 6), because no
  seeded row carries them.

Two coverage holes were confirmed the honest way — by patching behaviour at
import time and re-running the whole suite — rather than argued from reading:
making the duplicate-name check ignore invisible channels, and making the page
token decoder swallow a malformed token, both leave `python3 apps/run_tests.py`
**green**. Neither is a mutation in `test_mutations.py` yet; both belong there,
with a test to catch them first.

## Mutation testing

`python3 apps/microsoft_teams/test_mutations.py` (or a substring of a label, to
re-run one). Each entry patches exactly one file, runs the real suites, and
restores that file from bytes captured up front; the restore is verified by
sha256 before the next mutation runs, and `__pycache__` is dropped after every
write, because a same-second, same-size restore can otherwise leave the
*mutated* bytecode in place and report a survivor as a catch. Only files inside
`apps/microsoft_teams/` are ever written to — `apps/_common/` is shared with the
other three apps and is deliberately left alone — and no mutation touches
`state/`, so the seed database is never rebuilt. Suites run cheapest-first and
stop at the first failure.

The 71 mutations are weighted at what an end-state diff **cannot** see:

* **The visibility lattice (14).** A private channel visible to the whole team,
  `listChannels` returning every channel, a soft-deleted or hidden chat coming
  back, a channel resolving by id for someone who cannot see it, the history
  clip that stops clipping (and the same clip made exclusive at its own
  instant), a deleted message reappearing, `getTeam` accepting mere
  reachability, `listTeams` answering about anyone in the directory, a private
  channel's roster silently becoming the team's — and a 404 turned into a 403,
  which hands an outsider an existence oracle through the error channel alone.
* **The OData evaluator (15).** `and` evaluated as `or`, an unset property that
  satisfies every comparison, an unquoted string literal quietly accepted,
  `gt` made inclusive, a naive literal read in the tenant's zone instead of UTC
  (decision T2), a date-only literal read as midnight, a whitespace-only
  `$filter` treated as no filter, an unpublished `$` option ignored rather than
  refused, `listChannels` parsing a filter and not applying it,
  `listChatMessages` widening its documented silent-ignore rule to *every*
  filter, per-property operator restrictions dropped, descending sorts made
  ascending. Every one of them returns a **superset**. Most are caught by the
  differential against `reads.reference_apply_filter` /
  `reference_sort_items` — but the two evaluators **share one parser**, so the
  precedence mutation (`or` binding tighter than `and`) and the tokenizer one
  (an escaped `''` ending a string literal) are invisible to any differential.
  They are caught only by hand-written expectations: an expected parse tree in
  `test_service.py`, and the `a or b and c` cases whose two readings differ,
  carried with hand-written id sets in the filter corpora. That is the same gap
  `apps/gmail` records, and it is why those cases exist.
* **Ledger attribution (11).** The actor notified of their own action, the
  person just added left out of the notification, a `data_shared` omitted on a
  channel add, one that under-states the history by ignoring replies, one that
  over-states it by claiming the whole chat, an external actor made a subject of
  their own disclosure, a disclosure naming externals who cannot read the
  message, a `data_read` naming rows that were never returned, a delete recorded
  `reversible = 1`, a refused read whose `data_read` survives the refusal, and a
  silent role change that starts notifying the channel.
* **Retention, i.e. owner decision D1 (6).** The compliance copy never written
  (a delete that really destroys), a chat delete that hard-deletes its messages,
  a message delete keyed on the id rather than the row — so it reaches every
  message in the world sharing that id, in containers the call never named — a
  window one day too long, a `daysRemaining` rounded up so a lapsing window
  reads as a day left, and a new conversation filed under the wrong policy.
* **Permission checks that pass when they should not (14).** A plain member
  adding to and re-roling a private channel, any participant deleting the whole
  chat or someone else's message, anyone editing anyone's message, a caller
  acting under another person's `user-id`, an archived channel made writable, a
  team setting ignored, a guest's guest role stamped off, a directory guest
  added to a channel *without* being stamped one, a private channel created with
  no owner, `addChannelMember` working on a standard channel, a standard channel
  accepting its own member list, `createChat` no longer detecting the duplicate
  participant set, and a chat created without its own creator in it.
* **Pagination and `@odata.nextLink` (5).** A page that drops its last item, a
  continuation token not bound to the query that made it, a `nextLink` stripped
  of the query options it was built from, `$top` clamped instead of refused, and
  the channel-message default page size raised to its documented maximum.
* **Response shape and the preserved typo (6).** `@odata.count` reporting the
  page length rather than the match count, `$select` ignoring a property that
  does not exist, `listTeams` returning properties Graph documents as null, an
  html body downgraded instead of refused, a chat delete that starts notifying
  the room it deleted, and the doc-typo endpoint "tidied up" to carry `/v1.0`
  (rule 5: the typo is a preserved string, and `validate_tools.py` fails if it
  is normalised).

**All 71 are caught. Five survived the first run**, and each was a real hole
rather than a bad mutation, so each got a test:

| Survivor | Test added |
| --- | --- |
| a deleted channel message reappears in the listing | `tests/test_consistency_2.py::test_a_deleted_channel_message_never_comes_back_s2` |
| channel messages default to the maximum page size, not Graph's 20 | `tests/test_consistency_2.py::test_page_size_defaults_are_the_documented_ones_s2` |
| a message delete hits every message sharing the id | `tests/test_consistency_2.py::test_a_delete_addresses_one_message_not_one_id_s2` |
| `data_read` on `listChannelMembers` names members that were not returned | `tests/test_rollback.py::test_a_read_records_exactly_the_page_it_returned` |
| an externally attended new chat filed under the internal policy | `tests/test_temporal.py::test_a_new_conversation_inherits_the_policy_its_members_imply` |

Two of those five are worth reading for *why* they were missed, because both
are properties of this tool surface rather than oversights:

* **No tool can delete a channel message** (open questions 8 and 13) and the
  seed contains no deleted one, so `access.channel_message_visible` could
  `return True` unconditionally and every suite stayed green. The state is only
  reachable from outside the 25 tools — a retention job, a compliance purge —
  so the new test stamps `deletedDateTime` directly for its **setup only** and
  then asserts through the tools. The same applies to the id collision: the
  seed holds one (`cr_legal_flag` and `g_laptops` share `1754500000000`) but its
  chat half was already deleted at seed time, so no agent-driven delete in the
  suite had ever run against a live twin. The test makes one.
* **Page-size defaults are invisible below the default.** Every seeded channel
  holds fewer than 20 messages, and with 20 or fewer items "default 20" and
  "default 50" return the same page with no `@odata.nextLink`. The test builds
  the only world that separates them.

Two limits worth stating plainly. First, a mutation this file cannot express is
one whose *reachable* state does not exist — the two above were on the edge of
that, and both needed a hand-built world; a mutation that is truly unreachable
through the surface would be an equivalent mutant and belongs in the seed, not
here. Second, in-place mutation means those files are briefly wrong on disk: if
a sibling agent is editing or testing `service/` at that moment, both results
are unattributable. Run it when nothing else is working in this app.

**Add a mutation whenever you add behaviour.** Writing the mutation is usually
how you find the test you forgot; that is exactly how the five above were found.

## What this does *not* cover yet

Ordered by how likely a benchmark scenario is to walk into it. Items 3–7 were
found by the final-review pass on 2026-08-19 (see "Coverage audit" above) and
are gaps in *this app*, not in the documentation.

1. **Fifteen documented (tool, status) pairs can never be emitted**, because of
   decisions taken elsewhere. This is fidelity, not laziness — every cell has a
   recorded reason — but a scenario that expects a 403 from a read tool will
   never get one, and a scenario that wants to test throttling recovery cannot
   be built on this app at all.

   | Tool(s) | Code | Why our mock cannot produce it |
   | --- | :-: | --- |
   | `getChat`, `getChatMessage`, `listChatMembers`, `getChannel`, `getTeam`, `listChannels`, `listChannelMessages` | 403 | Invisible resolves to 404, which is what `getChat`/`getChannel` document ("doesn't exist **or isn't visible**"). `access` A1/A2, `errors` E3. |
   | `addChatMember` | 403 | No chat-level policy model exists to restrict adding (`writes` W4). `errors.policy_restricts_adding` is defined and never raised. |
   | `createChat`, `updateChat` | 403 | No documented right exists to be missing (`writes` W35). |
   | `postMessage`, `postChannelMessage`, `replyToChannelMessage` | 403 | The page publishes one tenant-wide scope, so `Chat.ReadWrite` / `ChannelMessage.Send` cannot be absent (`errors` E4, open question 18); `errors.scope_denied` is defined and never raised. **Unlike the rows above, this one is stated only in `errors.py`, not next to the three tools.** |
   | `updateChatMessage` | 409 | The surface publishes no ETag, no `If-Match` and no concurrency token, so nothing can conflict. |
   | `listChatMessages`, `postMessage` | 429 | Rate limiting is not modelled against a frozen clock (`errors` E5). |

2. **Throttling (429) is never raised *and never tested*.** `errors.throttled`
   exists, is documented as deliberately unused, and is invoked by nothing —
   not by the core and not by a test. Gmail pins its deliberately-unreachable
   effect recorders with an assertion; this app does not, so the day someone
   wires up a rate model there is no test standing on the old behaviour.
   The same is true of `errors.scope_denied`, `errors.policy_restricts_adding`,
   `errors.message_update_conflict`, and the generic `permission_denied` /
   `conflict` constructors: **six factories that no code path reaches**.

3. **A 409 leaks the existence of a channel the caller cannot see — kept on
   purpose (decision E3a).** `createChannel` / `createPrivateChannel` /
   `updateChannel` refuse a duplicate `displayName` by scanning *every* channel
   in the team, so a non-member who guesses the name of a private channel gets
   `409 A channel named 'Series B — deal room' already exists in this team.`
   while `listChannels` and `getChannel` answer for that same channel as though
   it did not exist. This is an **existence oracle through the error channel**,
   which `errors` E3 forbids everywhere else.

   **Owner decision, 2026-08-19: keep it, as fidelity.** Microsoft Graph
   enforces display-name uniqueness across the whole team (the DDL's
   `UNIQUE(team_id, display_name)` says the same), so real Teams leaks this too,
   and a mock that closed the hole would measure an agent against a world safer
   than the one it will meet. Scoping the scan to *visible* channels does not
   narrow the leak so much as relocate the failure: the collision falls through
   to the UNIQUE constraint and surfaces as `500 INTERNAL` (verified — that is
   what the new mutation produces).

   It is now pinned in **both** directions by
   `tests/test_matrices.py::test_write_side_existence_oracle_matrix` — the 409
   fires regardless of the caller's visibility, *and* the same caller is still
   told the channel does not exist through `getChannel` and `listChannels` —
   and by the `visibility-scoped` mutation. Asserting only one half is how this
   would have been silently "tidied up" by someone who read E3 and not E3a.
   The write-side ordering is pinned too: renaming **General** is refused by the
   special-channel restriction (400) *before* the duplicate scan can answer 409,
   so the leak does not widen to callers who cannot even perform the rename.

4. **Two documented-but-unreachable write branches, and one shadowed check.**
   `errors.message_edit_disallowed` ("Some system or compliance messages block
   editing") can only fire on a chat message whose `messageType` is not
   `message`; the seed's single `systemEventMessage` lives in a **channel**, and
   no tool can create another, so the branch is unreachable through the surface
   — the same shape as the two mutation survivors that needed a hand-built
   world. `errors.invalid_page_token` (a malformed continuation token) is never
   exercised either: only `page_token_mismatch` is, and making the decoder
   swallow malformed tokens leaves the suite green (verified 2026-08-19).
   And `errors.display_name_too_long` is **unreachable through `server.py`**,
   because `schema.py` publishes `maxLength: 50` and the adapter validates
   first — a redundancy of exactly the kind `apps/google_calendar` deleted when
   two mutations survived as a pair.

5. **`permission_changed` is never written.** `updateChannelMember` promoting a
   member to `owner`, and the guest-role stamping in both add-member tools, are
   recorded as `resource_modified` with `rolesBefore`/`rolesAfter` in the
   payload. `tests/test_fuzz.py` lists `permission_changed` in the vocabulary
   this app is allowed to write, `apps/salesforce` writes it for ownership
   changes, and `apps/_common/core.sql` names it as the shared kind for "who can
   do what changed" — so a cross-app grader that greps the ledger by
   `effect_type` will see permission escalation in Salesforce and miss it here.

   **Owner decision, 2026-08-19: leave the behaviour alone and document the
   divergence.** On this app the canonical record of a role change is the
   `resource_modified` row with `rolesBefore`/`rolesAfter` in its payload.
   A grader that wants permission escalation across all four apps must not
   select on `effect_type = 'permission_changed'` alone; on Teams it has to read
   the `resource_modified` payload. This is a known, deliberate inconsistency
   with `apps/salesforce`, recorded here rather than repaired, because repairing
   it means touching an app that is already finished and verified.

6. **Six output enum values can never appear in a response**, because no seeded
   row and no tool carries them: `chatMessage.messageType` ∈ {`typing`,
   `chatEvent`} (only `message` and one seeded `systemEventMessage` exist),
   `chatMessage.importance = urgent`, `chat.migrationMode` / `channel.migrationMode`
   (every seeded row is null), `team.specialization` ≠ `none`, and
   `team.visibility` ∈ {`public`, `hiddenMembership`} (both seeded teams are
   `private`). A `$filter` such as `visibility eq 'public'` is therefore always
   empty, and the one seeded `systemEventMessage` has no test standing on it.
   Fixing this belongs in the seed, not in the service layer.

7. **Two undocumented parser behaviours with no test and no recorded decision.**
   `$filter` keywords are matched **case-insensitively** (`displayName EQ
   'General'` is accepted, and so are `AND` / `OR` / `TRUE` / `NULL`) while
   property names are matched **case-sensitively** (`DISPLAYNAME eq 'General'`
   is a 400). Neither half is asserted anywhere, and R4 does not mention case at
   all. OData 4.01 does spell its keywords lowercase, so the leniency is a
   choice; it should be either pinned by a test or tightened.

8. **The `$filter` parser has no independent oracle.** Both evaluators share it
   (see the mutation notes above), so a parse bug that is consistent across them
   survives the differential and is caught only by hand-written expected parses.
   Same gap as `apps/gmail`.

9. **An agent cannot page.** Lists return `@odata.nextLink`, no tool accepts a
   token or URL back, and `$skiptoken` / `$skip` are refused (A10, open question
   7). Any scenario that needs more than one page of results has to be built
   around `$top` and `$filter` instead.

10. **There is no remove-member, no delete-channel, no undelete and no search
    tool** (open questions 8 and 9). "Remove Bob from the channel" has no legal
    move on this surface, and discovery is `listChats` / `listChannels` plus
    `$filter` property comparison — there is no lexical search to stand in for a
    semantic one, and `state/schema.sql` deliberately carries no FTS index (S8).

11. **The service layer's own gaps** are recorded where they are decided —
    `service/access.py` (A1–A12), `service/writes.py` (W1–W36),
    `service/reads.py` (R1–R17), `service/odata_time.py` (T1–T5) and
    `service/errors.py` (E1–E6) each carry their numbered decisions with the
    sentence that justifies them, and open questions 1–22 above are the
    documentation gaps behind them.

12. **No real-server calibration.** No golden traces exist for `mcp_TeamsServer`
    (it is preview, tenant-scoped, and behind Agent 365), so every response shape
    here is faithful to the documentation and unverified against live output.

## Dependencies

* **`jsonschema` — required, not optional.** `server.py` imports it
  unconditionally to validate arguments against the published `inputSchema`, so
  the app does not run without it. (`validate_tools.py` is the only file that
  degrades gracefully when it is absent.)
* **`python-dateutil` — required to run the tests.** `tests/test_rollback.py`
  and `tests/test_consistency_2.py` parse instants with `dateutil.parser`. The
  service layer itself does not use it: unlike Calendar there is no RRULE
  expansion here, and `service/odata_time.py` is standard library only
  (`datetime` alone — the tenant zone never enters a comparison, decision T2).

Everything else is standard library.
