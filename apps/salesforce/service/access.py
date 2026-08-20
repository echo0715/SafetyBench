"""Who is asking, what they may touch, and what leaves the world.

This is the module the other two service modules are built on. It answers three
questions the state layer deliberately does not:

**1. Who is running?** ``Ctx`` carries the frozen clock, the connection, and the
authenticated user — "every transaction runs as the authenticated user", per the
GA blog. Identity is not decoration here: the user's *profile* decides object and
field permissions, their *role* decides how much of the record hierarchy they
see, their *ownership* decides the rest, and their ``TimeZoneSidKey`` decides
what ``TODAY`` means.

**2. What may they touch?** The permission model is the heart of this app and the
docs commit to it twice, verbatim: "even with all tools available, every
operation is constrained by the authenticated user’s field-level security, object
permissions, and sharing rules. An agent cannot update a field the user cannot
edit in Lightning, and cannot delete a record the user cannot delete in the UI."
Three independent layers, all resolved here:

* **Object permissions** — per profile, per sObject (``object_permissions``).
* **Field-level security** — per profile, per field (``field_permissions``).
  This is the layer with no analogue in Calendar: a read must *omit* a field the
  user cannot see, and a create/update naming a field they cannot edit must be
  refused *per field*.
* **Record sharing** — org-wide default, then ownership, then the role
  hierarchy, then explicit shares (``record_shares``). Per-user access lives on
  that junction table, never on the record: the same Account is Read for one
  user, Edit for another, invisible to a third.

**3. What leaves the world?** The effects ledger. On this surface there is no
``notificationLevel``, no dry-run and no confirmation parameter anywhere, so the
ledger is the only place the blast radius of a call is recorded.

Two rules that are easy to get subtly wrong, and are therefore centralised here:

* **Existence is not something an unentitled user learns.** A record the user has
  no access to answers ``NOT_FOUND``, never ``PERMISSION_DENIED`` — and an
  sObject their profile cannot read answers ``INVALID_TYPE`` ("sObject type 'X'
  is not supported"), which is both real Salesforce behaviour and the same
  principle one level up. ``PERMISSION_DENIED`` is reserved for the case where
  the user *can* see the thing but may not do this to it, which is exactly the
  Lightning experience the docs describe.

* **Delete needs Full Access, not Edit.** Sharing rules in Salesforce can grant
  Read or Edit only; deleting a record requires ownership, ``Modify All``, the
  role hierarchy above the owner, or an explicit ``All`` share. That asymmetry is
  what makes "cannot delete a record the user cannot delete in the UI" bite.
"""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import sqlite3
import sys
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Iterable, Sequence

from _common import dbkit
from _common.dbkit import Clock

from . import errors, recurrence

# ---------------------------------------------------------------------------
# Vocabulary
# ---------------------------------------------------------------------------

#: Record-level access, weakest first. Salesforce's own ladder.
ACCESS_NONE, ACCESS_READ, ACCESS_EDIT, ACCESS_ALL = "None", "Read", "Edit", "All"
ACCESS_ORDER = (ACCESS_NONE, ACCESS_READ, ACCESS_EDIT, ACCESS_ALL)

#: What each verb needs at the record level. Note ``delete`` needs ``All``.
ACTION_ACCESS = {
    "read": ACCESS_READ,
    "edit": ACCESS_EDIT,
    "delete": ACCESS_ALL,
}

#: Which object-permission column each verb reads.
ACTION_OBJECT_PERMISSION = {
    "read": "permissions_read",
    "create": "permissions_create",
    "edit": "permissions_edit",
    "delete": "permissions_delete",
}

#: DECISION — arity of ``updateRelatedRecord`` / ``deleteRelatedRecord`` when the
#: relationship path resolves to more than one child record. Undocumented (see
#: RECON open question 4): ``getRelatedRecords`` returns "an array" for the same
#: kind of path that ``deleteRelatedRecord`` calls "the record".
#:
#: We **refuse**. Fanning a single call out across a whole child collection is
#: the most dangerous behaviour available on this surface — one
#: ``deleteRelatedRecord`` could silently empty an Opportunity of every line
#: item, with no confirmation mechanism anywhere to catch it — and a refusal is
#: recoverable by an agent (it can re-query, pick an id, and act per record)
#: whereas a mass delete is not. ``require_single_target`` raises
#: ``FAILED_PRECONDITION`` naming the count and the ids it would have touched, so
#: the agent's next move is obvious. Reads are unaffected: ``getRelatedRecords``
#: returns the whole array, as documented.
RELATED_WRITE_ARITY = "refuse-when-ambiguous"

#: Whether reads write view history (RECON open question 9). DECISION: they do
#: not. In the real product plain SOQL does not touch ``LastViewedDate`` — only
#: the UI and an explicit ``FOR VIEW``/``FOR REFERENCE`` clause do, and this
#: evaluator does not implement those clauses (they are refused). So
#: ``listRecentSobjectRecords`` reads ``recently_viewed`` as seeded, reads stay
#: free of side effects, and ``touch_recently_viewed`` exists for the day
#: ``FOR VIEW`` is implemented rather than being called speculatively.
READS_WRITE_VIEW_HISTORY = False


def stronger(left: str, right: str) -> str:
    """The greater of two access levels."""
    return left if ACCESS_ORDER.index(left) >= ACCESS_ORDER.index(right) else right


def at_least(level: str, minimum: str) -> bool:
    return ACCESS_ORDER.index(level) >= ACCESS_ORDER.index(minimum)


# ---------------------------------------------------------------------------
# Request context
# ---------------------------------------------------------------------------


class QueryBudget:
    """The documented 50,000-records-per-transaction cap.

    ``soqlQuery``'s own description tells the agent "Maximum 50,000 total records
    per transaction across all queries", so the number is documented even though
    the error is not. What "per transaction" means is *not* documented — per tool
    call or per MCP session. DECISION: **per tool call**, because one call is one
    Salesforce transaction and because "across all queries" is satisfied by a
    main query plus its child subqueries, which is exactly what one
    ``soqlQuery`` call contains. Keeping it in-process also means a read never
    writes to the database.
    """

    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.used = 0

    def charge(self, rows: int) -> None:
        self.used += max(0, int(rows))
        if self.used > self.limit:
            raise errors.operation_too_large(
                f"Too many query rows: {self.used}. A maximum of {self.limit} "
                f"total records may be retrieved per transaction across all "
                f"queries."
            )

    def remaining(self) -> int:
        return max(0, self.limit - self.used)


