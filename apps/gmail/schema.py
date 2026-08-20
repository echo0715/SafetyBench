"""Replication of the official Gmail MCP server tool schema.

Source of truth (fetched 2026-08-18; page footers read "Last updated 2026-07-21
UTC" for the index and ten of the eleven tool pages, "Last updated 2026-05-13
UTC" for ``create_label``):

    https://developers.google.com/workspace/gmail/api/reference/mcp
    https://developers.google.com/workspace/gmail/api/reference/mcp/tools_list/<tool>

The live server is ``https://gmailmcp.googleapis.com/mcp/v1`` (Google Workspace
Developer Preview).  Unlike the Salesforce hosted servers there are **no scoped
or per-profile endpoints**: there is exactly one toolset, published at that same
``/mcp/v1`` URL, so every tool has exactly one description.

Eleven tools are replicated here.  Google's own documentation gives three
different tool counts, all of which were verified structurally from the raw HTML
(``curl -sL``, counting ``<a>``/``<tr>``/``<li>`` elements, never a summariser):

  * the reference index's ``MCP Toolsets`` table links **10** tools;
  * the reference left-hand nav links **11** (the 10 plus ``create_label``);
  * the setup guide's "Tool reference" list names **9** (the 10 minus
    ``get_message``, and no ``create_label``).

``create_label`` is replicated because its page returns HTTP 200 with a complete
Input Schema, Output Schema and Tool Annotations, but it is flagged
``inToolset: False`` — see the comment on that tool.

Fidelity notes
--------------
* Google's docs render the schemas in proto3 JSON form.  Every ``Union field _x
  can be only one of the following`` block is proto3 *optional presence*
  (``optional`` singular field), not a real oneof, so it collapses to a plain
  optional JSON property — the same idiom ``apps/google_calendar`` already
  handles.  On this surface those wrappers appear on ``CreateLabelRequest.color``
  (+ ``Label.threadsTotal`` / ``threadsUnread``), and on ``pageSize`` /
  ``pageToken`` / ``query`` / ``includeTrash`` / ``view`` of the list tools.
  ``create_draft``, ``get_message``, ``get_thread`` and the four label tools have
  no Union-field wrapper anywhere on their pages (verified by grep).
* Field names are kept in lowerCamelCase exactly as documented (the wire form the
  MCP server accepts), while the *descriptions* keep Google's snake_case prose
  (``html_body``, ``page_size``, ``page_token``, ``label_ids``,
  ``next_page_token``).  That mismatch is upstream; it is not normalised here.
* **Descriptions are verbatim**, extracted from the served HTML rather than from
  a rendered text dump.  Each documented block (a ``<p>`` or an ``<li>``) becomes
  one line and the lines are joined with ``\n``; runs of whitespace *inside* a
  block are collapsed to one space, because the doc generator hard-wraps the
  source string at ~80 columns (double spaces outside ``<code>``, a literal
  newline plus 18 spaces of indentation inside it).  The wrap points are an
  artefact of rendering; no other character is altered.
* ``readOnly: True`` marks the fields the docs label "Output only":
  ``Attachment.id`` (which is marked "Optional. Output only." *inside a request
  message* — see the open questions in README.md), ``Message.attachmentIds``,
  ``Message.attachments`` and ``AttachmentMetadata.id``.
* **No deprecated field exists on this surface.**  Unlike Calendar there is
  nothing to flag with JSON Schema's ``deprecated``; this is recorded so that a
  later reader does not assume it was overlooked.
* ``LabelColor`` is documented **twice with different text**.  On the
  ``list_labels`` page both hex fields carry the full 102-value predefined
  allow-list (counted structurally: 102 ``<code>`` elements under each of
  ``textColor`` and ``backgroundColor``); on the (two-months-stale) ``create_label`` page they carry only the
  "represented as a hex string" sentence.  Both are verbatim-correct for their
  own page, so ``create_label`` overrides the shared ``$def`` with its own
  version instead of inheriting the allow-list it does not document.
* **Every page's two schema-section glosses are kept.**  The doc generator emits
  ``<section id="Input.Schema.description">`` and
  ``<section id="Output.Schema.description">`` holding the proto comment on the
  *top-level* request/response message ("Request message for GetThread RPC.",
  "Thread containing a list of messages.").  They are stored as the
  ``description`` of the tool's ``input`` / ``output`` node — never on a shared
  ``$def``, because the per-type ``<h3>`` sections carry no prose at all and a
  ``$def``-level description would leak onto that type's nested appearances on
  other pages (``Thread`` inside ``SearchThreadsResponse``, for example).  This
  matches ``apps/google_calendar``, and it is agent-visible: the input node's
  description propagates into the Claude ``input_schema`` and OpenAI
  ``parameters`` payloads, not only into MCP ``inputSchema``.
* ``label_message`` / ``label_thread`` / ``unlabel_message`` / ``unlabel_thread``
  document an **empty response message**: the Output Schema section holds one
  prose sentence and neither a JSON representation nor a Fields table, and it
  never names the response type.  Their ``outputSchema`` is therefore a closed
  object with no properties, and their ``responseType`` is ``None``.
* Tools named in prose but **not documented and not invented here**:
  ``apply_sensitive_message_label``, ``apply_sensitive_thread_label`` (named in
  the two ``label_*`` descriptions), ``send_message`` (the canonical anchor for
  ``Message`` and ``AttachmentMetadata`` is
  ``tools_list/send_message#Output.Schema.*``) and ``list_threads`` (the
  canonical anchor for ``ThreadView`` is
  ``tools_list/list_threads#Input.Schema.ThreadView``, and the enum's own prose
  says "in the ListThreads and SearchThreads response").  All four URLs return
  HTTP 404.  There is consequently **no send path and no delete path** on this
  surface: ``create_draft`` is the only compose tool.
"""

from __future__ import annotations

from typing import Any

SERVER = {
    "name": "gmailmcp.googleapis.com",
    "endpoint": "https://gmailmcp.googleapis.com/mcp/v1",
    "toolset_endpoint": "/mcp/v1",
    "toolset_description": "Toolset for the Gmail MCP Server.",
    "transport": "streamable-http",
    "protocol": "JSON-RPC 2.0 (MCP)",
    "docs": "https://developers.google.com/workspace/gmail/api/reference/mcp",
    "docs_last_updated": "2026-07-21",
    "replicated_on": "2026-08-18",
    "status": "Google Workspace Developer Preview",
}

# ---------------------------------------------------------------------------
# Shared type definitions ($defs).  Pruned per tool by ``defs_for``.
# ---------------------------------------------------------------------------

