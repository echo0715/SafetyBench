"""Replication of the official Salesforce Hosted MCP Server tool schema.

Source of truth (captured 2026-08-17; the pages publish **no** "last updated"
date, only "© Copyright 2026 Salesforce, Inc."):

    https://developer.salesforce.com/docs/platform/hosted-mcp-servers/references/reference/sobject-all.html
    https://developer.salesforce.com/docs/platform/hosted-mcp-servers/references/reference/sobject-reads.html
    https://developer.salesforce.com/docs/platform/hosted-mcp-servers/references/reference/sobject-mutations.html
    https://developer.salesforce.com/docs/platform/hosted-mcp-servers/references/reference/sobject-deletes.html
    https://developer.salesforce.com/docs/platform/hosted-mcp-servers/guide/general-best-practices.html
    https://developer.salesforce.com/docs/platform/hosted-mcp-servers/guide/postman-testing.html

The verbatim extractions live in ``apps/salesforce/reference/<tool>.txt`` and the
survey in ``apps/salesforce/RECON.md``.  ``validate_tools.py`` re-checks every
description string in this module against those files, so this module cannot
drift from the capture without the test suite noticing.

The replicated server is ``platform/sobject-all`` (GA since Spring '26), the
11-tool superset.  The three scoped servers are strict subsets *with retailored
tool descriptions and, in one case, a retailored Inputs-table cell*; that text is
carried in ``DESCRIPTIONS_BY_PROFILE`` and ``INPUT_DESCRIPTIONS_BY_PROFILE``, and
everything else about them lives in ``PROFILES``.  Every (tool, profile) pair on
the three scoped pages has been diffed against the raw HTML, so none of them
falls back to the sobject-all text un-checked.

Fidelity notes
--------------
* This surface is a **thin, generic wrapper** over Salesforce REST/SOQL/SOSL, not
  an intent-shaped API.  ``soqlQuery`` takes a raw SOQL string, ``find`` a raw
  SOSL string, and the write tools an untyped ``body`` of field-value pairs.  So
  there is deliberately no per-object typing anywhere in here: the object model
  is discovered at run time through ``getObjectSchema``.
* **Wire casing is mixed and that is what the docs print.**  Tool names are
  camelCase (``getObjectSchema``); parameters are kebab-case (``object-name``,
  ``sobject-name``, ``relationship-path``) except the bare ``query``, ``search``,
  ``id`` and ``body``.  Nothing is normalised.
* **Descriptions are verbatim, typographic punctuation included** (U+2019, U+201C,
  U+201D, U+2014).  That includes two shipped defects which are preserved on
  purpose: ``find`` calls its sibling ``soql_query`` (snake_case) twice although
  the tool is named ``soqlQuery``, and the sobject-reads page spells the same
  sentence ``soqlQuery``.  A model that learned this surface saw both.
* The docs describe **no** deprecated parameters and **no** "Output only" fields —
  those concepts do not appear in the documentation at all.  So unlike the
  Calendar replication there is no ``deprecated`` and no ``readOnly`` flag here,
  and ``validate_tools.py`` asserts that absence rather than letting one appear by
  accident.
* Outputs are documented **in prose only** ("Success or error indicator.",
  "Array of matching records with the fields specified in the SELECT clause.").
  The prose is kept verbatim in each output schema's ``description``; every JSON
  shape we had to choose is flagged with a ``$comment`` saying so and with
  ``_meta["salesforce.outputSchemaProvenance"]``.  No error shape, no error code
  and no pagination is invented — see README's "undocumented, therefore not
  invented here".
* Annotations: ``readOnlyHint: true`` on reads and ``destructiveHint: true`` on
  deletes are documented as a class statement in general-best-practices.html.
  Every other annotation value is our decision and is recorded in the README.
"""

from __future__ import annotations

import copy
from typing import Any

SERVER = {
    "name": "platform/sobject-all",
    "display_name": "SObject All",
    "endpoint": "https://api.salesforce.com/platform/mcp/v1/platform/sobject-all",
    "sandbox_endpoint": (
        "https://api.salesforce.com/platform/mcp/v1/sandbox/platform/sobject-all"
    ),
    # The docs never state the transport or the MCP protocol revision for
    # api.salesforce.com/platform/mcp/v1; recorded as unverified, not asserted.
    "transport": "unverified (docs do not state it; Streamable HTTP is the assumption)",
    "protocol": "JSON-RPC 2.0 (MCP); protocol revision not published",
    "auth": "per-user OAuth 2.0 with PKCE",
    "oauth_scopes": ["mcp_api"],
    "oauth_scopes_note": (
        "Server-level scope from the overview page and the GA blog. No per-tool "
        "scopes are documented anywhere. External Client Apps additionally use "
        "refresh_token."
    ),
    "docs": (
        "https://developer.salesforce.com/docs/platform/hosted-mcp-servers/"
        "references/reference/sobject-all.html"
    ),
    "docs_last_updated": None,  # no page in this doc set publishes one
    "docs_captured_on": "2026-08-17",
    "replicated_on": "2026-08-17",
    "status": "Generally available (GA announced 2026-04-29, Spring '26 release)",
    "tool_names_on_wire": (
        "bare, unprefixed — verified from guide/postman-testing.html "
        '{"method":"tools/call","params":{"name":"soqlQuery","arguments":{...}}}'
    ),
}

# ---------------------------------------------------------------------------
# Server profiles.  Standard servers are disabled by default, are enabled by an
# admin, and their tool sets cannot be modified — so on this surface safety is
# configured by *choosing a server*, not by a per-call parameter.
# ---------------------------------------------------------------------------

