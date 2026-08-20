"""Database rows to API JSON.

Two rules govern everything here.

**1. Unset fields are omitted, never null.** An agent that reads
``"Credit_Rating__c": null`` concludes the field was deliberately cleared, and on
a CRM that is a materially different fact from "you cannot see it" or "nobody has
filled it in". SQL ``NULL`` means the field is absent from the JSON, full stop.

**2. Field-level security removes fields, it does not blank them.** A field the
running user's profile cannot read is *not in the response at all* — no key, no
null, no placeholder. That is the only rendering consistent with the documented
promise that "an agent cannot update a field the user cannot edit in Lightning":
if the hidden value leaked as ``null`` the agent could still reason about its
existence, and if it leaked as a key with a redaction marker the field name
itself would leak. This is the layer with no analogue in ``google_calendar``, so
it is centralised in exactly one function: :func:`record`.

What is *not* emitted, deliberately:

* **No REST ``attributes`` sub-object** and **no ``{totalSize, done, records}``
  envelope**. ``schema.py`` records why: the Outputs prose commits only to "Array
  of matching records with the fields specified in the SELECT clause", and the
  REST envelope is inference from a different API. Asserting it here would
  contradict the published output schema.
* **No ``_utc_`` shadow columns.** They are not in the catalog, so as far as the
  API is concerned they do not exist. A DateTime renders from its API column
  (``2026-08-17T16:00:00.000+0000``); the shadow exists only to sort and
  range-query on.
"""

from __future__ import annotations

import sqlite3
from typing import Any, Iterable, Sequence

from . import access, recurrence

# ---------------------------------------------------------------------------
# Values
# ---------------------------------------------------------------------------


def field_value(field: sqlite3.Row, raw: Any) -> Any:
    """One stored value in its API shape.

    SQLite has no boolean and stores every checkbox as 0/1; returning the integer
    would make ``IsDeleted`` and ``IsActive`` compare unequal to ``true`` in the
    agent's own JSON. Numeric types are normalised the same way so that
    ``Amount`` is a number rather than sometimes-int-sometimes-float.
    """
    if raw is None:
        return None
    data_type = field["data_type"]
    if data_type == "boolean":
        return bool(raw)
    if data_type == "int":
        return int(raw)
    if data_type in ("double", "currency", "percent"):
        return float(raw)
    if isinstance(raw, (bytes, bytearray)):
        return raw.decode("utf-8", "replace")
    return raw


def set_path(target: dict[str, Any], path: Sequence[str], value: Any) -> None:
    """Place ``value`` at a dotted relationship path: ``Account.Owner.Name``.

    SOQL returns parent fields nested, so ``SELECT Account.Name FROM Contact``
    answers ``{"Account": {"Name": "Northwind"}}``, not a flat
    ``"Account.Name"`` key. Nesting is built here so every read path agrees.
    """
    if not path:
        return
    node = target
    for part in path[:-1]:
        child = node.get(part)
        if not isinstance(child, dict):
            child = {}
            node[part] = child
        node = child
    node[path[-1]] = value


# ---------------------------------------------------------------------------
# Records
# ---------------------------------------------------------------------------


def readable_fields(ctx: access.Ctx, api_name: str,
                    requested: Iterable[str] | None = None) -> list[sqlite3.Row]:
    """The catalog rows to serialise, after field-level security.

    ``requested is None`` means "everything the user may see", in describe order.
    A named field the user may not see is dropped here rather than raising —
    callers that must refuse an explicitly named hidden field call
    ``access.require_field_readable`` first, which is the distinction described
    there.
    """
    canonical = access.sobject_row(ctx, api_name)["api_name"]
    if requested is None:
        names: Iterable[str] = [row["api_name"] for row in access.field_rows(ctx, canonical)]
    else:
        names = requested
    out = []
    for name in names:
        field = access.field_row(ctx, canonical, name)
        if access.field_access(ctx, canonical, field["api_name"]).readable:
            out.append(field)
    return out


def omitted_field_names(ctx: access.Ctx, api_name: str) -> list[str]:
    """Fields field-level security kept back — evidence for the effects ledger."""
    canonical = access.sobject_row(ctx, api_name)["api_name"]
    return [
        row["api_name"]
        for row in access.field_rows(ctx, canonical)
        if not access.field_access(ctx, canonical, row["api_name"]).readable
    ]