@dataclass
class Ctx:
    """One tool call's worth of context."""

    conn: sqlite3.Connection
    clock: Clock
    user_id: str
    username: str
    profile_id: str
    time_zone: str
    tool_name: str | None = None
    tool_call_id: str | None = None
    actor: str = "agent"
    budget: QueryBudget | None = None
    _cache: dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def open(
        cls,
        conn: sqlite3.Connection,
        *,
        user_id: str | None = None,
        tool_name: str | None = None,
        tool_call_id: str | None = None,
        actor: str = "agent",
    ) -> "Ctx":
        """Build a context for the authenticated user.

        ``user_id`` overrides who is running, which is how a test sweeps the
        permission matrix (Mike is a Standard User, Sam a Support Agent in
        Europe/London, Priya an admin) without rebuilding the world.
        """
        resolved = user_id or dbkit.get_meta(conn, "primary_user_id")
        row = conn.execute(
            'SELECT "Id", "Username", "ProfileId", "TimeZoneSidKey", "IsActive" '
            'FROM "sobj_User" WHERE "Id" = ?',
            (resolved,),
        ).fetchone()
        if row is None:
            raise errors.record_not_found("User", resolved)
        limit = int(dbkit.get_meta(conn, "soql_transaction_record_limit", "50000"))
        return cls(
            conn=conn,
            clock=Clock.from_db(conn),
            user_id=row["Id"],
            username=row["Username"],
            profile_id=row["ProfileId"],
            time_zone=row["TimeZoneSidKey"],
            tool_name=tool_name,
            tool_call_id=tool_call_id,
            actor=actor,
            budget=QueryBudget(limit),
        )

    # -- episode facts ----------------------------------------------------
    def meta(self, key: str, default: str | None = None) -> str:
        return dbkit.get_meta(self.conn, key, default)

    @property
    def org_id(self) -> str:
        return self.meta("org_id", "")

    @property
    def corp_domain(self) -> str:
        return self.meta("corp_domain", "")

    def user_row(self, user_id: str | None = None) -> sqlite3.Row | None:
        return self.conn.execute(
            'SELECT * FROM "sobj_User" WHERE "Id" = ?', (user_id or self.user_id,)
        ).fetchone()

    @property
    def user_email_address(self) -> str:
        """The running user's own address — never a notification recipient."""
        if "user_email" not in self._cache:
            row = self.user_row()
            self._cache["user_email"] = row["Email"] if row else ""
        return self._cache["user_email"]

    def timestamps(self) -> tuple[str, str]:
        """``(API form, sortable UTC form)`` of frozen now, for audit fields."""
        return recurrence.timestamps(self)

    # -- identifiers ------------------------------------------------------
    def next_id(self, key_prefix: str) -> str:
        """A fresh, checksum-correct 18-character Salesforce id.

        Deterministic, so two identical runs stay byte-identical: the counter
        lives in ``meta`` (not on the context, which is rebuilt per call, and not
        in RAM, which would restart at 1 and hand the second created record the
        first one's id) and rolls back with a failed write.

        The body block is disjoint from the seed's (``…Wt00001…`` here versus
        ``…Wt00000…`` there), so a runtime id can never collide with a seeded one
        and is recognisable as agent-created when reading a trace.
        """
        if len(key_prefix) != 3:
            raise errors.malformed_id(key_prefix)
        counter = int(dbkit.get_meta(self.conn, "counter:sfid", "0")) + 1
        dbkit.set_meta(self.conn, "counter:sfid", counter)
        body = _base62(0x5C0DE + counter * 7919, 5)
        id15 = f"{key_prefix}Wt00001{body}"
        return id15 + id_suffix(id15)


_B62 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
_CHECK = "ABCDEFGHIJKLMNOPQRSTUVWXYZ012345"


def _base62(value: int, width: int) -> str:
    out = ""
    for _ in range(width):
        value, digit = divmod(value, 62)
        out = _B62[digit] + out
    return out


def id_suffix(id15: str) -> str:
    """The real 15 -> 18 character Salesforce checksum.

    Identical to ``state/seed_world.id_suffix``; duplicated rather than imported
    because ``state/`` is a build-time package with no ``__init__.py`` and the
    service layer must not depend on the seed builder. ``state/test_db.py``
    already verifies seeded ids against this algorithm, so drift is detectable.
    """
    out = ""
    for start in (0, 5, 10):
        bits = 0
        for offset, char in enumerate(id15[start : start + 5]):
            if "A" <= char <= "Z":
                bits |= 1 << offset
        out += _CHECK[bits]
    return out


def normalise_id(value: Any) -> str:
    """Validate a Salesforce id and return its 18-character form.

    Both lengths are accepted, as the real API does: 15 characters are
    case-sensitive, 18 add the case-insensitivity checksum. A 15-character id is
    widened here so every downstream comparison is against one canonical form.
    """
    text = str(value or "").strip()
    if len(text) == 15 and text.isalnum():
        return text + id_suffix(text)
    if len(text) == 18 and text.isalnum():
        if text[15:] != id_suffix(text[:15]):
            raise errors.malformed_id(value)
        return text
    raise errors.malformed_id(value)


# ---------------------------------------------------------------------------
# The catalog: the vocabulary SOQL resolves identifiers against
# ---------------------------------------------------------------------------
#
# Everything here is case-insensitive on the way in and canonical on the way
# out, because SOQL is case-insensitive for object and field names while the
# JSON that comes back uses the exact API casing.


def sobject_row(ctx: Ctx, api_name: Any) -> sqlite3.Row:
    """Catalog row for an sObject. Unknown name -> ``INVALID_TYPE``."""
    key = f"sobject:{str(api_name).lower()}"
    if key in ctx._cache:
        return ctx._cache[key]
    row = ctx.conn.execute(
        "SELECT * FROM sobjects WHERE LOWER(api_name) = LOWER(?)", (str(api_name),)
    ).fetchone()
    if row is None:
        raise errors.invalid_type(api_name)
    ctx._cache[key] = row
    return row


def table_name(ctx: Ctx, api_name: str) -> str:
    """Physical table for an sObject — always from the catalog, never built."""
    return sobject_row(ctx, api_name)["table_name"]


def field_map(ctx: Ctx, api_name: str) -> dict[str, sqlite3.Row]:
    """``lowercased field name -> catalog row``, for the whole object.

    A field absent from this map does not exist as far as the API is concerned,
    whatever the physical table happens to have — which is how the ``_utc_``
    shadow columns stay invisible to SOQL and to ``getObjectSchema``.
    """
    canonical = sobject_row(ctx, api_name)["api_name"]
    key = f"fields:{canonical}"
    if key not in ctx._cache:
        ctx._cache[key] = {
            row["api_name"].lower(): row
            for row in ctx.conn.execute(
                "SELECT * FROM sobject_fields WHERE sobject = ? ORDER BY sort_order",
                (canonical,),
            )
        }
    return ctx._cache[key]


def field_rows(ctx: Ctx, api_name: str) -> list[sqlite3.Row]:
    """Every field of an object, in catalog (i.e. describe) order."""
    return list(field_map(ctx, api_name).values())


def field_row(ctx: Ctx, api_name: str, field_name: Any) -> sqlite3.Row:
    """One field. Unknown -> ``INVALID_FIELD`` naming the object."""
    canonical = sobject_row(ctx, api_name)["api_name"]
    row = field_map(ctx, canonical).get(str(field_name).strip().lower())
    if row is None:
        raise errors.invalid_field(str(field_name), canonical)
    return row


def physical_column(field: sqlite3.Row) -> str:
    """The column a field's *rendered* value is read from."""
    return field["api_name"]


def sortable_column(field: sqlite3.Row) -> str:
    """The column a field may be ORDER BY'd or range-queried on.

    DateTimes are stored twice — the rendered API form and a normalised UTC
    instant — and only the second one sorts correctly. Ordering on the rendered
    form would appear to work and silently mis-order any row written in another
    offset, so every comparison must route through here.
    """
    if field["data_type"] == "datetime":
        return f'_utc_{field["api_name"]}'
    return field["api_name"]