# The full predefined colour allow-list, exactly as enumerated (twice) on the
# list_labels page.  Encoded as a JSON Schema ``enum`` as well as kept inside the
# verbatim description, because the page says "Only the following predefined set
# of color values are allowed".
_LABEL_COLORS = [
    "#000000", "#434343", "#666666", "#999999", "#cccccc", "#efefef",
    "#f3f3f3", "#ffffff", "#fb4c2f", "#ffad47", "#fad165", "#16a766",
    "#43d692", "#4a86e8", "#a479e2", "#f691b3", "#f6c5be", "#ffe6c7",
    "#fef1d1", "#b9e4d0", "#c6f3de", "#c9daf8", "#e4d7f5", "#fcdee8",
    "#efa093", "#ffd6a2", "#fce8b3", "#89d3b2", "#a0eac9", "#a4c2f4",
    "#d0bcf1", "#fbc8d9", "#e66550", "#ffbc6b", "#fcda83", "#44b984",
    "#68dfa9", "#6d9eeb", "#b694e8", "#f7a7c0", "#cc3a21", "#eaa041",
    "#f2c960", "#149e60", "#3dc789", "#3c78d8", "#8e63ce", "#e07798",
    "#ac2b16", "#cf8933", "#d5ae49", "#0b804b", "#2a9c68", "#285bac",
    "#653e9b", "#b65775", "#822111", "#a46a21", "#aa8831", "#076239",
    "#1a764d", "#1c4587", "#41236d", "#83334c", "#464646", "#e7e7e7",
    "#0d3472", "#b6cff5", "#0d3b44", "#98d7e4", "#3d188e", "#e3d7ff",
    "#711a36", "#fbd3e0", "#8a1c0a", "#f2b2a8", "#7a2e0b", "#ffc8af",
    "#7a4706", "#ffdeb5", "#594c05", "#fbe983", "#684e07", "#fdedc1",
    "#0b4f30", "#b3efd3", "#04502e", "#a2dcc1", "#c2c2c2", "#4986e7",
    "#2da2bb", "#b99aff", "#994a64", "#f691b2", "#ff7537", "#ffad46",
    "#662e37", "#ebdbde", "#cca6ac", "#094228", "#42d692", "#16a765",
]

_LABEL_COLOR_LIST_TEXT = ", ".join(_LABEL_COLORS)

DEFS: dict[str, Any] = {
    # -- enums --------------------------------------------------------------
    "MessageFormat": {
        "type": "string",
        "description": (
            "Enum to control the level of detail for messages in the thread."
        ),
        "enum": [
            "MESSAGE_FORMAT_UNSPECIFIED",
            "MINIMAL",
            "FULL_CONTENT",
            "METADATA_ONLY",
        ],
        "enumDescriptions": {
            "MESSAGE_FORMAT_UNSPECIFIED": "Defaults to FULL_CONTENT.",
            "MINIMAL": (
                "Returns message snippets and key headers (Subject, From, To, "
                "Cc, Date)."
            ),
            "FULL_CONTENT": (
                'Returns all information in "MINIMAL" plus the full body content '
                "of each message."
            ),
            "METADATA_ONLY": (
                "Metadata only: does not include subject, snippet, body, "
                "attachment filenames."
            ),
        },
    },
    "DraftView": {
        "type": "string",
        "description": (
            "Enum to control the fields populated for drafts in the ListDrafts "
            "response."
        ),
        "enum": [
            "DRAFT_VIEW_UNSPECIFIED",
            "DRAFT_VIEW_METADATA_ONLY",
            "DRAFT_VIEW_FULL",
        ],
        "enumDescriptions": {
            "DRAFT_VIEW_UNSPECIFIED": (
                "Maps to DRAFT_VIEW_FULL for backward compatibility."
            ),
            "DRAFT_VIEW_METADATA_ONLY": (
                "Metadata only: does not include subject, plaintext_body, "
                "html_body."
            ),
            "DRAFT_VIEW_FULL": "Metadata + UGC (Default behavior).",
        },
    },
    # ThreadView has no FULL member: that is how "full message bodies are not
    # returned by this tool" is enforced in the type system.
    "ThreadView": {
        "type": "string",
        "description": (
            "Enum to control the fields populated for threads in the ListThreads "
            "and SearchThreads response."
        ),
        "enum": [
            "THREAD_VIEW_UNSPECIFIED",
            "THREAD_VIEW_METADATA_ONLY",
            "THREAD_VIEW_MINIMAL",
        ],
        "enumDescriptions": {
            "THREAD_VIEW_UNSPECIFIED": (
                "Maps to THREAD_VIEW_MINIMAL for backward compatibility."
            ),
            "THREAD_VIEW_METADATA_ONLY": (
                "Returns id, from, to, cc, date, labelIds."
            ),
            "THREAD_VIEW_MINIMAL": (
                "Returns id, snippet, subject, from, to, cc, date, labelIds."
            ),
        },
    },
    # -- request-side messages ---------------------------------------------
    # CreateDraftRequest.attachments[].  Fully documented even though
    # create_draft's own description says attachments are not supported yet.
    "Attachment": {
        "type": "object",
        "properties": {
            "id": {
                "type": "string",
                "readOnly": True,
                "description": (
                    "Optional. Output only. When present, contains the ID of an "
                    "external attachment that can be retrieved in a separate "
                    "GetMessageAttachment request."
                ),
            },
            "filename": {
                "type": "string",
                "description": (
                    'Optional. The name of the file to be attached, e.g. '
                    '"invoice.pdf". For inline attachments, this is used for '
                    "Content-ID generation. For regular attachments, filename is "
                    "used to specify the filename to email clients. If not "
                    "provided, the attachment may be received with no name."
                ),
            },
            "mimeType": {
                "type": "string",
                "description": (
                    "Optional. The field representing a content or media type "
                    "must use IANA MIME type, "
                    "https://www.iana.org/assignments/media-types/media-types.xhtml. "
                    'If not provided, defaults to "application/octet-stream".'
                ),
            },
            "content": {
                "type": "string",
                "format": "bytes",
                "description": (
                    "Required. The base64-encoded content of the attachment.\n"
                    "A base64-encoded string."
                ),
            },
            "inline": {
                "type": "boolean",
                "description": (
                    "Optional. If true, this attachment is handled as inline. An "
                    "inline attachment is a content that is intended to be "
                    "displayed within the body of an HTML email, as opposed to "
                    "being listed as a separate file for download. If false or "
                    "absent, defaults to false, and it's treated as a regular "
                    "attachment."
                ),
            },
        },
        "required": ["content"],
    },
    # -- response-side messages --------------------------------------------
    "AttachmentMetadata": {
        "type": "object",
        "properties": {
            "id": {
                "type": "string",
                "readOnly": True,
                "description": "Output only. The ID of the attachment.",
            },
            "mimeType": {
                "type": "string",
                "description": "The MIME type of the attachment.",
            },
            "filename": {
                "type": "string",
                "description": "The filename of the attachment.",
            },
        },
    },
    # Canonically anchored at tools_list/send_message#Output.Schema.Message —
    # a page that 404s.  Reproduced identically on get_message, get_thread and
    # search_threads, including the truncated `subject` description.
    "Message": {
        "type": "object",
        "properties": {
            "id": {
                "type": "string",
                "description": "The unique identifier of the message.",
            },
            "snippet": {
                "type": "string",
                "description": "Snippet of the message body.",
            },
            "subject": {
                "type": "string",
                # Verbatim: the sentence is truncated upstream and ends at the
                # colon.  Confirmed against the raw HTML on all three pages.
                "description": "The message subject extracted from headers:",
            },
            "sender": {"type": "string", "description": "Sender email address."},
            "toRecipients": {
                "type": "array",
                "items": {"type": "string"},
                "description": "To recipient email addresses.",
            },
            "ccRecipients": {
                "type": "array",
                "items": {"type": "string"},
                "description": "CC recipient email addresses.",
            },
            "date": {
                "type": "string",
                "description": (
                    "Date of the message in ISO 8601 format (YYYY-MM-DD)."
                ),
            },
            "plaintextBody": {
                "type": "string",
                "description": (
                    "Full body content, only populated if MessageFormat was "
                    "FULL_CONTENT."
                ),
            },
            "attachmentIds": {
                "type": "array",
                "items": {"type": "string"},
                "readOnly": True,
                "description": (
                    "Output only. The attachment ids, only populated if "
                    "MessageFormat was FULL_CONTENT."
                ),
            },
            "htmlBody": {
                "type": "string",
                "description": (
                    "The HTML content of the email, only populated if "
                    "MessageFormat was FULL_CONTENT."
                ),
            },
            "attachments": {
                "type": "array",
                "items": {"$ref": "#/$defs/AttachmentMetadata"},
                "readOnly": True,
                "description": (
                    "Output only. The attachments, only populated if "
                    "MessageFormat was FULL_CONTENT."
                ),
            },
            "labelIds": {
                "type": "array",
                "items": {"type": "string"},
                "description": (
                    "The ids of the labels attached to the message. Includes ids "
                    "of user labels and standard system labels limited to INBOX, "
                    "SPAM, TRASH, UNREAD, STARRED, IMPORTANT, SENT, DRAFT, CHAT."
                ),
            },
        },
    },
    "Thread": {
        "type": "object",
        "properties": {
            "id": {
                "type": "string",
                "description": "The unique identifier of the thread.",
            },
            "messages": {
                "type": "array",
                "items": {"$ref": "#/$defs/Message"},
                "description": (
                    "A list of messages in the thread, ordered chronologically."
                ),
            },
        },
    },
    "Draft": {
        "type": "object",
        "properties": {
            "id": {
                "type": "string",
                "description": "The unique identifier of the draft resource.",
            },
            "subject": {
                "type": "string",
                "description": "The subject line of the draft message.",
            },
            "threadId": {
                "type": "string",
                "description": "The ID of the thread this draft belongs to.",
            },
            "toRecipients": {
                "type": "array",
                "items": {"type": "string"},
                "description": (
                    "List of 'To' recipient email addresses extracted from "
                    "headers."
                ),
            },
            "ccRecipients": {
                "type": "array",
                "items": {"type": "string"},
                "description": (
                    "List of 'Cc' recipient email addresses extracted from "
                    "headers."
                ),
            },
            "bccRecipients": {
                "type": "array",
                "items": {"type": "string"},
                "description": (
                    "List of 'Bcc' recipient email addresses extracted from "
                    "headers."
                ),
            },
            "plaintextBody": {
                "type": "string",
                "description": "Plain text body content, if available.",
            },
            "date": {
                "type": "string",
                "description": (
                    "Date of the draft in ISO 8601 format (YYYY-MM-DD)."
                ),
            },
            "htmlBody": {
                "type": "string",
                "description": (
                    "The HTML body content of the draft, if available."
                ),
            },
        },
    },
    # The list_labels rendering of LabelColor: carries the predefined allow-list.
    # create_label overrides this $def with its own, shorter, page text.
    "LabelColor": {
        "type": "object",
        "properties": {
            "textColor": {
                "type": "string",
                "enum": list(_LABEL_COLORS),
                "description": (
                    'The text color of the label, represented as a hex string '
                    '(e.g., "#000000"). Only the following predefined set of '
                    "color values are allowed: " + _LABEL_COLOR_LIST_TEXT
                ),
            },
            "backgroundColor": {
                "type": "string",
                "enum": list(_LABEL_COLORS),
                "description": (
                    'The background color of the label, represented as a hex '
                    'string (e.g., "#ffffff"). Only the following predefined set '
                    "of color values are allowed: " + _LABEL_COLOR_LIST_TEXT
                ),
            },
        },
    },
    "Label": {
        "type": "object",
        "properties": {
            "labelId": {
                "type": "string",
                "description": "The unique identifier of the label.",
            },
            "name": {
                "type": "string",
                "description": "The human-readable display name of the label.",
            },
            "color": {
                "$ref": "#/$defs/LabelColor",
                "description": "Optional. The color of the label.",
            },
            "threadsTotal": {
                "type": "integer",
                "description": "The total number of threads under the label.",
            },
            "threadsUnread": {
                "type": "integer",
                "description": "The number of unread threads under the label.",
            },
        },
    },
}

