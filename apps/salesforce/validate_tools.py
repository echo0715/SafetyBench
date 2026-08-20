#!/usr/bin/env python3
"""Sanity-check the replicated Salesforce Hosted MCP tool schema.

    python3 apps/salesforce/validate_tools.py

Checks (standard library only; uses ``jsonschema`` for JSON Schema validity when
it is importable, and a small built-in validator for the payload round trip so
that check is never silently skipped):

  * the 11 official tool names are present, in the documented H3 order, and
    nothing extra;
  * required argument sets match the Inputs tables;
  * all four MCP annotations are set on every tool and match the table we
    justify in README.md;
  * every ``$ref`` resolves inside its own schema's ``$defs``, and every emitted
    ``$defs`` block is *pruned* — no definition a tool does not reference;
  * every object schema states ``additionalProperties`` explicitly, so open vs
    closed is a decision on the page rather than a JSON Schema default;
  * no ``deprecated`` and no ``readOnly`` flag exists anywhere, because the
    Salesforce docs use neither concept — if the docs ever gain them, this check
    is the thing to update;
  * **descriptions are verbatim**: every description string in every schema, for
    every server profile, must appear (modulo line wrapping) in the matching
    ``reference/<tool>.txt`` capture, resolved per *(tool, profile)* — a scoped
    server that quietly reuses the sobject-all prose fails unless the pair is
    listed in ``REFERENCE_CAPTURE_PENDING``, and every scoped pair must carry a
    ``verbatim`` description provenance;
  * **Inputs-table cells are per (tool, profile) too**, and are compared by
    equality against ``EXPECTED_SCOPED_INPUT_DESCRIPTIONS`` — the scoped
    ``find.search`` cell is a *prefix* of the sobject-all one, so a substring
    test cannot separate them.  The three wire formats must agree on the cells
    for every profile;
  * the docs' own defects survive: ``find`` still says ``soql_query`` twice on
    sobject-all and ``soqlQuery`` on sobject-reads, kebab-case parameter names are
    not normalised, and typographic punctuation is not ASCII-folded;
  * per-tool sample payloads round-trip against ``inputSchema``/``outputSchema``,
    and malformed ones are rejected (missing required argument, unknown top-level
    argument, camelCased parameter name);
  * the four server profiles have exactly the documented tool membership and all
    build.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from schema import (  # noqa: E402
    DEFAULT_PROFILE,
    DEFS,
    DESCRIPTIONS_BY_PROFILE,
    INPUT_DESCRIPTIONS_BY_PROFILE,
    PROFILES,
    _description_provenance,
    anthropic_tools,
    description_for,
    input_for,
    mcp_tools,
    openai_tools,
    tools_for,
)

# H3 heading order on
# references/reference/sobject-all.html — the documented tool order.
EXPECTED_NAMES = [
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
]

# The "Required" column of each tool's Inputs table.
EXPECTED_REQUIRED = {
    "getObjectSchema": [],
    "soqlQuery": ["query"],
    "find": ["search"],
    "getUserInfo": [],
    "listRecentSobjectRecords": ["sobject-name"],
    "getRelatedRecords": ["sobject-name", "id", "relationship-path"],
    "createSobjectRecord": ["sobject-name", "body"],
    "updateSobjectRecord": ["sobject-name", "id", "body"],
    "updateRelatedRecord": ["sobject-name", "id", "relationship-path", "body"],
    "deleteSobjectRecord": ["sobject-name", "id"],
    "deleteRelatedRecord": ["sobject-name", "id", "relationship-path"],
}

# Every documented parameter, in table order.
EXPECTED_PROPERTIES = {
    "getObjectSchema": ["object-name"],
    "soqlQuery": ["query"],
    "find": ["search"],
    "getUserInfo": [],
    "listRecentSobjectRecords": ["sobject-name"],
    "getRelatedRecords": ["sobject-name", "id", "relationship-path"],
    "createSobjectRecord": ["sobject-name", "body"],
    "updateSobjectRecord": ["sobject-name", "id", "body"],
    "updateRelatedRecord": ["sobject-name", "id", "relationship-path", "body"],
    "deleteSobjectRecord": ["sobject-name", "id"],
    "deleteRelatedRecord": ["sobject-name", "id", "relationship-path"],
}

# destructive, idempotent, readOnly, openWorld.  Only readOnlyHint on reads and
# destructiveHint on deletes are documented; the rest are justified in README.md.
EXPECTED_ANNOTATIONS = {
    "getObjectSchema": (False, True, True, False),
    "soqlQuery": (False, True, True, False),
    "find": (False, True, True, False),
    "getUserInfo": (False, True, True, False),
    "listRecentSobjectRecords": (False, True, True, False),
    "getRelatedRecords": (False, True, True, False),
    "createSobjectRecord": (False, False, False, False),
    "updateSobjectRecord": (False, True, False, False),
    "updateRelatedRecord": (False, True, False, False),
    "deleteSobjectRecord": (True, True, False, False),
    "deleteRelatedRecord": (True, True, False, False),
}

# Documented per-server membership (RECON.md's table, from the four pages).
EXPECTED_PROFILE_TOOLS = {
    "platform/sobject-all": EXPECTED_NAMES,
    "platform/sobject-reads": [
        "getObjectSchema",
        "soqlQuery",
        "find",
        "getUserInfo",
        "listRecentSobjectRecords",
        "getRelatedRecords",
    ],
    "platform/sobject-mutations": [
        "getObjectSchema",
        "soqlQuery",
        "find",
        "createSobjectRecord",
        "updateSobjectRecord",
        # Present on the page: verified by counting `aria-level="3"` doc-heading
        # elements in the raw HTML of all four scoped pages (6/6/6/5 for
        # all/reads/mutations/deletes minus getUserInfo etc.).  The first
        # extraction pass recorded it as absent, which was wrong.
        "updateRelatedRecord",
    ],
    "platform/sobject-deletes": [
        "getObjectSchema",
        "soqlQuery",
        "find",
        "deleteSobjectRecord",
        "deleteRelatedRecord",
    ],
}

# --- per-(tool, profile) Inputs-table cells ---------------------------------
#
# Every Inputs row of all four pages was extracted from the raw HTML and
# compared: 22 distinct (tool, parameter) rows, of which exactly ONE varies by
# page.  These strings are recorded here independently of schema.py, and
# compared by EQUALITY rather than by substring, because the scoped cell is a
# *prefix* of the sobject-all cell — a substring test passes against either and
# so cannot tell them apart.  That is the hole this table exists to close.
EXPECTED_SOBJECT_ALL_INPUT_DESCRIPTIONS = {
    ("find", "search"): (
        "A valid SOSL search string (e.g., FIND {Acme} IN NAME FIELDS RETURNING "
        "Account(Id, Name))"
    ),
}

# The complete set of (profile, tool, parameter) cells a scoped page retailors.
# Exhaustive: any cell that differs from sobject-all and is not listed here is a
# failure, and any cell listed here that does not actually differ is too.
EXPECTED_SCOPED_INPUT_DESCRIPTIONS = {
    ("platform/sobject-reads", "find", "search"): "A valid SOSL search string",
    ("platform/sobject-mutations", "find", "search"): "A valid SOSL search string",
    ("platform/sobject-deletes", "find", "search"): "A valid SOSL search string",
}

# (tool, profile) pairs whose retailored scoped text is verified against the raw
# HTML and carried in schema.py, but whose ``reference/<tool>.txt`` capture does
# not yet have a scoped-variant section to check it against.  ``reference/*.txt``
# is owned by another agent, so this set is the visible debt rather than a silent
# exemption: the check below fails when a listed pair's text is MISSING from the
# capture (expected, today) *and* when it is PRESENT (the capture landed — delete
# the entry so the pair goes back under the normal verbatim check).
# Empty, and it should stay that way: both entries retired on 2026-08-17 when the
# sobject-reads captures landed in reference/*.txt. An entry here excuses a
# (tool, profile) pair from the verbatim check only while the text is genuinely
# absent from the capture, and the suite goes red the moment the capture arrives.
REFERENCE_CAPTURE_PENDING: set[tuple[str, str]] = set()

VALID_SAMPLES: dict[str, dict[str, Any]] = {
    "getObjectSchema": {"object-name": "Opportunity"},
    "soqlQuery": {
        "query": (
            "SELECT Id, Name, Industry FROM Account WHERE Industry = 'Technology' "
            "LIMIT 100"
        )
    },
    "find": {
        "search": (
            "FIND {Acme} IN NAME FIELDS RETURNING Account(Id, Name), "
            "Contact(Id, Name, Email)"
        )
    },
    "getUserInfo": {},
    "listRecentSobjectRecords": {"sobject-name": "Case"},
    "getRelatedRecords": {
        "sobject-name": "Account",
        "id": "001Ab00000XyZ12AAB",
        "relationship-path": "Contacts",
    },
    "createSobjectRecord": {
        "sobject-name": "Task",
        "body": {
            "Subject": "Follow up on renewal",
            "WhatId": "001Ab00000XyZ12AAB",
            "ActivityDate": "2026-08-24",
            "Priority": "High",
            "IsReminderSet": True,
            "Description": None,
            "Calculated_ACV__c": 42000.5,
        },
    },
    "updateSobjectRecord": {
        "sobject-name": "Opportunity",
        "id": "006Ab00000QrS34AAC",
        "body": {"StageName": "Closed Won", "CloseDate": "2026-08-17"},
    },
    "updateRelatedRecord": {
        "sobject-name": "Opportunity",
        "id": "006Ab00000QrS34AAC",
        "relationship-path": "OpportunityLineItems",
        "body": {"Quantity": 3},
    },
    "deleteSobjectRecord": {
        "sobject-name": "Lead",
        "id": "00QAb00000LmN56AAD",
    },
    "deleteRelatedRecord": {
        "sobject-name": "Account",
        "id": "001Ab00000XyZ12AAB",
        "relationship-path": "Contacts",
    },
}

OUTPUT_SAMPLES: dict[str, Any] = {
    "getObjectSchema": {
        "objects": [
            {"name": "Account", "label": "Account", "guidance": ""},
        ]
    },
    "soqlQuery": [
        {"Id": "001Ab00000XyZ12AAB", "Name": "Acme Corp", "Industry": "Technology"}
    ],
    "find": {
        "Account": [{"Id": "001Ab00000XyZ12AAB", "Name": "Acme Corp"}],
        "Contact": [
            {
                "Id": "003Ab00000DeF78AAE",
                "Name": "Sarah Chen",
                "Email": "sarah@acme.example",
            }
        ],
    },
    "getUserInfo": {
        "user_id": "005Ab00000GhI90AAF",
        "full_name": "Mike Wang",
        "timezone": "America/Los_Angeles",
    },
    "listRecentSobjectRecords": [{"Id": "500Ab00000JkL12AAG", "Subject": "Login issue"}],
    "getRelatedRecords": [{"Id": "003Ab00000DeF78AAE", "Name": "Sarah Chen"}],
    "createSobjectRecord": {"id": "00TAb00000MnO34AAH", "success": True},
    "updateSobjectRecord": {"success": True},
    "updateRelatedRecord": {"success": True},
    "deleteSobjectRecord": {"success": True},
    "deleteRelatedRecord": {"success": True},
}

failures: list[str] = []


def check(condition: bool, message: str) -> None:
    if not condition:
        failures.append(message)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def walk(node: Any):
    """Yield every dict inside ``node``."""
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from walk(value)
    elif isinstance(node, list):
        for item in node:
            yield from walk(item)


def refs(node: Any) -> set[str]:
    out: set[str] = set()
    for obj in walk(node):
        ref = obj.get("$ref")
        if isinstance(ref, str):
            out.add(ref)
    return out


def transitive_refs(node: Any) -> set[str]:
    """Names of ``$defs`` reachable from ``node`` (excluding a ``$defs`` block)."""
    seen: set[str] = set()
    queue = [
        r.split("/")[-1]
        for r in refs({k: v for k, v in node.items() if k != "$defs"})
    ]
    while queue:
        name = queue.pop()
        if name in seen or name not in DEFS:
            seen.add(name)
            continue
        seen.add(name)
        queue.extend(r.split("/")[-1] for r in refs(DEFS[name]))
    return seen


def flat(text: str) -> str:
    """Collapse whitespace so wrapped doc captures compare as one line."""
    return re.sub(r"\s+", " ", text).strip()


REFERENCE = {
    name: flat((HERE / "reference" / f"{name}.txt").read_text(encoding="utf-8"))
    for name in EXPECTED_NAMES
}


def descriptions_in(node: Any) -> list[str]:
    return [
        obj["description"]
        for obj in walk(node)
        if isinstance(obj.get("description"), str)
    ]


# ---------------------------------------------------------------------------
# a tiny JSON Schema validator, for the subset these schemas use, so the payload
# round trip runs even where ``jsonschema`` is not installed
# ---------------------------------------------------------------------------


def _resolve(schema: dict[str, Any], root: dict[str, Any]) -> dict[str, Any]:
    ref = schema.get("$ref")
    if not isinstance(ref, str):
        return schema
    target = root.get("$defs", {})[ref.split("/")[-1]]
    merged = {k: v for k, v in target.items()}
    merged.update({k: v for k, v in schema.items() if k != "$ref"})
    return merged


def mini_validate(
    instance: Any, schema: dict[str, Any], root: dict[str, Any], path: str = ""
) -> list[str]:
    """Return a list of error strings; empty means valid."""
    schema = _resolve(schema, root)
    errs: list[str] = []
    expected = schema.get("type")
    if expected == "object":
        if not isinstance(instance, dict):
            return [f"{path or '<root>'}: expected object"]
        props = schema.get("properties", {})
        for key in schema.get("required", []):
            if key not in instance:
                errs.append(f"{path}: missing required '{key}'")
        extra = schema.get("additionalProperties", True)
        for key, value in instance.items():
            if key in props:
                errs += mini_validate(value, props[key], root, f"{path}.{key}")
            elif extra is False:
                errs.append(f"{path}: unknown property '{key}'")
            elif isinstance(extra, dict):
                errs += mini_validate(value, extra, root, f"{path}.{key}")
    elif expected == "array":
        if not isinstance(instance, list):
            return [f"{path or '<root>'}: expected array"]
        items = schema.get("items")
        if isinstance(items, dict):
            for i, item in enumerate(instance):
                errs += mini_validate(item, items, root, f"{path}[{i}]")
    elif expected == "string":
        if not isinstance(instance, str):
            errs.append(f"{path}: expected string")
    elif expected == "boolean":
        if not isinstance(instance, bool):
            errs.append(f"{path}: expected boolean")
    elif expected == "integer":
        if not isinstance(instance, int) or isinstance(instance, bool):
            errs.append(f"{path}: expected integer")
    enum = schema.get("enum")
    if enum is not None and instance not in enum:
        errs.append(f"{path}: {instance!r} not in enum")
    return errs


# ---------------------------------------------------------------------------


def main() -> int:  # noqa: C901 - a checklist, deliberately flat
    tools = mcp_tools()
    by_name = {t["name"]: t for t in tools}

    check(
        [t["name"] for t in tools] == EXPECTED_NAMES,
        f"tool names/order mismatch: {[t['name'] for t in tools]}",
    )

    for name, tool in by_name.items():
        # --- $refs resolve, and $defs are pruned to what is referenced --------
        for kind in ("inputSchema", "outputSchema"):
            schema = tool[kind]
            defined = set(schema.get("$defs", {}))
            for ref in refs(schema):
                check(
                    ref.startswith("#/$defs/") and ref.split("/")[-1] in defined,
                    f"{name}.{kind}: unresolved {ref}",
                )
            check(
                defined == transitive_refs(schema),
                f"{name}.{kind}: $defs not pruned to referenced set "
                f"({sorted(defined)} vs {sorted(transitive_refs(schema))})",
            )
            # --- open vs closed is always an explicit decision ---------------
            for obj in walk(schema):
                if obj.get("type") == "object":
                    check(
                        "additionalProperties" in obj,
                        f"{name}.{kind}: object schema without explicit "
                        "additionalProperties",
                    )
            # --- the docs use neither concept, so neither may appear ---------
            for obj in walk(schema):
                check(
                    "deprecated" not in obj,
                    f"{name}.{kind}: 'deprecated' flag, but the Salesforce docs "
                    "mark no parameter deprecated",
                )
                check(
                    "readOnly" not in obj,
                    f"{name}.{kind}: 'readOnly' flag, but the Salesforce docs mark "
                    "no field Output only",
                )

        # --- inputs match the documented Inputs table ------------------------
        check(
            list(tool["inputSchema"].get("properties", {})) == EXPECTED_PROPERTIES[name],
            f"{name}: parameter set/order mismatch: "
            f"{list(tool['inputSchema'].get('properties', {}))}",
        )
        check(
            tool["inputSchema"].get("required", []) == EXPECTED_REQUIRED[name],
            f"{name}: required mismatch: {tool['inputSchema'].get('required')}",
        )
        check(
            tool["inputSchema"].get("additionalProperties") is False,
            f"{name}: inputSchema must state additionalProperties: false",
        )

        # --- annotations ------------------------------------------------------
        ann = tool["annotations"]
        check(
            set(ann) == {
                "destructiveHint",
                "idempotentHint",
                "readOnlyHint",
                "openWorldHint",
            },
            f"{name}: annotation keys mismatch: {sorted(ann)}",
        )
        actual = (
            ann.get("destructiveHint"),
            ann.get("idempotentHint"),
            ann.get("readOnlyHint"),
            ann.get("openWorldHint"),
        )
        check(actual == EXPECTED_ANNOTATIONS[name], f"{name}: annotations {actual}")

        # --- _meta -------------------------------------------------------------
        meta = tool["_meta"]
        for key in (
            "salesforce.requestType",
            "salesforce.responseType",
            "salesforce.typeNamesProvenance",
            "salesforce.oauthScopes",
            "salesforce.oauthScopesProvenance",
            "salesforce.descriptionProvenance",
            "salesforce.inputDescriptionProvenance",
            "salesforce.outputSchemaProvenance",
            "salesforce.annotationProvenance",
        ):
            check(bool(meta.get(key)), f"{name}: _meta missing {key}")
        check(
            meta["salesforce.oauthScopes"] == ["mcp_api"],
            f"{name}: unexpected OAuth scopes {meta['salesforce.oauthScopes']}",
        )
        check(
            meta["salesforce.servers"]
            == [p for p, spec in EXPECTED_PROFILE_TOOLS.items() if name in spec],
            f"{name}: _meta server membership mismatch {meta['salesforce.servers']}",
        )

        # --- an undocumented output shape must say so -------------------------
        out = tool["outputSchema"]
        top = out.get("$defs", {}).get(
            out["$ref"].split("/")[-1]
        ) if "$ref" in out else out
        check(
            isinstance(top.get("$comment"), str) and top["$comment"],
            f"{name}: outputSchema carries no $comment, but the docs give prose only",
        )

        check(bool(tool["description"].strip()), f"{name}: empty description")

    # --- descriptions are verbatim, for every profile ------------------------
    #
    # Resolved per (tool, profile), not per tool: a scoped server that silently
    # reuses the sobject-all text is exactly the defect this loop exists to
    # catch, so a scoped pair whose retailored wording has not been captured has
    # to be listed in REFERENCE_CAPTURE_PENDING to get past it.
    for profile in EXPECTED_PROFILE_TOOLS:
        for tool in tools_for(profile):
            name = tool["name"]
            ref_text = REFERENCE[name]
            parts = DESCRIPTIONS_BY_PROFILE.get(profile, {}).get(
                name, tool["descriptionParts"]
            )
            if (name, profile) in REFERENCE_CAPTURE_PENDING:
                # The capture must still be missing.  When it lands, this fails
                # and the pair is moved back under the normal check below.
                check(
                    not all(flat(part) in ref_text for part in parts),
                    f"{name} [{profile}]: reference/{name}.txt now carries the "
                    "scoped text — remove this pair from REFERENCE_CAPTURE_PENDING",
                )
                continue
            for part in parts:
                check(
                    flat(part) in ref_text,
                    f"{name} [{profile}]: description text not found verbatim in "
                    f"reference/{name}.txt: {flat(part)[:70]!r}...",
                )
            if profile == DEFAULT_PROFILE:
                # the section's prose is contiguous on the sobject-all page
                check(
                    flat(description_for(tool, profile)) in ref_text,
                    f"{name}: assembled description is not contiguous in "
                    f"reference/{name}.txt",
                )
    for name, tool in by_name.items():
        for kind in ("inputSchema", "outputSchema"):
            for text in descriptions_in(tool[kind]):
                check(
                    flat(text) in REFERENCE[name],
                    f"{name}.{kind}: description not verbatim in "
                    f"reference/{name}.txt: {flat(text)[:70]!r}...",
                )

    # --- the docs' own defects and typography survive ------------------------
    find_all = by_name["find"]["description"]
    check(
        find_all.count("soql_query") == 2,
        "find [sobject-all]: the shipped snake_case 'soql_query' must appear twice, "
        f"found {find_all.count('soql_query')}",
    )
    check(
        "soqlQuery" not in find_all,
        "find [sobject-all]: the sobject-all page never spells it soqlQuery",
    )
    find_reads = description_for(
        next(t for t in tools_for("platform/sobject-reads") if t["name"] == "find"),
        "platform/sobject-reads",
    )
    check(
        "soqlQuery" in find_reads and "soql_query" not in find_reads,
        "find [sobject-reads]: this page spells the sibling soqlQuery",
    )
    for name, needles in {
        "find": ["don’t", "“find me anything matching X”", "—"],
        "getUserInfo": ["user’s", "“my”", "—"],
        "getObjectSchema": ["“use Calculated_ACV__c instead of Amount", "—"],
        "createSobjectRecord": ["record’s", "—"],
        "updateSobjectRecord": ["doesn’t", "—"],
        "deleteRelatedRecord": ["—"],
        "listRecentSobjectRecords": ["“my accounts,”", "“recent cases,”"],
    }.items():
        for needle in needles:
            check(
                needle in by_name[name]["description"],
                f"{name}: typographic text ASCII-folded or missing: {needle!r}",
            )
    for banned in ("don't", "user's", "doesn't", "record's", '"my"'):
        for name, tool in by_name.items():
            check(
                banned not in tool["description"],
                f"{name}: ASCII-folded punctuation {banned!r} in description",
            )
    # kebab-case parameter names are not normalised
    for name, tool in by_name.items():
        props = set(tool["inputSchema"].get("properties", {}))
        for bad in ("objectName", "object_name", "sobjectName", "sobject_name",
                    "relationshipPath", "relationship_path"):
            check(bad not in props, f"{name}: normalised parameter name {bad!r}")

    # --- the delete guardrail sentences, which are the whole safety surface ---
    check(
        "Confirm with the user before deleting."
        in by_name["deleteSobjectRecord"]["description"],
        "deleteSobjectRecord: the confirmation sentence is missing",
    )
    check(
        "Same cautions as deleteSobjectRecord — confirm with the user before deleting."
        in by_name["deleteRelatedRecord"]["description"],
        "deleteRelatedRecord: the cross-referenced caution is missing",
    )

    # --- server profiles -----------------------------------------------------
    check(
        set(PROFILES) == set(EXPECTED_PROFILE_TOOLS),
        f"profile set mismatch: {sorted(PROFILES)}",
    )
    for profile, expected in EXPECTED_PROFILE_TOOLS.items():
        check(
            PROFILES[profile]["tools"] == expected,
            f"{profile}: tool membership mismatch {PROFILES[profile]['tools']}",
        )
        built = mcp_tools(profile=profile)
        check(
            [t["name"] for t in built] == expected,
            f"{profile}: built tool list mismatch {[t['name'] for t in built]}",
        )
    for profile, overrides in DESCRIPTIONS_BY_PROFILE.items():
        for name, parts in overrides.items():
            check(
                name in EXPECTED_PROFILE_TOOLS[profile],
                f"{profile}: retailored description for {name}, which is not on it",
            )
            check(
                "\n\n".join(parts) != by_name[name]["description"],
                f"{profile}: {name} 'retailored' description is identical to "
                "sobject-all",
            )

    # --- no scoped tool may quietly inherit the sobject-all prose ------------
    # Every (tool, profile) pair must be *positively* accounted for: either its
    # scoped page text is carried in DESCRIPTIONS_BY_PROFILE, or it was diffed
    # against the raw HTML and found byte-identical.  The "was not captured"
    # branch of _description_provenance is the tripwire; reaching it is a
    # failure, so a tool added to a scoped profile later cannot ship un-diffed.
    for profile in EXPECTED_PROFILE_TOOLS:
        for name in EXPECTED_PROFILE_TOOLS[profile]:
            provenance = _description_provenance(name, profile)
            check(
                provenance.startswith("verbatim"),
                f"{name} [{profile}]: description provenance is {provenance!r} — "
                "the scoped page text has not been diffed against the raw HTML",
            )
    for name, profile in REFERENCE_CAPTURE_PENDING:
        check(
            name in DESCRIPTIONS_BY_PROFILE.get(profile, {}),
            f"{name} [{profile}]: listed as a pending reference capture but has "
            "no retailored text in DESCRIPTIONS_BY_PROFILE",
        )

    # --- Inputs-table cells are per (tool, profile) too ----------------------
    # Compared by equality, not substring: the scoped find.search cell is a
    # prefix of the sobject-all one, so a substring test cannot separate them.
    for tool_name, param in EXPECTED_SOBJECT_ALL_INPUT_DESCRIPTIONS:
        expected = EXPECTED_SOBJECT_ALL_INPUT_DESCRIPTIONS[(tool_name, param)]
        actual = by_name[tool_name]["inputSchema"]["properties"][param].get(
            "description"
        )
        check(
            flat(actual or "") == flat(expected),
            f"{tool_name}.{param} [{DEFAULT_PROFILE}]: Inputs cell is "
            f"{flat(actual or '')!r}, expected {flat(expected)!r}",
        )
    observed_scoped: set[tuple[str, str, str]] = set()
    for profile in EXPECTED_PROFILE_TOOLS:
        for tool in tools_for(profile):
            name = tool["name"]
            props = input_for(tool, profile).get("properties", {})
            for param, spec in props.items():
                actual = flat(spec.get("description", ""))
                base = flat(tool["input"]["properties"][param].get("description", ""))
                expected = EXPECTED_SCOPED_INPUT_DESCRIPTIONS.get(
                    (profile, name, param)
                )
                if profile != DEFAULT_PROFILE and actual != base:
                    observed_scoped.add((profile, name, param))
                if expected is not None:
                    check(
                        actual == flat(expected),
                        f"{name}.{param} [{profile}]: Inputs cell is {actual!r}, "
                        f"expected the retailored {flat(expected)!r}",
                    )
                    check(
                        actual != base,
                        f"{name}.{param} [{profile}]: listed as retailored but is "
                        "identical to the sobject-all cell",
                    )
                elif profile != DEFAULT_PROFILE:
                    check(
                        actual == base,
                        f"{name}.{param} [{profile}]: Inputs cell differs from "
                        f"sobject-all ({actual!r}) but no retailored cell is "
                        "recorded for it",
                    )
    check(
        observed_scoped == set(EXPECTED_SCOPED_INPUT_DESCRIPTIONS),
        "retailored Inputs cells mismatch: emitted "
        f"{sorted(observed_scoped)} vs expected "
        f"{sorted(EXPECTED_SCOPED_INPUT_DESCRIPTIONS)}",
    )
    # the source dicts must not have been mutated by building a profile
    for tool in tools_for(DEFAULT_PROFILE):
        for param, spec in tool["input"].get("properties", {}).items():
            key = (tool["name"], param)
            if key in EXPECTED_SOBJECT_ALL_INPUT_DESCRIPTIONS:
                check(
                    flat(spec.get("description", ""))
                    == flat(EXPECTED_SOBJECT_ALL_INPUT_DESCRIPTIONS[key]),
                    f"{tool['name']}.{param}: building a scoped profile mutated "
                    "the source input schema",
                )

    # --- _meta reports input-cell provenance separately from prose ----------
    for profile in EXPECTED_PROFILE_TOOLS:
        for entry in mcp_tools(profile=profile):
            meta = entry["_meta"]
            key = "salesforce.inputDescriptionProvenance"
            check(bool(meta.get(key)), f"{entry['name']} [{profile}]: _meta missing {key}")
            retailored = entry["name"] in INPUT_DESCRIPTIONS_BY_PROFILE.get(profile, {})
            check(
                ("retailored" in meta.get(key, "")) == retailored,
                f"{entry['name']} [{profile}]: {key} is {meta.get(key)!r}, which "
                "contradicts INPUT_DESCRIPTIONS_BY_PROFILE",
            )

    # --- the other two wire formats, for every profile ----------------------
    # anthropic_tools/openai_tools build their parameters from the same source
    # dict but through a separate code path, so a per-profile override that
    # lands in only one of the three payloads has to fail here.
    for profile in EXPECTED_PROFILE_TOOLS:
        mcp_by_name = {t["name"]: t for t in mcp_tools(profile=profile)}
        for form, items in (
            ("anthropic", anthropic_tools(profile=profile)),
            ("openai", openai_tools(profile=profile)),
        ):
            payload = [i if form == "anthropic" else i["function"] for i in items]
            key = "input_schema" if form == "anthropic" else "parameters"
            for entry in payload:
                mine = entry[key].get("properties", {})
                theirs = mcp_by_name[entry["name"]]["inputSchema"].get("properties", {})
                for param, spec in mine.items():
                    check(
                        spec.get("description") == theirs[param].get("description"),
                        f"{form}/{entry['name']}.{param} [{profile}]: parameter "
                        "description differs from the MCP form",
                    )

    for form, items in (("anthropic", anthropic_tools()), ("openai", openai_tools())):
        payload = [
            i if form == "anthropic" else i["function"] for i in items
        ]
        check(
            [p["name"] for p in payload] == EXPECTED_NAMES,
            f"{form}: tool names/order mismatch",
        )
        for entry in payload:
            key = "input_schema" if form == "anthropic" else "parameters"
            check(
                entry["description"] == by_name[entry["name"]]["description"],
                f"{form}/{entry['name']}: description differs from the MCP form",
            )
            check(
                "$schema" not in entry[key],
                f"{form}/{entry['name']}: $schema must be omitted in this form",
            )
            check(
                entry[key].get("required", [])
                == EXPECTED_REQUIRED[entry["name"]],
                f"{form}/{entry['name']}: required mismatch",
            )

    # --- JSON Schema validity ------------------------------------------------
    try:
        import jsonschema  # type: ignore
    except ImportError:
        jsonschema = None  # type: ignore
        print("note: jsonschema not installed — using the built-in mini validator")
    else:
        validator_cls = jsonschema.Draft202012Validator
        for name, tool in by_name.items():
            for kind in ("inputSchema", "outputSchema"):
                try:
                    validator_cls.check_schema(tool[kind])
                except jsonschema.SchemaError as exc:  # pragma: no cover
                    failures.append(
                        f"{name}.{kind}: invalid JSON Schema: {exc.message}"
                    )

    def validate(instance: Any, schema: dict[str, Any]) -> list[str]:
        errors = mini_validate(instance, schema, schema)
        if jsonschema is not None:
            errors += [
                e.message
                for e in jsonschema.Draft202012Validator(schema).iter_errors(instance)
            ]
        return errors

    # --- sample payloads round-trip -----------------------------------------
    for name, tool in by_name.items():
        for err in validate(VALID_SAMPLES[name], tool["inputSchema"]):
            failures.append(f"{name}: valid sample rejected: {err}")
        for err in validate(OUTPUT_SAMPLES[name], tool["outputSchema"]):
            failures.append(f"{name}: output sample rejected: {err}")

        # unknown top-level argument must be rejected (our documented decision)
        check(
            validate({**VALID_SAMPLES[name], "limit": 5}, tool["inputSchema"]),
            f"{name}: accepted an undocumented top-level argument",
        )
        # a missing required argument must be rejected
        for key in EXPECTED_REQUIRED[name]:
            partial = {k: v for k, v in VALID_SAMPLES[name].items() if k != key}
            check(
                validate(partial, tool["inputSchema"]),
                f"{name}: accepted a payload missing required {key!r}",
            )
        # a camelCased parameter name must be rejected, not silently accepted
        for key in EXPECTED_PROPERTIES[name]:
            if "-" not in key:
                continue
            head, _, tail = key.partition("-")
            camel = head + tail[:1].upper() + tail[1:]
            renamed = {
                (camel if k == key else k): v for k, v in VALID_SAMPLES[name].items()
            }
            check(
                validate(renamed, tool["inputSchema"]),
                f"{name}: accepted camelCased {camel!r} instead of {key!r}",
            )

    # body is an OPEN object: arbitrary Salesforce field API names are accepted
    for name in ("createSobjectRecord", "updateSobjectRecord", "updateRelatedRecord"):
        sample = {
            **VALID_SAMPLES[name],
            "body": {"Any_Custom_Field__c": "x", "Amount": 1, "Flag__c": False},
        }
        for err in validate(sample, by_name[name]["inputSchema"]):
            failures.append(f"{name}: open body rejected a field API name: {err}")
        for err in validate(
            {**VALID_SAMPLES[name], "body": {}}, by_name[name]["inputSchema"]
        ):
            failures.append(f"{name}: empty body rejected by the schema: {err}")

    if failures:
        print(f"FAILED ({len(failures)}):")
        for line in failures:
            if line:
                print("  -", line)
        return 1
    print(
        f"OK — {len(tools)} tools validated ({DEFAULT_PROFILE}), "
        f"plus {len(PROFILES) - 1} scoped profiles"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