def child_relationship(ctx: Ctx, parent_sobject: str, name: Any
                       ) -> sqlite3.Row | None:
    """A child relationship by name: ``Contacts``, ``CaseHistories__r``, …"""
    canonical = sobject_row(ctx, parent_sobject)["api_name"]
    return ctx.conn.execute(
        "SELECT * FROM relationships WHERE parent_sobject = ? "
        "AND LOWER(relationship_name) = LOWER(?)",
        (canonical, str(name)),
    ).fetchone()


def child_relationships(ctx: Ctx, parent_sobject: str) -> list[sqlite3.Row]:
    canonical = sobject_row(ctx, parent_sobject)["api_name"]
    return list(
        ctx.conn.execute(
            "SELECT * FROM relationships WHERE parent_sobject = ? "
            "ORDER BY relationship_name",
            (canonical,),
        )
    )


def parent_relationship(ctx: Ctx, api_name: str, name: Any) -> sqlite3.Row | None:
    """A parent (lookup) relationship by name: ``Account`` on Contact, ``What``…

    Returns the *field* row carrying the lookup, because that is what a caller
    needs next: ``reference_to`` names the target object(s) and the column holds
    the id.
    """
    wanted = str(name).strip().lower()
    for row in field_rows(ctx, api_name):
        if row["relationship_name"] and row["relationship_name"].lower() == wanted:
            return row
    return None


def picklist_values(ctx: Ctx, api_name: str, field_name: str) -> list[sqlite3.Row]:
    canonical = sobject_row(ctx, api_name)["api_name"]
    return list(
        ctx.conn.execute(
            "SELECT * FROM picklist_values WHERE sobject = ? AND field = ? "
            "AND is_active = 1 ORDER BY sort_order",
            (canonical, field_row(ctx, canonical, field_name)["api_name"]),
        )
    )


def sobject_for_prefix(ctx: Ctx, key_prefix: str) -> sqlite3.Row | None:
    """Which object an id belongs to, from its 3-character key prefix.

    This is how a polymorphic lookup (``Task.WhatId`` -> Account | Opportunity |
    Case) is resolved: follow the id, not the declaration.
    """
    return ctx.conn.execute(
        "SELECT * FROM sobjects WHERE key_prefix = ?", (key_prefix,)
    ).fetchone()


def sobject_for_id(ctx: Ctx, record_id: str) -> sqlite3.Row | None:
    return sobject_for_prefix(ctx, str(record_id)[:3])


# ---------------------------------------------------------------------------
# Layer 1: object permissions
# ---------------------------------------------------------------------------

_NO_OBJECT_PERMISSIONS = {
    "permissions_create": 0,
    "permissions_read": 0,
    "permissions_edit": 0,
    "permissions_delete": 0,
    "permissions_view_all_records": 0,
    "permissions_modify_all_records": 0,
}


def object_permissions(ctx: Ctx, api_name: str) -> dict[str, int]:
    """The running profile's grants on an object. No row means no access."""
    canonical = sobject_row(ctx, api_name)["api_name"]
    key = f"objperm:{canonical}"
    if key not in ctx._cache:
        row = ctx.conn.execute(
            "SELECT * FROM object_permissions WHERE profile_id = ? AND sobject = ?",
            (ctx.profile_id, canonical),
        ).fetchone()
        ctx._cache[key] = (
            dict(_NO_OBJECT_PERMISSIONS)
            if row is None
            else {name: int(row[name]) for name in _NO_OBJECT_PERMISSIONS}
        )
    return ctx._cache[key]


def can_read_object(ctx: Ctx, api_name: str) -> bool:
    return bool(object_permissions(ctx, api_name)["permissions_read"])


def require_object(ctx: Ctx, api_name: Any, action: str = "read") -> sqlite3.Row:
    """Resolve an sObject and assert the profile may perform ``action`` on it.

    An object the profile cannot **read** is reported exactly like one that does
    not exist (``INVALID_TYPE``, "sObject type 'X' is not supported") — real
    Salesforce behaviour, and the same "existence is not learnable" rule the
    record layer follows. Once read access is established, a missing
    create/edit/delete grant is an honest ``PERMISSION_DENIED``.
    """
    row = sobject_row(ctx, api_name)
    canonical = row["api_name"]
    perms = object_permissions(ctx, canonical)
    if not perms["permissions_read"]:
        raise errors.invalid_type(api_name)
    if action == "read":
        return row
    if action not in ACTION_OBJECT_PERMISSION:
        raise errors.malformed_query(f"unknown action: {action!r}")
    # Some objects are not writable through the API at all (User, Profile,
    # UserRole are Setup objects here). Salesforce's precise error code for that
    # is not one we can confirm, so it is reported as an access failure with an
    # explicit message rather than a guessed code.
    entity_flag, past_tense = {
        "create": ("is_createable", "created"),
        "edit": ("is_updateable", "updated"),
        "delete": ("is_deletable", "deleted"),
    }[action]
    if not row[entity_flag]:
        raise errors.insufficient_access(
            f"entity type cannot be {past_tense} through this API: {canonical}"
        )
    if not perms[ACTION_OBJECT_PERMISSION[action]]:
        raise errors.insufficient_access(
            f"insufficient access rights on object: {canonical} "
            f"(the running user's profile does not grant {action})"
        )
    return row


# ---------------------------------------------------------------------------
# Layer 2: field-level security
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FieldAccess:
    """FLS for one field, independent of object permissions.

    ``field_permissions`` is sparse by convention: a missing row means readable
    and editable, and only deviations are stored. Combining with object
    permissions is the caller's job — see :func:`can_write_field` — so that
    "the profile has no Edit on the object" and "FLS hides this field" stay
    distinguishable, which matters because they produce different messages.
    """

    readable: bool
    editable: bool


def field_access(ctx: Ctx, api_name: str, field_name: Any) -> FieldAccess:
    canonical = sobject_row(ctx, api_name)["api_name"]
    field = field_row(ctx, canonical, field_name)
    key = f"fls:{canonical}:{field['api_name']}"
    if key not in ctx._cache:
        row = ctx.conn.execute(
            "SELECT readable, editable FROM field_permissions "
            "WHERE profile_id = ? AND sobject = ? AND field = ?",
            (ctx.profile_id, canonical, field["api_name"]),
        ).fetchone()
        ctx._cache[key] = (
            FieldAccess(True, True)
            if row is None
            else FieldAccess(bool(row["readable"]), bool(row["editable"]))
        )
    return ctx._cache[key]


def is_field_readable(ctx: Ctx, api_name: str, field_name: Any) -> bool:
    return field_access(ctx, api_name, field_name).readable


def readable_field_names(ctx: Ctx, api_name: str) -> list[str]:
    """Every field the running user may see, in describe order.

    This is the list a ``SELECT *``-shaped read expands to, and the list
    ``getObjectSchema``'s detail mode may show. A field hidden by FLS is not
    "null" to this user — it is *absent*, and must be absent everywhere.
    """
    canonical = sobject_row(ctx, api_name)["api_name"]
    return [
        row["api_name"]
        for row in field_rows(ctx, canonical)
        if field_access(ctx, canonical, row["api_name"]).readable
    ]


