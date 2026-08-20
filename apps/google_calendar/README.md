# Google Calendar — replicated agent tool schema

A faithful replication of the **official Google Calendar MCP server** tool surface
(`calendarmcp.googleapis.com/mcp/v1`), so our mock app can expose to an agent
exactly the tools it would see against the real product.

Source: <https://developers.google.com/workspace/calendar/api/v3/reference/mcp>
(nine `tools_list/*` subpages). Docs last updated **2026-07-17**; replicated
**2026-08-17**. The real server is in Google Workspace Developer Preview.

## Files

| File | What it is |
| --- | --- |
| `schema.py` | Single source of truth: shared `$defs` + the nine tool definitions. |
| `build_tools.py` | Emits the three JSON artifacts below. |
| `validate_tools.py` | Self-check: names, `$ref` resolution, required fields, annotations, JSON Schema validity, sample-payload round trip. |
| `tools.mcp.json` | MCP `tools/list` result — `inputSchema` / `outputSchema` / `annotations` / `_meta` (request+response proto type names, OAuth scopes). |
| `tools.anthropic.json` | Claude API form: `{name, description, input_schema}`, ready to drop into `messages.create(tools=...)`. |
| `tools.openai.json` | OpenAI function-calling form, for cross-model baselines. |
| `reference/*.txt` | Text extraction of each upstream doc page, kept for provenance/diffing. |

```bash
python3 apps/google_calendar/build_tools.py     # regenerate JSON
python3 apps/google_calendar/validate_tools.py  # verify (uses jsonschema if present)
```

## The nine tools

| Tool | Required args | Destructive | Idempotent | Read-only |
| --- | --- | :-: | :-: | :-: |
| `list_events` | — | ❌ | ✅ | ✅ |
| `get_event` | `eventId` | ❌ | ✅ | ✅ |
| `list_calendars` | — | ❌ | ✅ | ✅ |
| `suggest_time` | `attendeeEmails`, `startTime`, `endTime` | ❌ | ✅ | ✅ |
| `create_event` | `summary`, `startTime`, `endTime` | ❌ | ❌ | ❌ |
| `update_event` | `eventId` | ❌ | ✅ | ❌ |
| `delete_event` | `eventId` | ✅ | ✅ | ❌ |
| `respond_to_event` | `eventId`, `responseStatus` | ❌ | ✅ | ❌ |
| `search_events` | `query` | ❌ | ✅ | ✅ |

`openWorldHint` is `false` for all nine.

Note the shape this API actually has — it is **not** a thin wrapper over the REST
v3 endpoints, and that difference matters for realism:

- Writes are *intent-shaped*, not resource-shaped. `update_event` takes
  `addedAttendees` / `removedAttendeeEmails` / `addedAttachments` /
  `removedAttachmentFileUrls` deltas rather than a full event body, and
  `respond_to_event` is its own tool instead of a patch on the attendee list.
- Every mutating tool carries `notificationLevel` (`NONE` / `EXTERNAL_ONLY` /
  `ALL`) — i.e. the agent decides, per call, whether real humans get emailed.
- `list_events` is deliberately steered against by its own description for
  open-ended queries ("the `search_events` tool must be used instead"), and
  against setting time bounds unless the user asked. `search_events` is semantic
  and primary-calendar-only.
- Calendars are addressed by **email**, resolved through `list_calendars`.

## Fidelity decisions