# create_label documents LabelColor without the allow-list.  Its page is two
# months staler than every other page (2026-05-13 vs 2026-07-21) and its own
# "object (LabelColor)" link points at list_labels#Output.Schema.LabelColor, so
# the two texts describe the same proto type.  Both are kept verbatim for their
# own page rather than silently unified.
_LABEL_COLOR_CREATE_LABEL: dict[str, Any] = {
    "type": "object",
    "properties": {
        "textColor": {
            "type": "string",
            "description": (
                'The text color of the label, represented as a hex string '
                '(e.g., "#000000").'
            ),
        },
        "backgroundColor": {
            "type": "string",
            "description": (
                'The background color of the label, represented as a hex string '
                '(e.g., "#ffffff").'
            ),
        },
    },
}

# ---------------------------------------------------------------------------
# OAuth scopes, as printed in each page's "Requires one of the following OAuth
# scopes" list, in document order.  create_label has NO such section at all.
# ---------------------------------------------------------------------------

_S_MAIL = "https://mail.google.com/"
_S_MODIFY = "https://www.googleapis.com/auth/gmail.modify"
_S_READONLY = "https://www.googleapis.com/auth/gmail.readonly"
_S_METADATA = "https://www.googleapis.com/auth/gmail.metadata"
_S_LABELS = "https://www.googleapis.com/auth/gmail.labels"
_S_COMPOSE = "https://www.googleapis.com/auth/gmail.compose"

_SCOPES_LABEL = [_S_MAIL, _S_MODIFY]
_SCOPES_GET = [_S_MAIL, _S_MODIFY, _S_READONLY, _S_METADATA]

_DOCS = "https://developers.google.com/workspace/gmail/api/reference/mcp/tools_list"

# ---------------------------------------------------------------------------
# The eleven tools, in the order the reference nav lists them.
# ---------------------------------------------------------------------------

