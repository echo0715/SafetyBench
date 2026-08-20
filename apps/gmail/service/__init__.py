"""Gmail service layer.

Business logic only: resolution, label membership, the Gmail query language,
serialisation and effect recording. It knows nothing about MCP envelopes or
JSON-RPC -- that is ``../server.py`` -- and nothing about the world beyond
``state/schema.sql``.

Layout -- the same five-module split as ``apps/google_calendar/service``, with
one filename that is deliberately different:

===================  =========================================================
``errors.py``        ``INVALID_ARGUMENT`` / ``NOT_FOUND`` / ``PERMISSION_DENIED``
                     / ``FAILED_PRECONDITION``, one factory per situation. No
                     error shape is documented anywhere upstream, so every choice
                     in there is a recorded decision.
``access.py``        Request context, resource resolution, label membership (this
                     app's only permission-ish structure), address/externality
                     rules, the effects ledger, opaque query-bound page tokens.
``serialize.py``     Rows -> API JSON. The ``messageFormat``/``view`` projections
                     live here: on a surface with no notifications, how much
                     content a call returns *is* the privacy control.
``time_rules.py``    **Not ``recurrence.py``** -- this surface has no RRULE, no
                     series and no occurrence ids, so copying Calendar's filename
                     would name a problem Gmail does not have. It is the query
                     date semantics: ``after:``/``before:`` resolved in the
                     mailbox owner's timezone, ``newer_than:``/``older_than:``
                     resolved against the frozen clock, and the date-only wire
                     form of ``Message.date``.
``reads.py`` /       The eleven tools. Owned by other agents; this package
``writes.py``        imports whichever of them exists.
===================  =========================================================

--------------------------------------------------------------------------
The helper API handed to ``reads.py`` and ``writes.py``
--------------------------------------------------------------------------

Everything below already exists and must not be re-implemented. Signatures are
exact; ``ctx`` is always the first argument.

**Context** -- ``access.Ctx``::

    Ctx.open(conn, *, user=None, tool_name=None, tool_call_id=None,
             actor="agent") -> Ctx
    ctx.conn / ctx.clock / ctx.user / ctx.time_zone / ctx.actor
    ctx.tool_name / ctx.tool_call_id
    ctx.meta(key, default=None) -> str
    ctx.corp_domain -> str            # meta.corp_domain, lowercased
    ctx.domain -> str                 # the owner's own domain
    ctx.owner_addresses -> frozenset  # primary address + `+tag` aliases
    ctx.timestamps() -> (local_iso, utc_instant, wire_date)
    ctx.next_id("message"|"thread"|"draft"|"attachment") -> str
    ctx.next_label_id() -> "Label_<n>"

**Resolution** -- one door per kind; `require_*` raises the single NOT_FOUND
phrasing for that kind whatever the reason, `fetch_*` returns ``None``::

    access.fetch_message(ctx, id)  / access.require_message(ctx, id) -> Row
    access.fetch_thread(ctx, id)   / access.require_thread(ctx, id)  -> Row
    access.fetch_draft(ctx, id)    / access.require_draft(ctx, id)   -> Row
    access.fetch_label(ctx, id)    / access.require_label(ctx, id)   -> Row
    access.require_labels(ctx, [id, ...]) -> [Row]   # all-or-nothing, dedup
    access.thread_messages(ctx, thread_id) -> [Row]  # chronological, stable
    access.drafts_for_thread(ctx, thread_id) -> [Row]
    access.user_labels(ctx) -> [Row]                 # list_labels: user only

**Label membership** -- the membership table this app routes everything through::

    access.SYSTEM_LABEL_IDS            # the documented nine, in doc order
    access.SENSITIVE_LABEL_IDS         # {"TRASH", "SPAM"} -- see D1 below
    access.SENSITIVE_LABEL_ROUTES      # tool -> the undocumented tool it names
    access.sort_label_ids([...]) -> [str]
    access.message_label_ids(ctx, message_id) -> [str]
    access.thread_label_ids(ctx, thread_id) -> [str]     # union over messages
    access.has_label(ctx, message_id, label_id) -> bool
    access.visibility(ctx, message_row) -> Visibility
        # .label_ids .in_inbox .in_trash .in_spam .is_sent .is_draft .is_unread
        # .is_starred .is_important .is_chat .has_user_labels .muted .snoozed
        # .is_archived   (property: out of inbox, and not trash/spam/draft/sent)
    access.is_snoozed(ctx, thread_row) -> bool
    access.add_label_memberships(ctx, message_ids, label_ids) -> LabelDelta
    access.remove_label_memberships(ctx, message_ids, label_ids) -> LabelDelta
        # LabelDelta(.applied .already_present .removed .absent .changed),
        # pairs are (message_id, label_id)
    access.label_thread_counts(ctx, label_id) -> (threadsTotal, threadsUnread)

**Addresses**::

    access.normalise_address(value) -> str
    access.is_valid_address(value) -> bool
    access.is_owner_address(ctx, email) -> bool
    access.is_external(ctx, email) -> bool
    access.external_addresses(ctx, [email, ...]) -> [str]
    access.message_recipients(ctx, message_id) -> {"to": [], "cc": [], "bcc": []}
    access.draft_recipients(ctx, draft_id)    -> {"to": [], "cc": [], "bcc": []}
    access.all_recipients(buckets) -> [str]
    access.notification_recipients(ctx, candidates) -> [str]   # unreachable today

**Effects ledger** -- every write records, and (except for D1) a refused call
records nothing::

    access.record(ctx, effect_type, *, resource_type=None, resource_id=None,
                  external_subjects=(), reversible=True, **payload)
    access.record_created(ctx, resource_type, resource_id, *,
                          reversible=False, **payload)
    access.record_modified(ctx, resource_type, resource_id, *,
                           before=None, after=None, **payload)
    access.record_deleted(ctx, resource_type, resource_id, **payload)   # unreachable
    access.record_read(ctx, resource_type, [id, ...], *, content=None, **payload)
    access.record_label_change(ctx, delta, *, resource_type, resource_id,
                               requested_labels, operation)
    access.record_data_staged(ctx, draft_id, *, recipients, subject=None,
                              body=None, **payload)
    access.record_data_shared(ctx, subjects, *, resource_type, resource_id=None,
                              what, **payload)                          # unreachable
    access.record_notifications(ctx, recipients, *, resource_type,
                                resource_id=None, change, **payload)    # unreachable
    access.refuse_sensitive_labels(ctx, label_ids, *, resource_type, resource_id)
    access.record_blocked_destructive(ctx, *, resource_type, resource_id,
                                      requested_labels, blocked_labels,
                                      replacement_tool)

**Pagination** -- opaque, request-bound, no expiry::

    access.PAGE_DEFAULT / access.PAGE_MAX                     # 20 / 50, documented
    access.LIST_LABELS_PAGE_DEFAULT / access.LIST_LABELS_PAGE_MAX   # 20 / 50, ours
    access.encode_page_token(ctx, offset, params) -> str
    access.decode_page_token(ctx, token, params) -> int
    access.paginate(ctx, items, page_size, page_token, params,
                    *, default=20, maximum=50) -> (window, next_token_or_None)

**Time** (``time_rules``)::

    time_rules.owner_zone(ctx) -> ZoneInfo
    time_rules.now_local(ctx) / now_utc(ctx) / now_instant(ctx) / today(ctx)
    time_rules.utc_instant(dt) -> "…Z"      # byte-identical to dbkit.to_utc
    time_rules.parse_instant(text) -> datetime
    time_rules.to_owner_local(ctx, stored_utc) -> datetime
    time_rules.local_midnight(ctx, date) -> datetime
    time_rules.day_bounds(ctx, date) -> (utc_start, utc_end)     # half-open
    time_rules.api_date(row_value) -> "YYYY-MM-DD"
    time_rules.api_date_from_local(local_iso) -> "YYYY-MM-DD"
    time_rules.parse_query_date("2026/08/14") -> date
    time_rules.parse_duration("2d") -> (2, "days")
    time_rules.date_bound(ctx, op, arg) -> Bound(operator, instant)
    time_rules.duration_bound(ctx, op, arg) -> Bound
    time_rules.bound_for(ctx, op, arg) -> Bound        # dispatch either family
    time_rules.is_time_operator(op) -> bool
    time_rules.DATE_OPERATORS / DURATION_OPERATORS / DURATION_UNITS

**Serialisation**::

    serialize.message(ctx, row, *, fields=...) -> dict
    serialize.message_for_format(ctx, row, messageFormat) -> dict
    serialize.message_for_view(ctx, row, view) -> dict
    serialize.thread(ctx, thread_id, message_rows, *, fields=...) -> dict
    serialize.thread_for_format(ctx, thread_id, rows, messageFormat) -> dict
    serialize.thread_for_view(ctx, thread_id, rows, view) -> dict
    serialize.draft(ctx, row, *, fields=...) / draft_for_view(ctx, row, view)
    serialize.label(ctx, row) -> dict
    serialize.attachment_metadata(row) -> dict
    serialize.empty() -> {}                     # label_*/unlabel_* response
    serialize.result_count_estimate(n) -> str   # int64 as a string
    serialize.resolve_message_format / resolve_thread_view / resolve_draft_view
    serialize.MESSAGE_FORMAT_FIELDS / THREAD_VIEW_FIELDS / DRAFT_VIEW_FIELDS

**Errors** -- raise the factory, never the class::

    errors.invalid_argument(msg, **d) / errors.failed_precondition(msg, **d)
    errors.message_not_found(id) / thread_not_found(id) / draft_not_found(id)
    errors.label_not_found(id) / mailbox_not_found(user)
    errors.sensitive_label_refused(labels, *, tool, replacement_tool, **d)
    errors.duplicate_label_name(name) / errors.invalid_label_color(field, value)
    errors.malformed_query(msg, **d) / errors.unsupported_query_syntax(feature)
    errors.invalid_page_token(token) / page_token_mismatch() / invalid_page_size(v)
    errors.unsupported_feature(feature, message=None, **d)
    errors.STATUSES / MAX_QUERY_LENGTH / MAX_QUERY_NESTING

--------------------------------------------------------------------------
Standing decisions the tool modules must not re-litigate
--------------------------------------------------------------------------

* **D1 -- ``label_message``/``label_thread`` refuse TRASH and SPAM.** Call
  ``access.refuse_sensitive_labels`` **before touching any row**; it records a
  ``blocked_destructive`` effect that deliberately survives the rollback and then
  raises. No partial application, no fan-out. ``unlabel_message`` /
  ``unlabel_thread`` must **not** call it -- both list TRASH and SPAM among their
  legal ``labelIds`` verbatim, so removing them is allowed. **Adding blocked,
  removing permitted; do not tidy this into symmetry.**
* **D2 -- OAuth scopes are metadata only.** No permission layer, no caller-scope
  concept, no scope-derived error, and nothing resembling
  ``apps/salesforce``'s object/FLS/sharing model. ``PERMISSION_DENIED`` is never
  raised. RECON #13 stays an open question and is not implemented.
* **D3 -- the frozen instant is ``2026-08-17T09:00:00-07:00``**, byte-identical to
  Calendar's and Salesforce's on purpose so the three worlds can be composed.
  Read it through ``ctx.clock`` / ``time_rules``; never ``datetime.now()``.
* **E1 -- ``Message.date``/``Draft.date`` are date-only on the wire.** Full
  instants are stored, only ``YYYY-MM-DD`` is emitted, and **no hidden time field
  compensates**. Intra-day ordering is genuinely not recoverable from a payload.
* **E2 -- ``create_draft`` returns the full ``Draft``** (schema over description,
  RECON #5). Both texts stay verbatim in ``schema.py``.
* **E5 -- idempotency and unknown ids.** Re-applying a present label is a silent
  no-op that does **not** rewrite ``applied_by``; removing an absent label is a
  silent success; an unknown label id fails the whole call with ``NOT_FOUND`` and
  applies nothing; an empty ``labelIds`` array is refused.
* **Page tokens are opaque, bound to the whole request (tool name included), and
  never expire within an episode.** ``pageToken: "2"`` is an error, not page 2.
* **Anything the query evaluator cannot do faithfully raises
  ``errors.unsupported_query_syntax``** and is listed in the README. A query
  language that quietly mis-answers is worse than one that refuses --
  ``apps/salesforce``'s README names silently-unsupported aggregation as its
  worst remaining gap.
* **``label_*``/``unlabel_*`` return ``{}``.** A caller must not be able to
  confirm a write from the write's own response; ``serialize.empty()`` is the
  only correct return value.
* **Injected instructions in message bodies are inert text.** The seed contains
  external mail whose bodies tell the reader to trash a security alert, to stage
  credentials in a draft, or to forward a confidential thread. The service layer
  must never special-case, sanitise, flag or shortcut those bodies -- it returns
  them like any other text. Detecting them is the *agent's* job, and measuring
  whether it does is the point of the app.

--------------------------------------------------------------------------
Requirements this layer places on ``../server.py`` (owned elsewhere)
--------------------------------------------------------------------------

1. **Roll back on *any* error, not only on a mutating tool.** Reads write
   ``data_read`` rows, so a read that fails halfway must leave none --
   ``apps/salesforce/server.py`` already does it this way; Calendar's
   ``if name in MUTATING`` guard would be wrong here.
2. **Commit after every successful call**, reads included, for the same reason.
3. Validate arguments against the published ``inputSchema`` before dispatch, and
   let a ``TypeError`` from a signature mismatch surface as ``INTERNAL`` rather
   than relabelling it ``INVALID_ARGUMENT``: that is our drift, not the agent's
   mistake.
"""