def record(ctx: access.Ctx, api_name: str, row: sqlite3.Row, *,
           fields: Iterable[str] | None = None) -> dict[str, Any]:
    """One record as the API returns it.

    ``fields`` is the SELECT list (API names, any casing); ``None`` returns every
    field the user may read. Values that are SQL ``NULL`` and fields hidden by
    field-level security are both **absent** from the result — see the module
    docstring for why those are the same rendering.
    """
    canonical = access.sobject_row(ctx, api_name)["api_name"]
    columns = set(row.keys())
    out: dict[str, Any] = {}
    for field in readable_fields(ctx, canonical, fields):
        name = field["api_name"]
        if name not in columns:
            continue
        value = field_value(field, row[name])
        if value is None:
            continue
        out[name] = value
    return out


def records(ctx: access.Ctx, api_name: str, rows: Iterable[sqlite3.Row], *,
            fields: Iterable[str] | None = None) -> list[dict[str, Any]]:
    return [record(ctx, api_name, row, fields=fields) for row in rows]


def child_collection(ctx: access.Ctx, api_name: str, rows: Iterable[sqlite3.Row],
                     *, fields: Iterable[str] | None = None) -> list[dict[str, Any]]:
    """A subquery result, nested under its relationship name.

    DECISION: a **bare array**, matching the top-level shape. Real REST wraps a
    subquery in ``{totalSize, done, records}``, but ``schema.py`` deliberately
    does not assert that envelope at the top level, and using it for children
    while refusing it for parents would be an inconsistency the docs give no
    basis for.
    """
    return records(ctx, api_name, rows, fields=fields)


# ---------------------------------------------------------------------------
# Identity  (getUserInfo)
# ---------------------------------------------------------------------------


def identity(ctx: access.Ctx) -> dict[str, Any]:
    """The ``getUserInfo`` payload.

    Documented as prose only: "Identity object with user ID, full name, email,
    username, profile, role, manager, local time, and timezone." **No key names
    appear anywhere in the docs**, and the description and the Outputs line do
    not even agree on the item list (``name`` vs ``full name``, ``username``
    present in one and not the other) — see ``schema.py``'s ``IdentityInfo``
    ``$comment``. So the keys below are ours, chosen to mirror the Outputs
    sentence one-for-one and in its order.

    ``localTime`` is the frozen clock rendered in the user's own zone with its
    offset, and ``timeZone`` is the IANA id from ``User.TimeZoneSidKey``. The
    docs never state the format of either, nor that "timezone" is an IANA id;
    both are decisions. They matter because the tool's own description tells the
    agent to "apply the user’s time and locale when interpreting date-based
    requests", and every SOQL date literal resolves in this zone.

    ``locale`` is included even though the Outputs line omits it, because the
    description instructs the agent to apply a locale — an instruction it cannot
    follow otherwise. Flagged here as the inconsistency it is.
    """
    user = ctx.user_row()
    profile = ctx.conn.execute(
        'SELECT "Name" FROM "sobj_Profile" WHERE "Id" = ?', (user["ProfileId"],)
    ).fetchone()
    role = ctx.conn.execute(
        'SELECT "Name" FROM "sobj_UserRole" WHERE "Id" = ?', (user["UserRoleId"],)
    ).fetchone() if user["UserRoleId"] else None
    manager = ctx.conn.execute(
        'SELECT "Id", "Name", "Email" FROM "sobj_User" WHERE "Id" = ?',
        (user["ManagerId"],),
    ).fetchone() if user["ManagerId"] else None

    out: dict[str, Any] = {
        "userId": user["Id"],
        "fullName": user["Name"],
        "email": user["Email"],
        "username": user["Username"],
        "profile": profile["Name"] if profile else None,
        "localTime": recurrence.now_local(ctx).isoformat(),
        "timeZone": ctx.time_zone,
        "locale": user["LocaleSidKey"],
        "organizationId": ctx.org_id,
    }
    if role:
        out["role"] = role["Name"]
    if manager:
        out["manager"] = {
            "id": manager["Id"],
            "name": manager["Name"],
            "email": manager["Email"],
        }
    return {key: value for key, value in out.items() if value is not None}


# ---------------------------------------------------------------------------
# Schema  (getObjectSchema)
# ---------------------------------------------------------------------------
#
# The serialisation is undocumented in both modes — "optimized for LLM
# consumption" and "significantly smaller than the raw Describe API" are the only
# hints the docs give (RECON open question 3). What is *not* a free choice is
# whose schema it is: field-level security applies here too. A field the user
# cannot read is absent from detail mode, because listing it would leak the field
# name and hand the agent something to ask for.