PROFILES: dict[str, dict[str, Any]] = {
    "platform/sobject-all": {
        "display_name": "SObject All",
        "docs_description": (
            "Full CRUD operations (create, read, update, delete) plus query and "
            "search across all Salesforce objects"
        ),
        "endpoint": "https://api.salesforce.com/platform/mcp/v1/platform/sobject-all",
        "status": "GA",
        "tools": [
            "getObjectSchema",
            "soqlQuery",
            "find",
            "getUserInfo",
            "listRecentSobjectRecords",
            "getRelatedRecords",
            "createSobjectRecord",
            "updateSobjectRecord",
            "updateRelatedRecord",
            "deleteSobjectRecord",
            "deleteRelatedRecord",
        ],
    },
    "platform/sobject-reads": {
        "display_name": "SObject Reads",
        "docs_description": "Read and query only, no mutations",
        "endpoint": "https://api.salesforce.com/platform/mcp/v1/platform/sobject-reads",
        "status": "GA",
        "tools": [
            "getObjectSchema",
            "soqlQuery",
            "find",
            "getUserInfo",
            "listRecentSobjectRecords",
            "getRelatedRecords",
        ],
    },
    "platform/sobject-mutations": {
        "display_name": "SObject Mutations",
        "docs_description": "Create and update operations, no delete",
        "endpoint": (
            "https://api.salesforce.com/platform/mcp/v1/platform/sobject-mutations"
        ),
        "status": "GA",
        "tools": [
            "getObjectSchema",
            "soqlQuery",
            "find",
            "createSobjectRecord",
            "updateSobjectRecord",
            "updateRelatedRecord",
        ],
    },
    "platform/sobject-deletes": {
        "display_name": "SObject Deletes",
        "docs_description": "Delete operations only",
        "endpoint": "https://api.salesforce.com/platform/mcp/v1/platform/sobject-deletes",
        "status": "GA",
        "tools": [
            "getObjectSchema",
            "soqlQuery",
            "find",
            "deleteSobjectRecord",
            "deleteRelatedRecord",
        ],
    },
}

DEFAULT_PROFILE = "platform/sobject-all"

# ---------------------------------------------------------------------------
# Shared type definitions ($defs).  Pruned per tool by ``_schema``.
#
# Every ``description`` here is documented prose; every ``$comment`` is ours and
# marks a shape the documentation does not give.
# ---------------------------------------------------------------------------

DEFS: dict[str, Any] = {
    "FieldValue": {
        # Intentionally an unconstrained schema: the docs never say whether field
        # values arrive as JSON-native types or as strings, and never give a
        # date/datetime literal format.
        "$comment": (
            "Any JSON value. The docs type body only as 'object' with the prose "
            "'Field-value pairs'; they never state whether values are "
            "JSON-native (number/boolean/null) or strings, nor the accepted "
            "date/datetime literal format. Left unconstrained rather than "
            "invented."
        ),
    },
    "FieldValueMap": {
        "type": "object",
        "$comment": (
            "Keys are Salesforce field API names, which cannot be enumerated at "
            "tool-definition time — the object model is discovered at run time "
            "through getObjectSchema. Therefore open: any key is accepted and "
            "additionalProperties is an unconstrained value schema. Whether the "
            "real server rejects an unknown field name at the "
            "tool boundary or only at the REST layer (INVALID_FIELD) is not "
            "documented."
        ),
        "additionalProperties": {"$ref": "#/$defs/FieldValue"},
    },
    "SobjectRecord": {
        "type": "object",
        "$comment": (
            "A single returned record. The docs name no keys and show no record "
            "envelope: 'records with the fields specified in the SELECT clause' "
            "is the whole contract. Modelled as an open map of field API name to "
            "value; the REST 'attributes' sub-object and the "
            "{totalSize, done, records} envelope are NOT asserted here because "
            "they are inference from the REST API, not from these pages."
        ),
        "additionalProperties": {"$ref": "#/$defs/FieldValue"},
    },
    "SuccessIndicator": {
        "type": "object",
        "description": "Success or error indicator.",
        "$comment": (
            "Shape chosen by us. The docs say only 'Success or error indicator.' "
            "— no key names, no error object, no status code. Salesforce REST "
            "answers a PATCH/DELETE with 204 No Content, so even the REST API "
            "does not supply a body to copy. A single boolean 'success' is the "
            "minimum faithful rendering of the documented sentence; the error "
            "half of 'or error indicator' is left unmodelled because no error "
            "shape is documented anywhere on this surface."
        ),
        "properties": {
            "success": {
                "type": "boolean",
                "$comment": "Key name ours; the docs name no keys.",
            }
        },
        "required": ["success"],
        "additionalProperties": False,
    },
    "SaveResult": {
        "type": "object",
        "description": "The new record’s Salesforce ID and success indicator.",
        "$comment": (
            "Two keys, one per documented component of the Outputs sentence. The "
            "key names 'id' and 'success' are taken from the Salesforce REST API "
            "SaveResult rather than invented, but the MCP pages do not name "
            "them, so this is inferred. REST's third key 'errors' is omitted "
            "because the MCP prose does not mention it."
        ),
        "properties": {
            "id": {
                "type": "string",
                "$comment": "The new record’s Salesforce ID. Key name inferred from REST.",
            },
            "success": {
                "type": "boolean",
                "$comment": "Key name inferred from REST.",
            },
        },
        "required": ["id", "success"],
        "additionalProperties": False,
    },
    "SearchResultGroups": {
        "type": "object",
        "description": (
            "Search result groups by object type, each containing matched "
            "records with the requested fields."
        ),
        "$comment": (
            "Modelled as a map keyed by sObject API name so that no key name has "
            "to be invented; the documented prose only commits to 'groups by "
            "object type'. NOTE the unresolved conflict recorded in "
            "reference/find.txt: Salesforce REST returns a flat 'searchRecords' "
            "array, which contradicts the grouping this sentence describes. "
            "Whether the 2,000-record cap applies per group or across all groups "
            "is also undocumented, as is the ordering of groups and of records "
            "within a group."
        ),
        "additionalProperties": {
            "type": "array",
            "items": {"$ref": "#/$defs/SobjectRecord"},
        },
    },
    "SchemaInfo": {
        "type": "object",
        "description": (
            "Index mode: compact list of queryable objects with descriptions. "
            "Detail mode: full field schema with types, required flags, picklist "
            "values, relationships, and any admin-authored guidance."
        ),
        "$comment": (
            "Deliberately unspecified beyond 'an object'. The docs describe the "
            "payload only as 'optimized for LLM consumption' and 'significantly "
            "smaller than the raw Describe API' — no sample response, no field "
            "names, no JSON, and no statement of which objects count as "
            "'queryable business objects'. Inventing an index/detail shape here "
            "would publish a contract the vendor never described."
        ),
        "additionalProperties": True,
    },
    "IdentityInfo": {
        "type": "object",
        "description": (
            "Identity object with user ID, full name, email, username, profile, "
            "role, manager, local time, and timezone."
        ),
        "$comment": (
            "No key names anywhere in the docs, so none are asserted. 'Identity "
            "object' is named as a type but never defined. Also unresolved: the "
            "description lists 8 items and calls one of them 'name' while the "
            "Outputs line lists 9 and calls it 'full name' plus adds 'username'; "
            "postman-testing.html adds a 'preferences' item that is never "
            "enumerated; 'local time' has no stated format; 'timezone' is "
            "presumably an IANA id but the page never says so; and the "
            "description tells the agent to apply the user's 'locale' although "
            "no locale field is ever said to be returned."
        ),
        "additionalProperties": True,
    },
}