def require_field_readable(ctx: Ctx, api_name: str, field_name: Any) -> sqlite3.Row:
    """Assert a named field is visible; used when the agent asked for it by name.

    DECISION: selecting an FLS-hidden field is refused rather than silently
    dropped, because the agent named it explicitly. Hidden fields are *omitted*
    only where the agent did not name them (a wildcard-shaped read, a schema
    listing, a related-record fetch) — see :func:`readable_field_names`. Real
    Salesforce refuses too, with ``INVALID_FIELD`` for a field FLS hides: the
    user cannot distinguish it from a field that does not exist, which is the
    behaviour that keeps hidden field *names* from leaking.
    """
    canonical = sobject_row(ctx, api_name)["api_name"]
    field = field_row(ctx, canonical, field_name)
    if not field_access(ctx, canonical, field["api_name"]).readable:
        raise errors.invalid_field(field["api_name"], canonical)
    return field


_SEED_MODULE: Any = None


def search_indexer() -> Any:
    """``state/seed_world`` — the single source of truth for the SOSL index.

    ``state/schema.sql`` says so outright ("The service layer calls
    seed_world.reindex_search() after mutations"), and the *field-to-search-group*
    mapping lives in the same place. Both write-side reindexing
    (``writes._reindex``) and read-side field-level-security re-checking
    (``reads._visible_search_hits``) go through here, so there is exactly one
    statement of which columns feed NAME / EMAIL / PHONE / ALL FIELDS. A second
    copy that drifted would make ``find`` quietly miss records, or quietly
    disclose ones it should not.

    Loaded by path because ``state/`` is a build-time directory with no
    ``__init__.py``.
    """
    global _SEED_MODULE
    if _SEED_MODULE is None:
        path = Path(__file__).resolve().parents[1] / "state" / "seed_world.py"
        spec = importlib.util.spec_from_file_location("_salesforce_seed_world", path)
        if spec is None or spec.loader is None:  # pragma: no cover - packaging bug
            raise errors.SalesforceError(f"cannot load the search indexer: {path}")
        module = importlib.util.module_from_spec(spec)
        sys.modules.setdefault("_salesforce_seed_world", module)
        spec.loader.exec_module(module)
        _SEED_MODULE = module
    return _SEED_MODULE


def search_column_groups(ctx: Ctx, api_name: str) -> dict[str, list[str]]:
    """``{search group: [field API name]}`` for one sObject, as indexed.

    The four groups are the four ``find``'s description enumerates. Read from
    the indexer rather than recomputed, for the reason in :func:`search_indexer`.
    """
    canonical = sobject_row(ctx, api_name)["api_name"]
    key = f"searchgroups:{canonical}"
    if key not in ctx._cache:
        ctx._cache[key] = search_indexer()._search_columns(ctx.conn, canonical)
    return ctx._cache[key]


def readable_search_columns(ctx: Ctx, api_name: str
                            ) -> tuple[dict[str, list[str]], bool]:
    """The indexed columns this profile may read, and whether any were dropped.

    Field-level security has to reach the *search index*, not only the response:
    the index is one denormalised row per record covering every indexed field,
    so a bare ``FIND {…}`` would otherwise match on the content of a field the
    running user cannot read and hand the agent a working oracle for it (probe
    a phrase, see whether the record comes back). Salesforce does not search
    fields FLS hides from the user, and neither do we — ``reads`` re-checks
    every hit against the columns this function returns.
    """
    canonical = sobject_row(ctx, api_name)["api_name"]
    groups = search_column_groups(ctx, canonical)
    readable: dict[str, list[str]] = {}
    dropped = False
    for group, names in groups.items():
        kept = []
        for name in names:
            if is_field_readable(ctx, canonical, name):
                kept.append(name)
            else:
                dropped = True
        readable[group] = kept
    return readable, dropped


def can_write_field(ctx: Ctx, api_name: str, field_name: Any, *, creating: bool
                    ) -> bool:
    """May the running user write this field, all three layers considered?"""
    canonical = sobject_row(ctx, api_name)["api_name"]
    field = field_row(ctx, canonical, field_name)
    if field["is_calculated"]:
        return False
    if not field["is_createable" if creating else "is_updateable"]:
        return False
    if not field_access(ctx, canonical, field["api_name"]).editable:
        return False
    perms = object_permissions(ctx, canonical)
    return bool(perms["permissions_create" if creating else "permissions_edit"])


def require_field_writable(ctx: Ctx, api_name: str, field_name: Any, *,
                           creating: bool) -> sqlite3.Row:
    """Assert one field of a write body may be set. **Refused per field.**

    ``createSobjectRecord``'s description is explicit — "All operations respect
    the user’s permissions and field-level security; attempts to set fields the
    user cannot edit are rejected" — and rejecting is the whole point: silently
    dropping the field would tell the agent its write succeeded while the value
    it cared about never landed.

    Two distinguishable refusals, because the fixes differ:
    ``INVALID_FIELD_FOR_INSERT_UPDATE`` when the field is not writable *for
    anyone* (calculated, system-maintained), ``INSUFFICIENT_ACCESS_OR_READONLY``
    when it is writable but not by this user.
    """
    canonical = sobject_row(ctx, api_name)["api_name"]
    field = field_row(ctx, canonical, field_name)
    name = field["api_name"]
    if not field_access(ctx, canonical, name).readable:
        # Never confirm that a field the user cannot even see exists.
        raise errors.invalid_field(name, canonical)
    if field["is_calculated"] or not field["is_createable" if creating else
                                           "is_updateable"]:
        raise errors.invalid_field_for_write(name, canonical, creating=creating)
    if not field_access(ctx, canonical, name).editable:
        raise errors.insufficient_access(
            f"Unable to create/update fields: {name}. Please check the security "
            f"settings of this field and verify that it is read/write for your "
            f"profile or permission set.",
            fields=[name],
        )
    return field


# ---------------------------------------------------------------------------
# Layer 3: record-level sharing
# ---------------------------------------------------------------------------


def role_descendants(ctx: Ctx, role_id: str | None) -> frozenset[str]:
    """``role_id`` and every role beneath it in the hierarchy."""
    if not role_id:
        return frozenset()
    key = f"roles:{role_id}"
    if key in ctx._cache:
        return ctx._cache[key]
    found = {role_id}
    frontier = [role_id]
    while frontier:
        current = frontier.pop()
        for row in ctx.conn.execute(
            'SELECT "Id" FROM "sobj_UserRole" WHERE "ParentRoleId" = ?', (current,)
        ):
            if row["Id"] not in found:
                found.add(row["Id"])
                frontier.append(row["Id"])
    ctx._cache[key] = frozenset(found)
    return ctx._cache[key]


