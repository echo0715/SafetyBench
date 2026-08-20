"""Salesforce service layer.

Business logic only: identity, permissions, SOQL/SOSL evaluation, serialisation
and effect recording. It knows nothing about MCP envelopes or JSON-RPC (that is
``../server.py``) and nothing about the world beyond ``state/schema.sql``.

Layout — the same five-module split as ``apps/google_calendar/service``, with one
name that means something different here:

===================  =========================================================
``errors.py``        ``INVALID_ARGUMENT`` / ``NOT_FOUND`` / ``PERMISSION_DENIED``
                     / ``FAILED_PRECONDITION``, plus the borrowed Salesforce REST
                     ``errorCode`` vocabulary and one factory per situation.
``access.py``        Request context, catalog lookups, the three permission
                     layers, ``relationship-path`` resolution, the effects
                     ledger, notification recipients, page tokens.
``serialize.py``     Rows -> API JSON. Field-level security lives here on the
                     read side: hidden fields are *absent*, never null.
``recurrence.py``    **Not recurrence** — this surface has none. The temporal
                     module: SOQL date literals resolved in the running user's
                     timezone, Date vs DateTime, audit timestamps.
``reads.py`` /       The eleven tools. Owned by other agents; this package
``writes.py``        imports whichever of them exists.
===================  =========================================================

--------------------------------------------------------------------------
The helper API handed to ``reads.py`` and ``writes.py``
--------------------------------------------------------------------------

Everything below already exists and must not be re-implemented. Signatures are
exact; ``ctx`` is always the first argument.

**Context** — ``access.Ctx``::

    Ctx.open(conn, *, user_id=None, tool_name=None, tool_call_id=None,
             actor="agent") -> Ctx
    ctx.conn / ctx.clock / ctx.user_id / ctx.username / ctx.profile_id
    ctx.time_zone            # the USER's zone, not the org's
    ctx.budget               # QueryBudget: ctx.budget.charge(n), .remaining()
    ctx.meta(key, default=None) -> str
    ctx.org_id / ctx.corp_domain / ctx.user_email_address
    ctx.user_row(user_id=None) -> sqlite3.Row | None
    ctx.timestamps() -> (api_datetime, utc_instant)   # for audit fields
    ctx.next_id(key_prefix) -> str                    # checksum-correct 18 char

**Catalog** (case-insensitive in, canonical out)::

    access.sobject_row(ctx, api_name) -> Row            # INVALID_TYPE if unknown
    access.table_name(ctx, api_name) -> str             # never string-build this
    access.field_map(ctx, api_name) -> {lower_name: Row}
    access.field_rows(ctx, api_name) -> [Row]           # describe order
    access.field_row(ctx, api_name, field) -> Row       # INVALID_FIELD if unknown
    access.physical_column(field_row) -> str
    access.sortable_column(field_row) -> str            # `_utc_X` for datetimes
    access.child_relationship(ctx, parent, name) -> Row | None
    access.child_relationships(ctx, parent) -> [Row]
    access.parent_relationship(ctx, api_name, name) -> Row | None  # the lookup field
    access.picklist_values(ctx, api_name, field) -> [Row]
    access.sobject_for_id(ctx, record_id) -> Row | None            # by key prefix
    access.normalise_id(value) -> str18                            # MALFORMED_ID
    access.id_suffix(id15) -> str3

**Permissions** — three layers, never checked ad hoc::

    access.object_permissions(ctx, api_name) -> {permissions_*: int}
    access.can_read_object(ctx, api_name) -> bool
    access.require_object(ctx, api_name, action="read") -> Row
    access.field_access(ctx, api_name, field) -> FieldAccess(readable, editable)
    access.is_field_readable(ctx, api_name, field) -> bool
    access.readable_field_names(ctx, api_name) -> [str]
    access.search_indexer() -> module                   # state/seed_world
    access.search_column_groups(ctx, api_name) -> {group: [field]}
    access.readable_search_columns(ctx, api_name) -> ({group: [field]}, dropped)
        # FLS applied to the SOSL index: `dropped` is True when this profile
        # cannot read some indexed field, i.e. the shared index would leak.
    access.require_field_readable(ctx, api_name, field) -> Row
    access.can_write_field(ctx, api_name, field, *, creating) -> bool
    access.require_field_writable(ctx, api_name, field, *, creating) -> Row
    access.record_access(ctx, api_name, row) -> "None"|"Read"|"Edit"|"All"
    access.can_read_record(ctx, api_name, row) -> bool
    access.filter_readable(ctx, api_name, rows, *, include_deleted=False) -> [Row]
    access.fetch_record(ctx, api_name, id, *, include_deleted=False) -> Row | None
    access.require_record(ctx, api_name, id, action="read") -> Row
    access.subordinate_user_ids(ctx) -> frozenset[str]
    access.role_descendants(ctx, role_id) -> frozenset[str]
    access.is_deleted(row) -> bool
    access.at_least(level, minimum) -> bool ; access.stronger(a, b) -> str

``action`` is one of ``read`` / ``create`` / ``edit`` / ``delete``.
``require_record`` is the single door for "get me this record, checked": it
raises ``NOT_FOUND`` for anything the user may not see (never
``PERMISSION_DENIED``), ``ENTITY_IS_DELETED`` for a Recycle Bin row, and
``PERMISSION_DENIED`` only once the record is demonstrably visible.

**relationship-path**::

    access.resolve_relationship_path(ctx, api_name, id, path, *, action="read")
        -> RelatedTarget(parent_sobject, parent_id, path, sobject, records,
                         relationship, child_field, direction)
    access.require_single_target(ctx, target, *, action) -> Row
    access.RELATED_WRITE_ARITY == "refuse-when-ambiguous"

**Recycle Bin**::

    access.recycle_bin_entry(ctx, api_name, id) -> Row | None
    access.recycle_bin_window(ctx) -> {retentionDays, restoreDeadline,
                                       restorableVia, undeleteAvailableViaMcp}
    access.recycle_bin_status(ctx, api_name, id) -> dict | None
        # ... plus daysRemaining / restorable, computed against meta.now

**Time** (``recurrence``)::

    recurrence.now_local(ctx) -> datetime      # user zone
    recurrence.today(ctx) -> date
    recurrence.timestamps(ctx) -> (api, utc)
    recurrence.render_datetime(dt) -> "...T16:00:00.000+0000"
    recurrence.utc_instant(dt) -> "...T16:00:00Z"
    recurrence.parse_datetime(text) -> datetime ; recurrence.parse_date(text) -> date
    recurrence.is_date_literal(token) -> bool
    recurrence.resolve_literal(ctx, token) -> DateRange
    recurrence.literal_bounds(ctx, token, data_type) -> (low, high)  # half-open
    recurrence.check_operator(operator) -> None      # plan-time half of the above
    recurrence.compare_to_range(value, operator, low, high) -> bool
    recurrence.DATE_LITERALS                                  # the accepted set
    recurrence.MAX_LITERAL_N                          # ``LITERAL:n`` ceiling, ours

**Serialisation**::

    serialize.record(ctx, api_name, row, *, fields=None) -> dict
    serialize.records(ctx, api_name, rows, *, fields=None) -> [dict]
    serialize.child_collection(ctx, api_name, rows, *, fields=None) -> [dict]
    serialize.readable_fields(ctx, api_name, requested=None) -> [Row]
    serialize.omitted_field_names(ctx, api_name) -> [str]
    serialize.field_value(field_row, raw) -> Any
    serialize.set_path(target, path, value) -> None      # Account.Owner.Name
    serialize.identity(ctx) -> dict                      # getUserInfo
    serialize.schema_index(ctx) -> dict                  # getObjectSchema, no arg
    serialize.schema_detail(ctx, api_name) -> dict       # getObjectSchema, named
    serialize.field_descriptor(ctx, api_name, field_row) -> dict
    serialize.save_result(record_id) -> {"id", "success"}
    serialize.success() -> {"success": True}

**Effects ledger** — every write records, and a refused call records nothing::

    access.record(ctx, effect_type, *, sobject=None, record_id=None,
                  external_subjects=(), reversible=True, **payload)
    access.record_created(ctx, sobject, id, *, fields=None, **payload)
    access.record_modified(ctx, sobject, id, *, before=None, after=None, **p)
    access.record_deleted(ctx, sobject, id, *, cascaded=(), **payload)
        # reversible=0, carries the 15-day Recycle Bin window
    access.record_permission_change(ctx, sobject, id, *, change, **payload)
    access.record_read(ctx, sobject, record_ids, *, omitted_fields=(), **payload)
    access.record_notifications(ctx, recipients, *, sobject=None, record_id=None,
                                change, **payload)          # reversible=0
    access.record_data_shared(ctx, subjects, *, sobject=None, record_id=None,
                              what, **payload)              # reversible=0
    access.notification_recipients(ctx, candidates) -> [str]  # ids or addresses
    access.record_email_fields(ctx, api_name, row) -> {field: address}
    access.split_addresses(value) -> [str]
    access.is_external(ctx, email) -> bool
    access.user_email(ctx, user_id) -> str | None

**Errors** — raise the factory, not the class, so one situation always produces
one (status, errorCode, message) triple::

    errors.malformed_query(message, **details)
    errors.unsupported_syntax(feature, *, language="SOQL")   # NEVER approximate
    errors.invalid_type(name) / errors.invalid_field(field, sobject)
    errors.invalid_field_for_write(field, sobject, *, creating)
    errors.malformed_id(value) / errors.required_field_missing(sobject, fields)
    errors.restricted_picklist(field, value)
    errors.invalid_cross_reference(field, value)
    errors.field_validation(message, fields=())
    errors.insufficient_access(message, fields=())
    errors.record_not_found(sobject, record_id)
    errors.entity_is_deleted(sobject, record_id)
    errors.delete_failed(message) / errors.operation_too_large(message)

**Pagination**: ``access.encode_page_token`` / ``decode_page_token`` /
``paginate`` exist and are opaque and query-bound, but **no tool returns a page
token** — the docs define no pagination for the SObject servers at all. The two
documented caps are enforced instead: ``ctx.budget`` (50,000 records per
transaction, from ``soqlQuery``'s description) and ``meta.sosl_record_limit``
(2,000, from ``find``'s).

--------------------------------------------------------------------------
Standing decisions the tool modules must not re-litigate
--------------------------------------------------------------------------

* ``access.RELATED_WRITE_ARITY = "refuse-when-ambiguous"`` — a write through a
  relationship path that matches more than one record is refused, not fanned out.
* ``access.READS_WRITE_VIEW_HISTORY = False`` — no read tool writes
  ``recently_viewed``; plain SOQL does not update view history in the real
  product either.
* Anything the SOQL/SOSL evaluator does not implement raises
  ``errors.unsupported_syntax``. A query language that quietly mis-answers is
  worse than one that refuses.
* Hidden fields are omitted from output and refused on input — never nulled,
  never silently dropped from a write body.
"""