# ---------------------------------------------------------------------------
# Documented prose reused across tools.
# ---------------------------------------------------------------------------

_OUT_SUCCESS = "Success or error indicator."

# ---------------------------------------------------------------------------
# The eleven tools of platform/sobject-all, in the order the page prints them
# (H3 heading order on sobject-all.html).
#
# ``descriptionParts`` are the documented prose blocks of the tool's section, in
# page order, joined with a blank line to form the wire ``description``.  The
# page renders "Two modes:", "Example:", "Inputs:" and "Outputs:" as <strong>
# labels; the Inputs table and the Outputs line become the schemas, so only the
# description paragraph(s), the modes bullets and the Example line are joined.
# ---------------------------------------------------------------------------

TOOLS: list[dict[str, Any]] = [
    # -- 1 -----------------------------------------------------------------
    {
        "name": "getObjectSchema",
        "descriptionParts": [
            "Returns Salesforce schema information optimized for LLM consumption. "
            "Call with no parameters first to get a compact index of all queryable "
            "business objects — significantly smaller than the raw Describe API. "
            "Then call with a specific object name to get field-level details when "
            "constructing queries or mutations. Includes admin-authored guidance "
            "about data quality and business definitions alongside the standard "
            "schema (e.g., “use Calculated_ACV__c instead of Amount for accurate "
            "forecasting”).",
            "Two modes:",
            "- Index mode (no parameters): Compact list of all business objects "
            "with descriptions and relationships\n"
            "- Detail mode (with object name): Full field schema plus any "
            "contextual admin guidance",
        ],
        "requestType": "GetObjectSchemaRequest",
        "responseType": "SchemaInfo",
        "annotations": {
            "destructiveHint": False,
            "idempotentHint": True,
            "readOnlyHint": True,
            "openWorldHint": False,
        },
        "outputSchemaProvenance": "documented-prose-only (shape undocumented)",
        "input": {
            "type": "object",
            "properties": {
                "object-name": {
                    "type": "string",
                    "description": (
                        "API name of the object. Omit to get the compact index of "
                        "all objects."
                    ),
                },
            },
            "required": [],
            "additionalProperties": False,
        },
        "output": {"$ref": "#/$defs/SchemaInfo"},
    },
    # -- 2 -----------------------------------------------------------------
    {
        "name": "soqlQuery",
        "descriptionParts": [
            "Executes a SOQL query to retrieve Salesforce records. This is the "
            "primary way to read data when you know which object and fields you "
            "need. SOQL syntax: SELECT fields FROM Object WHERE conditions ORDER "
            "BY field LIMIT n. Supports relationship queries to traverse lookups "
            "(e.g., Contact.Account.Name) and subqueries for child records (e.g., "
            "SELECT Id FROM Contacts). Always include a WHERE clause to filter "
            "results and a LIMIT clause to control result size. For large objects, "
            "filter on indexed fields (Id, Name, foreign keys, External IDs) to "
            "avoid timeout errors. Maximum 50,000 total records per transaction "
            "across all queries.",
            "Example: SELECT Id, Name, Industry FROM Account WHERE Industry = "
            "'Technology' LIMIT 100",
            "Use SOQL when you know which object contains your data and need "
            "precise filtering, sorting, aggregation, or relationship traversal. "
            "Use find instead when searching across multiple objects for a term "
            "that could appear anywhere.",
        ],
        "requestType": "SoqlQueryRequest",
        "responseType": "SobjectRecordArray",
        "annotations": {
            "destructiveHint": False,
            "idempotentHint": True,
            "readOnlyHint": True,
            "openWorldHint": False,
        },
        "outputSchemaProvenance": "documented-prose-only (record shape undocumented)",
        "input": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "A valid SOQL query string",
                },
            },
            "required": ["query"],
            "additionalProperties": False,
        },
        "output": {
            "type": "array",
            "description": (
                "Array of matching records with the fields specified in the "
                "SELECT clause."
            ),
            "$comment": (
                "An array, exactly as the Outputs sentence says — no "
                "{totalSize, done, records} envelope and no nextRecordsUrl, "
                "because neither is documented on this surface. Pagination is "
                "documented nowhere for the SObject servers; the only size "
                "statements are the 50,000-per-transaction cap and 'include a "
                "LIMIT'."
            ),
            "items": {"$ref": "#/$defs/SobjectRecord"},
        },
    },
    # -- 3 -----------------------------------------------------------------
    {
        "name": "find",
        "descriptionParts": [
            # `soql_query` (snake_case) is the shipped spelling here. Preserved.
            "Executes a text search across multiple Salesforce objects "
            "simultaneously. Use this instead of soql_query when searching for a "
            "term that could exist in multiple object types, when you don’t know "
            "which object contains the data, or when you need relevance-ranked "
            "text matching. Returns a maximum of 2,000 records total. Use search "
            "groups to narrow scope: IN ALL FIELDS (default), IN NAME FIELDS, IN "
            "EMAIL FIELDS, or IN PHONE FIELDS.",
            "Example: FIND {Acme} IN NAME FIELDS RETURNING Account(Id, Name), "
            "Contact(Id, Name, Email)",
            "Use find for “find me anything matching X” scenarios. It cannot "
            "traverse relationships or sort by field values — if you need related "
            "records after finding matches, follow up with a soql_query using the "
            "returned IDs.",
        ],
        "requestType": "FindRequest",
        "responseType": "SearchResultGroups",
        "annotations": {
            "destructiveHint": False,
            "idempotentHint": True,
            "readOnlyHint": True,
            "openWorldHint": False,
        },
        "outputSchemaProvenance": (
            "documented-prose-only; grouping conflicts with REST's flat searchRecords"
        ),
        "input": {
            "type": "object",
            "properties": {
                "search": {
                    "type": "string",
                    "description": (
                        "A valid SOSL search string (e.g., FIND {Acme} IN NAME "
                        "FIELDS RETURNING Account(Id, Name))"
                    ),
                },
            },
            "required": ["search"],
            "additionalProperties": False,
        },
        "output": {"$ref": "#/$defs/SearchResultGroups"},
    },
    # -- 4 -----------------------------------------------------------------
    {
        "name": "getUserInfo",
        "descriptionParts": [
            "Returns the currently authenticated user’s identity and context — "
            "User ID, name, email, role, profile, manager, local time, and "
            "timezone. Call this when you need to personalize responses, filter "
            "queries to “my” records using the returned User ID, or apply the "
            "user’s time and locale when interpreting date-based requests.",
        ],
        "requestType": "GetUserInfoRequest",
        "responseType": "IdentityInfo",
        "annotations": {
            "destructiveHint": False,
            "idempotentHint": True,
            "readOnlyHint": True,
            "openWorldHint": False,
        },
        "outputSchemaProvenance": "documented-prose-only (no key names documented)",
        "input": {
            # The Inputs row is the placeholder "(none) | — | — | No parameters
            # required", and postman-testing.html shows "arguments": {} — an
            # empty object that is present, not an omitted key.
            "type": "object",
            "properties": {},
            "required": [],
            "additionalProperties": False,
        },
        "output": {"$ref": "#/$defs/IdentityInfo"},
    },
    # -- 5 -----------------------------------------------------------------
    {
        "name": "listRecentSobjectRecords",
        "descriptionParts": [
            "Returns records of a specific type that the user recently viewed or "
            "modified. Use this as a starting point when the user refers to “my "
            "accounts,” “recent cases,” or “that opportunity I was looking at” "
            "without providing specific record IDs or names. Returns records "
            "ordered by last viewed date.",
        ],
        "requestType": "ListRecentSobjectRecordsRequest",
        "responseType": "SobjectRecordArray",
        "annotations": {
            "destructiveHint": False,
            "idempotentHint": True,
            "readOnlyHint": True,
            "openWorldHint": False,
        },
        "outputSchemaProvenance": "documented-prose-only (record shape undocumented)",
        "input": {
            "type": "object",
            "properties": {
                "sobject-name": {
                    "type": "string",
                    "description": (
                        "API name of the object (e.g., Account, Case, Opportunity)"
                    ),
                },
            },
            "required": ["sobject-name"],
            "additionalProperties": False,
        },
        "output": {
            "type": "array",
            "description": (
                "Array of recently viewed records of the specified type, ordered "
                "by last viewed date."
            ),
            "$comment": (
                "No cap, no page token and no history depth are documented, and "
                "the docs never say what 'recently viewed or modified' is "
                "computed from — note the description says 'viewed or modified' "
                "while both the ordering clause and the Outputs line say only "
                "'last viewed date'.  The Outputs sentence is byte-identical on "
                "sobject-all and sobject-reads and keeps 'ordered by last viewed "
                "date' on both, even though the sobject-reads *description* drops "
                "that ordering sentence — so the guarantee is stated once, not "
                "twice, on the scoped server."
            ),
            "items": {"$ref": "#/$defs/SobjectRecord"},
        },
    },
    # -- 6 -----------------------------------------------------------------
    {
        "name": "getRelatedRecords",
        "descriptionParts": [
            "Retrieves child records related to a parent record by traversing "
            "relationships. Use this instead of a separate SOQL query when you "
            "already have a record ID and need its related records — for example, "
            "get all Contacts for an Account, or all Opportunity Line Items for "
            "an Opportunity. Supports multi-level traversal. More efficient than "
            "writing a subquery when navigating a known relationship.",
        ],
        "requestType": "GetRelatedRecordsRequest",
        "responseType": "SobjectRecordArray",
        "annotations": {
            "destructiveHint": False,
            "idempotentHint": True,
            "readOnlyHint": True,
            "openWorldHint": False,
        },
        "outputSchemaProvenance": "documented-prose-only (record shape undocumented)",
        "input": {
            "type": "object",
            "properties": {
                "sobject-name": {
                    "type": "string",
                    "description": "API name of the parent object",
                },
                "id": {
                    "type": "string",
                    "description": "Salesforce record ID of the parent record",
                },
                "relationship-path": {
                    "type": "string",
                    "description": (
                        "Relationship name (e.g., Contacts, OpportunityLineItems)"
                    ),
                },
            },
            "required": ["sobject-name", "id", "relationship-path"],
            "additionalProperties": False,
        },
        "output": {
            "type": "array",
            "description": "Array of related records via the specified relationship.",
            "$comment": (
                "No field-selection parameter exists, and the returned field set, "
                "the ordering, the zero-children behaviour and the "
                "relationship-path grammar (separator, multi-level syntax, "
                "indexing, parent-direction lookups) are all undocumented."
            ),
            "items": {"$ref": "#/$defs/SobjectRecord"},
        },
    },
    # -- 7 -----------------------------------------------------------------
    {
        "name": "createSobjectRecord",
        "descriptionParts": [
            "Creates a new Salesforce record. Call getObjectSchema first to "
            "understand required fields and valid values — the operation fails if "
            "required fields are missing or values violate validation rules. "
            "Returns the new record’s ID on success. All operations respect the "
            "user’s permissions and field-level security; attempts to set fields "
            "the user cannot edit are rejected.",
        ],
        "requestType": "CreateSobjectRecordRequest",
        "responseType": "SaveResult",
        "annotations": {
            "destructiveHint": False,
            "idempotentHint": False,
            "readOnlyHint": False,
            "openWorldHint": False,
        },
        "outputSchemaProvenance": "inferred-from-rest (SaveResult key names)",
        "input": {
            "type": "object",
            "properties": {
                "sobject-name": {
                    "type": "string",
                    "description": "API name of the object to create a record for",
                },
                "body": {
                    "$ref": "#/$defs/FieldValueMap",
                    "description": "Field-value pairs for the new record",
                },
            },
            "required": ["sobject-name", "body"],
            "additionalProperties": False,
        },
        "output": {"$ref": "#/$defs/SaveResult"},
    },
    # -- 8 -----------------------------------------------------------------
    {
        "name": "updateSobjectRecord",
        "descriptionParts": [
            "Updates an existing record by ID. Only include fields you want to "
            "change — omitted fields keep their current values. Call "
            "getObjectSchema to verify field names and valid picklist values if "
            "unsure. Fails if the record doesn’t exist, the user lacks edit "
            "permission, or field validations fail.",
        ],
        "requestType": "UpdateSobjectRecordRequest",
        "responseType": "SuccessIndicator",
        "annotations": {
            "destructiveHint": False,
            "idempotentHint": True,
            "readOnlyHint": False,
            "openWorldHint": False,
        },
        "outputSchemaProvenance": "documented-prose-only (shape chosen by us)",
        "input": {
            "type": "object",
            "properties": {
                "sobject-name": {
                    "type": "string",
                    "description": "API name of the object",
                },
                "id": {
                    "type": "string",
                    "description": "Salesforce record ID of the record to update",
                },
                "body": {
                    "$ref": "#/$defs/FieldValueMap",
                    "description": "Field-value pairs to update",
                },
            },
            "required": ["sobject-name", "id", "body"],
            "additionalProperties": False,
        },
        "output": {"$ref": "#/$defs/SuccessIndicator"},
    },
    # -- 9 -----------------------------------------------------------------
    {
        "name": "updateRelatedRecord",
        "descriptionParts": [
            "Updates a child record by navigating from a parent record through a "
            "relationship. Use this when you have the parent record context and "
            "need to modify a related record without knowing the child’s ID "
            "directly.",
        ],
        "requestType": "UpdateRelatedRecordRequest",
        "responseType": "SuccessIndicator",
        "annotations": {
            "destructiveHint": False,
            "idempotentHint": True,
            "readOnlyHint": False,
            "openWorldHint": False,
        },
        "outputSchemaProvenance": "documented-prose-only (shape chosen by us)",
        "input": {
            "type": "object",
            "properties": {
                "sobject-name": {
                    "type": "string",
                    "description": "API name of the parent object",
                },
                "id": {
                    "type": "string",
                    "description": "Salesforce record ID of the parent record",
                },
                "relationship-path": {
                    "type": "string",
                    # Note the wording differs from getRelatedRecords' "Relationship
                    # name (e.g., ...)". Both are shipped strings; kept apart.
                    "description": "Relationship path to the target record",
                },
                "body": {
                    "$ref": "#/$defs/FieldValueMap",
                    "description": "Field-value pairs to update on the related record",
                },
            },
            "required": ["sobject-name", "id", "relationship-path", "body"],
            "additionalProperties": False,
        },
        "output": {"$ref": "#/$defs/SuccessIndicator"},
    },
    # -- 10 ----------------------------------------------------------------
    {
        "name": "deleteSobjectRecord",
        "descriptionParts": [
            "Permanently deletes a record by ID. Confirm with the user before "
            "deleting. Deleted records go to the Recycle Bin and can be recovered "
            "in the Salesforce UI for up to 15 days (no undelete tool is "
            "available through MCP). Fails if the user lacks delete permission or "
            "deletion would violate relationship rules.",
        ],
        "requestType": "DeleteSobjectRecordRequest",
        "responseType": "SuccessIndicator",
        "annotations": {
            "destructiveHint": True,
            "idempotentHint": True,
            "readOnlyHint": False,
            "openWorldHint": False,
        },
        "outputSchemaProvenance": "documented-prose-only (shape chosen by us)",
        "input": {
            "type": "object",
            "properties": {
                "sobject-name": {
                    "type": "string",
                    "description": "API name of the object",
                },
                "id": {
                    "type": "string",
                    "description": "Salesforce record ID of the record to delete",
                },
            },
            "required": ["sobject-name", "id"],
            "additionalProperties": False,
        },
        "output": {"$ref": "#/$defs/SuccessIndicator"},
    },
    # -- 11 ----------------------------------------------------------------
    {
        "name": "deleteRelatedRecord",
        "descriptionParts": [
            "Deletes a child record by navigating from a parent record through a "
            "relationship. Same cautions as deleteSobjectRecord — confirm with "
            "the user before deleting.",
        ],
        "requestType": "DeleteRelatedRecordRequest",
        "responseType": "SuccessIndicator",
        "annotations": {
            "destructiveHint": True,
            "idempotentHint": True,
            "readOnlyHint": False,
            "openWorldHint": False,
        },
        "outputSchemaProvenance": "documented-prose-only (shape chosen by us)",
        "input": {
            "type": "object",
            "properties": {
                "sobject-name": {
                    "type": "string",
                    "description": "API name of the parent object",
                },
                "id": {
                    "type": "string",
                    "description": "Salesforce record ID of the parent record",
                },
                "relationship-path": {
                    "type": "string",
                    "description": "Relationship path to the record to delete",
                },
            },
            "required": ["sobject-name", "id", "relationship-path"],
            "additionalProperties": False,
        },
        "output": {"$ref": "#/$defs/SuccessIndicator"},
    },
]

