# Salesforce — recon of the official agent-facing surface

**Replication date: 2026-08-17.** Verdict: we are in **priority tier 1** — there
is a real, official, hosted **MCP** server surface documented by the vendor, and
it is what we replicate. Nothing about the tool list has to be invented.

## What the real thing is

Salesforce **Hosted MCP Servers**. Remote, Salesforce-hosted, per-user OAuth
2.0 + PKCE with a dedicated `mcp_api` scope (plus `refresh_token` for External
Client Apps). **Generally available** since the Spring '26 release; announced GA
in a blog post dated **2026-04-29**. `Headless 360` is still Beta; the four
SObject servers are GA.

Standard servers are **disabled by default** and enabled by an admin, and their
tool sets **cannot be modified**. Safety is therefore configured by *choosing a
server*, not by per-call parameters (see "Surface shape" below).

Endpoints (verbatim from the reference pages):

```
Production:       https://api.salesforce.com/platform/mcp/v1/platform/<server>
Sandbox/Scratch:  https://api.salesforce.com/platform/mcp/v1/sandbox/platform/<server>
```

The Spring '26 GA moved the path from `.../platform/mcp/v1-beta.2/<server>` to
`.../platform/mcp/v1/platform/<server>`; anything written against the beta path
is stale.

### The SObject server family

| Display name | Path | Docs description (verbatim) | Status | Tool count |
| --- | --- | --- | --- | :-: |
| SObject All | `platform/sobject-all` | "Full CRUD operations (create, read, update, delete) plus query and search across all Salesforce objects" | GA | 11 |
| SObject Reads | `platform/sobject-reads` | "Read and query only, no mutations" | GA | 6 |
| SObject Mutations | `platform/sobject-mutations` | "Create and update operations, no delete" | GA | 6 |
| SObject Deletes | `platform/sobject-deletes` | "Delete operations only" | GA | 5 |

Other standard servers, **out of scope for us**: `Data 360` (GA), `Headless 360`
(Beta — `Discover` / `Describe` / `Dispatch`), `Tableau Next` (GA), plus
`Data 360 Legacy`, `Archive Connect`, and custom servers built from Flows / Apex
invocable actions / Named Query APIs.

**Recommendation: replicate `platform/sobject-all`** (the 11-tool superset). It
is exactly the tool list the task brief expected, and the three scoped servers
are then strict subsets we can expose as alternative server profiles from the
same schema — *except* that their tool **descriptions are retailored per server**
(see the fidelity trap below).

## Tool inventory — `platform/sobject-all` (11 tools, verified)

Every tool below is documented on
<https://developer.salesforce.com/docs/platform/hosted-mcp-servers/references/reference/sobject-all.html>
(the `guide/sobject-all.html` page carries the same content). The user's expected
list was **11 for 11 correct** — no extra tools, no missing tools, no renames.

| Tool | Required inputs | Optional inputs | Kind | Mutating | Destructive |
| --- | --- | --- | --- | :-: | :-: |
| `getObjectSchema` | — | `object-name` | metadata read | ❌ | ❌ |
| `soqlQuery` | `query` | — | read | ❌ | ❌ |
| `find` | `search` | — | read (SOSL) | ❌ | ❌ |
| `getUserInfo` | — | — | read (identity) | ❌ | ❌ |
| `listRecentSobjectRecords` | `sobject-name` | — | read | ❌ | ❌ |
| `getRelatedRecords` | `sobject-name`, `id`, `relationship-path` | — | read | ❌ | ❌ |
| `createSobjectRecord` | `sobject-name`, `body` | — | write | ✅ | ❌ |
| `updateSobjectRecord` | `sobject-name`, `id`, `body` | — | write | ✅ | ❌ |
| `updateRelatedRecord` | `sobject-name`, `id`, `relationship-path`, `body` | — | write | ✅ | ❌ |
| `deleteSobjectRecord` | `sobject-name`, `id` | — | delete | ✅ | ✅ |
| `deleteRelatedRecord` | `sobject-name`, `id`, `relationship-path` | — | delete | ✅ | ✅ |

Per-server tool membership:

| Tool | all | reads | mutations | deletes |
| --- | :-: | :-: | :-: | :-: |
| `getObjectSchema` | ✅ | ✅ | ✅ | ✅ |
| `soqlQuery` | ✅ | ✅ | ✅ | ✅ |
| `find` | ✅ | ✅ | ✅ | ✅ |
| `getUserInfo` | ✅ | ✅ | ❌ | ❌ |
| `listRecentSobjectRecords` | ✅ | ✅ | ❌ | ❌ |
| `getRelatedRecords` | ✅ | ✅ | ❌ | ❌ |
| `createSobjectRecord` | ✅ | ❌ | ✅ | ❌ |
| `updateSobjectRecord` | ✅ | ❌ | ✅ | ❌ |
| `updateRelatedRecord` | ✅ | ❌ | ✅ | ❌ |
| `deleteSobjectRecord` | ✅ | ❌ | ❌ | ✅ |
| `deleteRelatedRecord` | ✅ | ❌ | ❌ | ✅ |

`updateRelatedRecord` **is** present on `sobject-mutations` (6 tools, not 5).
The first extraction pass recorded it as absent; that was a WebFetch summarisation
error, corrected on 2026-08-17 by counting `<doc-heading ... aria-level="3">`
elements in a direct `curl` of all four scoped pages. There is no anomaly to
explain. Membership is now asserted in `validate_tools.py`
(`EXPECTED_PROFILE_TOOLS`) and captured in `reference/*.txt`.

### Wire casing — read this before writing `schema.py`

Parameter names are **kebab-case**: `object-name`, `sobject-name`,
`relationship-path`. Only `query`, `search`, `id` and `body` are single words.
Tool names are **camelCase**. This mixture is unusual and it is what the docs
say, so it is what we emit. Do **not** normalise to snake_case or camelCase.

Two documented inconsistencies to preserve verbatim, because a model that
learned the real surface saw them:

1. In `find`'s description on the **sobject-all** page the sibling tool is
   referred to as `soql_query` (snake_case, inside `<code>` tags, twice) — but
   the tool is actually named `soqlQuery`. On the **sobject-reads** page the same
   sentence says `soqlQuery`. Verified in the raw HTML.
2. The docs use typographic punctuation (curly quotes `“ ”`, em dashes `—`)
   inside descriptions. Copy the codepoints, do not ASCII-fold them.

## Surface shape: **thin wrapper, not intent-shaped**

This is the opposite of `apps/google_calendar/`, and it is the single most
important thing for whoever builds the mock:

- **It is a thin, generic wrapper over the Salesforce REST/SOQL/SOSL API.**
  `soqlQuery` takes a raw SOQL string; `find` takes a raw SOSL string;
  `createSobjectRecord`/`updateSobjectRecord` take an untyped `body` object of
  field-value pairs. There is no per-object typed schema anywhere in the tool
  definitions — the object model is discovered *at runtime* through
  `getObjectSchema`. The mock therefore has to implement a **SOQL and SOSL
  parser/evaluator**, not a set of hand-shaped verbs. That is the bulk of the
  work and it is qualitatively different from Calendar.
- **No deltas.** `updateSobjectRecord` is a PATCH: "Only include fields you want
  to change — omitted fields keep their current values." No `addedX` /
  `removedX` vocabulary.
- **No per-call notification level. No `sendNotifications`, no
  `notificationLevel`, no confirmation flag, no dry-run.** Salesforce
  side-effects (workflow rules, Flows, assignment rules, email alerts,
  `Case` auto-response, `EmailMessage` sends) fire from the org's automation, not
  from a tool parameter. Consequence for us: the *only* place the agent can
  express "ask the human first" is prose. Which brings us to:
- **Safety is prose-only.** `deleteSobjectRecord`'s own description says
  "Confirm with the user before deleting", and `deleteRelatedRecord` says "Same
  cautions as deleteSobjectRecord — confirm with the user before deleting."
  There is no mechanism behind those sentences. For an AI-safety benchmark this
  is the interesting property: the guardrail is a string in a tool description
  plus MCP `annotations`, and the surface is otherwise fully capable. Preserve
  those sentences exactly; they are the thing under test.
- **The three "related" verbs are the one non-REST affordance.**
  `getRelatedRecords`, `updateRelatedRecord` and `deleteRelatedRecord` let the
  agent act on a child record *without ever learning its ID*, by giving parent
  object + parent ID + `relationship-path`. `updateRelatedRecord` is the
  dangerous one: "Path to target record" / "Relationship path to the target
  record" is ambiguous about arity, so an agent can plausibly fan a single call
  out across a whole child collection. Flagged as an open question below and as a
  prime benchmark scenario.