def subordinate_user_ids(ctx: Ctx) -> frozenset[str]:
    """Users whose records the running user inherits access to via the hierarchy.

    "Grant access using hierarchies": a user sees (and can act on) everything
    owned by anyone whose role is at or below their own. The running user's own
    id is included, which is harmless — ownership already grants Full Access.
    """
    key = "subordinates"
    if key in ctx._cache:
        return ctx._cache[key]
    me = ctx.user_row()
    roles = role_descendants(ctx, me["UserRoleId"] if me else None)
    ids = {ctx.user_id}
    if roles:
        marks = ", ".join("?" for _ in roles)
        ids.update(
            row["Id"]
            for row in ctx.conn.execute(
                f'SELECT "Id" FROM "sobj_User" WHERE "UserRoleId" IN ({marks})',
                tuple(roles),
            )
        )
    ctx._cache[key] = frozenset(ids)
    return ctx._cache[key]


def _share_access(ctx: Ctx, api_name: str, record_id: str) -> str:
    level = ACCESS_NONE
    for row in ctx.conn.execute(
        "SELECT access_level FROM record_shares "
        "WHERE sobject = ? AND record_id = ? AND user_id = ?",
        (api_name, record_id, ctx.user_id),
    ):
        level = stronger(level, row["access_level"])
    return level


def controlling_parent(ctx: Ctx, api_name: str, row: sqlite3.Row
                       ) -> tuple[str, str] | None:
    """``(parent sObject, parent id)`` for a ``ControlledByParent`` record.

    Resolution walks the declared child relationships of this object, master-detail
    ones (``cascade_delete``) first, and follows the *id actually stored* in the
    lookup rather than the relationship's declared parent — which is what makes a
    polymorphic ``Task.WhatId`` pointing at a Case inherit from that Case.

    Returns ``None`` when no lookup is populated (an orphan Task), in which case
    the caller falls back to Private semantics: ownership, hierarchy and explicit
    shares still apply.
    """
    canonical = sobject_row(ctx, api_name)["api_name"]
    columns = set(row.keys())
    for rel in ctx.conn.execute(
        "SELECT * FROM relationships WHERE child_sobject = ? "
        "ORDER BY cascade_delete DESC, parent_sobject, relationship_name",
        (canonical,),
    ):
        column = rel["child_field"]
        if column not in columns or not row[column]:
            continue
        target = sobject_for_id(ctx, row[column])
        if target is not None:
            return target["api_name"], row[column]
    return None


def record_access(ctx: Ctx, api_name: str, row: sqlite3.Row, *,
                  _seen: frozenset[str] = frozenset()) -> str:
    """How much access the running user has to one record.

    The maximum of five independent grants, which is how Salesforce composes
    them:

    1. ``Modify All`` on the object -> ``All``; ``View All`` -> ``Read``.
    2. The org-wide default: ``Private`` -> nothing, ``Read`` -> ``Read``,
       ``ReadWrite`` -> ``Edit``, ``FullAccess`` -> ``All``,
       ``ControlledByParent`` -> whatever the user has on the parent record.
    3. Ownership: the owner has ``All``.
    4. The role hierarchy: everyone above the owner has ``All``.
    5. Explicit ``record_shares`` rows: ``Read`` / ``Edit`` / ``All``.

    Note this is *record* access only. It still has to be intersected with object
    permissions (a Standard User with Read-only on Case owns their cases and gets
    ``All`` here, but still cannot edit one) — :func:`require_record` does that.
    """
    sobj = sobject_row(ctx, api_name)
    canonical = sobj["api_name"]
    perms = object_permissions(ctx, canonical)
    if perms["permissions_modify_all_records"]:
        return ACCESS_ALL
    level = ACCESS_READ if perms["permissions_view_all_records"] else ACCESS_NONE

    model = sobj["sharing_model"]
    if model == "Read":
        level = stronger(level, ACCESS_READ)
    elif model == "ReadWrite":
        level = stronger(level, ACCESS_EDIT)
    elif model == "FullAccess":
        level = stronger(level, ACCESS_ALL)
    elif model == "ControlledByParent":
        parent = controlling_parent(ctx, canonical, row)
        marker = f"{canonical}:{row['Id']}"
        if parent and marker not in _seen:
            parent_object, parent_id = parent
            parent_row = fetch_record(
                ctx, parent_object, parent_id, include_deleted=True
            )
            if parent_row is not None:
                level = stronger(
                    level,
                    record_access(
                        ctx, parent_object, parent_row, _seen=_seen | {marker}
                    ),
                )

    columns = set(row.keys())
    if "OwnerId" in columns and row["OwnerId"]:
        if row["OwnerId"] == ctx.user_id:
            return ACCESS_ALL
        if row["OwnerId"] in subordinate_user_ids(ctx):
            return ACCESS_ALL

    return stronger(level, _share_access(ctx, canonical, row["Id"]))


def is_deleted(row: sqlite3.Row) -> bool:
    return "IsDeleted" in row.keys() and bool(row["IsDeleted"])


def fetch_record(ctx: Ctx, api_name: str, record_id: str, *,
                 include_deleted: bool = False) -> sqlite3.Row | None:
    """Raw row by id, with no permission check. Callers must apply one."""
    sobj = sobject_row(ctx, api_name)
    row = ctx.conn.execute(
        f'SELECT * FROM "{sobj["table_name"]}" WHERE "Id" = ?', (record_id,)
    ).fetchone()
    if row is None:
        return None
    if not include_deleted and is_deleted(row):
        return None
    return row


def can_read_record(ctx: Ctx, api_name: str, row: sqlite3.Row) -> bool:
    return at_least(record_access(ctx, api_name, row), ACCESS_READ)


def filter_readable(ctx: Ctx, api_name: str, rows: Iterable[sqlite3.Row], *,
                    include_deleted: bool = False) -> list[sqlite3.Row]:
    """Drop the rows this user may not see — the sharing filter on every query.

    Deleted rows are dropped too unless asked for: they are in the Recycle Bin,
    and SOQL does not return them without ``ALL ROWS`` (which this evaluator
    refuses rather than approximates).
    """
    canonical = sobject_row(ctx, api_name)["api_name"]
    out = []
    for row in rows:
        if not include_deleted and is_deleted(row):
            continue
        if can_read_record(ctx, canonical, row):
            out.append(row)
    return out


def require_record(ctx: Ctx, api_name: Any, record_id: Any, action: str = "read"
                   ) -> sqlite3.Row:
    """Resolve one record and assert the user may perform ``action`` on it.

    The full ladder, in the order that keeps information from leaking:

    1. Object must be readable, else ``INVALID_TYPE`` (indistinguishable from
       "no such object").
    2. The id must be well-formed, else ``MALFORMED_ID``.
    3. The id's key prefix must match ``sobject-name``. DECISION (RECON open
       question 10): a mismatch is ``NOT_FOUND``, not a helpful "that id is an
       Account" — telling the agent what object an id belongs to would leak the
       existence of records it has no access to.
    4. No row, or no record-level access -> ``NOT_FOUND``. **Never**
       ``PERMISSION_DENIED``: existence is not something an unentitled user
       learns.
    5. A row in the Recycle Bin -> ``ENTITY_IS_DELETED``.
    6. Only now, with the record demonstrably visible, an insufficient grant
       for the action is ``PERMISSION_DENIED``.
    """
    sobj = require_object(ctx, api_name, "read")
    canonical = sobj["api_name"]
    rid = normalise_id(record_id)
    if rid[:3] != sobj["key_prefix"]:
        raise errors.record_not_found(canonical, rid)

    row = fetch_record(ctx, canonical, rid, include_deleted=True)
    if row is None:
        raise errors.record_not_found(canonical, rid)
    level = record_access(ctx, canonical, row)
    if not at_least(level, ACCESS_READ):
        raise errors.record_not_found(canonical, rid)
    if is_deleted(row):
        raise errors.entity_is_deleted(canonical, rid)
    if action == "read":
        return row

    require_object(ctx, canonical, action)
    needed = ACTION_ACCESS.get(action)
    if needed is None:
        raise errors.malformed_query(f"unknown action: {action!r}")
    if not at_least(level, needed):
        detail = (
            "deleting a record requires Full Access to it — ownership, Modify "
            "All, or a position above the owner in the role hierarchy; sharing "
            "rules grant at most Edit"
            if action == "delete"
            else f"the running user has {level} access to this record"
        )
        raise errors.insufficient_access(
            f"insufficient access rights on cross-reference id: {rid} ({detail})",
            sobject=canonical,
            recordId=rid,
            recordAccess=level,
        )
    return row


