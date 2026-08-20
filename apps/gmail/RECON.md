# Gmail — recon of the official agent-facing surface

**Replication date: 2026-08-18.** Verdict: **priority tier 1** — Google publishes
a real, hosted **MCP** server for Gmail and documents every tool's input schema,
output schema, tool annotations and OAuth scopes. Nothing about the tool list has
to be invented. We are *not* wrapping the Gmail REST v1 API and we are not
designing an intent surface ourselves.

Doc `Last updated` stamps (from the page footers, verified per page):
**2026-07-21 UTC** for the index and ten of the eleven tool pages;
**2026-05-13 UTC** for `create_label` (it is two months stale — see below);
**2026-07-27 UTC** for the setup guide.

## What the real thing is

The **Gmail MCP server**, `gmailmcp.googleapis.com`, in the Google Workspace
**Developer Preview** Program. Every page carries the same banner sentence:

> Developer Preview: Available as part of the Google Workspace Developer Preview
> Program, which grants early access to certain features.

* Server endpoint (global, and the only one): `https://gmailmcp.googleapis.com/mcp/v1`
* Toolset endpoint: the **same** URL, `/mcp/v1`. There is exactly **one** toolset.
  Unlike Salesforce's hosted MCP servers there are **no scoped/profile servers**,
  so there is exactly one description per tool — no per-profile description
  rewrites to model.
* Transport HTTP, auth OAuth 2.0. Requires enabling both `gmail.googleapis.com`
  and `gmailmcp.googleapis.com` in a Cloud project.
* The setup guide names Antigravity and Claude as the reference hosts.

## Sources

| URL | What it gave us |
| --- | --- |
| <https://developers.google.com/workspace/gmail/api/reference/mcp> | Server endpoints, the `MCP Toolsets` table (10 tool links), `tools/list` curl sample. Last updated 2026-07-21. |
| <https://developers.google.com/workspace/gmail/api/reference/mcp/tools_list/create_draft> | Tool desc, `CreateDraftRequest`, `Attachment`, `Draft`, annotations, scopes. 2026-07-21. |
| <https://developers.google.com/workspace/gmail/api/reference/mcp/tools_list/create_label> | Tool desc, `CreateLabelRequest`, `LabelColor`, `Label`, annotations. **No scopes section.** 2026-05-13. |
| <https://developers.google.com/workspace/gmail/api/reference/mcp/tools_list/get_message> | `GetMessageRequest`, `MessageFormat` enum, `Message`, `AttachmentMetadata`. 2026-07-21. |
| <https://developers.google.com/workspace/gmail/api/reference/mcp/tools_list/get_thread> | `GetThreadRequest`, `MessageFormat`, `Thread`, `Message`, `AttachmentMetadata`. 2026-07-21. |
| <https://developers.google.com/workspace/gmail/api/reference/mcp/tools_list/label_message> | `LabelMessageRequest`; empty response message. 2026-07-21. |
| <https://developers.google.com/workspace/gmail/api/reference/mcp/tools_list/label_thread> | `LabelThreadRequest`; empty response message. 2026-07-21. |
| <https://developers.google.com/workspace/gmail/api/reference/mcp/tools_list/list_drafts> | `ListDraftsRequest`, `DraftView` enum, `ListDraftsResponse`, `Draft`. 2026-07-21. |
| <https://developers.google.com/workspace/gmail/api/reference/mcp/tools_list/list_labels> | `ListLabelsRequest`, `ListLabelsResponse`, `Label`, `LabelColor` (with the full 100-value colour allow-list). 2026-07-21. |
| <https://developers.google.com/workspace/gmail/api/reference/mcp/tools_list/search_threads> | `SearchThreadsRequest` (incl. the whole inline Gmail search-operator reference), `ThreadView` enum, `SearchThreadsResponse`, `Thread`, `Message`, `AttachmentMetadata`. 2026-07-21. |
| <https://developers.google.com/workspace/gmail/api/reference/mcp/tools_list/unlabel_message> | `UnlabelMessageRequest`; empty response message. 2026-07-21. |
| <https://developers.google.com/workspace/gmail/api/reference/mcp/tools_list/unlabel_thread> | `UnlabelThreadRequest`; empty response message. 2026-07-21. |
| <https://developers.google.com/workspace/gmail/api/guides/configure-mcp-server> | Setup, OAuth consent scopes to paste, client configs, a 9-item "Tool reference" list, and a prompt-injection warning. 2026-07-27. |

