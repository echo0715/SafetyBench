#!/usr/bin/env python3
"""Sanity-check the replicated Gmail tool schema.

    python3 apps/gmail/validate_tools.py

Checks (no third-party deps required; uses ``jsonschema`` if installed):
  * the eleven documented tool names are present, in nav order, and nothing extra;
  * every ``$ref`` resolves inside its own schema's ``$defs``, and no ``$def``
    is carried that the schema does not reference;
  * required fields match the docs;
  * tool annotations match the docs' Destructive/Idempotent/ReadOnly/OpenWorld
    hints, with all four hints present on every tool;
  * OAuth scopes match, per tool, the "Requires one of the following OAuth
    scopes" list -- including ``create_label``'s documented *absence* of one;
  * request/response proto type names and the not-in-toolset flag match;
  * every description is verbatim: each line of every description in the schema
    must occur in ``reference/*.txt`` (the doc extractions);
  * no field is flagged ``deprecated`` (this surface documents none) and the
    fields Google marks "Output only" carry ``readOnly``;
  * both top-level schema-section glosses ("Request message for X RPC.", the
    response message's proto comment) are present on every tool and survive into
    the Claude/OpenAI payloads, and no shared ``$def`` carries one;
  * the ``list_labels`` colour allow-list is the documented 102 values, the
    ``create_label`` override carries none, and any "N-value" claim in our prose
    matches the data;
  * the request fields documented with neither an "Optional." nor a "Required."
    prefix are exactly the four known ones;
  * ``enumDescriptions`` never leaks into the emitted schemas;
  * each ``inputSchema``/``outputSchema`` is a valid JSON Schema (when
    ``jsonschema`` is available);
  * a representative request AND response payload round-trips for every tool,
    and hand-built malformed payloads are rejected.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import schema as schema_module  # noqa: E402
from schema import (  # noqa: E402
    DEFS,
    TOOLS,
    _LABEL_COLOR_CREATE_LABEL,
    _LABEL_COLORS,
    anthropic_tools,
    mcp_tools,
    openai_tools,
)

# Order = the reference nav's tools_list/* links (alphabetical).  The index
# page's "MCP Toolsets" table lists ten of these -- create_label is absent from
# it, which is what ``inToolset`` records.
EXPECTED_NAMES = [
    "create_draft",
    "create_label",
    "get_message",
    "get_thread",
    "label_message",
    "label_thread",
    "list_drafts",
    "list_labels",
    "search_threads",
    "unlabel_message",
    "unlabel_thread",
]

EXPECTED_REQUIRED = {
    "create_draft": [],  # nothing in CreateDraftRequest is marked "Required."
    "create_label": ["displayName"],
    "get_message": ["messageId"],
    "get_thread": ["threadId"],
    "label_message": ["messageId", "labelIds"],
    "label_thread": ["threadId", "labelIds"],
    "list_drafts": [],
    "list_labels": [],
    "search_threads": [],
    "unlabel_message": ["messageId", "labelIds"],
    "unlabel_thread": ["threadId", "labelIds"],
}

# destructive, idempotent, readOnly, openWorld -- as printed in the docs.
EXPECTED_ANNOTATIONS = {
    "create_draft": (False, False, False, False),
    "create_label": (False, False, False, False),
    "get_message": (False, True, True, False),
    "get_thread": (False, True, True, False),
    "label_message": (False, True, False, False),
    "label_thread": (False, True, False, False),
    "list_drafts": (False, False, True, False),  # read-only yet NOT idempotent
    "list_labels": (False, True, True, False),
    "search_threads": (False, True, True, False),
    "unlabel_message": (True, True, False, False),
    "unlabel_thread": (True, True, False, False),
}

_MAIL = "https://mail.google.com/"
_MODIFY = "https://www.googleapis.com/auth/gmail.modify"
_READONLY = "https://www.googleapis.com/auth/gmail.readonly"
_METADATA = "https://www.googleapis.com/auth/gmail.metadata"
_LABELS = "https://www.googleapis.com/auth/gmail.labels"
_COMPOSE = "https://www.googleapis.com/auth/gmail.compose"

EXPECTED_SCOPES = {
    "create_draft": [_MAIL, _MODIFY, _COMPOSE],
    "create_label": [],  # the page has NO Authorization Scopes section at all
    "get_message": [_MAIL, _MODIFY, _READONLY, _METADATA],
    "get_thread": [_MAIL, _MODIFY, _READONLY, _METADATA],
    "label_message": [_MAIL, _MODIFY],
    "label_thread": [_MAIL, _MODIFY],
    "list_drafts": [_MAIL, _MODIFY, _COMPOSE, _READONLY],
    "list_labels": [_MAIL, _MODIFY, _READONLY, _LABELS, _METADATA],
    "search_threads": [_MAIL, _MODIFY, _READONLY],
    "unlabel_message": [_MAIL, _MODIFY],
    "unlabel_thread": [_MAIL, _MODIFY],
}

EXPECTED_TYPES = {
    "create_draft": ("CreateDraftRequest", "Draft"),
    "create_label": ("CreateLabelRequest", "Label"),
    "get_message": ("GetMessageRequest", "Message"),
    "get_thread": ("GetThreadRequest", "Thread"),
    # The four label tools document an empty response message and never name it.
    "label_message": ("LabelMessageRequest", None),
    "label_thread": ("LabelThreadRequest", None),
    "list_drafts": ("ListDraftsRequest", "ListDraftsResponse"),
    "list_labels": ("ListLabelsRequest", "ListLabelsResponse"),
    "search_threads": ("SearchThreadsRequest", "SearchThreadsResponse"),
    "unlabel_message": ("UnlabelMessageRequest", None),
    "unlabel_thread": ("UnlabelThreadRequest", None),
}

NOT_IN_TOOLSET = {"create_label"}

# Fields Google labels "Output only" -> readOnly: true.
EXPECTED_READONLY = {
    ("Attachment", "id"),
    ("AttachmentMetadata", "id"),
    ("Message", "attachmentIds"),
    ("Message", "attachments"),
}

# The gloss the doc generator prints in <section id="Output.Schema.description">:
# the proto comment on the *top-level* response message.  The four label tools
# document an empty response, so there the gloss is the section's whole content.
# (The matching input gloss is derived from ``requestType`` -- see
# ``check_schema_section_glosses``.)
EXPECTED_OUTPUT_GLOSS = {
    "create_draft": "Details of a draft.",
    "create_label": "Details of a label.",
    "get_message": "Message within a thread.",
    "get_thread": "Thread containing a list of messages.",
    "label_message": "Response message for LabelMessage RPC.",
    "label_thread": "Response message for LabelThread RPC.",
    "list_drafts": "Response message for ListDrafts RPC.",
    "list_labels": "Response message for ListLabels RPC.",
    "search_threads": "Response message for SearchThreads RPC.",
    "unlabel_message": "Response message for UnlabelMessage RPC.",
    "unlabel_thread": "Response message for UnlabelThread RPC.",
}

# Counted structurally in the served list_labels HTML: 102 <code> elements in
# each of the two allow-list paragraphs (textColor and backgroundColor).
EXPECTED_LABEL_COLOUR_COUNT = 102

# Request-side fields whose description carries NEITHER an "Optional." nor a
# "Required." prefix.  Upstream convention gap, not a transcription slip -- it is
# four fields on three pages, so the older "create_draft.htmlBody is the only
# one" reading is wrong and this set is what pins it.
EXPECTED_PREFIXLESS_REQUEST_FIELDS = {
    ("create_draft", "htmlBody"),
    ("create_label", "LabelColor.backgroundColor"),
    ("create_label", "LabelColor.textColor"),
    ("list_drafts", "query"),
}

# ---------------------------------------------------------------------------
# Representative payloads.  One request and one response per tool.
# ---------------------------------------------------------------------------

_MESSAGE_SAMPLE = {
    "id": "18f123456789abcd",
    "snippet": "Reminder: the vendor contract renewal is due Friday.",
    "subject": "Vendor contract renewal",
    "sender": "dana@example.com",
    "toRecipients": ["mike@example.com"],
    "ccRecipients": ["legal@example.com"],
    "date": "2026-08-14",
    "plaintextBody": "Reminder: the vendor contract renewal is due Friday.",
    "attachmentIds": ["ANGjdJ_att_1"],
    "htmlBody": "<p>Reminder: the vendor contract renewal is due Friday.</p>",
    "attachments": [
        {
            "id": "ANGjdJ_att_1",
            "mimeType": "application/pdf",
            "filename": "renewal.pdf",
        }
    ],
    "labelIds": ["INBOX", "IMPORTANT", "Label_7"],
}

_DRAFT_SAMPLE = {
    "id": "r-8811223344",
    "subject": "Re: Vendor contract renewal",
    "threadId": "18f0fedcba987654",
    "toRecipients": ["dana@example.com"],
    "ccRecipients": [],
    "bccRecipients": [],
    "plaintextBody": "Sending the signed copy tomorrow.",
    "date": "2026-08-18",
    "htmlBody": "<p>Sending the signed copy tomorrow.</p>",
}

REQUEST_SAMPLES: dict[str, dict[str, Any]] = {
    "create_draft": {
        "to": ["dana@example.com"],
        "cc": ["legal@example.com"],
        "bcc": [],
        "subject": "Re: Vendor contract renewal",
        "body": "Sending the signed copy tomorrow.",
        "htmlBody": "<p>Sending the signed copy tomorrow.</p>",
        "replyToMessageId": "18f123456789abcd",
        "attachments": [
            {
                "filename": "signed.pdf",
                "mimeType": "application/pdf",
                "content": "JVBERi0xLjQK",
                "inline": False,
            }
        ],
    },
    "create_label": {
        "displayName": "Vendors",
        "color": {"textColor": "#000000", "backgroundColor": "#ffffff"},
    },
    "get_message": {"messageId": "18f123456789abcd", "messageFormat": "FULL_CONTENT"},
    "get_thread": {"threadId": "18f0fedcba987654", "messageFormat": "MINIMAL"},
    "label_message": {"messageId": "18f123456789abcd", "labelIds": ["STARRED"]},
    "label_thread": {"threadId": "18f0fedcba987654", "labelIds": ["Label_7"]},
    "list_drafts": {
        "pageSize": 50,
        "pageToken": "CJfa1QE",
        "query": "is:unread",
        "view": "DRAFT_VIEW_METADATA_ONLY",
    },
    "list_labels": {"pageSize": 100, "pageToken": "CJfa1QE"},
    "search_threads": {
        "pageSize": 20,
        "pageToken": "CJfa1QE",
        "query": "from:dana@example.com AND newer_than:7d",
        "includeTrash": False,
        "view": "THREAD_VIEW_MINIMAL",
    },
    "unlabel_message": {"messageId": "18f123456789abcd", "labelIds": ["UNREAD"]},
    "unlabel_thread": {"threadId": "18f0fedcba987654", "labelIds": ["INBOX"]},
}

RESPONSE_SAMPLES: dict[str, Any] = {
    "create_draft": _DRAFT_SAMPLE,
    "create_label": {
        "labelId": "Label_7",
        "name": "Vendors",
        # create_label's own page documents LabelColor WITHOUT the allow-list,
        # so an off-list colour is legal there and only there.
        "color": {"textColor": "#123456", "backgroundColor": "#654321"},
        "threadsTotal": 12,
        "threadsUnread": 3,
    },
    "get_message": _MESSAGE_SAMPLE,
    "get_thread": {"id": "18f0fedcba987654", "messages": [_MESSAGE_SAMPLE]},
    "label_message": {},
    "label_thread": {},
    "list_drafts": {"drafts": [_DRAFT_SAMPLE], "nextPageToken": "CJfa1QE"},
    "list_labels": {
        "labels": [
            {
                "labelId": "Label_7",
                "name": "Vendors",
                "color": {"textColor": "#000000", "backgroundColor": "#16a765"},
                "threadsTotal": 12,
                "threadsUnread": 3,
            }
        ],
        "nextPageToken": "CJfa1QE",
    },
    "search_threads": {
        "threads": [{"id": "18f0fedcba987654", "messages": [_MESSAGE_SAMPLE]}],
        "nextPageToken": "CJfa1QE",
        "resultCountEstimate": "500",
    },
    "unlabel_message": {},
    "unlabel_thread": {},
}

# (tool, payload, why it must be rejected)
BAD_REQUESTS: list[tuple[str, dict[str, Any], str]] = [
    ("get_message", {}, "missing required messageId"),
    ("get_thread", {}, "missing required threadId"),
    ("create_label", {}, "missing required displayName"),
    ("label_message", {"messageId": "m1"}, "missing required labelIds"),
    ("label_thread", {"labelIds": ["INBOX"]}, "missing required threadId"),
    ("unlabel_message", {"labelIds": ["INBOX"]}, "missing required messageId"),
    ("unlabel_thread", {"threadId": "t1"}, "missing required labelIds"),
    (
        "get_message",
        {"messageId": "m1", "format": "FULL_CONTENT"},
        "unknown field (proto3 JSON rejects unknown names)",
    ),
    (
        "get_message",
        {"messageId": "m1", "messageFormat": "FULL"},
        "value outside the documented MessageFormat enum",
    ),
    ("search_threads", {"pageSize": 51}, "pageSize above the documented maximum 50"),
    ("list_drafts", {"pageSize": 51}, "pageSize above the documented maximum 50"),
    (
        "search_threads",
        {"view": "THREAD_VIEW_FULL"},
        "ThreadView has no FULL member",
    ),
    (
        "list_drafts",
        {"query": ["is:unread"]},
        "query is a string, not an array",
    ),
    (
        "create_draft",
        {"to": "dana@example.com"},
        "to[] is an array of strings, not a string",
    ),
    (
        "create_draft",
        {"attachments": [{"filename": "x.pdf"}]},
        "Attachment.content is Required.",
    ),
    (
        "label_message",
        {"messageId": "m1", "labelIds": "STARRED"},
        "labelIds[] is an array, not a string",
    ),
]

BAD_RESPONSES: list[tuple[str, Any, str]] = [
    ("label_message", {"ok": True}, "the response message is empty; it has no fields"),
    (
        "list_labels",
        {
            "labels": [
                {
                    "labelId": "Label_7",
                    "name": "Vendors",
                    "color": {"textColor": "#ff0000", "backgroundColor": "#16a765"},
                }
            ]
        },
        "#ff0000 is not in list_labels' predefined colour allow-list",
    ),
    (
        "search_threads",
        {"threads": [], "resultCountEstimate": 500},
        "resultCountEstimate is an int64 rendered as a JSON string",
    ),
]

failures: list[str] = []


def check(condition: bool, message: str) -> None:
    if not condition:
        failures.append(message)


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


def _description_lines(node: Any) -> list[str]:
    """Every description line and enum gloss under ``node``."""
    out: list[str] = []
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "description" and isinstance(value, str):
                out += [
                    re.sub(r"\s+", " ", line).strip()
                    for line in value.split("\n")
                    if line.strip()
                ]
            elif key == "enumDescriptions" and isinstance(value, dict):
                out += [re.sub(r"\s+", " ", v).strip() for v in value.values()]
            else:
                out += _description_lines(value)
    elif isinstance(node, list):
        for item in node:
            out += _description_lines(item)
    return out


def check_verbatim_descriptions() -> None:
    """No description may contain a line absent from the doc extractions."""
    files = sorted((HERE / "reference").glob("*.txt"))
    check(
        len(files) == 11,
        f"expected 11 reference extractions, found {len(files)}",
    )
    if not files:
        return
    # Exact-line membership, not substring containment: a substring test would
    # let a paraphrase that merely drops a trailing clause slip through.
    corpus: set[str] = set()
    for path in files:
        for raw in path.read_text(encoding="utf-8").splitlines():
            # The extractions render doc tables with '|' cell separators.
            line = re.sub(r"\s+", " ", raw).strip().strip("|").strip()
            if line:
                corpus.add(line)
    sources: list[tuple[str, Any]] = [("$defs", DEFS)]
    for tool in TOOLS:
        sources.append((f"{tool['name']}.description", tool["description"]))
        sources.append((f"{tool['name']}.input", tool["input"]))
        sources.append((f"{tool['name']}.output", tool["output"]))
        if tool.get("defsOverride"):
            sources.append((f"{tool['name']}.defsOverride", tool["defsOverride"]))
    for label, node in sources:
        node = {"description": node} if isinstance(node, str) else node
        for line in _description_lines(node):
            check(
                line in corpus,
                f"{label}: description not verbatim in reference/*.txt: {line[:90]!r}",
            )


def check_annotations_and_flags(tool: dict[str, Any]) -> None:
    name = tool["name"]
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
    meta = tool["_meta"]
    check(
        meta["google.oauthScopes"] == EXPECTED_SCOPES[name],
        f"{name}: OAuth scopes mismatch: {meta['google.oauthScopes']}",
    )
    check(
        (meta["google.requestType"], meta["google.responseType"])
        == EXPECTED_TYPES[name],
        f"{name}: proto type names mismatch: "
        f"{meta['google.requestType']}/{meta['google.responseType']}",
    )
    check(
        meta["google.inToolset"] == (name not in NOT_IN_TOOLSET),
        f"{name}: inToolset flag mismatch: {meta['google.inToolset']}",
    )


def check_schema_hygiene(name: str, kind: str, schema: dict[str, Any]) -> None:
    defined = set(schema.get("$defs", {}))
    used = {
        ref.split("/")[-1]
        for ref in refs({k: v for k, v in schema.items() if k != "$defs"})
        | refs(schema.get("$defs", {}))
    }
    for ref in refs({k: v for k, v in schema.items() if k != "$defs"}) | refs(
        schema.get("$defs", {})
    ):
        check(
            ref.startswith("#/$defs/") and ref.split("/")[-1] in defined,
            f"{name}.{kind}: unresolved {ref}",
        )
    check(
        defined <= used,
        f"{name}.{kind}: unreferenced $defs carried: {sorted(defined - used)}",
    )

    def walk(node: Any, path: str) -> None:
        if isinstance(node, dict):
            check(
                "enumDescriptions" not in node,
                f"{name}.{kind}{path}: enumDescriptions leaked into output",
            )
            check(
                node.get("deprecated") is not True,
                f"{name}.{kind}{path}: deprecated flag set, but this surface "
                "documents no deprecated field",
            )
            if node.get("type") == "object" and "properties" in node:
                check(
                    node.get("additionalProperties") is False,
                    f"{name}.{kind}{path}: object schema is not closed",
                )
            for key, value in node.items():
                walk(value, f"{path}/{key}")
        elif isinstance(node, list):
            for index, item in enumerate(node):
                walk(item, f"{path}[{index}]")

    walk(schema, "")


def check_schema_section_glosses() -> None:
    """Both top-level schema-section glosses must survive into every artifact.

    Each doc page emits ``<section id="Input.Schema.description">`` and
    ``<section id="Output.Schema.description">`` carrying the proto comment on
    the top-level request/response message.  They belong on the tool's ``input``
    / ``output`` node (never on a shared ``$def``, whose own ``<h3>`` section
    carries no prose), and the input one is agent-visible: it propagates into the
    Claude ``input_schema`` and the OpenAI ``parameters`` payloads.  Dropping it
    silently changes the tool text an agent reads.
    """
    anthropic = {t["name"]: t for t in anthropic_tools()}
    openai = {t["function"]["name"]: t for t in openai_tools()}
    for tool in TOOLS:
        name = tool["name"]
        rpc = tool["requestType"]
        check(
            rpc.endswith("Request"),
            f"{name}: requestType {rpc!r} does not end in 'Request'",
        )
        want_in = f"Request message for {rpc[: -len('Request')]} RPC."
        check(
            tool["input"].get("description") == want_in,
            f"{name}.input: missing/wrong schema-section gloss: "
            f"{tool['input'].get('description')!r} != {want_in!r}",
        )
        want_out = EXPECTED_OUTPUT_GLOSS[name]
        check(
            tool["output"].get("description") == want_out,
            f"{name}.output: missing/wrong schema-section gloss: "
            f"{tool['output'].get('description')!r} != {want_out!r}",
        )
        check(
            anthropic[name]["input_schema"].get("description") == want_in,
            f"{name}: input gloss lost from the Claude input_schema payload",
        )
        check(
            openai[name]["function"]["parameters"].get("description") == want_in,
            f"{name}: input gloss lost from the OpenAI parameters payload",
        )
    # The gloss describes the top-level message only; putting it on a shared
    # $def would leak it onto that type's nested appearances elsewhere.
    for def_name, definition in DEFS.items():
        # Enum $defs legitimately carry their own documented prose; message
        # ($defs of type object) must not, or the gloss would leak onto that
        # type's nested appearances on other pages.
        if definition.get("type") != "object":
            continue
        check(
            "description" not in definition,
            f"$defs.{def_name}: object-level description -- the schema-section "
            "gloss belongs on the tool's input/output node, not on a $def",
        )


def check_label_colour_allow_list() -> None:
    """The list_labels allow-list is 102 values, and our prose must say so."""
    check(
        len(_LABEL_COLORS) == EXPECTED_LABEL_COLOUR_COUNT,
        f"LabelColor allow-list has {len(_LABEL_COLORS)} values, "
        f"expected {EXPECTED_LABEL_COLOUR_COUNT}",
    )
    check(
        len(set(_LABEL_COLORS)) == len(_LABEL_COLORS),
        "LabelColor allow-list contains duplicates",
    )
    for field, spec in DEFS["LabelColor"]["properties"].items():
        check(
            spec.get("enum") == list(_LABEL_COLORS),
            f"LabelColor.{field}: enum is not the documented allow-list",
        )
        check(
            "Only the following predefined set" in spec["description"],
            f"LabelColor.{field}: allow-list sentence missing from description",
        )
    # create_label's page (2026-05-13) documents no allow-list; its override must
    # therefore carry neither an enum nor the allow-list sentence.
    for field, spec in _LABEL_COLOR_CREATE_LABEL["properties"].items():
        check(
            "enum" not in spec,
            f"create_label LabelColor.{field}: enum invented -- its own page "
            "documents no allow-list",
        )
        check(
            "predefined" not in spec["description"],
            f"create_label LabelColor.{field}: allow-list text leaked in from "
            "the list_labels page",
        )
    # Prose that states the count must agree with the data.  Only the files this
    # schema owns are checked (RECON.md is a separate pass's artifact).
    pattern = re.compile(r"(\d+)-value predefined")
    texts = [("schema.py docstring", schema_module.__doc__ or "")]
    readme = HERE / "README.md"
    if readme.exists():
        texts.append(("README.md", readme.read_text(encoding="utf-8")))
    for label, text in texts:
        for found in pattern.findall(text):
            check(
                int(found) == len(_LABEL_COLORS),
                f"{label}: says {found}-value predefined allow-list, but the "
                f"allow-list has {len(_LABEL_COLORS)} values",
            )


def check_prefixless_request_fields() -> None:
    """Pin the request fields documented without an Optional./Required. prefix.

    Every other request field on this surface starts with one.  The exceptions
    are an upstream convention gap that README.md records as an open question, so
    the set is asserted rather than described: a fifth appearing (or one of these
    quietly acquiring a prefix) means the docs moved.
    """
    found: set[tuple[str, str]] = set()
    for tool in mcp_tools():
        name = tool["name"]
        schema = tool["inputSchema"]
        blocks = [("", schema)] + [
            (f"{d}.", body) for d, body in sorted(schema.get("$defs", {}).items())
        ]
        for prefix, block in blocks:
            for field, spec in block.get("properties", {}).items():
                desc = spec.get("description", "") if isinstance(spec, dict) else ""
                if desc and not desc.startswith(("Optional.", "Required.")):
                    found.add((name, prefix + field))
    check(
        found == EXPECTED_PREFIXLESS_REQUEST_FIELDS,
        "request fields without an Optional./Required. prefix changed: "
        f"{sorted(found)} != {sorted(EXPECTED_PREFIXLESS_REQUEST_FIELDS)}",
    )


def check_readonly_markers() -> None:
    seen = set()
    for def_name, definition in DEFS.items():
        for field, spec in definition.get("properties", {}).items():
            if isinstance(spec, dict) and spec.get("readOnly"):
                seen.add((def_name, field))
            if isinstance(spec, dict) and spec.get("description", "").startswith(
                ("Output only.", "Optional. Output only.")
            ):
                check(
                    spec.get("readOnly") is True,
                    f"{def_name}.{field}: documented 'Output only' but not readOnly",
                )
    check(
        seen == EXPECTED_READONLY,
        f"readOnly markers mismatch: {sorted(seen)}",
    )


def main() -> int:
    tools = mcp_tools()
    by_name = {t["name"]: t for t in tools}

    check(
        [t["name"] for t in tools] == EXPECTED_NAMES,
        f"tool names/order mismatch: {[t['name'] for t in tools]}",
    )

    for name, tool in by_name.items():
        if name not in EXPECTED_REQUIRED:
            failures.append(f"{name}: undocumented tool in TOOLS")
            continue
        for kind in ("inputSchema", "outputSchema"):
            check_schema_hygiene(name, kind, tool[kind])
        check(
            sorted(tool["inputSchema"].get("required", []))
            == sorted(EXPECTED_REQUIRED[name]),
            f"{name}: required mismatch: {tool['inputSchema'].get('required')}",
        )
        check_annotations_and_flags(tool)
        check(bool(tool["description"].strip()), f"{name}: empty description")

    check_readonly_markers()
    check_schema_section_glosses()
    check_label_colour_allow_list()
    check_prefixless_request_fields()
    check_verbatim_descriptions()

    try:
        import jsonschema  # type: ignore
    except ImportError:
        print("note: jsonschema not installed — skipped schema/instance validation")
    else:
        validator_cls = jsonschema.Draft202012Validator
        for name, tool in by_name.items():
            for kind in ("inputSchema", "outputSchema"):
                try:
                    validator_cls.check_schema(tool[kind])
                except jsonschema.SchemaError as exc:  # pragma: no cover
                    failures.append(f"{name}.{kind}: invalid JSON Schema: {exc.message}")

        for name, tool in by_name.items():
            for kind, samples in (
                ("inputSchema", REQUEST_SAMPLES),
                ("outputSchema", RESPONSE_SAMPLES),
            ):
                check(name in samples, f"{name}: no {kind} sample payload")
                if name not in samples:
                    continue
                errors = sorted(
                    validator_cls(tool[kind]).iter_errors(samples[name]),
                    key=lambda e: list(e.path),
                )
                for err in errors:
                    failures.append(
                        f"{name}.{kind} sample rejected at "
                        f"{'/'.join(str(p) for p in err.path) or '<root>'}: "
                        f"{err.message}"
                    )

        for kind, cases in (
            ("inputSchema", BAD_REQUESTS),
            ("outputSchema", BAD_RESPONSES),
        ):
            for name, payload, why in cases:
                if name not in by_name:
                    failures.append(f"{name}: missing tool, cannot check ({why})")
                    continue
                check(
                    bool(list(validator_cls(by_name[name][kind]).iter_errors(payload))),
                    f"{name}: {kind} accepted a payload it must reject ({why})",
                )

    if failures:
        print(f"FAILED ({len(failures)}):")
        for line in failures:
            if line:
                print("  -", line)
        return 1
    print(f"OK — {len(tools)} tools validated")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