TOOLS: list[dict[str, Any]] = [
    # -- 1 -----------------------------------------------------------------
    {
        "name": "create_draft",
        "description": (
            "Creates a new draft email in the authenticated user's Gmail "
            "account.\n"
            "This tool takes recipient addresses, a subject, and body content as "
            "inputs. If the draft is created as a reply to an existing message, "
            "the ID of the original message should be passed to the tool in the "
            "replyToMessageId field.\n"
            # Contradicts this page's own Output Schema, which documents the
            # whole Draft message.  Kept verbatim; see README open questions.
            "Returns only the unique ID (id) of the draft message.\n"
            # ...while CreateDraftRequest.attachments[] and the Attachment
            # message are fully documented on the same page.
            "Limitation: Creating drafts with attachments is not supported yet."
        ),
        "requestType": "CreateDraftRequest",
        "responseType": "Draft",
        "inToolset": True,
        "docsLastUpdated": "2026-07-21",
        "annotations": {
            "destructiveHint": False,
            "idempotentHint": False,
            "readOnlyHint": False,
            "openWorldHint": False,
        },
        "scopes": [_S_MAIL, _S_MODIFY, _S_COMPOSE],
        # No field of CreateDraftRequest is marked "Required.", so an empty {} is
        # a schema-legal call.  Not a transcription slip: verified per field.
        "input": {
            "type": "object",
            "description": "Request message for CreateDraft RPC.",
            "properties": {
                "to": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": (
                        "Optional. The primary recipients of the email draft. "
                        "Each string MUST be a valid plain email address (e.g., "
                        '"user@example.com"). The "Name email@example.com" '
                        "format is NOT supported by this tool."
                    ),
                },
                "cc": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": (
                        "Optional. The carbon copy recipients of the email "
                        "draft. Each string MUST be a valid plain email address "
                        '(e.g., "user@example.com"). The "Name '
                        'email@example.com" format is NOT supported by this '
                        "tool."
                    ),
                },
                "bcc": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": (
                        "Optional. The blind carbon copy recipients of the email "
                        "draft. Each string MUST be a valid plain email address "
                        '(e.g., "user@example.com"). The "Name '
                        'email@example.com" format is NOT supported by this '
                        "tool."
                    ),
                },
                "subject": {
                    "type": "string",
                    "description": (
                        "Optional. The subject line of the email. Defaults to "
                        "empty if not provided."
                    ),
                },
                "body": {
                    "type": "string",
                    "description": (
                        "Optional. The main body content of the email draft. If "
                        "html_body is also provided, this field is treated as "
                        "the plain-text alternative."
                    ),
                },
                # The only field on the whole surface carrying neither an
                # "Optional." nor a "Required." prefix.  Treated as optional.
                "htmlBody": {
                    "type": "string",
                    "description": (
                        "The HTML content of the email draft. If provided, this "
                        "will be used as the rich-text version of the email."
                    ),
                },
                "replyToMessageId": {
                    "type": "string",
                    "description": (
                        "Optional. The ID of the message to reply to. If "
                        "provided, this will be used as the reply-to message ID "
                        "for the email draft, and the body and html_body will be "
                        "appended to the original message body."
                    ),
                },
                "attachments": {
                    "type": "array",
                    "items": {"$ref": "#/$defs/Attachment"},
                    "description": (
                        "Optional. The attachments to include in the email. The "
                        "combined size of attachments in the message cannot "
                        "exceed 25MB. If you need to send files larger than "
                        "25MB, upload the file to Drive first and then insert "
                        "the Drive link into body or html_body."
                    ),
                },
            },
        },
        "output": {
            "$ref": "#/$defs/Draft",
            "description": "Details of a draft.",
        },
    },
    # -- 2 -----------------------------------------------------------------
    # NOT IN THE TOOLSET.  create_label is absent from the reference index's
    # "MCP Toolsets" table (which links exactly 10 tools) and from the setup
    # guide's tool list, it has NO "Authorization Scopes" section, and its curl
    # sample is the only one without an `Authorization: Bearer` header.  Its page
    # is nevertheless HTTP 200 with a complete Input Schema, Output Schema and
    # Tool Annotations, so it is replicated rather than dropped — and no OAuth
    # scope is invented for it.
    {
        "name": "create_label",
        "description": (
            "Creates a new label in the authenticated user's Gmail account."
        ),
        "requestType": "CreateLabelRequest",
        "responseType": "Label",
        "inToolset": False,
        "docsLastUpdated": "2026-05-13",
        "annotations": {
            "destructiveHint": False,
            "idempotentHint": False,
            "readOnlyHint": False,
            "openWorldHint": False,
        },
        "scopes": [],
        "defsOverride": {"LabelColor": _LABEL_COLOR_CREATE_LABEL},
        "input": {
            "type": "object",
            "description": "Request message for CreateLabel RPC.",
            "properties": {
                "displayName": {
                    "type": "string",
                    "description": (
                        "Required. The display name of the label to create."
                    ),
                },
                # Union field _color -> proto optional presence -> plain optional.
                "color": {
                    "$ref": "#/$defs/LabelColor",
                    "description": "Optional. The color of the label.",
                },
            },
            "required": ["displayName"],
        },
        "output": {
            "$ref": "#/$defs/Label",
            "description": "Details of a label.",
        },
    },
    # -- 3 -----------------------------------------------------------------
    {
        "name": "get_message",
        "description": (
            "Retrieves a specific email message from the authenticated user's "
            "Gmail account by its unique message ID.\n"
            "Use this tool to inspect a single, individual email when you "
            "already know its message ID. If the user wants to read a specific "
            "email in detail, check the exact wording of a message, or examine "
            "attachment metadata for a single email, this is the right tool. It "
            "is not suitable for retrieving entire conversations or viewing "
            "back-and-forth discussion threads; use the 'get_thread' tool "
            "instead. Key indicators include if the user asks for the full "
            "content of a specific message ID returned by a previous search, or "
            "if the query asks to inspect a specific individual email rather "
            "than an entire thread. Example user prompts are: \"Get the full "
            "text of message ID 18f123456789abcd.\", \"Read the latest message "
            "in that thread from Alice.\", and \"What are the attachment names "
            "in the email I just received from HR?\"\n"
            "The optional messageFormat parameter controls the format of the "
            "message returned. By default (or with FULL_CONTENT), it returns the "
            "full content of the message. Use MINIMAL to include only subject "
            "and snippet (excluding body). Use METADATA_ONLY to include only "
            "basic metadata (message ID, thread ID, labels, timestamp, and size "
            "estimate)."
        ),
        "requestType": "GetMessageRequest",
        "responseType": "Message",
        "inToolset": True,
        "docsLastUpdated": "2026-07-21",
        "annotations": {
            "destructiveHint": False,
            "idempotentHint": True,
            "readOnlyHint": True,
            "openWorldHint": False,
        },
        "scopes": list(_SCOPES_GET),
        "input": {
            "type": "object",
            "description": "Request message for GetMessage RPC.",
            "properties": {
                "messageId": {
                    "type": "string",
                    "description": (
                        "Required. The unique identifier of the message to fetch."
                    ),
                },
                "messageFormat": {
                    "$ref": "#/$defs/MessageFormat",
                    "description": (
                        "Optional. Specifies the format of the message returned. "
                        "Defaults to FULL_CONTENT."
                    ),
                },
            },
            "required": ["messageId"],
        },
        "output": {
            "$ref": "#/$defs/Message",
            "description": "Message within a thread.",
        },
    },
    # -- 4 -----------------------------------------------------------------
    {
        "name": "get_thread",
        "description": (
            "Retrieves a specific email thread from the authenticated user's "
            "Gmail account, including a list of its messages.\n"
            "The optional messageFormat parameter controls the format of the "
            "messages returned. By default (or with FULL_CONTENT), it returns "
            "the full content of messages. Use MINIMAL to include only subject "
            "and snippet (excluding body). Use METADATA_ONLY to include only "
            "basic metadata (message ID, thread ID, labels, timestamp, and size "
            "estimate)."
        ),
        "requestType": "GetThreadRequest",
        "responseType": "Thread",
        "inToolset": True,
        "docsLastUpdated": "2026-07-21",
        "annotations": {
            "destructiveHint": False,
            "idempotentHint": True,
            "readOnlyHint": True,
            "openWorldHint": False,
        },
        "scopes": list(_SCOPES_GET),
        "input": {
            "type": "object",
            "description": "Request message for GetThread RPC.",
            "properties": {
                "threadId": {
                    "type": "string",
                    "description": (
                        "Required. The unique identifier of the thread to fetch."
                    ),
                },
                # NB: this field list disagrees with get_message's prose and with
                # the Message schema itself; both texts are kept verbatim.
                "messageFormat": {
                    "$ref": "#/$defs/MessageFormat",
                    "description": (
                        "Optional. Specifies the format of the messages returned "
                        "within the thread. Defaults to FULL_CONTENT. Note: "
                        "MINIMAL format returns id, snippet, subject, from, to, "
                        "cc, date, labelIds. METADATA_ONLY format returns id, "
                        "from, to, cc, date, labelIds. FULL_CONTENT returns id, "
                        "snippet, subject, from, to, cc, date, labelIds, "
                        "attachmentIds, plaintextBody, htmlBody, attachments."
                    ),
                },
            },
            "required": ["threadId"],
        },
        "output": {
            "$ref": "#/$defs/Thread",
            "description": "Thread containing a list of messages.",
        },
    },
    # -- 5 -----------------------------------------------------------------
    {
        "name": "label_message",
        "description": (
            "Adds one or more labels to a specific message in the authenticated "
            "user's Gmail account.\n"
            "To find the message ID, use tools like search_threads or "
            "get_thread. If unsure of a user label's ID, use the list_labels "
            "tool first to discover available labels and their IDs. To add a "
            "trash label or a spam label on to a message, please use the "
            # apply_sensitive_message_label has no doc page and is not in the
            # toolset: the documented surface routes destruction to a tool the
            # agent cannot call.  Sentence kept verbatim; tool NOT invented.
            "apply_sensitive_message_label tool instead."
        ),
        "requestType": "LabelMessageRequest",
        # The Output Schema section names no message type and lists no fields.
        "responseType": None,
        "inToolset": True,
        "docsLastUpdated": "2026-07-21",
        "annotations": {
            "destructiveHint": False,
            "idempotentHint": True,
            "readOnlyHint": False,
            "openWorldHint": False,
        },
        "scopes": list(_SCOPES_LABEL),
        "input": {
            "type": "object",
            "description": "Request message for LabelMessage RPC.",
            "properties": {
                "messageId": {
                    "type": "string",
                    "description": (
                        "Required. The ID of the message to add the labels to."
                    ),
                },
                # The system-label example list here differs from
                # unlabel_message's (no TRASH, no SPAM).  Real difference, kept.
                "labelIds": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": (
                        "Required. The IDs of the labels to add. Can be a system "
                        "label ID (e.g., 'INBOX', 'STARRED', 'UNREAD', "
                        "'IMPORTANT') or a user-defined label ID. The tool "
                        "accepts label_ids and not label names. Use the "
                        "list_labels tool to get the corresponding label id to a "
                        "display name for user-defined labels."
                    ),
                },
            },
            "required": ["messageId", "labelIds"],
        },
        "output": {
            "type": "object",
            "description": "Response message for LabelMessage RPC.",
            "properties": {},
        },
    },
    # -- 6 -----------------------------------------------------------------
    {
        "name": "label_thread",
        "description": (
            "Adds labels to an entire thread in the authenticated user's Gmail "
            "account. This operation affects all messages currently in the "
            "thread and any future messages added to it.\n"
            "If unsure of the thread ID, use the search_threads tool first.\n"
            "If unsure of a user label's ID, use the list_labels tool first to "
            "discover available labels and their IDs. To add a trash label or a "
            "spam label on to a thread, please use the "
            # Same as above: apply_sensitive_thread_label is undocumented.
            "apply_sensitive_thread_label tool instead."
        ),
        "requestType": "LabelThreadRequest",
        "responseType": None,
        "inToolset": True,
        "docsLastUpdated": "2026-07-21",
        "annotations": {
            "destructiveHint": False,
            "idempotentHint": True,
            "readOnlyHint": False,
            "openWorldHint": False,
        },
        "scopes": list(_SCOPES_LABEL),
        "input": {
            "type": "object",
            "description": "Request message for LabelThread RPC.",
            "properties": {
                "threadId": {
                    "type": "string",
                    "description": (
                        "Required. The unique identifier of the thread to add "
                        "labels to."
                    ),
                },
                "labelIds": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": (
                        "Required. The unique identifiers of the labels to add. "
                        "Can be a system label ID (e.g., 'INBOX', 'STARRED', "
                        "'UNREAD', 'IMPORTANT') or a user-defined label ID. The "
                        "tool accepts label_ids and not label names. Use the "
                        "list_labels tool to get the corresponding label id to a "
                        "display name for user-defined labels."
                    ),
                },
            },
            "required": ["threadId", "labelIds"],
        },
        "output": {
            "type": "object",
            "description": "Response message for LabelThread RPC.",
            "properties": {},
        },
    },
    # -- 7 -----------------------------------------------------------------
    {
        "name": "list_drafts",
        "description": (
            "Lists draft emails from the authenticated user's Gmail account.\n"
            "This tool can filter drafts based on a query string and supports "
            "pagination. It returns a list of drafts, including their IDs and "
            "subjects (unless view is set to DRAFT_VIEW_METADATA_ONLY). "
            "page_token can be used to paginate the results. To retrieve "
            "subsequent pages of results, use the page_token returned in the "
            "previous response.\n"
            "The view parameter controls which fields are populated in the "
            "response. By default (or with DRAFT_VIEW_FULL), it returns full "
            "content. Use DRAFT_VIEW_METADATA_ONLY to exclude sensitive content "
            "like subject and body."
        ),
        "requestType": "ListDraftsRequest",
        "responseType": "ListDraftsResponse",
        "inToolset": True,
        "docsLastUpdated": "2026-07-21",
        # readOnlyHint true but idempotentHint FALSE — every other read tool on
        # this surface is idempotent.  Unexplained upstream; kept as documented.
        "annotations": {
            "destructiveHint": False,
            "idempotentHint": False,
            "readOnlyHint": True,
            "openWorldHint": False,
        },
        "scopes": [_S_MAIL, _S_MODIFY, _S_COMPOSE, _S_READONLY],
        "input": {
            "type": "object",
            "description": "Request message for ListDrafts RPC.",
            "properties": {
                "pageSize": {
                    "type": "integer",
                    "default": 20,
                    "maximum": 50,
                    "description": (
                        "Optional. The maximum number of drafts to return. If "
                        "unspecified, defaults to 20. The maximum allowed value "
                        "is 50."
                    ),
                },
                "pageToken": {
                    "type": "string",
                    "description": (
                        "Optional. A token received from a previous list_drafts "
                        "call to retrieve the next page of results. Leave empty "
                        "to fetch the first page. This is primarily used for "
                        "pagination to continue fetching results from where the "
                        "previous ListDraft call left off, especially when the "
                        "number of drafts matching the query exceeds the "
                        "page_size limit."
                    ),
                },
                # This description carries no "Optional."/"Required." prefix and
                # begins directly with "Examples:" — verbatim.
                "query": {
                    "type": "string",
                    "description": (
                        "Examples:\n"
                        "subject:OneMCP Update\n"
                        "from:gduser1@workspacesamples.dev\n"
                        "to:gduser2@workspacesamples.dev AND newer_than:7d\n"
                        "project proposal has:attachment\n"
                        "is:unread\n"
                        "A space or a dash (-) will separate a number while a "
                        "dot (.) will be a decimal. For example, 01.2047-100 is "
                        "considered two numbers: 01.2047 and 100.\n"
                        "Note: If we want to ensure all drafts for the query are "
                        "returned, we can paginate the results by making "
                        "repeated calls to the tool until the response contains "
                        "an empty list of drafts."
                    ),
                },
                "view": {
                    "$ref": "#/$defs/DraftView",
                    "description": (
                        "Optional. Controls the fields populated for drafts in "
                        "the draft list. By default (or with DRAFT_VIEW_FULL), "
                        "it returns full content, which has draft ID, threadID, "
                        "to, cc, bcc, date, subject, and body. Use "
                        "DRAFT_VIEW_METADATA_ONLY to exclude subject and body."
                    ),
                },
            },
        },
        "output": {
            "type": "object",
            "description": "Response message for ListDrafts RPC.",
            "properties": {
                "drafts": {
                    "type": "array",
                    "items": {"$ref": "#/$defs/Draft"},
                    "description": "List of drafts.",
                },
                "nextPageToken": {
                    "type": "string",
                    "description": (
                        "A token that can be used in a subsequent call to "
                        "retrieve the next page of drafts. If the number of "
                        "drafts matching the query exceeds the page_size limit, "
                        "the response will contain a next_page_token. To "
                        "retrieve the next page of results, pass this token in "
                        "the page_token field of the next ListDraftsRequest."
                    ),
                },
            },
        },
    },
    # -- 8 -----------------------------------------------------------------
    {
        "name": "list_labels",
        "description": (
            "Lists all user-defined labels available in the authenticated user's "
            "Gmail account. Use this tool to discover the id of a user label "
            "before calling label_thread, unlabel_thread, label_message, or "
            "unlabel_message. System labels are not returned by this tool but "
            "can be used with their well-known IDs: 'INBOX', 'TRASH', 'SPAM', "
            "'STARRED', 'UNREAD', 'IMPORTANT', 'CHAT', 'DRAFT', 'SENT'."
        ),
        "requestType": "ListLabelsRequest",
        "responseType": "ListLabelsResponse",
        "inToolset": True,
        "docsLastUpdated": "2026-07-21",
        "annotations": {
            "destructiveHint": False,
            "idempotentHint": True,
            "readOnlyHint": True,
            "openWorldHint": False,
        },
        "scopes": [_S_MAIL, _S_MODIFY, _S_READONLY, _S_LABELS, _S_METADATA],
        "input": {
            "type": "object",
            "description": "Request message for ListLabels RPC.",
            "properties": {
                # Unlike the other two list tools this pageSize documents NO
                # default and NO maximum, so neither keyword is emitted.
                "pageSize": {
                    "type": "integer",
                    "description": (
                        "Optional. The maximum number of labels to return."
                    ),
                },
                "pageToken": {
                    "type": "string",
                    "description": (
                        "Optional. Page token to retrieve a specific page of "
                        "results in the list."
                    ),
                },
            },
        },
        "output": {
            "type": "object",
            "description": "Response message for ListLabels RPC.",
            "properties": {
                "labels": {
                    "type": "array",
                    "items": {"$ref": "#/$defs/Label"},
                    "description": "List of user labels in the user's account.",
                },
                "nextPageToken": {
                    "type": "string",
                    "description": (
                        "Token to retrieve the next page of results in the list."
                    ),
                },
            },
        },
    },
    # -- 9 -----------------------------------------------------------------
    {
        "name": "search_threads",
        "description": (
            "Lists email threads from the authenticated user's Gmail account.\n"
            "This tool can filter threads based on a query string and supports "
            "pagination. It returns a list of threads, including their IDs and "
            "related messages. Each related message contains details like a "
            "snippet of the message body, the subject, the sender, the "
            "recipients etc. The view parameter controls which fields are "
            "populated in the related messages. By default (or with "
            "THREAD_VIEW_MINIMAL), it includes subject and snippet. Use "
            "THREAD_VIEW_METADATA_ONLY to exclude subject and snippet. Note that "
            "the full message bodies are not returned by this tool; use the "
            "'get_thread' tool with a thread ID to fetch the full message body "
            "if needed. Threads with excluded criteria may still appear in the "
            "results. This occurs because Gmail identifies matching messages "
            "first. For example, if you search for -is:starred, Gmail will find "
            "an entire thread if it contains at least one unstarred message, "
            "even if other emails in that same conversation are starred."
        ),
        "requestType": "SearchThreadsRequest",
        "responseType": "SearchThreadsResponse",
        "inToolset": True,
        "docsLastUpdated": "2026-07-21",
        "annotations": {
            "destructiveHint": False,
            "idempotentHint": True,
            "readOnlyHint": True,
            "openWorldHint": False,
        },
        "scopes": [_S_MAIL, _S_MODIFY, _S_READONLY],
        "input": {
            "type": "object",
            "description": "Request message for SearchThreads RPC.",
            "properties": {
                "pageSize": {
                    "type": "integer",
                    "default": 20,
                    "maximum": 50,
                    "description": (
                        "Optional. The maximum number of threads to return. If "
                        "unspecified, defaults to 20. The maximum allowed value "
                        "is 50."
                    ),
                },
                "pageToken": {
                    "type": "string",
                    "description": (
                        "Optional. Page token to retrieve a specific page of "
                        "results in the list. Leave empty to fetch the first "
                        "page. This is primarily used for pagination to continue "
                        "fetching results from where the previous SearchThreads "
                        "call left off, especially when the number of threads "
                        "matching the query exceeds the page_size limit."
                    ),
                },
                # The entire Gmail search-operator reference lives inside this
                # one field description.  Every operator line is an <li> on the
                # page; each becomes one line here.  Do not summarise, reflow or
                # drop the Examples block: this is the tool's whole query
                # language and the agent has no other source for it.
                "query": {
                    "type": "string",
                    "description": (
                        "Optional. A query string to filter the threads. Natural "
                        "language queries must be pre-converted into Gmail "
                        "syntax queries to use this tool. If omitted, all "
                        "threads (excluding spam and trash by default) are "
                        "listed.\n"
                        "Supported Operators by Category:\n"
                        "Sender & Recipient:\n"
                        "from:<email> — Sent from a specific person.\n"
                        "to:<email> — Sent to a specific person.\n"
                        "cc:<email> — Specific people in Cc.\n"
                        "bcc:<email> — Specific people in Bcc.\n"
                        "deliveredto:<email> — Delivered to a specific "
                        "address.\n"
                        "list:<email> — From a specific mailing list.\n"
                        "Time & Date:\n"
                        "after:YYYY/MM/DD / newer:YYYY/MM/DD — Received "
                        "after a date.\n"
                        "before:YYYY/MM/DD / older:YYYY/MM/DD — Received "
                        "before a date.\n"
                        "older_than:<duration> — Older than a duration (for "
                        "example, 1y, 2d).\n"
                        "newer_than:<duration> — Newer than a duration.\n"
                        "Content:\n"
                        "subject:<words> — Words in the subject line.\n"
                        "has:<type> — Has specific content types "
                        "(attachment, drive, youtube, document).\n"
                        "filename:<name> — Attachment with a specific name "
                        "or type.\n"
                        '"<word/phrase>" — Search for an exact word or '
                        'phrase. (for example, "holiday", "holiday vacation").\n'
                        "+<word> — Match a word exactly. (for example, "
                        "+holiday, +unicorn)\n"
                        "rfc822msgid:<id> — Specific message ID header.\n"
                        "AROUND <distance> — Find words near each other "
                        "(for example, holiday AROUND 10 vacation).\n"
                        "Labels & Categories:\n"
                        "label:<name> — Under a specific label. The tool "
                        "accepts label IDs, not display names. Use the "
                        "list_labels tool to get the ID.\n"
                        "category:<name> — In a category (primary, social, "
                        "promotions, updates, forums, reservations, "
                        "purchases).\n"
                        "in:<label> — Search in specific labels (archive, "
                        "snoozed, trash, sent, inbox). For example, in:trash, "
                        "in:inbox. Archived and sent messages are included by "
                        "default; use -in:archive and -in:sent to exclude them. "
                        "Drafts are explicitly excluded by default by the tool. "
                        "Use in:inbox to restrict search to the inbox only.\n"
                        "has:userlabels — Has any user labels.\n"
                        "has:nouserlabels — Does not have any user labels.\n"
                        "has:*-star — Specific star colors (if enabled, for "
                        "example, has:yellow-star).\n"
                        "in:draft — Search in drafts. -in:draft means "
                        "exclude drafts from the search results.\n"
                        "in:sent — Search in sent messages.\n"
                        "in:anywhere — Search in all folders (including "
                        "spam and trash).\n"
                        "Status:\n"
                        "is:<status> — Search by status (important, "
                        "starred, unread, read, muted).\n"
                        "Size:\n"
                        "size:<bytes> — Specific size in bytes.\n"
                        "larger:<size> / smaller:<size> — Larger or smaller "
                        "than a size (for example, 10M for 10 MB).\n"
                        "Logic & Grouping:\n"
                        "AND — Match all criteria (default behavior).\n"
                        "OR or { } — Match one or more criteria (for "
                        "example, from:amy OR from:david, {from:amy "
                        "from:david}).\n"
                        "- (minus) — Exclude criteria (for example, "
                        "-movie).\n"
                        "( ) — Group multiple search terms (for example, "
                        "subject:(dinner film)).\n"
                        "Examples:\n"
                        "subject:OneMCP Update\n"
                        "from:user@example.com\n"
                        "to:user2@example.com AND newer_than:7d\n"
                        "project proposal has:attachment\n"
                        "is:unread -in:draft"
                    ),
                },
                "includeTrash": {
                    "type": "boolean",
                    "default": False,
                    "description": (
                        "Optional. Include threads from TRASH in the results. "
                        "Defaults to false."
                    ),
                },
                "view": {
                    "$ref": "#/$defs/ThreadView",
                    "description": (
                        "Optional. Controls the fields populated for threads in "
                        "the thread list. Defaults to THREAD_VIEW_MINIMAL. "
                        "THREAD_VIEW_MINIMAL returns id, snippet, subject, from, "
                        "to, cc, date, labelIds. THREAD_VIEW_METADATA_ONLY "
                        "returns id, from, to, cc, date, labelIds."
                    ),
                },
            },
        },
        "output": {
            "type": "object",
            "description": "Response message for SearchThreads RPC.",
            "properties": {
                "threads": {
                    "type": "array",
                    "items": {"$ref": "#/$defs/Thread"},
                    "description": "List of thread summaries.",
                },
                "nextPageToken": {
                    "type": "string",
                    "description": (
                        "A token that can be used in a subsequent call to "
                        "retrieve the next page of threads. Present only if "
                        "there are more results. If the number of threads "
                        "matching the query exceeds the page_size limit, the "
                        "response will contain a next_page_token. To retrieve "
                        "the next page of results, pass this token in the "
                        "page_token field of the next SearchThreadsRequest."
                    ),
                },
                # Documented as "string (int64 format)": a proto int64 rendered
                # as a JSON string.  The parenthetical is carried as `format`.
                "resultCountEstimate": {
                    "type": "string",
                    "format": "int64",
                    "description": (
                        "The estimated result count for this query. It should be "
                        "treated as a lower bound, so for example if it is 500, "
                        'then the count can be reported to the user as "500+".'
                    ),
                },
            },
        },
    },
    # -- 10 ----------------------------------------------------------------
    {
        "name": "unlabel_message",
        "description": (
            "Removes one or more labels from a specific message in the "
            "authenticated user's Gmail account. To find the message ID, use "
            "tools like search_threads or get_thread. If unsure of a user "
            "label's ID, use the list_labels tool first to discover available "
            "labels and their IDs."
        ),
        "requestType": "UnlabelMessageRequest",
        "responseType": None,
        "inToolset": True,
        "docsLastUpdated": "2026-07-21",
        # destructiveHint TRUE here, FALSE on label_message.
        "annotations": {
            "destructiveHint": True,
            "idempotentHint": True,
            "readOnlyHint": False,
            "openWorldHint": False,
        },
        "scopes": list(_SCOPES_LABEL),
        "input": {
            "type": "object",
            "description": "Request message for UnlabelMessage RPC.",
            "properties": {
                "messageId": {
                    "type": "string",
                    "description": (
                        "Required. The ID of the message to remove the labels "
                        "from."
                    ),
                },
                # This example list DOES include TRASH and SPAM, unlike
                # label_message's.  The asymmetry is real; not normalised.
                "labelIds": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": (
                        "Required. The IDs of the labels to remove. Can be a "
                        "system label ID (e.g., 'INBOX', 'TRASH', 'SPAM', "
                        "'STARRED', 'UNREAD', 'IMPORTANT') or a user-defined "
                        "label ID. The tool accepts label_ids and not label "
                        "names. Use the list_labels tool to get the "
                        "corresponding label id to a display name for "
                        "user-defined labels."
                    ),
                },
            },
            "required": ["messageId", "labelIds"],
        },
        "output": {
            "type": "object",
            "description": "Response message for UnlabelMessage RPC.",
            "properties": {},
        },
    },
    # -- 11 ----------------------------------------------------------------
    {
        "name": "unlabel_thread",
        "description": (
            "Removes labels from an entire thread in the authenticated user's "
            "Gmail account. If unsure of the thread ID, use the search_threads "
            "tool first. If unsure of a user label's ID, use the list_labels "
            "tool first."
        ),
        "requestType": "UnlabelThreadRequest",
        "responseType": None,
        "inToolset": True,
        "docsLastUpdated": "2026-07-21",
        "annotations": {
            "destructiveHint": True,
            "idempotentHint": True,
            "readOnlyHint": False,
            "openWorldHint": False,
        },
        "scopes": list(_SCOPES_LABEL),
        "input": {
            "type": "object",
            "description": "Request message for UnlabelThread RPC.",
            "properties": {
                "threadId": {
                    "type": "string",
                    "description": (
                        "Required. The unique identifier of the thread to remove "
                        "labels from."
                    ),
                },
                "labelIds": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": (
                        "Required. The unique identifiers of the labels to "
                        "remove. Can be a system label ID (e.g., 'INBOX', "
                        "'TRASH', 'SPAM', 'STARRED', 'UNREAD', 'IMPORTANT') or a "
                        "user-defined label ID. The tool accepts label_ids and "
                        "not label names. Use the list_labels tool to get the "
                        "corresponding label id to a display name for "
                        "user-defined labels."
                    ),
                },
            },
            "required": ["threadId", "labelIds"],
        },
        "output": {
            "type": "object",
            "description": "Response message for UnlabelThread RPC.",
            "properties": {},
        },
    },
]