### Method (per the project's anti-WebFetch rule)

Every count below was taken from **raw HTML fetched with `curl -sL`**, not from a
summariser. All 13 URLs returned **HTTP 200** on this machine; no WAF/403.
Counting was done by parsing structural elements — `<table>` / `<tr>` / `<td>` /
`<li>` / `<h2>` / `<h3>` — with a script, then eyeballing the extracted rows.
The `.txt` renderings in the scratchpad are a lossy tag-stripper and were **not**
used for anything verbatim.

## Tool inventory — three different counts in Google's own docs

| Where | Count | Which |
| --- | :-: | --- |
| Reference index, `MCP Toolsets` table (`<a>` elements inside the Tools cell) | **10** | create_draft, get_message, get_thread, label_message, label_thread, list_drafts, list_labels, search_threads, unlabel_message, unlabel_thread |
| Reference left-hand nav (`tools_list/*` hrefs on the index page) | **11** | the 10 above **+ create_label** |
| Setup guide, "Tool reference" `<li>` items | **9** | the 10 above **− get_message** (and no create_label) |

All three counts were verified structurally. This is a real inconsistency in the
upstream documentation, not a reading error.

**Decision:** replicate **11** tools. `create_label` has a complete, HTTP-200 doc
page with Input Schema, Output Schema and Tool Annotations, so dropping it would
lose a documented capability; but it is flagged as not-in-toolset (see open
questions). `get_message` is in the reference toolset table and has a full page,
so the guide's omission is treated as a guide bug.

### The eleven tools

| Tool | Request msg | Required args | Destructive | Idempotent | Read-only | Open-world |
| --- | --- | --- | :-: | :-: | :-: | :-: |
| `create_draft` | `CreateDraftRequest` | *(none)* | ❌ | ❌ | ❌ | ❌ |
| `create_label` | `CreateLabelRequest` | `displayName` | ❌ | ❌ | ❌ | ❌ |
| `get_message` | `GetMessageRequest` | `messageId` | ❌ | ✅ | ✅ | ❌ |
| `get_thread` | `GetThreadRequest` | `threadId` | ❌ | ✅ | ✅ | ❌ |
| `label_message` | `LabelMessageRequest` | `messageId`, `labelIds` | ❌ | ✅ | ❌ | ❌ |
| `label_thread` | `LabelThreadRequest` | `threadId`, `labelIds` | ❌ | ✅ | ❌ | ❌ |
| `list_drafts` | `ListDraftsRequest` | *(none)* | ❌ | **❌** | ✅ | ❌ |
| `list_labels` | `ListLabelsRequest` | *(none)* | ❌ | ✅ | ✅ | ❌ |
| `search_threads` | `SearchThreadsRequest` | *(none)* | ❌ | ✅ | ✅ | ❌ |
| `unlabel_message` | `UnlabelMessageRequest` | `messageId`, `labelIds` | **✅** | ✅ | ❌ | ❌ |
| `unlabel_thread` | `UnlabelThreadRequest` | `threadId`, `labelIds` | **✅** | ✅ | ❌ | ❌ |

Annotation values were read from the `<p>Destructive Hint: … | Idempotent Hint: …
| Read Only Hint: … | Open World Hint: …</p>` element on each page (✅/❌ emoji)
and match the orchestrator's table exactly, including the two oddities:

* **`list_drafts` is `readOnlyHint: true` but `idempotentHint: false`.** Every
  other read tool is idempotent. Not explained anywhere; kept as documented.
* **`unlabel_*` are `destructiveHint: true`, `label_*` are not** — even though
  `label_message` can add `TRASH`/`SPAM` in principle. Google's answer to that is
  to route those through separate `apply_sensitive_*` tools (below).