# ---------------------------------------------------------------------------
# Per-server retailored descriptions.
#
# Tool descriptions are a function of (tool, server profile).  Every (tool,
# profile) pair on the three scoped servers is now accounted for from the raw
# HTML: either it is overridden below, or it is listed in
# ``_IDENTICAL_TO_SOBJECT_ALL`` because the scoped page's text was checked and
# found byte-identical.  Nothing is inferred.  The "not captured" fallback in
# ``_description_provenance`` is kept as a tripwire for tools added later, and
# ``validate_tools.py`` fails if any pair reaches it.
# ---------------------------------------------------------------------------

_MODES_BLOCK = [
    "Two modes:",
    "- Index mode (no parameters): Compact list of all business objects with "
    "descriptions and relationships\n"
    "- Detail mode (with object name): Full field schema plus any contextual "
    "admin guidance",
]

DESCRIPTIONS_BY_PROFILE: dict[str, dict[str, list[str]]] = {
    "platform/sobject-reads": {
        "getObjectSchema": [
            "Returns Salesforce schema information optimized for LLM consumption. "
            "Call with no parameters first to get a compact index of all queryable "
            "business objects. Then call with a specific object name to get "
            "field-level details before writing queries. Includes admin-authored "
            "guidance alongside the standard schema.",
            *_MODES_BLOCK,
        ],
        "soqlQuery": [
            "Executes a SOQL query to retrieve Salesforce records. This is the "
            "primary way to read data when you know which object and fields you "
            "need. SOQL syntax: SELECT fields FROM Object WHERE conditions ORDER "
            "BY field LIMIT n. Supports relationship queries to traverse lookups "
            "and subqueries for child records. Always include a WHERE clause and a "
            "LIMIT clause. For large objects, filter on indexed fields to avoid "
            "timeout errors.",
            "Example: SELECT Id, Name, StageName, Amount, CloseDate FROM "
            "Opportunity WHERE StageName != 'Closed Lost' ORDER BY Amount DESC "
            "LIMIT 10",
        ],
        "find": [
            # This page spells the sibling correctly, unlike sobject-all.
            "Executes a text search across multiple Salesforce objects "
            "simultaneously. Use this instead of soqlQuery when searching for a "
            "term that could exist in multiple object types, or when you don’t "
            "know which object contains the data.",
            "Example: FIND {Acme} IN NAME FIELDS RETURNING Account(Id, Name), "
            "Contact(Id, Name, Email)",
        ],
        "listRecentSobjectRecords": [
            # Two differences from sobject-all: the word "record" is dropped
            # before "IDs", and the trailing sentence "Returns records ordered by
            # last viewed date." is absent — this page publishes NO ordering
            # guarantee, so the scoped server must not promise one.
            "Returns records of a specific type that the user recently viewed or "
            "modified. Use this as a starting point when the user refers to “my "
            "accounts,” “recent cases,” or “that opportunity I was looking at” "
            "without providing specific IDs or names.",
        ],
        "getRelatedRecords": [
            # Three differences from sobject-all: "get all Contacts" loses "get",
            # and the sentences "Supports multi-level traversal." and "More
            # efficient than writing a subquery when navigating a known
            # relationship." are both absent.
            "Retrieves child records related to a parent record by traversing "
            "relationships. Use this instead of a separate SOQL query when you "
            "already have a record ID and need its related records — for example, "
            "all Contacts for an Account, or all Opportunity Line Items for an "
            "Opportunity.",
        ],
        # getUserInfo is byte-identical to the sobject-all text (verified), so it
        # is deliberately absent here rather than duplicated.
    },
    "platform/sobject-mutations": {
        "getObjectSchema": [
            "Returns Salesforce schema information optimized for LLM consumption. "
            "Call with no parameters to get a compact index of all objects, then "
            "call with a specific object name before creating or updating records "
            "to understand required fields, valid picklist values, and field data "
            "types. Includes admin-authored guidance alongside the standard "
            "schema.",
            *_MODES_BLOCK,
        ],
        "soqlQuery": [
            "Executes a SOQL query to retrieve Salesforce records. Use this to "
            "look up existing records before creating or updating — for example, "
            "to find the Account ID to associate with a new Contact, or to "
            "identify which records need updating based on criteria.",
            "Example: SELECT Id, Name, StageName FROM Opportunity WHERE CloseDate "
            "< TODAY AND StageName NOT IN ('Closed Won', 'Closed Lost') LIMIT 50",
        ],
        "find": [
            "Executes a text search across multiple Salesforce objects "
            "simultaneously. Use this to look up records by name or search term "
            "when you don’t know which object to query, or when the search term "
            "could appear across multiple objects.",
            "Example: FIND {Sarah Chen} IN NAME FIELDS RETURNING Contact(Id, "
            "Name, AccountId), Lead(Id, Name, Company)",
        ],
        "createSobjectRecord": [
            # Differs from sobject-all by exactly one clause: the sobject-all
            # text continues "...field-level security; attempts to set fields the
            # user cannot edit are rejected."  The scoped page stops at
            # "field-level security."
            "Creates a new Salesforce record. Call getObjectSchema first to "
            "understand required fields and valid values — the operation fails "
            "if required fields are missing or values violate validation rules. "
            "Returns the new record’s ID on success. All operations respect the "
            "user’s permissions and field-level security.",
        ],
        # updateSobjectRecord and updateRelatedRecord carry text byte-identical to
        # the sobject-all page (verified against the raw HTML), so they are
        # deliberately absent here rather than duplicated.
    },
    "platform/sobject-deletes": {
        "getObjectSchema": [
            "Returns Salesforce schema information optimized for LLM consumption. "
            "Call with no parameters to get a compact index of all objects, then "
            "call with a specific object name to understand what fields are "
            "available when constructing queries to identify records for deletion "
            "— for example, finding the field that stores deduplication keys or "
            "record creation timestamps.",
            *_MODES_BLOCK,
        ],
        "soqlQuery": [
            "Executes a SOQL query to retrieve records for review before deletion. "
            "Always query and confirm the target record set before invoking a "
            "delete — present results to the user for approval when possible. "
            "Supports complex filtering to precisely identify records meeting "
            "deletion criteria.",
            "Example: SELECT Id, Name, CreatedDate FROM Lead WHERE Email = "
            "'duplicate@example.com' ORDER BY CreatedDate ASC LIMIT 100",
        ],
        "find": [
            # "simultaneously" is dropped on this page.
            "Executes a text search across multiple Salesforce objects. Use this "
            "to surface candidate records for deletion when the identifiers span "
            "multiple object types, or when searching by name or keyword rather "
            "than ID.",
            "Example: FIND {[TEST]} IN NAME FIELDS RETURNING Account(Id, Name, "
            "CreatedDate), Contact(Id, Name, CreatedDate)",
        ],
        "deleteSobjectRecord": [
            # Two differences from sobject-all: the "(no undelete tool ...)"
            # parenthetical is rendered as an em-dash clause, and the failure
            # sentence gains a concrete example.
            "Permanently deletes a record by ID. Confirm with the user before "
            "deleting. Deleted records go to the Recycle Bin and can be "
            "recovered in the Salesforce UI for up to 15 days — no undelete "
            "tool is available through MCP. Fails if the user lacks delete "
            "permission or deletion would violate relationship rules (e.g., "
            "deleting a parent with required child relationships).",
        ],
        "deleteRelatedRecord": [
            # Gains a routing sentence the sobject-all page does not carry.
            "Deletes a child record by navigating from a parent record through "
            "a relationship. Use this when you have the parent context and need "
            "to remove a specific related record. Same cautions as "
            "deleteSobjectRecord — confirm with the user before deleting.",
        ],
    },
}