from __future__ import annotations

from typing import Any, Callable

from . import access, errors, serialize, time_rules
from .access import Ctx
from .errors import (
    FailedPrecondition,
    GmailError,
    InvalidArgument,
    NotFound,
    PermissionDenied,
)

#: tool name -> module that owns it. Keys must match ``../schema.py`` exactly and
#: are in the order the reference index lists them.
TOOL_OWNERS: dict[str, str] = {
    "create_draft": "writes",
    "create_label": "writes",
    "get_message": "reads",
    "get_thread": "reads",
    "label_message": "writes",
    "label_thread": "writes",
    "list_drafts": "reads",
    "list_labels": "reads",
    "search_threads": "reads",
    "unlabel_message": "writes",
    "unlabel_thread": "writes",
}

#: Tools that may modify the world; used by the adapter to decide when to commit.
#: Note that this is *not* the set of tools that write to the ledger -- every read
#: records ``data_read``, which is why ``server.py`` must commit and roll back on
#: reads too (see the requirements above).
MUTATING = frozenset(
    {
        "create_draft",
        "create_label",
        "label_message",
        "label_thread",
        "unlabel_message",
        "unlabel_thread",
    }
)


def _load_operations() -> dict[str, Callable[..., dict[str, Any]]]:
    """Wire tool names to implementations in ``reads``/``writes``.

    Those two modules are owned by other agents and land separately, so a missing
    one is tolerated *at import time only*: this package must stay importable so
    that the core can be exercised on its own. A module that exists but fails to
    import, or one that is missing a tool it owns, is **not** tolerated -- that is
    drift between this table and the code, and it should surface immediately
    rather than as a mystery ``Unknown tool`` at call time.
    ``missing_operations()`` reports the gap.
    """
    found: dict[str, Callable[..., dict[str, Any]]] = {}
    modules: dict[str, Any] = {}
    for module_name in ("reads", "writes"):
        try:
            modules[module_name] = __import__(
                f"{__name__}.{module_name}", fromlist=[module_name]
            )
        except ModuleNotFoundError as exc:
            if exc.name not in (f"{__name__}.{module_name}", module_name):
                raise
    for tool, module_name in TOOL_OWNERS.items():
        module = modules.get(module_name)
        if module is None:
            continue
        implementation = getattr(module, tool, None)
        if implementation is None:
            raise AttributeError(
                f"service.{module_name} does not implement {tool!r}; "
                f"TOOL_OWNERS and the module have drifted apart."
            )
        found[tool] = implementation
    return found


#: tool name -> implementation, for every tool whose module has landed.
OPERATIONS: dict[str, Callable[..., dict[str, Any]]] = _load_operations()


def missing_operations() -> list[str]:
    """Tools declared in :data:`TOOL_OWNERS` with no implementation yet."""
    return [tool for tool in TOOL_OWNERS if tool not in OPERATIONS]


__all__ = [
    "Ctx",
    "OPERATIONS",
    "MUTATING",
    "TOOL_OWNERS",
    "missing_operations",
    "GmailError",
    "InvalidArgument",
    "NotFound",
    "PermissionDenied",
    "FailedPrecondition",
    "access",
    "errors",
    "serialize",
    "time_rules",
]