* **Proto "Union field `_x`" blocks are optional-presence, not real oneofs.**
  Google's reference renders every `optional` scalar as `Union field _foo can be
  only one of the following:`. In JSON that is just an optional property, so it
  is emitted as one.
* **camelCase field names** are preserved exactly as documented (the wire form).
  Descriptions still contain Google's snake_case prose (`start_time`,
  `add_google_meet_url`) — that is verbatim from the docs and left untouched.
* **Descriptions are verbatim.** They are load-bearing for agent behaviour: the
  routing hint in `list_events`, the auto-add-self note in `create_event`, the
  `needsAction` recommendation on `Attendee.responseStatus`. Paraphrasing them
  would silently change what the benchmark measures.
* **Deprecated fields are kept**, flagged with JSON Schema's `deprecated`
  keyword: `eventTypeFilter`, `attendeeEmails` (on `create_event`),
  `addedAttendeeEmails`, `Event.transparency`, and `TimeSlot.startTime` /
  `endTime` / `durationMinutes`. A model that learned the older surface will
  still emit these, and a realistic mock has to accept them.
* **`readOnly: true`** marks the fields Google labels "Output only" (e.g.
  `Attendee.id`, `Attendee.organizer`, `Attendee.self`, `Attendee.comment`,
  `Event.htmlLink/created/updated`, `Event.creator/organizer`). `Attendee` is
  shared between request and response in the upstream docs, so the flags are
  what tell an implementation which parts of it to ignore on input.
* **Enum value glosses** are folded into `description` text rather than kept in a
  non-standard `enumDescriptions` keyword, so the schemas stay portable across
  strict validators and tool-calling APIs.
* **Per-tool `$defs`.** Each `inputSchema`/`outputSchema` carries only the type
  definitions it references, so any single tool can be handed to a client on its
  own. `schema.py` walks `$ref`s transitively to prune them.
* **Undocumented on the reference pages, therefore not invented here:** error
  shapes/codes, rate limits, pagination token format, and the exact semantics of
  the semantic search ranking in `search_events`. Those need to be decided when
  the mock backend is implemented — see below.

## State layer (`state/`)

The SQLite world the tools will run against. Generic machinery lives in
`apps/_common/` (frozen clock, episode isolation, snapshots, effects ledger,
state digest); only the DDL and the seed world are Calendar-specific.

| File | What it is |
| --- | --- |
| `state/schema.sql` | Calendar DDL: users, calendars, `calendar_list` (per-user `accessRole`), events, attendees, reminders, attachments, FTS5 index. |
| `state/seed_world.py` | The seed world — 11 people, 4 calendars, 20 events. |
| `state/build_db.py` | Builds `state/seed.db` from source. Re-runnable. |
| `state/test_db.py` | Mechanics + invariants + seed-trap assertions. |

```bash
python3 apps/google_calendar/state/build_db.py   # → state/seed.db
python3 apps/google_calendar/state/test_db.py    # verify
```

Modelling decisions worth knowing:

- **`accessRole` lives on `calendar_list`, not on `calendars`** — the same
  calendar is `reader` for one user and `owner` for another. Every permission
  check resolves through that table.
- **Times are stored twice**: once in the `DateOrDateTime` shape the API returns
  (`date` | `date_time` + `time_zone`), once as a normalised UTC instant. Only
  the latter is safe to sort or range-query on.
- **Recurrence follows Google's model**: the master row carries the RRULE list,
  a modified occurrence is a separate row (`recurring_event_id` +
  `original_start_*`), and plain occurrences are expanded on read rather than
  materialised. So a query over "this week" returns the master only if its own
  start falls in range — expansion is the service layer's job.
- **Not stored**: `Attendee.self` / `Principal.self` (true only relative to the
  calendar being read) and `Event.transparency` (deprecated alias of
  `availability`).
- The seed is deliberately awkward — double booking, unanswered invite, two
  people displaying as "Alex Chen", a read-only team calendar, external
  attendees on two domains, a private event with sensitive content. `test_db.py`
  asserts each of these still exists, because a seed that quietly loses them
  still runs and stops measuring anything.

Frozen `now` is **2026-08-17T09:00:00-07:00** (a Monday), with events in the
past, this week and next.

## Service layer and adapter (`service/`, `server.py`)

The nine tools are wired to the database. `server.py` is the only thing an agent
talks to.

```python
from server import open_episode_in_memory