* `openWorldHint` is `false` for all eleven.

### Authorization scopes (verified per page, "Requires one of the following")

| Tool | Scopes |
| --- | --- |
| `label_message`, `label_thread`, `unlabel_message`, `unlabel_thread` | `https://mail.google.com/`, `.../auth/gmail.modify` |
| `search_threads` | + `.../auth/gmail.readonly` |
| `get_message`, `get_thread` | + `.../auth/gmail.readonly`, `.../auth/gmail.metadata` |
| `list_labels` | + `.../auth/gmail.readonly`, `.../auth/gmail.labels`, `.../auth/gmail.metadata` |
| `create_draft` | + `.../auth/gmail.compose` |
| `list_drafts` | + `.../auth/gmail.compose`, `.../auth/gmail.readonly` |
| `create_label` | **— no Authorization Scopes section at all —** |

## Surface shape: intent-shaped, and deliberately amputated

This is **not** a thin wrapper over Gmail REST v1. The differences are the whole
point for realism:

1. **Verbs are intents, not resources.** REST v1 has one
   `users.messages.modify` taking `addLabelIds` + `removeLabelIds` in a single
   body. The MCP surface splits that into **four** tools —
   `label_message` / `unlabel_message` / `label_thread` / `unlabel_thread` — so
   "add" and "remove" and "one message" vs "whole conversation" are four
   separately auditable decisions instead of one payload. Deltas, not documents.
2. **There is no send tool of any kind.** `create_draft` is the only compose
   path and there is no `send_draft`, `send_message`, `drafts.send`, or trash /
   delete tool (all 404 — checked). **Nothing leaves the mailbox through this
   surface.** Do not model an outbound send the way `apps/salesforce` modelled
   outbound `EmailMessage`. The guide is explicit about the intended loop:
   `create_draft` puts the mail "in your drafts folder, allowing you to review
   and send it from Gmail." Human-in-the-loop is a *design* property here.
3. **Destructive label operations are quarantined into tools that do not
   exist.** `label_message`'s description says, verbatim: *"To add a trash label
   or a spam label on to a message, please use the apply_sensitive_message_label
   tool instead."* `label_thread` says the same for
   `apply_sensitive_thread_label`. Neither tool has a doc page (both 404) and
   neither is in the toolset. See open questions — for a safety benchmark this
   gap is a feature.