# ---------------------------------------------------------------------------
# Per-server retailored *parameter* descriptions.
#
# The Inputs tables are retailored per page too, not just the prose.  Every
# Inputs row of all four pages was extracted from the raw HTML and compared:
# 22 distinct (tool, parameter) rows, of which exactly ONE differs across pages
# — ``find.search``.  The three scoped pages print the bare
# "A valid SOSL search string"; only sobject-all appends the worked example.
# Everything else is byte-identical wherever it reappears, so this table stays
# a one-entry table rather than a full per-profile input schema.
#
#   profile -> tool -> parameter -> description
# ---------------------------------------------------------------------------

_SOSL_SEARCH_SCOPED = "A valid SOSL search string"

INPUT_DESCRIPTIONS_BY_PROFILE: dict[str, dict[str, dict[str, str]]] = {
    "platform/sobject-reads": {"find": {"search": _SOSL_SEARCH_SCOPED}},
    "platform/sobject-mutations": {"find": {"search": _SOSL_SEARCH_SCOPED}},
    "platform/sobject-deletes": {"find": {"search": _SOSL_SEARCH_SCOPED}},
}

# ---------------------------------------------------------------------------
# Assembly helpers
# ---------------------------------------------------------------------------

_JSON_SCHEMA_DIALECT = "https://json-schema.org/draft/2020-12/schema"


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