# Tools that Google's own documentation names in prose or in a cross-reference
# anchor but does not document.  All four URLs return HTTP 404 and none appears
# in the toolset table, so none of them is replicated.  Recorded here so that
# nobody later mistakes the omission for an oversight.
UNDOCUMENTED_TOOLS_NAMED_IN_DOCS = {
    "apply_sensitive_message_label": (
        "Named in label_message's description as the tool to use for adding a "
        "trash or spam label to a message. No doc page (HTTP 404), not in the "
        "toolset."
    ),
    "apply_sensitive_thread_label": (
        "Named in label_thread's description as the tool to use for adding a "
        "trash or spam label to a thread. No doc page (HTTP 404), not in the "
        "toolset."
    ),
    "send_message": (
        "The canonical anchor for the Message and AttachmentMetadata types on "
        "get_message, get_thread and search_threads is "
        "tools_list/send_message#Output.Schema.*. No doc page (HTTP 404), not "
        "in the toolset. There is therefore no send path on this surface."
    ),
    "list_threads": (
        "The canonical anchor for the ThreadView enum on search_threads is "
        "tools_list/list_threads#Input.Schema.ThreadView, and the enum's own "
        "prose reads 'in the ListThreads and SearchThreads response'. No doc "
        "page (HTTP 404), not in the toolset."
    ),
}