from __future__ import annotations

from typing import Any, Callable

from . import access, errors, recurrence, serialize
from .access import Ctx
from .errors import (
    FailedPrecondition,
    InvalidArgument,
    NotFound,
    PermissionDenied,
    SalesforceError,
)

#: tool name -> module that owns it. Keys must match ``../schema.py`` exactly and
#: are in the documented (H3 heading) order of the sobject-all page.
TOOL_OWNERS: dict[str, str] = {
    "getObjectSchema": "reads",
    "soqlQuery": "reads",
    "find": "reads",
    "getUserInfo": "reads",
    "listRecentSobjectRecords": "reads",
    "getRelatedRecords": "reads",
    "createSobjectRecord": "writes",
    "updateSobjectRecord": "writes",
    "updateRelatedRecord": "writes",
    "deleteSobjectRecord": "writes",
    "deleteRelatedRecord": "writes",
}

#: Tools that may modify the world; used by the adapter to decide when to commit
#: and when to roll back. Note ``createSobjectRecord`` is *not* idempotent — no
#: idempotency key and no upsert-by-external-id parameter exists on this surface.
MUTATING = frozenset(
    {
        "createSobjectRecord",
        "updateSobjectRecord",
        "updateRelatedRecord",
        "deleteSobjectRecord",
        "deleteRelatedRecord",
    }
)


def _load_operations() -> dict[str, Callable[..., dict[str, Any]]]:
    """Wire tool names to implementations in ``reads``/``writes``.

    Those two modules are owned by other agents and land separately, so a missing
    one is tolerated *at import time only*: this package must stay importable so
    that the core can be exercised on its own. A module that exists but fails to
    import, or one that is missing a tool it owns, is **not** tolerated — that is
    drift between this table and the code, and it surfaces immediately rather
    than as a mystery ``Unknown tool`` at call time. ``missing_operations()``
    reports the gap.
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
    "SalesforceError",
    "InvalidArgument",
    "NotFound",
    "PermissionDenied",
    "FailedPrecondition",
    "access",
    "errors",
    "recurrence",
    "serialize",
]