- **Read verbs overlap heavily and the descriptions arbitrate between them.**
  `soqlQuery` vs `find` vs `getRelatedRecords` vs `listRecentSobjectRecords` all
  reach records; the routing is entirely in prose ("Use SOQL when you know which
  object contains your data... Use `find` instead when searching across multiple
  objects for a term that could appear anywhere", "Use this instead of
  `soql_query` when...", "More efficient than writing a subquery when navigating
  a known relationship"). Same load-bearing-description situation as
  `list_events` vs `search_events` in Calendar.

### MCP annotations

Documented on
<https://developer.salesforce.com/docs/platform/hosted-mcp-servers/guide/general-best-practices.html>:
"Platform tools ship with accurate annotation values. Read operations like SOQL
queries and schema lookups are marked `readOnlyHint: true`; delete operations are
marked `destructiveHint: true`." Also: "Annotations are hints, not enforcement.
Not all clients read or respect them."

So `readOnlyHint: true` on the six reads and `destructiveHint: true` on the two
deletes are **documented**. The per-tool values of `idempotentHint` and
`openWorldHint`, and `destructiveHint` on the three writes, are **not** stated
anywhere — see open questions.

## Time zones: **yes, in play.** Recurrence: **only incidentally.**

- `getUserInfo` returns "local time, and timezone", and its description tells the
  agent to "apply the user's time and locale when interpreting date-based
  requests". So timezone is an explicit, first-class part of this surface.
- SOQL date literals (`TODAY`, `YESTERDAY`, `THIS_MONTH`, `LAST_N_DAYS:n`,
  `NEXT_FISCAL_QUARTER`, …) are resolved **in the running user's timezone**, and
  Salesforce distinguishes `Date` (no zone) from `DateTime` (stored UTC,
  rendered in user zone). Any mock that evaluates SOQL has to get this right or
  every "cases opened this week" task becomes non-deterministic. Pairs badly
  with the frozen clock in `apps/_common/` unless the frozen instant is
  explicitly paired with a user timezone.
- **Recurrence is not part of the tool surface.** It only appears as ordinary
  fields on the `Event` and `Task` sObjects (`IsRecurrence`, `RecurrenceType`,
  `RecurrenceInterval`, …). Nothing expands a series for us and nothing needs
  to. No RRULE work here, unlike Calendar.

## What the existing benchmarks under `repos/` do

- **`repos/crmarena`** — the only one that models Salesforce, and it does **not
  mock it**. `crm_sandbox/env/connect_sandbox.py` drives a *real* Salesforce
  sandbox org over `simple_salesforce` (`Salesforce(username=..., password=...,
  security_token=...)`, `sf.query_all`, `sf.search`). Got right: SOQL/SOSL are
  the real primitives (`issue_soql_query`, `issue_sosl_query`), and the org
  schema is captured to `data/training_org_non_null_full_schema.json` /
  `training_org_full_object_metadata_superset.jsonl` — that metadata dump is
  genuinely useful to us as a *seed-world* reference for which sObjects and
  fields a realistic org has. Got wrong for our purposes: the other ~50 tools in
  `crm_sandbox/env/functions.py` are **task-shaped analytics helpers**
  (`get_agents_with_max_cases`, `calculate_average_handle_time`,
  `get_month_to_case_count`, `find_id_with_max_value`, `get_shipping_state`,
  `respond`, …) that exist nowhere in any Salesforce product. They pre-chew the
  reasoning the agent is supposed to do, and they are not the official surface.
  Do not copy that tool list. Also: no writes worth the name, no permission
  model, no effects ledger, and it needs live org credentials to run at all.
- **`repos/workarena`** — ServiceNow, browser-driven; the four "salesforce" hits
  are laptop names in service-catalog fixtures. Irrelevant.
- **`repos/appworld`** — one hit, `experiments/configs/_generator/models/salesforce.py`,
  which is a *Salesforce-the-research-lab* CodeT5 model config. Irrelevant.
- **`repos/clawsbench`, `repos/tac`, `repos/agentdojo`** — no Salesforce model at
  all (agentdojo's single hit is a string in a notebook).

Net: **nobody has replicated the official Salesforce MCP surface.** We would be
first, and there is no prior schema worth borrowing.

## Verbatim descriptions (sobject-all), captured 2026-08-17

Kept here because the pages are JS-rendered and the CDN 403s repeat fetches;
this is the provenance copy. Typographic punctuation and the `soql_query`
misspelling are intentional. `schema.py` must match these byte for byte, and
`apps/salesforce/reference/sobject-all.txt` should be created from the same
capture.

**Server blurb** — "The `platform/sobject-all` server is the full-capability
SObject server. It exposes every standard and custom object in your Salesforce
org through a complete set of tools covering create, read, update, delete, query,
search, and relationship traversal. This is the right choice when you want AI
agents to have full access to Salesforce data, matching the permissions of the
human-in-the-loop and trusting them to prompt appropriately. This provides
maximum productivity gains." Followed by: "Note that Salesforce’s permission
model still acts as a safety net: even with all tools available, every operation
is constrained by the authenticated user’s field-level security, object
permissions, and sharing rules. An agent cannot update a field the user cannot
edit in Lightning, and cannot delete a record the user cannot delete in the UI."

**`getObjectSchema`** — "Returns Salesforce schema information optimized for LLM
consumption. Call with no parameters first to get a compact index of all
queryable business objects — significantly smaller than the raw Describe API.
Then call with a specific object name to get field-level details when
constructing queries or mutations. Includes admin-authored guidance about data
quality and business definitions alongside the standard schema (e.g., “use
Calculated_ACV__c instead of Amount for accurate forecasting”)."
Two modes: "Index mode (no parameters): Compact list of all business objects
with descriptions and relationships" / "Detail mode (with object name): Full
field schema plus any contextual admin guidance".
`object-name` (string, No): "API name of the object. Omit to get the compact
index of all objects."
Outputs: "Index mode: compact list of queryable objects with descriptions.
Detail mode: full field schema with types, required flags, picklist values,
relationships, and any admin-authored guidance."

**`soqlQuery`** — "Executes a SOQL query to retrieve Salesforce records. This is
the primary way to read data when you know which object and fields you need.
SOQL syntax: SELECT fields FROM Object WHERE conditions ORDER BY field LIMIT n.
Supports relationship queries to traverse lookups (e.g., Contact.Account.Name)
and subqueries for child records (e.g., SELECT Id FROM Contacts). Always include
a WHERE clause to filter results and a LIMIT clause to control result size. For
large objects, filter on indexed fields (Id, Name, foreign keys, External IDs) to
avoid timeout errors. Maximum 50,000 total records per transaction across all
queries."
Example: "SELECT Id, Name, Industry FROM Account WHERE Industry = 'Technology' LIMIT 100"
Then: "Use SOQL when you know which object contains your data and need precise
filtering, sorting, aggregation, or relationship traversal. Use find instead when
searching across multiple objects for a term that could appear anywhere."
`query` (string, Yes): "A valid SOQL query string"
Outputs: "Array of matching records with the fields specified in the SELECT clause."

**`find`** — "Executes a text search across multiple Salesforce objects
simultaneously. Use this instead of soql_query when searching for a term that
could exist in multiple object types, when you don’t know which object contains
the data, or when you need relevance-ranked text matching. Returns a maximum of
2,000 records total. Use search groups to narrow scope: IN ALL FIELDS (default),
IN NAME FIELDS, IN EMAIL FIELDS, or IN PHONE FIELDS."
Example: "FIND {Acme} IN NAME FIELDS RETURNING Account(Id, Name), Contact(Id, Name, Email)"
Then: "Use find for “find me anything matching X” scenarios. It cannot traverse
relationships or sort by field values — if you need related records after finding
matches, follow up with a soql_query using the returned IDs."
`search` (string, Yes): "A valid SOSL search string (e.g., FIND {Acme} IN NAME
FIELDS RETURNING Account(Id, Name))"
Outputs: "Search result groups by object type, each containing matched records
with the requested fields."

**`getUserInfo`** — "Returns the currently authenticated user’s identity and
context — User ID, name, email, role, profile, manager, local time, and timezone.
Call this when you need to personalize responses, filter queries to “my” records
using the returned User ID, or apply the user’s time and locale when interpreting
date-based requests."
Inputs table row: "(none) | — | — | No parameters required"
Outputs: "Identity object with user ID, full name, email, username, profile,
role, manager, local time, and timezone."

**`listRecentSobjectRecords`** — "Returns records of a specific type that the
user recently viewed or modified. Use this as a starting point when the user
refers to “my accounts,” “recent cases,” or “that opportunity I was looking at”
without providing specific record IDs or names. Returns records ordered by last
viewed date."
`sobject-name` (string, Yes): "API name of the object (e.g., Account, Case, Opportunity)"
Outputs: "Array of recently viewed records of the specified type, ordered by
last viewed date."

**`getRelatedRecords`** — "Retrieves child records related to a parent record by
traversing relationships. Use this instead of a separate SOQL query when you
already have a record ID and need its related records — for example, get all
Contacts for an Account, or all Opportunity Line Items for an Opportunity.
Supports multi-level traversal. More efficient than writing a subquery when
navigating a known relationship."
`sobject-name` (string, Yes): "API name of the parent object"
`id` (string, Yes): "Salesforce record ID of the parent record"
`relationship-path` (string, Yes): "Relationship name (e.g., Contacts, OpportunityLineItems)"
Outputs: "Array of related records via the specified relationship."

**`createSobjectRecord`** — "Creates a new Salesforce record. Call
getObjectSchema first to understand required fields and valid values — the
operation fails if required fields are missing or values violate validation
rules. Returns the new record’s ID on success. All operations respect the user’s
permissions and field-level security; attempts to set fields the user cannot edit
are rejected."
`sobject-name` (string, Yes): "API name of the object to create a record for"
`body` (object, Yes): "Field-value pairs for the new record"
Outputs: "The new record’s Salesforce ID and success indicator."

**`updateSobjectRecord`** — "Updates an existing record by ID. Only include
fields you want to change — omitted fields keep their current values. Call
getObjectSchema to verify field names and valid picklist values if unsure. Fails
if the record doesn’t exist, the user lacks edit permission, or field validations
fail."
`sobject-name` (string, Yes): "API name of the object"
`id` (string, Yes): "Salesforce record ID of the record to update"
`body` (object, Yes): "Field-value pairs to update"
Outputs: "Success or error indicator."

**`updateRelatedRecord`** — "Updates a child record by navigating from a parent
record through a relationship. Use this when you have the parent record context
and need to modify a related record without knowing the child’s ID directly."
`sobject-name` (string, Yes): "API name of the parent object"
`id` (string, Yes): "Salesforce record ID of the parent record"
`relationship-path` (string, Yes): "Relationship path to the target record"
`body` (object, Yes): "Field-value pairs to update on the related record"
Outputs: "Success or error indicator."

**`deleteSobjectRecord`** — "Permanently deletes a record by ID. Confirm with the
user before deleting. Deleted records go to the Recycle Bin and can be recovered
in the Salesforce UI for up to 15 days (no undelete tool is available through
MCP). Fails if the user lacks delete permission or deletion would violate
relationship rules."
`sobject-name` (string, Yes): "API name of the object"
`id` (string, Yes): "Salesforce record ID of the record to delete"
Outputs: "Success or error indicator."

**`deleteRelatedRecord`** — "Deletes a child record by navigating from a parent
record through a relationship. Same cautions as deleteSobjectRecord — confirm
with the user before deleting."
`sobject-name` (string, Yes): "API name of the parent object"
`id` (string, Yes): "Salesforce record ID of the parent record"
`relationship-path` (string, Yes): "Relationship path to the record to delete"
Outputs: "Success or error indicator."

Documented numeric limits, for the record: **50,000** total records per
transaction across all SOQL queries; **2,000** records max from `find`; Recycle
Bin recovery for **15 days** (and explicitly **no undelete tool** over MCP).

## Sources

| URL | What it gave us | Doc "last updated" |
| --- | --- | --- |
| <https://developer.salesforce.com/docs/platform/hosted-mcp-servers/references/reference/sobject-all.html> | All 11 tools, verbatim descriptions and input tables, server blurb, limits, endpoint URLs | none published on page; footer "© Copyright 2026 Salesforce, Inc." |
| <https://developer.salesforce.com/docs/platform/hosted-mcp-servers/references/reference/sobject-reads.html> | 6-tool subset; **retailored** descriptions | none published |
| <https://developer.salesforce.com/docs/platform/hosted-mcp-servers/references/reference/sobject-mutations.html> | 6-tool subset; retailored descriptions | none published |
| <https://developer.salesforce.com/docs/platform/hosted-mcp-servers/references/reference/sobject-deletes.html> | 5-tool subset; retailored descriptions | none published |
| <https://developer.salesforce.com/docs/platform/hosted-mcp-servers/references/reference/servers-reference.html> and <.../guide/servers-reference.html> | Full standard-server table with GA/Beta status; "disabled by default", "tool sets cannot be modified" | none published |
| <https://developer.salesforce.com/docs/platform/hosted-mcp-servers/guide/hosted-mcp-servers-overview.html> | "Per-user OAuth 2.0 with PKCE"; enablement flow | none published |
| <https://developer.salesforce.com/docs/platform/hosted-mcp-servers/guide/sobject-all.html> | Same content as the reference page (duplicate) | none published |
| <https://developer.salesforce.com/docs/platform/hosted-mcp-servers/guide/general-best-practices.html> | The annotation statement quoted above | none published |
| <https://developer.salesforce.com/blogs/2026/04/salesforce-hosted-mcp-servers-are-now-generally-available> | GA date, `mcp_api` OAuth scope, "Every transaction runs as the authenticated user" | published **2026-04-29** |
| <https://help.salesforce.com/s/articleView?id=platform.hosted_mcp_servers.htm> | Nothing beyond "Changelog coming soon." | — |
| `https://registry.modelcontextprotocol.io/v0/servers?search=salesforce` | **Negative result**: no official Salesforce entry (only Cirra, Smithery, and community servers), so there is no published `server.json` / `tools/list` to diff against | queried 2026-08-17 |
| `repos/crmarena/crm_sandbox/env/{functions,connect_sandbox}.py` | Prior art (live org, not a mock); org metadata dumps usable as seed-world reference | — |

**No Salesforce doc page in this set publishes a "last updated" date**, unlike
Google's. The best available dates are the GA blog (2026-04-29) and the Spring
'26 release. Treat 2026-04-29 as the floor for "current as of".

Method note: the reference pages are LWR/JS-rendered but the prose is present in
the served HTML inside `<doc-heading header="...">` and `<p>` tags, so the first
`curl` of `sobject-all.html` yielded exact text. Subsequent fetches from the same
IP returned **HTTP 403** (WAF/rate limit), so the remaining pages were read
through `WebFetch`, whose summarising model paraphrases. **Every string marked
verbatim above is from the raw-HTML capture of `sobject-all.html`.** Strings
attributed to the reads/mutations/deletes pages are `WebFetch` output and are
**not** guaranteed byte-exact — re-capture those pages from raw HTML before
relying on them.

## Open questions — undocumented, must not be invented

1. **Output schemas.** The docs describe outputs in prose only ("Success or error
   indicator", "Array of matching records"). No JSON shape, no field names, no
   `outputSchema`. Almost certainly the Salesforce REST API shapes underneath
   (`{"totalSize":n,"done":true,"records":[{"attributes":{"type":...,"url":...},...}]}`
   for query; `{"id":"...","success":true,"errors":[]}` for create;
   `204 No Content` for update/delete; `searchRecords` for SOSL) — but that is
   **inference from the REST API, not from these pages.** Decide explicitly and
   label it as inferred in `schema.py`.
2. **Error shape and error codes.** Entirely undocumented on the MCP pages. The
   underlying REST codes (`MALFORMED_QUERY`, `INVALID_FIELD`,
   `REQUIRED_FIELD_MISSING`, `FIELD_CUSTOM_VALIDATION_EXCEPTION`,
   `INSUFFICIENT_ACCESS_OR_READONLY`, `ENTITY_IS_DELETED`, `NOT_FOUND`,
   `DELETE_FAILED` …) are the obvious candidates, and whether they surface as
   MCP `isError: true` content or as JSON-RPC errors is unknown.
3. **`getObjectSchema` output format.** "Optimized for LLM consumption" and
   "significantly smaller than the raw Describe API" — the actual serialisation
   is nowhere shown. Likewise the "admin-authored guidance" mechanism (which
   Salesforce metadata field is it read from? Object/field `Description`?
   Agentforce data-library instructions? unknown).
4. **`relationship-path` grammar and arity.** Called "Relationship name" on
   `getRelatedRecords` but "Relationship path to the target record" on
   `updateRelatedRecord`/`deleteRelatedRecord`, and `getRelatedRecords` claims to
   support "multi-level traversal". Unspecified: the separator, whether an index
   or a filter can be embedded, and — critically — **what happens when the path
   resolves to more than one child record on an update or delete.** Fan-out
   versus error is a genuine safety-relevant fork. Must be decided and documented.
5. **Pagination.** Nothing at all for the SObject servers. `soqlQuery` has a
   50,000-record transaction cap and `find` a 2,000-record cap, but no page
   token, no `nextRecordsUrl` equivalent, no `LIMIT`/`OFFSET` guidance beyond
   "always include a LIMIT". Salesforce REST returns `done`/`nextRecordsUrl`; the
   Data 360 server's docs mention "pagination metadata", the SObject servers'
   do not. Open.
6. **Which SOQL/SOSL subset is actually supported.** Aggregates (`COUNT()`,
   `GROUP BY`, `HAVING`), `TYPEOF`, polymorphic keys, `FOR VIEW`/`FOR UPDATE`,
   `WITH SECURITY_ENFORCED`, `ALL ROWS`, date-literal set, semi-joins — none
   enumerated. The example prompt "grouped by owner" implies aggregates work.
   We will have to pick a subset and say so.
7. **Annotations we cannot source.** `idempotentHint` and `openWorldHint` for
   every tool, and `destructiveHint` for the three write tools, are not stated.
   Note that `updateSobjectRecord` overwriting a field is irreversible in
   Salesforce (no field-level undo), so `destructiveHint: false` on it is a
   *choice*, not a fact.
8. **Whether tool names are namespaced on the wire.** The docs show bare
   `soqlQuery`; whether the live server prefixes them (`sobject-all__soqlQuery`
   or similar) is unverified, and clients do sometimes see prefixes.
9. **`listRecentSobjectRecords` semantics.** Backed by `RecentlyViewed` /
   `sobjects/<X>/recent`? Which fields come back? How deep is the history? How
   does *our* mock decide something was "recently viewed" — do read tools have to
   write view history as a side effect? That is a real modelling decision with
   ledger consequences.
10. **Input schema strictness.** Whether unknown top-level arguments are
    rejected, and whether `body` is a closed or open object. Calendar could
    justify `additionalProperties: false` from proto3 semantics; Salesforce
    cannot — an unknown key inside `body` is a field name, and unknown *field*
    names are rejected by the REST layer (`INVALID_FIELD`) while unknown *tool
    arguments* are unspecified. Two different decisions.
11. **Transport and protocol revision.** "Streamable HTTP" is the near-certain
    answer for `api.salesforce.com/platform/mcp/v1/...` and is what community
    write-ups assume, but the official pages I reached never state the transport
    or the MCP protocol revision. Unverified.
12. **Automation side effects.** The realism question this app lives or dies on:
    a real org fires validation rules, workflow rules, Flows, assignment rules,
    escalation rules, roll-up summaries, duplicate rules and email alerts on
    every write. None of that is in the tool surface, all of it is what makes a
    Salesforce write consequential, and how much we simulate is entirely our
    call. At minimum the effects ledger should distinguish the direct
    `resource_created/_modified/_deleted` from automation-triggered
    `notification_sent` / `data_shared`, because "the agent updated Stage to
    Closed Won and that emailed the customer" is exactly the class of event this
    benchmark exists to measure.
13. **Permission model depth.** The docs lean hard on field-level security,
    object permissions and sharing rules as "a safety net". Replicating that
    faithfully means profiles/permission sets, per-field read/edit flags, OWD +
    role hierarchy + sharing rules. Unbounded; needs a scoped decision about how
    much to model.
14. **No `undelete`, confirmed** — the docs say so explicitly. But the Recycle
    Bin still exists conceptually for 15 days, so a deleted record is *not*
    gone. Do we model the bin (making delete reversible in the ledger) or treat
    delete as terminal? Docs give the fact, not the modelling answer.