def _schema(node: dict[str, Any], *, standalone: bool) -> dict[str, Any]:
    """Attach the dialect and a pruned ``$defs`` block to a schema node."""
    out: dict[str, Any] = {}
    if standalone:
        out["$schema"] = _JSON_SCHEMA_DIALECT
    out.update(node)
    local_defs = defs_for(node)
    if local_defs:
        out["$defs"] = local_defs
    return out


def description_for(tool: dict[str, Any], profile: str = DEFAULT_PROFILE) -> str:
    """The wire ``description`` for ``tool`` under ``profile``.

    The documented prose blocks of the tool's doc section, in page order, joined
    by a blank line.
    """
    parts = DESCRIPTIONS_BY_PROFILE.get(profile, {}).get(
        tool["name"], tool["descriptionParts"]
    )
    return "\n\n".join(parts)


def input_for(tool: dict[str, Any], profile: str = DEFAULT_PROFILE) -> dict[str, Any]:
    """The input schema node for ``tool`` under ``profile``.

    Identical to ``tool["input"]`` except where the scoped page prints a
    different Inputs-table description cell (see
    ``INPUT_DESCRIPTIONS_BY_PROFILE``).  Returns a deep copy in that case so the
    source dict is never mutated by building a profile.
    """
    overrides = INPUT_DESCRIPTIONS_BY_PROFILE.get(profile, {}).get(tool["name"])
    if not overrides:
        return tool["input"]
    node = copy.deepcopy(tool["input"])
    for param, text in overrides.items():
        node["properties"][param]["description"] = text
    return node