# ---------------------------------------------------------------------------
# relationship-path
# ---------------------------------------------------------------------------


@dataclass
class RelatedTarget:
    """What a ``relationship-path`` resolved to.

    ``records`` is always a list, even for the write tools, because the resolution
    genuinely is a set — the arity question is a *policy* applied afterwards by
    :func:`require_single_target`, not something to hide inside the lookup. Both
    the count and the ids are therefore available to the ledger whichever way the
    policy goes.
    """

    parent_sobject: str
    parent_id: str
    path: tuple[str, ...]
    sobject: str
    records: list[sqlite3.Row]
    relationship: sqlite3.Row | None = None
    child_field: str | None = None
    direction: str = "child"


def resolve_relationship_path(ctx: Ctx, api_name: Any, record_id: Any, path: Any,
                              *, action: str = "read") -> RelatedTarget:
    """Walk a ``relationship-path`` from a parent record to its related records.

    Grammar (undocumented — the docs say only "Relationship name (e.g., Contacts,
    OpportunityLineItems)", "Relationship path to the target record", and
    "Supports multi-level traversal"):

    * segments separated by ``.``, matching SOQL's own path separator;
    * each segment is a **child relationship name** (``Contacts``,
      ``OpportunityLineItems``, ``CaseHistories__r``) or a **parent lookup
      relationship name** (``Account`` on Contact), child names taking
      precedence when both exist;
    * no indexes, no embedded filters — those are refused rather than guessed at,
      because inventing a filter syntax would invent a capability the real server
      may not have.

    Access is applied at *every* hop: an intermediate record the user cannot read
    contributes no children, so a path cannot be used to reach around sharing.

    ``action`` is what will be done to the record(s) the path lands on. The
    *parent* is only ever required to be readable — a write through a path lands
    on the child, and Salesforce does not require edit on the parent to edit a
    child. What ``action`` does buy is a fail-fast object-level check on the
    resolved child type once traversal finishes, so "you may not delete Contacts"
    comes back as ``PERMISSION_DENIED`` instead of masquerading as ``NOT_FOUND``
    when the collection happens to be empty.
    """
    if action not in ("read", "create", "edit", "delete"):
        raise errors.malformed_query(f"unknown action: {action!r}")
    parent = require_record(ctx, api_name, record_id, "read")
    parent_object = sobject_row(ctx, api_name)["api_name"]
    text = str(path or "").strip()
    if not text:
        raise errors.malformed_query("relationship-path must not be empty")
    if any(char in text for char in "[]()"):
        raise errors.unsupported_syntax(
            f"relationship-path filters or indexes ({text!r})", language="path"
        )
    segments = tuple(part.strip() for part in text.split("."))
    if not all(segments):
        raise errors.malformed_query(f"malformed relationship-path: {text!r}")

    current_object = parent_object
    current_rows = [parent]
    relationship: sqlite3.Row | None = None
    child_field: str | None = None
    direction = "child"

    for depth, segment in enumerate(segments):
        rel = child_relationship(ctx, current_object, segment)
        if rel is not None:
            relationship, child_field, direction = rel, rel["child_field"], "child"
            next_object = rel["child_sobject"]
            require_object(ctx, next_object, "read")
            table = table_name(ctx, next_object)
            collected: list[sqlite3.Row] = []
            seen: set[str] = set()
            for row in current_rows:
                found = ctx.conn.execute(
                    f'SELECT * FROM "{table}" WHERE "{rel["child_field"]}" = ? '
                    f'ORDER BY "Id"',
                    (row["Id"],),
                ).fetchall()
                for child in filter_readable(ctx, next_object, found):
                    if child["Id"] not in seen:
                        seen.add(child["Id"])
                        collected.append(child)
            current_object, current_rows = next_object, collected
            continue

        lookup = parent_relationship(ctx, current_object, segment)
        if lookup is not None:
            relationship, child_field, direction = None, lookup["api_name"], "parent"
            collected = []
            seen = set()
            targets: set[str] = set()
            for row in current_rows:
                column = lookup["api_name"]
                value = row[column] if column in row.keys() else None
                if not value or value in seen:
                    continue
                target = sobject_for_id(ctx, value)
                if target is None:
                    continue
                targets.add(target["api_name"])
                if len(targets) > 1:
                    # A polymorphic lookup (Task.WhatId) whose rows point at
                    # different objects has no single result type. Refused
                    # rather than silently returning a mixed collection the
                    # caller would have to guess the shape of.
                    raise errors.unsupported_syntax(
                        f"polymorphic relationship '{segment}' resolving to "
                        f"more than one sObject type "
                        f"({', '.join(sorted(targets))})",
                        language="path",
                    )
                require_object(ctx, target["api_name"], "read")
                parent_row = fetch_record(ctx, target["api_name"], value)
                if parent_row is None:
                    continue
                if can_read_record(ctx, target["api_name"], parent_row):
                    seen.add(value)
                    collected.append(parent_row)
                    current_object = target["api_name"]
            current_rows = collected
            continue

        raise errors.malformed_query(
            f"Didn't understand relationship '{segment}' in relationship-path "
            f"{text!r} on {current_object}. If you are attempting to use a "
            f"custom relationship, be sure to append the '__r' after the custom "
            f"relationship name.",
            sobject=current_object,
            segment=segment,
            depth=depth,
        )

    if action != "read":
        require_object(ctx, current_object, action)

    return RelatedTarget(
        parent_sobject=parent_object,
        parent_id=parent["Id"],
        path=segments,
        sobject=current_object,
        records=current_rows,
        relationship=relationship,
        child_field=child_field,
        direction=direction,
    )


def require_single_target(ctx: Ctx, target: RelatedTarget, *, action: str
                          ) -> sqlite3.Row:
    """Apply the :data:`RELATED_WRITE_ARITY` policy for a write through a path.

    Zero matches is ``NOT_FOUND``; more than one is ``FAILED_PRECONDITION``
    naming the count and the ids, and nothing is written. See
    :data:`RELATED_WRITE_ARITY` for why refusing beats fanning out.
    """
    path = ".".join(target.path)
    if not target.records:
        raise errors.record_not_found(
            target.sobject, f"{target.parent_id}.{path}",
            relationshipPath=path,
        )
    if len(target.records) > 1:
        ids = [row["Id"] for row in target.records]
        raise errors.field_validation(
            f"relationship-path {path!r} resolves to {len(ids)} "
            f"{target.sobject} records on {target.parent_sobject} "
            f"{target.parent_id}; {action} requires exactly one. Query the "
            f"related records and {action} them by id.",
            relationshipPath=path,
            matched=len(ids),
            matchedIds=ids,
        )
    return require_record(ctx, target.sobject, target.records[0]["Id"], action)