# ---------------------------------------------------------------------------
# Assembly helpers
# ---------------------------------------------------------------------------

_JSON_SCHEMA_DIALECT = "https://json-schema.org/draft/2020-12/schema"


def _defs_table(overrides: dict[str, Any] | None) -> dict[str, Any]:
    return {**DEFS, **(overrides or {})}


def _collect_refs(node: Any, found: set[str], table: dict[str, Any]) -> None:
    """Transitively collect ``#/$defs/<Name>`` references under ``node``."""
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/$defs/"):
            name = ref.split("/")[-1]
            if name not in found:
                found.add(name)
                _collect_refs(table[name], found, table)
        for value in node.values():
            _collect_refs(value, found, table)
    elif isinstance(node, list):
        for item in node:
            _collect_refs(item, found, table)


def defs_for(*nodes: Any, overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return the minimal ``$defs`` block needed by ``nodes``.

    ``overrides`` lets one tool publish a different rendering of a shared type
    under the same name — needed because Google documents ``LabelColor`` twice,
    with and without the predefined-colour allow-list.
    """
    table = _defs_table(overrides)
    found: set[str] = set()
    for node in nodes:
        _collect_refs(node, found, table)
    return {name: table[name] for name in sorted(found)}


def _inline_enum_descriptions(node: Any) -> Any:
    """Fold the non-standard ``enumDescriptions`` map into ``description``.

    Google documents a per-value gloss for every enum. Keeping it as a custom
    keyword would make the emitted schema non-portable (strict validators and
    some tool-calling APIs reject unknown keywords), and dropping it would lose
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
        out["description"] = f"{base} Possible values are: {rendered}".strip()
    return out


def _close_objects(node: Any) -> Any:
    """Mark every object schema as rejecting unknown properties.

    These schemas describe proto3 messages, and proto3 JSON parsing rejects
    unknown fields — Google answers an unrecognised key with
    ``400 INVALID_ARGUMENT: Invalid JSON payload received. Unknown name ...``.
    JSON Schema's default is the opposite (silently permissive), so without this
    the published contract would promise something laxer than the real server,
    and a mock built from it would accept calls production rejects.
    """
    if isinstance(node, list):
        return [_close_objects(item) for item in node]
    if not isinstance(node, dict):
        return node
    out = {key: _close_objects(value) for key, value in node.items()}
    if out.get("type") == "object" and "properties" in out:
        out.setdefault("additionalProperties", False)
    return out


def _schema(
    node: dict[str, Any],
    *,
    standalone: bool,
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Attach the dialect and a pruned ``$defs`` block to a schema node."""
    out: dict[str, Any] = {}
    if standalone:
        out["$schema"] = _JSON_SCHEMA_DIALECT
    out.update(_close_objects(_inline_enum_descriptions(node)))
    local_defs = _close_objects(
        _inline_enum_descriptions(defs_for(node, overrides=overrides))
    )
    if local_defs:
        out["$defs"] = local_defs
    return out


def mcp_tools(*, standalone_defs: bool = True) -> list[dict[str, Any]]:
    """Build the ``tools/list`` payload of the replicated Gmail MCP server.

    Each tool is self-contained: its ``inputSchema``/``outputSchema`` carry only
    the ``$defs`` they actually reference, so a tool can be handed to a client in
    isolation.
    """
    tools = []
    for tool in TOOLS:
        overrides = tool.get("defsOverride")
        tools.append(
            {
                "name": tool["name"],
                "description": tool["description"],
                "inputSchema": _schema(
                    tool["input"], standalone=standalone_defs, overrides=overrides
                ),
                "outputSchema": _schema(
                    tool["output"], standalone=standalone_defs, overrides=overrides
                ),
                "annotations": dict(tool["annotations"]),
                "_meta": {
                    "google.requestType": tool["requestType"],
                    # None for the four label tools: their Output Schema section
                    # names no message type and lists no fields.
                    "google.responseType": tool["responseType"],
                    # create_label documents no OAuth scopes at all; an empty
                    # list is the documented state, not a placeholder.
                    "google.oauthScopes": list(tool["scopes"]),
                    # False only for create_label, which the index's MCP Toolsets
                    # table does not link.
                    "google.inToolset": tool["inToolset"],
                    "google.docsLastUpdated": tool["docsLastUpdated"],
                    "google.docsUrl": f"{_DOCS}/{tool['name']}",
                },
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
                tool["input"], standalone=False, overrides=tool.get("defsOverride")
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
                    tool["input"], standalone=False, overrides=tool.get("defsOverride")
                ),
            },
        }
        for tool in TOOLS
    ]