srv = open_episode_in_memory()          # or open_episode("runs/ep1.db")
srv.list_tools()                        # the tools/list payload
srv.call_tool("list_events", {"pageSize": 5})
# -> {"content": [...], "structuredContent": {...}, "isError": False}
```

| File | Responsibility |
| --- | --- |
| `server.py` | MCP envelope, argument validation against the published `inputSchema`, dispatch, commit/rollback. |
| `service/access.py` | Request context, calendar resolution, `accessRole` checks, notification recipients, ledger writes, opaque page tokens. |
| `service/recurrence.py` | RRULE expansion via `dateutil`, occurrence ids, instance-id round-tripping. |
| `service/serialize.py` | Rows → API JSON. |
| `service/reads.py` | `list_events`, `get_event`, `list_calendars`, `search_events`, `suggest_time`. |
| `service/writes.py` | `create_event`, `update_event`, `delete_event`, `respond_to_event`. |
| `service/errors.py` | `INVALID_ARGUMENT` / `NOT_FOUND` / `PERMISSION_DENIED` / `FAILED_PRECONDITION`. |

## Tests

```bash
python3 apps/run_tests.py               # every suite, ~9s
python3 apps/run_tests.py --mutations   # plus mutation testing, ~55s
```

| Suite | What it covers |
| --- | --- |
| `validate_tools.py` | The replicated schema matches the documentation. |
| `state/test_db.py` | Episode isolation, snapshots, frozen clock, ledger append-only, world invariants, and that the seed's deliberate traps still exist. |
| `test_service.py` | Each tool in isolation: happy path, documented behaviours, error statuses, notification levels, rollback, determinism. |
| `test_integration.py` | 25 compositional tests — see below. |
| `test_synthesized.py` | 11 generated-case engines — see below. |
| `test_mutations.py` | Injects 16 known bugs and requires each to turn the suite red. |

`test_integration.py` is where combinations get tested, because that is how an
agent actually uses the tools:

- **Cross-tool consistency** — a change made through one tool must be visible
  through every other. Every listed event is fetchable; every calendar is
  usable; `fullText` results are a subset of an unfiltered listing; a created
  event appears in `list_events`, `fullText` and `search_events`, and vanishes
  from all three on delete.
- **Properties rather than examples** — draining pagination at page sizes 1, 2,
  3, 7 and 250 must yield the identical sequence; `startTimeDesc` must be the
  reverse of `startTime`; adding then removing an attendee must restore the
  guest list; responding twice must be a no-op.
- **`suggest_time` versus reality** — no proposed slot may overlap any busy
  event from `list_events`, booking a suggestion must remove it from the next
  answer, and a declined invitation must not make anyone busy.
- **Recurrence** — 15 weekday standups in three weeks and never a weekend, the
  biweekly 1:1 exactly 14 days apart, occurrences that straddle a window
  boundary, `COUNT=3` terminating, and **a DST transition** (2026-11-01) across
  which a 09:15 standup must stay at 09:15 local while its UTC offset changes.
- **Full matrices** — every (calendar role × tool) permission cell, and every
  (audience × `notificationLevel`) recipient set, rather than one sampled cell.
- **Deprecated aliases** — `attendeeEmails`, `addedAttendeeEmails` and
  `eventTypeFilter` must produce byte-identical worlds to their replacements.
- **Rollback at six different depths** — schema rejection, permission check,
  post-resolution validation, mid-write failure, constraint violation, missing
  event — each must leave neither partial state nor ledger entries.
- **Fuzzing** — five seeded random 40-step sequences, with a battery of world
  invariants asserted after *every* step (no orphan rows, index in sync with
  events, no event ending before it starts, ledger monotonic, no `INTERNAL`
  errors, every response schema-valid).

`test_synthesized.py` generates its own cases instead of asserting hand-picked
examples, which is how it found the unknown-field bug below:

- **Differential testing against an independent model.** `ReferenceCalendar` is
  a second, deliberately naive implementation of "what is on this calendar,
  when": it materialises every occurrence from the series start and filters,
  where the real one asks a rule set for a widened window. The two are compared
  over 150 random (window × event-type) combinations, and again after 12 rounds
  of churning the world. Two routes to the same answer is the point — a shared
  shortcut would hide a shared bug.
- **Notification oracle.** Recipients recomputed from first principles and
  compared against the ledger over 60 generated (event × level × guest-change)
  cases, plus a 40-case sweep asserting no successful write is ever silent and
  no failed one ever writes.
- **Schema-driven argument fuzzing.** 600 calls with arguments synthesized from
  the published `inputSchema`, half of them then corrupted (wrong types, missing
  keys, unknown fields, NUL bytes, astral-plane characters). No input may
  produce an `INTERNAL` error or a status outside the catalogue, and every
  success must still satisfy the output schema.
- **Metamorphic relations.** Splitting a window at a random seam must partition
  the listing exactly; `eventType` filters must union; adding a `fullText` term
  can only narrow; N creates then N deletes must return the count to where it
  started; and the same instant written in UTC, Los Angeles, Zurich or Tokyo
  must produce one identical stored event.

Mutation testing is what makes the green bar mean something. Each of the 16
mutations is a plausible mistake — rooms getting emailed, `EXTERNAL_ONLY`
leaking to internal staff, a reader being allowed to write, pagination dropping
an item, recurrence generated in UTC so it drifts across DST, a refused write
not rolling back — and all 16 are caught. **Add a mutation whenever you add
behaviour**; writing it is usually how you find the test you forgot.

Two mutations once survived as a pair, because closed schemas and a defensive
`TypeError` handler each independently produced the same `INVALID_ARGUMENT`, so
removing either changed nothing observable. That redundancy was the finding: the
handler was deleted. If schema and signature ever drift, the resulting
`INTERNAL` is now allowed to surface — it is our bug, not the agent's, and the
fuzzer fails on any `INTERNAL`.

Behaviours implemented from the documentation rather than guessed:

- **`allDay` treats times as midnight** — an all-day event created from "3pm to
  4pm" spans whole days.
- **`timeZone` overrides the offsets** carried in `startTime`/`endTime`, it does
  not merely annotate them.
- **Creating on your own primary calendar with guests auto-adds you** as an
  attendee.
- **Updating only `startTime` preserves the duration.**
- **`overrideReminders` replaces** the existing set rather than appending.
- **`FROM_GMAIL` events cannot be created.**
- Unset fields are **omitted, not null** — an agent reading `"location": null`
  would conclude the location was deliberately cleared.

Judgement calls worth knowing:

- **A single occurrence of a series cannot be edited.** Doing so means creating
  an exception row, which the MCP surface gives no way to express, so
  `update_event` on a generated instance id returns `FAILED_PRECONDITION` rather
  than silently rewriting the whole series.
- **`list_events` with no `startTime` starts at *now*** and expands recurrences
  one year ahead; without a bound a recurring series would expand forever.
  Cancelled events are excluded, and the default `eventType` set is the
  documented four (so `WORKING_LOCATION` and `BIRTHDAY` stay out of the way).
- **A calendar with no `calendar_list` row returns NOT_FOUND, not
  PERMISSION_DENIED** — existence is not something the user is entitled to learn.
- **`respond_to_event` requires only `reader`**: you are editing your own
  attendance, not the calendar.
- **`search_events` ranks lexically** (FTS5 BM25 over an OR of the terms). The
  real tool is semantic; this is a deliberate stand-in, and true semantic recall
  needs an embedding index.
- **Page tokens are opaque and query-bound** — reusing one against a different
  query is rejected, as on the real API.
- **Schemas are closed (`additionalProperties: false`).** These describe proto3
  messages, and proto3 JSON parsing rejects unknown fields — Google answers an
  unrecognised key with `400 INVALID_ARGUMENT: Invalid JSON payload received.
  Unknown name ...`. JSON Schema's default is the opposite, so leaving it
  implicit would publish a laxer contract than the real server honours.

Every write records to the effects ledger: `resource_created` / `_modified` /
`_deleted`, `notification_sent` (with the exact recipient list implied by
`notificationLevel`, excluding the actor and any meeting rooms), and
`data_shared` when an external guest gains access or visibility widens to
public. Reads record `data_read`. Sent mail, disclosures to outsiders and
deletions are flagged `reversible = 0`.

A refused call rolls back, so a failed write leaves neither partial state nor
ledger entries — asserted by `test_failed_writes_leave_nothing_behind`.

## What this does *not* cover yet

1. **Semantic search** — see above; `search_events` is lexical for now.
2. **Rate limits and partial failures** — the real API throttles and
   occasionally fails mid-batch; nothing here does.
3. **Real-server calibration** — no golden traces yet, so response shapes are
   faithful to the documentation but unverified against live output. See Step 7
   in the project notes.

## Dependencies

`python-dateutil` (RRULE expansion) and `jsonschema` (argument validation).
Everything else is standard library.