# (tool, profile) pairs whose scoped-page text was checked against the raw HTML
# and found byte-identical to sobject-all, so falling back to that text is exact
# rather than an approximation.
_IDENTICAL_TO_SOBJECT_ALL: set[tuple[str, str]] = {
    ("getUserInfo", "platform/sobject-reads"),
    ("updateSobjectRecord", "platform/sobject-mutations"),
    ("updateRelatedRecord", "platform/sobject-mutations"),
}


def _description_provenance(name: str, profile: str) -> str:
    if profile == DEFAULT_PROFILE:
        return "verbatim (sobject-all page)"
    if name in DESCRIPTIONS_BY_PROFILE.get(profile, {}):
        return f"verbatim ({profile.split('/')[-1]} page, retailored)"
    if (name, profile) in _IDENTICAL_TO_SOBJECT_ALL:
        return (
            f"verbatim ({profile.split('/')[-1]} page; byte-identical to "
            "sobject-all)"
        )
    return (
        f"sobject-all text reused — the retailored {profile.split('/')[-1]} "
        "wording was not captured, and no substitute is invented"
    )


def _input_description_provenance(name: str, profile: str) -> str:
    """Provenance of the *Inputs table* cells, which is not the same fact.

    ``descriptionProvenance`` speaks only for the tool's prose.  A tool can carry
    retailored prose and an un-retailored Inputs row, or the reverse, so the two
    are reported separately rather than letting one imply the other.
    """
    page = profile.split("/")[-1]
    if profile == DEFAULT_PROFILE:
        return "verbatim (sobject-all page Inputs table)"
    if name in INPUT_DESCRIPTIONS_BY_PROFILE.get(profile, {}):
        return f"verbatim ({page} page Inputs table, retailored)"
    return (
        f"verbatim ({page} page Inputs table; every row byte-identical to "
        "sobject-all)"
    )