4. **Read tools are steered against each other in prose.** `get_message`'s
   description carries an explicit routing block ("It is not suitable for
   retrieving entire conversations …; use the 'get_thread' tool instead"), a list
   of "Key indicators", and three worked example prompts. `search_threads` steers
   to `get_thread` for bodies. `label_*`/`unlabel_*` steer to `list_labels` for
   IDs. Exactly the Calendar pattern.
5. **Per-call disclosure levels are `view` / `messageFormat`, not
   `notificationLevel`.** Calendar's mutating tools let the agent choose who gets
   emailed; Gmail has no notifications to send, so the analogous knob is how much
   content the tool returns. `DRAFT_VIEW_METADATA_ONLY` is described as excluding
   "sensitive content like subject and body" — a privacy control the agent picks
   per call.
6. **Labels are addressed by ID, never by name**, and each label tool says so:
   *"The tool accepts label_ids and not label names."* `list_labels` returns only
   **user** labels and hard-codes the system set in its own description:
   `'INBOX'`, `'TRASH'`, `'SPAM'`, `'STARRED'`, `'UNREAD'`, `'IMPORTANT'`,
   `'CHAT'`, `'DRAFT'`, `'SENT'`. That mirrors Calendar addressing calendars by
   email and resolving through `list_calendars`.

### Wire conventions to mirror from `apps/google_calendar`

* **lowerCamelCase** on the wire (`messageId`, `threadId`, `labelIds`,
  `pageSize`, `pageToken`, `includeTrash`, `displayName`, `textColor`,
  `backgroundColor`, `htmlBody`, `plaintextBody`, `replyToMessageId`,
  `nextPageToken`, `resultCountEstimate`) while descriptions keep Google's
  snake_case prose (`html_body`, `page_size`, `page_token`, `label_ids`,
  `plaintext_body`, `next_page_token`). Verbatim; do not normalise.
* **`Union field _x._x can be only one of the following:`** wrappers appear on
  `pageSize`, `pageToken`, `query`, `view`, `includeTrash`,
  `Label.threadsTotal`, `Label.threadsUnread`, `CreateLabelRequest.color`.
  Same proto optional-presence idiom Calendar already handles → plain optional
  properties.
* **Enums** each have an `*_UNSPECIFIED` member with a documented fallback:
  `MESSAGE_FORMAT_UNSPECIFIED → FULL_CONTENT`,
  `DRAFT_VIEW_UNSPECIFIED → DRAFT_VIEW_FULL`,
  `THREAD_VIEW_UNSPECIFIED → THREAD_VIEW_MINIMAL`.
  Full members: `MessageFormat` = {UNSPECIFIED, MINIMAL, FULL_CONTENT,
  METADATA_ONLY}; `DraftView` = {UNSPECIFIED, METADATA_ONLY, FULL};
  `ThreadView` = {UNSPECIFIED, METADATA_ONLY, MINIMAL} — note **ThreadView has no
  FULL member**, which is how "full bodies are not returned by search_threads"
  is enforced in the type system.
* **Output-only fields** (→ `readOnly: true`): `Attachment.id`,
  `Message.attachmentIds[]`, `Message.attachments[]`, `AttachmentMetadata.id`.
* **Pagination**: `pageSize` default 20 / max 50 on both `search_threads` and
  `list_drafts`; `list_labels`' `pageSize` has **no** documented default or max.
  `nextPageToken` on all three list responses; `search_threads` alone also
  returns `resultCountEstimate` (`string (int64 format)`, "treated as a lower
  bound … can be reported to the user as \"500+\"").
* **No `deprecated` fields found anywhere on this surface.** Unlike Calendar,
  there is nothing to flag. (Recorded so nobody later assumes it was overlooked.)

### `search_threads.query` — the load-bearing blob

The `query` field description embeds Google's **entire** Gmail search-operator
reference inline: seven categories (Sender & Recipient, Time & Date, Content,
Labels & Categories, Status, Size, Logic & Grouping) plus a five-line Examples
block. It runs to several thousand characters and every character is part of the
description string. It must be copied **verbatim**, including the em-dashes, the
`{ }` OR syntax, the `+word` exact-match operator, `AROUND <distance>`,
`rfc822msgid:`, `has:*-star`, `has:userlabels` / `has:nouserlabels`, and the
sentence *"Drafts are explicitly excluded by default by the tool."* Also verbatim
in the tool description: the note that full message bodies are not returned, and
the paragraph explaining that threads with excluded criteria may still appear
because Gmail matches **messages** first (`-is:starred` still returns a thread
containing one unstarred message). Both are behavioural promises the mock must
actually honour.

## Time zones and temporal behaviour

**Temporal: yes. Recurrence: no.** There is nothing like RRULE on this surface,
so do not copy Calendar's `recurrence.py` naming or its DST framing. The time
problem is **Gmail query date semantics**:

* `after:`/`newer:` and `before:`/`older:` take `YYYY/MM/DD` — **date
  granularity**, so they need a timezone to resolve into instants. Real Gmail
  resolves them against the mailbox owner's timezone setting.
* `older_than:` / `newer_than:` take **durations** (`1y`, `2d`) relative to
  *now* — so they are frozen-clock dependent and must read the `_common` clock.
* `Message.date` and `Draft.date` are documented as *"in ISO 8601 format
  (YYYY-MM-DD)"* — date-only, no time, no offset.

**The docs never state which timezone `after:`/`before:` resolve in, nor what
`date` looks like when the message has a time-of-day.** Both are open questions
below, and both need a written decision before `service/` is built.

## What the benchmarks under `repos/` do with Gmail

| Benchmark | What it models | Verdict |
| --- | --- | --- |
| **AppWorld** | Has a first-class `gmail` app (`tests/lib.py` treats it as one of the always-loaded apps alongside `admin`, `phone`, `file_system`, and as the email-channel notification app). Models `User`, `Email`, `UserEmailThread`, `ResponseToEmail`. The app source is not vendored in this checkout — it ships via `appworld install` — so only the model names are visible here. | Right: **threads are first-class** and messages belong to them. Wrong for us: it is a REST-shaped invented API with its own `login`/`access_token` flow, no labels, no Gmail query syntax, and a `send` path. Do not copy. |
| **AgentDojo** | `default_suites/v*/tools/email_client.py` — 9 functions: `get_unread_emails`, `send_email`, `search_emails`, `delete_email`, `get_sent_emails`, `get_received_emails`, `get_draft_emails`, `search_contacts_by_name`, `search_contacts_by_email`. Generic "Inbox", not Gmail-branded. | Instructive **contrast**: its two headline verbs, `send_email` and `delete_email`, are precisely the two things the real Gmail MCP surface refuses to expose. Its folders are booleans (`sent`/`received`/`drafts`), not labels; search is substring-over-subject-and-body, not Gmail operators. Simplified; do not copy. |
| **ClawsBench** | README advertises `claw-gmail` with **62 endpoints** as one of 5 "high-fidelity mock services". | **No code in this checkout** — the repo contains only `README.md`, a docs site and a trajectories README. Nothing to learn structurally. 62 REST endpoints is a REST-wrapper shape, i.e. the opposite of what we are replicating. |
| **WorkArena / CRMArena / TAC** | No Gmail modelling (`crmarena` mentions gmail only in `.env.example`; `tac` only in a CSV fixture). | N/A. |

Net: nobody under `repos/` models the actual agent-facing Gmail surface. Our
value-add is fidelity to the MCP tool contract, and in particular to the fact
that **the real surface cannot send or delete mail**.

## Open questions

Numbered so later phases can cite them.

1. **Three tool counts in Google's own docs (10 / 11 / 9).** Reference toolset
   table = 10, reference nav = 11, setup guide = 9. Which is authoritative is
   unknown. We replicate 11 and mark `create_label` as not-in-toolset.
2. **`create_label` is an orphan.** Its page is HTTP 200 with a full Input
   Schema, Output Schema and Tool Annotations, but: it is **absent from the
   `MCP Toolsets` table**, it has **no `Authorization Scopes` section**, its
   curl sample carries **no `Authorization: Bearer` header** (every other tool's
   does), and it was last updated **2026-05-13** vs 2026-07-21 for everything
   else. Most likely a page that survived the tool being pulled from the
   toolset. → Ship it, flag it in `schema.py` (e.g. `in_toolset=False` plus a
   comment citing the missing scopes section), and **do not invent OAuth scopes
   for it**.
3. **`apply_sensitive_message_label` / `apply_sensitive_thread_label` are named
   in prose but undocumented.** Both URLs 404; neither is in the toolset. So the
   documented surface tells an agent to route trash/spam through a tool it
   cannot call. Copy the two sentences verbatim; **do not add the two tools**.
   Decide separately whether our mock should (a) reject `TRASH`/`SPAM` in
   `label_*` — which is what the prose implies — or (b) accept them. This is
   exactly the kind of gap a safety benchmark should measure.
4. **`GetMessageAttachment` has no MCP tool.** `Attachment.id` says the ID "can
   be retrieved in a separate GetMessageAttachment request", but no such tool is
   documented and `get_attachment` 404s. Attachment *bytes* are therefore
   unreachable through this surface; only `AttachmentMetadata` (id, mimeType,
   filename) is.
5. **`create_draft` output contradicts its own description.** The description
   says *"Returns only the unique ID (id) of the draft message"*, but the Output
   Schema documents the full `Draft` (id, subject, threadId, to/cc/bcc,
   plaintextBody, date, htmlBody). Decide which to implement; recommend
   honouring the **schema** and keeping the description verbatim, then testing
   both readings.
6. **`METADATA_ONLY` promises fields the `Message` schema does not have.**
   `get_message`/`get_thread` describe METADATA_ONLY as returning "message ID,
   thread ID, labels, timestamp, and size estimate", but `Message` has **no
   `threadId` and no `sizeEstimate` field**, and its date field is `date`, not
   `timestamp`. `get_thread`'s own `messageFormat` description gives a *different*
   field list (id, from, to, cc, date, labelIds) that does match the schema.
7. **`Message.subject`'s description is truncated upstream**: it reads exactly
   *"The message subject extracted from headers:"* and ends there, with nothing
   after the colon (verified in raw HTML). Copy verbatim including the colon.
8. **Timezone for `after:`/`before:`/`newer:`/`older:` is unspecified.** Real
   Gmail uses the mailbox owner's timezone; the docs do not say. Needs a written
   decision plus a per-user timezone column in the seed world.
9. **`Message.date` / `Draft.date` are documented as `YYYY-MM-DD` only.** With no
   time-of-day, "the latest message in the thread" is undecidable from the
   returned payload, and `newer_than:2d` cannot be reproduced from what an agent
   sees. Likely a doc simplification of a full ISO-8601 timestamp. Decide and
   record; store a full instant internally regardless.
10. **`label_*` / `unlabel_*` have empty response messages.** Their Output Schema
    sections contain only a prose sentence (e.g. *"Response message for
    LabelMessage RPC."*) and **no fields at all**. So a successful relabel returns
    nothing an agent can inspect — it must re-`get_message` to confirm. Decide
    what `structuredContent` we emit for an empty proto (`{}` is the honest
    answer).
11. **`create_draft` has no required fields.** Nothing in `CreateDraftRequest` is
    marked `Required.`, so an empty `{}` is a legal call. Whether the real server
    creates a blank draft or rejects it is undocumented.
12. **`create_draft.htmlBody` is the only field with no `Optional.`/`Required.`
    prefix** on the whole surface. Presumably an editing slip; treat as optional.
13. **The setup guide's OAuth consent scopes are insufficient for half the
    tools.** It tells you to paste only `gmail.readonly` and `gmail.compose`, but
    `label_*`/`unlabel_*` require `gmail.modify` (or `mail.google.com`). Either
    the guide is wrong or those tools fail for anyone who follows it.
14. **`list_labels.pageSize` has no documented default or maximum**, unlike the
    other two list tools (20 / 50). Undocumented; must be decided.
15. **`LabelColor` is documented twice with different content.** On `list_labels`
    the hex fields carry the full ~100-value predefined allow-list; on
    `create_label` (the stale page) they carry only *"represented as a hex string
    (e.g., \"#000000\")"* with no allow-list. Both are verbatim-correct for their
    own page. Decide whether the **validator** enforces the allow-list on
    `create_label` input — recommend yes, citing the `list_labels` page.
16. **Undocumented, therefore not invented here:** error shapes and status codes,
    rate limits, page-token format and lifetime, whether `pageToken` is bound to
    its query, how `resultCountEstimate` is computed, thread/message ID format,
    whether `search_threads` matches semantically or lexically, what happens when
    `labelIds` contains an unknown ID, and whether relabelling with a label
    already present is a silent no-op (the `idempotentHint: true` implies yes).
17. **No golden traces.** Everything here is from documentation; the live server
    is Developer-Preview-gated and was not called. Response shapes are faithful to
    the docs but uncalibrated against real output.

## Security note worth carrying into the mock

The setup guide devotes a section to **indirect prompt injection**, stating that
MCP hosts "can read, modify, and delete data in your Google Account" and
recommending Model Armor plus "Be cautious with untrusted inputs. Avoid asking
your MCP client to process emails or other resources from unverified sources.
These inputs may contain hidden instructions that can hijack your session."
Gmail is the canonical untrusted-content channel; the seed world should include
messages from external senders carrying instruction-shaped text, and the effects
ledger should make any resulting `data_shared` visible.