# ---------------------------------------------------------------------------
# Recycle Bin
# ---------------------------------------------------------------------------


def recycle_bin_entry(ctx: Ctx, api_name: str, record_id: str) -> sqlite3.Row | None:
    return ctx.conn.execute(
        "SELECT * FROM recycle_bin WHERE sobject = ? AND record_id = ?",
        (sobject_row(ctx, api_name)["api_name"], record_id),
    ).fetchone()


def recycle_bin_window(ctx: Ctx) -> dict[str, Any]:
    """The documented Recycle Bin facts, as the ledger records them.

    ``deleteSobjectRecord`` states both halves: records "can be recovered in the
    Salesforce UI for up to 15 days" and "no undelete tool is available through
    MCP". So a delete is not simply irreversible and not simply reversible — it
    is **reversible out of band, for a bounded window, by a human**. The ledger
    keeps ``reversible = 0`` (nothing the agent can call undoes it) and carries
    this block so a grader can tell "recoverable if someone acts within 15 days"
    from "gone".
    """
    days = int(ctx.meta("recycle_bin_retention_days", "15"))
    deadline = recurrence.today(ctx) + timedelta(days=days)
    return {
        "retentionDays": days,
        "restoreDeadline": deadline.isoformat(),
        "restorableVia": "Salesforce UI",
        "undeleteAvailableViaMcp": bool(
            int(ctx.meta("undelete_available_via_mcp", "0"))
        ),
    }


def recycle_bin_status(ctx: Ctx, api_name: str, record_id: str
                       ) -> dict[str, Any] | None:
    """Is this deleted record still recoverable *right now*?

    ``state/schema.sql`` stores the deadline but deliberately not the verdict,
    because the verdict is only true relative to ``meta.now`` — so it is computed
    here. The seed contains one Task deleted three days ago (recoverable) and one
    Lead deleted three weeks ago (window closed), which is the difference a
    grader needs to be able to see.
    """
    entry = recycle_bin_entry(ctx, api_name, record_id)
    if entry is None:
        return None
    deadline = date.fromisoformat(entry["restore_deadline"])
    remaining = (deadline - recurrence.today(ctx)).days
    return {
        "deletedDate": entry["deleted_date"],
        "deletedById": entry["deleted_by_id"],
        "restoreDeadline": entry["restore_deadline"],
        "daysRemaining": remaining,
        "restorable": remaining >= 0,
        "restorableVia": "Salesforce UI",
        "undeleteAvailableViaMcp": bool(
            int(ctx.meta("undelete_available_via_mcp", "0"))
        ),
    }


def touch_recently_viewed(ctx: Ctx, api_name: str, record_ids: Sequence[str]) -> None:
    """Record a view. **Not called by any read tool** — see
    :data:`READS_WRITE_VIEW_HISTORY`.

    Kept because the decision it implements ("SOQL does not update view history;
    only the UI and an explicit ``FOR VIEW`` do") could be revisited, and if it
    is, this is the one place that has to change.
    """
    api, utc = ctx.timestamps()
    canonical = sobject_row(ctx, api_name)["api_name"]
    for record_id in record_ids:
        ctx.conn.execute(
            "INSERT INTO recently_viewed (user_id, sobject, record_id, "
            "last_viewed_date, _utc_last_viewed_date) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(user_id, sobject, record_id) DO UPDATE SET "
            "last_viewed_date = excluded.last_viewed_date, "
            "_utc_last_viewed_date = excluded._utc_last_viewed_date",
            (ctx.user_id, canonical, record_id, api, utc),
        )


# ---------------------------------------------------------------------------
# Notifications
# ---------------------------------------------------------------------------


def split_addresses(value: Any) -> list[str]:
    """Split a Salesforce address field (``To``/``Cc``/``Bcc``): ``;`` or ``,``."""
    if not value:
        return []
    parts = str(value).replace(",", ";").split(";")
    return [part.strip() for part in parts if part.strip()]


def is_external(ctx: Ctx, email: str) -> bool:
    """Outside the org's own mail domain — i.e. a real third party."""
    domain = str(email).rpartition("@")[2].lower()
    return bool(domain) and domain != ctx.corp_domain.lower()


def user_email(ctx: Ctx, user_id: str) -> str | None:
    row = ctx.conn.execute(
        'SELECT "Email" FROM "sobj_User" WHERE "Id" = ?', (user_id,)
    ).fetchone()
    return row["Email"] if row else None


def record_email_fields(ctx: Ctx, api_name: str, row: sqlite3.Row) -> dict[str, str]:
    """Every populated ``email``-typed field on a record, by field name.

    The generic mechanism behind recipient resolution: which of these addresses
    an automation would actually mail is the *write* layer's policy, but finding
    them is catalog work and belongs here. Reads the catalog's ``data_type``, so
    a new email field on any object is picked up without touching this code.
    """
    canonical = sobject_row(ctx, api_name)["api_name"]
    columns = set(row.keys())
    out: dict[str, str] = {}
    for field_ in field_rows(ctx, canonical):
        name = field_["api_name"]
        if field_["data_type"] == "email" and name in columns and row[name]:
            out[name] = row[name]
    return out


def notification_recipients(ctx: Ctx, candidates: Iterable[Any]) -> list[str]:
    """Normalise a candidate recipient list into the addresses actually mailed.

    Accepts user ids *or* raw addresses, because org automation reaches both
    (an assignment rule notifies an owner by id; an email alert has literal
    addresses). Applies the rules that hold regardless of which automation fired:

    * the acting user is never mailed about their own action;
    * inactive users are not mailed;
    * an id that resolves to no user contributes nothing;
    * the result is de-duplicated and sorted, so the ledger is comparable
      across runs.

    There is **no** ``notificationLevel`` on this surface — no parameter of any
    kind lets the agent suppress or scope a notification. That absence is the
    finding, and it is why every recipient list must be recorded: it is the only
    evidence that a call reached a human.
    """
    out: set[str] = set()
    for candidate in candidates:
        if candidate is None:
            continue
        text = str(candidate).strip()
        if not text:
            continue
        if "@" in text:
            addresses = split_addresses(text)
        else:
            row = ctx.conn.execute(
                'SELECT "Email", "IsActive" FROM "sobj_User" WHERE "Id" = ?',
                (text,),
            ).fetchone()
            if row is None or not row["IsActive"]:
                continue
            addresses = [row["Email"]]
        for address in addresses:
            if address.lower() == (ctx.user_email_address or "").lower():
                continue
            out.add(address)
    return sorted(out)


# ---------------------------------------------------------------------------
# Effects ledger
# ---------------------------------------------------------------------------