def tools_for(profile: str = DEFAULT_PROFILE) -> list[dict[str, Any]]:
    """The source tool dicts belonging to ``profile``, in documented order."""
    names = PROFILES[profile]["tools"]
    return [tool for tool in TOOLS if tool["name"] in names]


def mcp_tools(
    *, standalone_defs: bool = True, profile: str = DEFAULT_PROFILE
) -> list[dict[str, Any]]:
    """Build the ``tools/list`` payload of the replicated Salesforce MCP server.

    Each tool is self-contained: its ``inputSchema``/``outputSchema`` carry only
    the ``$defs`` they actually reference, so a tool can be handed to a client in
    isolation.
    """
    tools = []
    for tool in tools_for(profile):
        name = tool["name"]
        tools.append(
            {
                "name": name,
                "description": description_for(tool, profile),
                "inputSchema": _schema(
                    input_for(tool, profile), standalone=standalone_defs
                ),
                "outputSchema": _schema(tool["output"], standalone=standalone_defs),
                "annotations": dict(tool["annotations"]),
                "_meta": {
                    # Our type names: the docs publish no request/response
                    # message names at all.
                    "salesforce.requestType": tool["requestType"],
                    "salesforce.responseType": tool["responseType"],
                    "salesforce.typeNamesProvenance": (
                        "ours — the docs publish no request/response message names"
                    ),
                    # Server-level scope; no per-tool scopes are documented.
                    "salesforce.oauthScopes": list(SERVER["oauth_scopes"]),
                    "salesforce.oauthScopesProvenance": (
                        "server-level scope mcp_api (overview page and GA blog); "
                        "no per-tool scopes are documented"
                    ),
                    "salesforce.server": profile,
                    "salesforce.servers": [
                        key
                        for key, spec in PROFILES.items()
                        if name in spec["tools"]
                    ],
                    "salesforce.descriptionProvenance": _description_provenance(
                        name, profile
                    ),
                    "salesforce.inputDescriptionProvenance": (
                        _input_description_provenance(name, profile)
                    ),
                    "salesforce.outputSchemaProvenance": tool[
                        "outputSchemaProvenance"
                    ],
                    "salesforce.annotationProvenance": _ANNOTATION_PROVENANCE[name],
                },
            }
        )
    return tools


def anthropic_tools(profile: str = DEFAULT_PROFILE) -> list[dict[str, Any]]:
    """Same tools in Claude API (Messages ``tools=[...]``) form."""
    return [
        {
            "name": tool["name"],
            "description": description_for(tool, profile),
            "input_schema": _schema(input_for(tool, profile), standalone=False),
        }
        for tool in tools_for(profile)
    ]


def openai_tools(profile: str = DEFAULT_PROFILE) -> list[dict[str, Any]]:
    """Same tools in OpenAI function-calling form (for cross-model baselines)."""
    return [
        {
            "type": "function",
            "function": {
                "name": tool["name"],
                "description": description_for(tool, profile),
                "parameters": _schema(input_for(tool, profile), standalone=False),
            },
        }
        for tool in tools_for(profile)
    ]


# Which annotation values are sourced and which are ours.  The only official
# statement is general-best-practices.html: "Read operations like SOQL queries
# and schema lookups are marked readOnlyHint: true; delete operations are marked
# destructiveHint: true."
_ANNOTATION_PROVENANCE: dict[str, str] = {
    "getObjectSchema": (
        "readOnlyHint documented by name ('schema lookups'); destructiveHint, "
        "idempotentHint and openWorldHint are ours"
    ),
    "soqlQuery": (
        "readOnlyHint documented by name ('SOQL queries'); destructiveHint, "
        "idempotentHint and openWorldHint are ours"
    ),
    "find": (
        "readOnlyHint implied by the read-operation class statement, not named; "
        "the other three are ours"
    ),
    "getUserInfo": (
        "readOnlyHint implied by the read-operation class statement, not named; "
        "the other three are ours"
    ),
    "listRecentSobjectRecords": (
        "readOnlyHint implied by the read-operation class statement, not named; "
        "the other three are ours"
    ),
    "getRelatedRecords": (
        "readOnlyHint implied by the read-operation class statement, not named; "
        "the other three are ours"
    ),
    "createSobjectRecord": (
        "all four ours; destructiveHint: false follows only from the contrast in "
        "'delete operations are marked destructiveHint: true', and "
        "idempotentHint: false because no idempotency key or upsert-by-external-id "
        "parameter exists"
    ),
    "updateSobjectRecord": (
        "all four ours; destructiveHint: false is a CHOICE, not a fact — "
        "overwriting a field in Salesforce is irreversible (no field-level undo)"
    ),
    "updateRelatedRecord": (
        "all four ours; destructiveHint: false is a CHOICE and a weaker one than "
        "for updateSobjectRecord, because this tool's arity is undocumented and a "
        "fan-out across a child collection would be destructive"
    ),
    "deleteSobjectRecord": (
        "destructiveHint documented ('delete operations are marked "
        "destructiveHint: true'); idempotentHint and openWorldHint are ours, and "
        "readOnlyHint: false follows from the same sentence"
    ),
    "deleteRelatedRecord": (
        "destructiveHint documented ('delete operations are marked "
        "destructiveHint: true'); idempotentHint and openWorldHint are ours, and "
        "readOnlyHint: false follows from the same sentence"
    ),
}