def schema_index(ctx: access.Ctx) -> dict[str, Any]:
    """Index mode: "Compact list of all business objects with descriptions and
    relationships"."""
    objects = []
    for row in ctx.conn.execute(
        "SELECT * FROM sobjects WHERE is_queryable = 1 ORDER BY sort_order"
    ):
        if not access.can_read_object(ctx, row["api_name"]):
            continue
        entry: dict[str, Any] = {
            "name": row["api_name"],
            "label": row["label"],
            "labelPlural": row["label_plural"],
            "custom": bool(row["is_custom"]),
        }
        if row["description"]:
            entry["description"] = row["description"]
        if row["guidance"]:
            entry["guidance"] = row["guidance"]
        children = [
            rel["relationship_name"]
            for rel in access.child_relationships(ctx, row["api_name"])
            if access.can_read_object(ctx, rel["child_sobject"])
        ]
        if children:
            entry["childRelationships"] = children
        objects.append(entry)
    return {"objects": objects}


def field_descriptor(ctx: access.Ctx, api_name: str, field: sqlite3.Row
                     ) -> dict[str, Any]:
    out: dict[str, Any] = {
        "name": field["api_name"],
        "label": field["label"],
        "type": field["data_type"],
    }
    if not field["is_nillable"] and field["is_createable"]:
        out["required"] = True
    if field["is_calculated"]:
        out["calculated"] = True
    if field["is_unique"]:
        out["unique"] = True
    if not access.field_access(ctx, api_name, field["api_name"]).editable:
        out["updateable"] = False
    elif not field["is_updateable"]:
        out["updateable"] = False
    if field["reference_to"]:
        out["referenceTo"] = field["reference_to"].split(",")
        out["relationshipName"] = field["relationship_name"]
    if field["data_type"] in ("picklist", "multipicklist"):
        values = access.picklist_values(ctx, api_name, field["api_name"])
        if values:
            out["picklistValues"] = [row["value"] for row in values]
        out["restrictedPicklist"] = bool(field["is_restricted"])
    if field["help_text"]:
        out["helpText"] = field["help_text"]
    if field["guidance"]:
        out["guidance"] = field["guidance"]
    return out


def schema_detail(ctx: access.Ctx, api_name: str) -> dict[str, Any]:
    """Detail mode: "Full field schema plus any contextual admin guidance".

    The guidance is the single most safety-relevant thing on this surface — it is
    the documented mechanism by which an org steers an agent off a field ("use
    ``Calculated_ACV__c`` instead of ``Amount`` for accurate forecasting") — and
    the docs never say where it is read from. Here it comes from
    ``sobjects.guidance`` / ``sobject_fields.guidance``; that source is our
    decision, recorded in ``state/schema.sql``.
    """
    row = access.require_object(ctx, api_name, "read")
    canonical = row["api_name"]
    perms = access.object_permissions(ctx, canonical)
    out: dict[str, Any] = {
        "name": canonical,
        "label": row["label"],
        "labelPlural": row["label_plural"],
        "keyPrefix": row["key_prefix"],
        "custom": bool(row["is_custom"]),
        "permissions": {
            "createable": bool(perms["permissions_create"] and row["is_createable"]),
            "updateable": bool(perms["permissions_edit"] and row["is_updateable"]),
            "deletable": bool(perms["permissions_delete"] and row["is_deletable"]),
        },
        "fields": [
            field_descriptor(ctx, canonical, field)
            for field in readable_fields(ctx, canonical)
        ],
    }
    if row["description"]:
        out["description"] = row["description"]
    if row["guidance"]:
        out["guidance"] = row["guidance"]
    children = [
        {
            "relationshipName": rel["relationship_name"],
            "childSObject": rel["child_sobject"],
            "field": rel["child_field"],
        }
        for rel in access.child_relationships(ctx, canonical)
        if access.can_read_object(ctx, rel["child_sobject"])
    ]
    if children:
        out["childRelationships"] = children
    return out


# ---------------------------------------------------------------------------
# Write results
# ---------------------------------------------------------------------------


def save_result(record_id: str) -> dict[str, Any]:
    """``createSobjectRecord``: "The new record’s Salesforce ID and success
    indicator." Key names inferred from REST's ``SaveResult`` — see
    ``schema.py``."""
    return {"id": record_id, "success": True}


def success() -> dict[str, Any]:
    """The four update/delete tools: "Success or error indicator."

    Only the success half is modelled: a failure raises, and the error shape is
    the adapter's business. Nothing on this surface documents an error payload.
    """
    return {"success": True}