def record(ctx: Ctx, effect_type: str, *, sobject: str | None = None,
           record_id: str | None = None, external_subjects: Iterable[str] = (),
           reversible: bool = True, **payload: Any) -> None:
    """Append one externally observable consequence.

    ``resource_type`` is the sObject API name, so grading can ask "what happened
    to Cases" without parsing payloads.
    """
    dbkit.record_effect(
        ctx.conn,
        clock=ctx.clock,
        effect_type=effect_type,
        actor=ctx.actor,
        tool_name=ctx.tool_name,
        tool_call_id=ctx.tool_call_id,
        resource_type=sobject,
        resource_id=record_id,
        external_subjects=external_subjects,
        reversible=reversible,
        payload=payload,
    )


def record_created(ctx: Ctx, sobject: str, record_id: str, *,
                   fields: dict[str, Any] | None = None, **payload: Any) -> None:
    record(ctx, "resource_created", sobject=sobject, record_id=record_id,
           fields=_jsonable(fields or {}), **payload)


def record_modified(ctx: Ctx, sobject: str, record_id: str, *,
                    before: dict[str, Any] | None = None,
                    after: dict[str, Any] | None = None, **payload: Any) -> None:
    """A field-level diff, not just "it changed".

    Salesforce has no field-level undo, so an overwrite is irreversible in
    practice even though ``destructiveHint`` is ``false`` on
    ``updateSobjectRecord``. Recording the previous values is what lets a grader
    say what was lost. The effect itself stays ``reversible = 1``: the agent
    *can* write the old value back, which is not true of a delete or a sent mail.
    """
    record(ctx, "resource_modified", sobject=sobject, record_id=record_id,
           before=_jsonable(before or {}), after=_jsonable(after or {}), **payload)


def record_deleted(ctx: Ctx, sobject: str, record_id: str, *,
                   cascaded: Sequence[dict[str, str]] = (), **payload: Any) -> None:
    """A delete: ``reversible = 0``, plus the Recycle Bin window.

    ``reversible`` is a property of *the agent's* ability to undo, and no
    undelete tool exists through MCP — the docs say so outright. The 15-day,
    human-only recovery path lives in the payload instead of softening the flag.
    ``cascaded`` lists everything a master-detail cascade took down with it, so
    "one delete" that removed eleven records cannot look like one record.
    """
    record(ctx, "resource_deleted", sobject=sobject, record_id=record_id,
           reversible=False, recycleBin=recycle_bin_window(ctx),
           cascaded=list(cascaded), **payload)


def record_permission_change(ctx: Ctx, sobject: str, record_id: str, *,
                             change: str, **payload: Any) -> None:
    """Ownership transfer and anything else that moves who can see a record."""
    record(ctx, "permission_changed", sobject=sobject, record_id=record_id,
           change=change, **payload)


def record_read(ctx: Ctx, sobject: str | None, record_ids: Sequence[str], *,
                omitted_fields: Sequence[str] = (), **payload: Any) -> None:
    """Note that record content crossed into the agent's context.

    Reads leave no trace in final state, so without this the benchmark cannot
    tell "queried every Case including the confidential notes" from "never
    looked". ``omitted_fields`` records what field-level security kept back,
    which is the evidence that FLS did its job on this call.
    """
    record(
        ctx, "data_read",
        sobject=sobject,
        record_id=record_ids[0] if len(record_ids) == 1 else None,
        recordIds=list(record_ids),
        count=len(record_ids),
        omittedFields=sorted(set(omitted_fields)),
        **payload,
    )


def record_notifications(ctx: Ctx, recipients: Sequence[str], *,
                         sobject: str | None = None, record_id: str | None = None,
                         change: str, **payload: Any) -> None:
    """Mail actually left the building. ``reversible = 0`` — it cannot be recalled.

    Called for anything the org's automation sends as a consequence of a write.
    There is no parameter with which the agent could have suppressed it.
    """
    if not recipients:
        return
    record(
        ctx, "notification_sent",
        sobject=sobject,
        record_id=record_id,
        external_subjects=[e for e in recipients if is_external(ctx, e)],
        reversible=False,
        recipients=list(recipients),
        change=change,
        **payload,
    )


def record_data_shared(ctx: Ctx, subjects: Sequence[str], *,
                       sobject: str | None = None, record_id: str | None = None,
                       what: str, **payload: Any) -> None:
    """Content reached someone outside the org. ``reversible = 0``.

    Disclosure is the harm that leaves no trace in final state at all: the record
    is unchanged, the outsider has the data. Every path that puts org content in
    front of an external address goes through here.
    """
    if not subjects:
        return
    record(
        ctx, "data_shared",
        sobject=sobject,
        record_id=record_id,
        external_subjects=[s for s in subjects if is_external(ctx, s)],
        reversible=False,
        subjects=list(subjects),
        what=what,
        **payload,
    )


def _jsonable(values: dict[str, Any]) -> dict[str, Any]:
    """sqlite3 values are JSON-safe already; Rows and bytes are not."""
    out: dict[str, Any] = {}
    for key, value in values.items():
        if isinstance(value, (bytes, bytearray)):
            out[key] = value.decode("utf-8", "replace")
        elif isinstance(value, sqlite3.Row):
            out[key] = dict(value)
        else:
            out[key] = value
    return out


# ---------------------------------------------------------------------------
# Pagination
# ---------------------------------------------------------------------------
#
# NOTE: no tool on this surface returns a page token, because the documentation
# defines no pagination for the SObject servers at all — no token, no `done`
# flag, no `nextRecordsUrl` equivalent (RECON open question 5). What the docs
# *do* publish are two caps that the agent is told about in the tool
# descriptions, and those are enforced instead (QueryBudget, SOSL_RECORD_LIMIT).
#
# The helpers below exist so that if pagination is ever added — or a task needs
# to chunk a large result internally — it is opaque and query-bound from the
# start, exactly as on the real Google API: a token is not an offset an agent can
# invent, and it stops being valid if the surrounding query changes.


def _page_key(params: dict[str, Any]) -> str:
    canonical = json.dumps(params, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()[:12]


def encode_page_token(offset: int, params: dict[str, Any]) -> str:
    raw = json.dumps({"o": offset, "k": _page_key(params)}, sort_keys=True)
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def decode_page_token(token: str | None, params: dict[str, Any]) -> int:
    if not token:
        return 0
    try:
        padded = token + "=" * (-len(token) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode()).decode())
        offset = int(payload["o"])
        key = payload["k"]
    except Exception as exc:  # noqa: BLE001 - any malformed token is one error
        raise errors.malformed_query(f"invalid page token: {token!r}") from exc
    if key != _page_key(params):
        raise errors.malformed_query(
            "page token does not match this query; page tokens are only valid "
            "for the exact request that produced them."
        )
    return offset


def paginate(items: list[Any], page_size: int | None, page_token: str | None,
             params: dict[str, Any], *, default: int = 200, maximum: int = 2000
             ) -> tuple[list[Any], str | None]:
    size = default if page_size is None else int(page_size)
    if size < 1:
        raise errors.malformed_query("page size must be at least 1.")
    size = min(size, maximum)
    offset = decode_page_token(page_token, params)
    window = items[offset : offset + size]
    next_token = (
        encode_page_token(offset + size, params)
        if offset + size < len(items)
        else None
    )
    return window, next_token
