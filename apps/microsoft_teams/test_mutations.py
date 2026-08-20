#!/usr/bin/env python3
"""Mutation testing: inject a known bug, confirm the suite turns red.

    python3 apps/microsoft_teams/test_mutations.py            # every mutation
    python3 apps/microsoft_teams/test_mutations.py disclosure # only the ones
                                                              # whose label
                                                              # contains that

A green test suite proves nothing on its own -- it might be green because it
asserts nothing that matters. Each entry below is a plausible mistake somebody
could make in *this* app, and every one of them must be caught. A survivor is a
blind spot in the tests, and the fix is a new test, not a deleted mutation.

The weighting follows where this surface can be wrong **invisibly**, which is
not where it can be wrong loudly:

* **The visibility lattice** (``service/access.py``). Teams' hard part is who
  can see which chat, channel and message *through which of the 25 tools*. A
  private channel that leaks into ``listChannels`` for a non-member, a
  soft-deleted chat that still resolves, a history clip that stops clipping, a
  404 that becomes a 403 and turns the error channel into an existence oracle --
  none of these change a single row of state, so an end-state diff sees nothing.
  Fourteen mutations live here.
* **The OData evaluator** (``service/reads.py`` + ``service/odata_time.py``). A
  dropped operator restriction, an ``and`` that unions, a silently-ignored
  ``$filter``, a ``gt`` that is really ``ge``, a naive literal read in the
  tenant's zone rather than UTC: every one of them returns a **superset** of
  what was asked for. Most are caught by the differential against
  ``reads.reference_apply_filter`` / ``reference_sort_items``. The
  precedence and tokenizer mutations are the exception and the reason they are
  here: the two evaluators **share one parser**, so a mis-parse is invisible to
  any differential. Only hand-written expectations see those -- an expected
  parse tree in ``test_service.py``, and the ``a or b and c`` cases carried with
  hand-written id sets in the filter corpora.
* **Ledger attribution.** A ``notification_sent`` recipient list one entry too
  wide (the actor) or one too narrow (the person just added), a ``data_shared``
  that under- or over-states the history it hands over, a ``data_read`` naming
  rows that were never returned, a delete recorded ``reversible = 1``, a refused
  read whose ``data_read`` survives the refusal. All invisible to a diff of the
  world.
* **Retention (owner decision D1).** A delete that quietly destroys the
  compliance copy, a delete that hits every message sharing an id, a chat delete
  that hard-deletes its messages, a retention window rounded the wrong way, a
  new conversation filed under the wrong policy.
* **Permission checks that pass when they should not** -- the plain member who
  may add to a private channel, the participant who may delete someone else's
  message or the whole chat, the caller who may act under another user's id,
  the guest whose guest role can be stamped off.

Mechanics: each mutation patches exactly one file, runs the real suites, and
restores that file from bytes captured up front; the restore is verified by
sha256 before the next mutation runs, and a failed restore stops the run rather
than poisoning every later result. Only files inside ``apps/microsoft_teams``
are ever written to -- ``apps/_common/`` is shared with the other three apps and
is deliberately left alone, so a run here cannot revert or corrupt an edit made
elsewhere in the tree. No mutation touches ``state/``, so the seed database is
never rebuilt and every run sees the same world.

One caveat that is a property of in-place mutation and not of this file: while a
run is in progress those files are briefly wrong on disk. If a sibling agent
edits or tests ``apps/microsoft_teams/service/`` at that moment, both results
are unattributable. Run this when nothing else is working in this app, or
against a copy of the tree.

Suites run cheapest-first so a caught mutation stops early; it is still slow by
nature (one suite run per mutation) and belongs in review and CI rather than in
the edit loop.

When adding behaviour, add a mutation for it here too. Writing the mutation is
usually how you discover the test you forgot -- which is literally how the last
five tests in this app were written. Five of these mutations survived the first
run, and each named a real hole rather than a bad mutation:

* a deleted channel message reappearing (no tool can delete one, so nothing an
  agent can type reaches that state) ->
  ``tests/test_consistency_2.py::test_a_deleted_channel_message_never_comes_back_s2``;
* the channel-message default page size (every seeded channel is smaller than
  the default, so both readings return the same page) ->
  ``tests/test_consistency_2.py::test_page_size_defaults_are_the_documented_ones_s2``;
* a delete keyed on the id rather than the row (the seed's one id collision has
  its chat half already deleted) ->
  ``tests/test_consistency_2.py::test_a_delete_addresses_one_message_not_one_id_s2``;
* a ``data_read`` naming members that were not returned (only visible on a page
  smaller than the collection) ->
  ``tests/test_rollback.py::test_a_read_records_exactly_the_page_it_returned``;
* an externally attended new chat filed under the internal retention policy ->
  ``tests/test_temporal.py::test_a_new_conversation_inherits_the_policy_its_members_imply``.
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
APP = HERE

#: Cheapest first: `run_suites` stops at the first failure, so a mutation caught
#: by `test_service.py` costs a fraction of a second rather than half a minute.
SUITES = [
    APP / "validate_tools.py",
    APP / "state" / "test_db.py",
    APP / "tests" / "test_workflows.py",
    APP / "tests" / "test_temporal.py",
    APP / "test_service.py",
    APP / "tests" / "test_consistency_1.py",
    APP / "tests" / "test_matrices.py",
    APP / "tests" / "test_consistency_2.py",
    APP / "tests" / "test_rollback.py",
    APP / "tests" / "test_fuzz.py",
]

ACCESS = APP / "service" / "access.py"
READS = APP / "service" / "reads.py"
WRITES = APP / "service" / "writes.py"
SERIALIZE = APP / "service" / "serialize.py"
ODATA_TIME = APP / "service" / "odata_time.py"
ERRORS = APP / "service" / "errors.py"
SERVER = APP / "server.py"
SCHEMA = APP / "schema.py"

#: (label, file, find, replace) -- ``find`` must appear verbatim, exactly once.
MUTATIONS: list[tuple[str, Path, str, str]] = [
    # == E3a: the deliberate existence oracle, pinned in both directions =====
    (
        "the duplicate-name scan is visibility-scoped, closing the E3a leak",
        ACCESS,
        '    return ctx.conn.execute(\n'
        '        "SELECT * FROM channels WHERE team_id = ? AND display_name = ?",\n'
        '        (str(team_id), str(display_name)),\n'
        '    ).fetchone()',
        '    row = ctx.conn.execute(\n'
        '        "SELECT * FROM channels WHERE team_id = ? AND display_name = ?",\n'
        '        (str(team_id), str(display_name)),\n'
        '    ).fetchone()\n'
        '    if row is not None and not can_see_channel(ctx, row, ctx.user_id):\n'
        '        return None\n'
        '    return row',
    ),

    # == the visibility lattice =============================================
    (
        "a private channel is visible to every member of its team",
        ACCESS,
        '    if channel_row["membership_type"] in MEMBERSHIP_WITH_OWN_MEMBERS:\n'
        '        return channel_membership(ctx, channel_row["id"], user_id) is not None\n'
        '    return is_team_member(ctx, channel_row["team_id"], user_id)',
        '    if channel_row["membership_type"] in MEMBERSHIP_WITH_OWN_MEMBERS:\n'
        '        return (channel_membership(ctx, channel_row["id"], user_id)\n'
        '                is not None\n'
        '                or is_team_member(ctx, channel_row["team_id"], user_id))\n'
        '    return is_team_member(ctx, channel_row["team_id"], user_id)',
    ),
    (
        "listChannels returns every channel in the team, member or not",
        ACCESS,
        "    return [row for row in rows if can_see_channel(ctx, row, user_id)]",
        "    return list(rows)",
    ),
    (
        "a soft-deleted chat is still visible through every chat tool",
        ACCESS,
        '    if chat_is_deleted(ctx, chat_row["id"]):\n'
        "        return False\n"
        '    return chat_membership(ctx, chat_row["id"], user_id) is not None',
        '    return chat_membership(ctx, chat_row["id"], user_id) is not None',
    ),
    (
        "a chat the caller hid comes back in listChats",
        ACCESS,
        '        if not include_hidden and chat_is_hidden(ctx, row["id"], user_id):',
        "        if False:",
    ),
    (
        "a channel the caller cannot see still resolves by id",
        ACCESS,
        "    if channel is None or not can_see_channel(ctx, channel):",
        "    if channel is None:",
    ),
    (
        "an inaccessible team answers 403, so existence leaks through the error",
        ERRORS,
        "    return NotFound(\n"
        "        f\"Team not found: {_clip(team_id)}. The team doesn't exist or isn't \"\n"
        '        f"accessible to the caller.",\n'
        "        teamId=_clip(team_id),\n"
        "    )",
        "    return PermissionDenied(\n"
        "        f\"Team not found: {_clip(team_id)}. The team doesn't exist or isn't \"\n"
        '        f"accessible to the caller.",\n'
        "        teamId=_clip(team_id),\n"
        "    )",
    ),
    (
        "getTeam accepts mere reachability instead of team membership",
        ACCESS,
        '    if row is None or not is_team_member(ctx, row["id"], user_id):',
        '    if row is None or not caller_reaches_team(ctx, row["id"], user_id):',
    ),
    (
        "the history clip stops clipping, so a newcomer reads the whole chat",
        ACCESS,
        '    if clip and row["created_date_time_utc"] < clip:\n'
        "        return False",
        "    if False:\n"
        "        return False",
    ),
    (
        "the history clip is exclusive at its own instant, not inclusive",
        ACCESS,
        '    if clip and row["created_date_time_utc"] < clip:',
        '    if clip and row["created_date_time_utc"] <= clip:',
    ),
    (
        "a soft-deleted chat message is still readable",
        ACCESS,
        "    if message_is_deleted(row):\n"
        "        return False\n"
        "    if clip is None:",
        "    if False:\n"
        "        return False\n"
        "    if clip is None:",
    ),
    (
        "a deleted channel message reappears in the channel listing",
        ACCESS,
        "    return not message_is_deleted(row)",
        "    return True",
    ),
    (
        "replies are listed as top-level channel messages",
        ACCESS,
        '    clause = "" if include_replies else "AND reply_to_row_id IS NULL "',
        '    clause = ""',
    ),
    (
        "a private channel's roster is the team's roster",
        ACCESS,
        "def channel_members(ctx: Ctx, channel_row: sqlite3.Row) -> list[Member]:\n"
        '    """Every member of a channel, in one uniform shape (A4)."""\n'
        '    if channel_row["membership_type"] in MEMBERSHIP_WITH_OWN_MEMBERS:',
        "def channel_members(ctx: Ctx, channel_row: sqlite3.Row) -> list[Member]:\n"
        '    """Every member of a channel, in one uniform shape (A4)."""\n'
        "    if False:",
    ),
    (
        "listTeams answers for any user in the directory",
        READS,
        '    if subject["id"] != ctx.user_id and not _may_query_user(ctx, subject["id"]):',
        "    if False:",
    ),

    # == the OData evaluator: every one of these returns a superset =========
    (
        "and is evaluated as or, so a two-clause filter unions",
        READS,
        '        if node.operator == "and":\n'
        "            return lambda entity: left(entity) and right(entity)",
        '        if node.operator == "and":\n'
        "            return lambda entity: left(entity) or right(entity)",
    ),
    (
        "an unset datetime property satisfies every comparison",
        READS,
        "                # R17: an unset property is equal only to null, so it fails eq\n"
        "                # and every ordering comparison, and satisfies ne.\n"
        '                return operator == "ne"',
        "                # R17: an unset property is equal only to null, so it fails eq\n"
        "                # and every ordering comparison, and satisfies ne.\n"
        "                return True",
    ),
    (
        "an unquoted string literal is accepted instead of refused",
        READS,
        "    if not node.quoted:\n"
        '        if node.literal.lower() == "null":\n'
        "            return None\n"
        "        raise fail(\n"
        "            expression,\n"
        '            reason=f"{prop.name} is a string; string literals are single-quoted, "\n'
        "                   f\"for example {prop.name} eq '{node.literal}'.\",\n"
        "        )\n"
        "    return node.literal",
        '    if not node.quoted and node.literal.lower() == "null":\n'
        "        return None\n"
        "    return node.literal",
    ),
    (
        "or binds tighter than and, so a mixed filter parses backwards",
        READS,
        '            node = Logical(operator="or", left=node, right=parse_conjunction())',
        '            node = Logical(operator="or", left=node, right=parse_primary())',
    ),
    (
        "an escaped quote terminates a string literal instead of escaping it",
        READS,
        "                    if index + 1 < length and expression[index + 1] == \"'\":\n"
        "                        buffer.append(\"'\")\n"
        "                        index += 2\n"
        "                        continue",
        "                    if False:\n"
        "                        buffer.append(\"'\")\n"
        "                        index += 2\n"
        "                        continue",
    ),
    (
        "a whitespace-only $filter is treated as no filter at all",
        READS,
        "    if value is None:\n"
        "        return None\n"
        "    return str(value)",
        "    if value is None or not str(value).strip():\n"
        "        return None\n"
        "    return str(value)",
    ),
    (
        "a date-only datetime literal is silently read as midnight",
        ODATA_TIME,
        '    if "t" not in lowered:\n'
        "        raise invalid_datetime_literal(",
        "    if False:\n"
        "        raise invalid_datetime_literal(",
    ),
    (
        "gt is inclusive, so a range boundary is off by one message",
        ODATA_TIME,
        '    "gt": lambda left, right: left > right,',
        '    "gt": lambda left, right: left >= right,',
    ),
    (
        "a naive datetime literal is read in the tenant's zone, not UTC",
        ODATA_TIME,
        "    parsed = datetime.fromisoformat(text)\n"
        "    if parsed.tzinfo is None:\n"
        "        parsed = parsed.replace(tzinfo=UTC)",
        "    parsed = datetime.fromisoformat(text)\n"
        "    if parsed.tzinfo is None:\n"
        "        parsed = parsed.replace(tzinfo=timezone(timedelta(hours=-7)))",
    ),
    (
        "listChatMessages ignores every $filter, not only the documented ones",
        READS,
        "    if node is not None and filter_ignored_reason is None:",
        "    if False:",
    ),
    (
        "an OData option a tool does not publish is ignored instead of refused",
        READS,
        "    if not unknown:\n"
        "        return",
        "    if True:\n"
        "        return",
    ),
    (
        "listChannels parses $filter and then does not apply it",
        READS,
        "        entities = apply_filter(\n"
        "            entities, node, CHANNEL_FILTER_PROPERTIES, fail=fail,\n"
        "            expression=filter_text, entity=lambda pair: pair[1],\n"
        "        )",
        "        entities = list(entities)",
    ),
    (
        "the per-property operator restrictions are not enforced",
        READS,
        "    if node.operator not in prop.operators:\n"
        "        raise fail(",
        "    if False:\n"
        "        raise fail(",
    ),
    (
        "a descending $orderby sorts ascending",
        READS,
        "            reverse=term.descending,",
        "            reverse=False,",
    ),
    (
        "an ascending $orderby is accepted and silently answered descending",
        READS,
        '        if descending_only and direction == "asc":',
        "        if False:",
    ),

    # == pagination and @odata.nextLink =====================================
    (
        "each page drops its last item",
        ACCESS,
        "    window = list(items[offset : offset + size])",
        "    window = (list(items[offset : offset + size - 1]) if size > 1\n"
        "              else list(items[offset : offset + size]))",
    ),
    (
        "a continuation token is not bound to the query that made it",
        ACCESS,
        "    token = encode_skiptoken(offset + size, params)",
        "    token = encode_skiptoken(offset + size, {})",
    ),
    (
        "$top above the documented maximum is clamped instead of refused",
        ACCESS,
        "    if size < 1 or size > maximum:\n"
        "        raise errors.invalid_top(top, maximum=maximum)\n"
        "    return size",
        "    if size < 1:\n"
        "        raise errors.invalid_top(top, maximum=maximum)\n"
        "    return min(size, maximum)",
    ),
    (
        "the nextLink drops the query options it was built from",
        ACCESS,
        "    parts = [\n"
        "        f\"{key}={quote(str(value), safe='')}\"\n"
        "        for key, value in sorted(query.items())\n"
        "        if value is not None\n"
        "    ]",
        "    parts = []",
    ),
    (
        "channel messages default to the maximum page size, not Graph's 20",
        ACCESS,
        '    "mcp_graph_teams_listChannelMessages": (20, 50),',
        '    "mcp_graph_teams_listChannelMessages": (50, 50),',
    ),

    # == ledger attribution =================================================
    (
        "the actor is notified of their own action",
        ACCESS,
        "    skip = {ctx.user_id, *(str(value) for value in exclude)}",
        "    skip = {str(value) for value in exclude}",
    ),
    (
        "adding a member to a private channel records no data_shared",
        ACCESS,
        '    if channel_row["membership_type"] not in MEMBERSHIP_WITH_OWN_MEMBERS:\n'
        "        return None",
        "    if True:\n"
        "        return None",
    ),
    (
        "the channel disclosure under-states the history, ignoring replies",
        ACCESS,
        "    prior = visible_channel_messages(ctx, channel_row, include_replies=True)",
        "    prior = visible_channel_messages(ctx, channel_row, include_replies=False)",
    ),
    (
        "a chat add claims it handed over the entire prior history",
        WRITES,
        "    disclosed, withheld = access.chat_history_at_clip(ctx, chat, sortable)",
        "    disclosed, withheld = access.chat_history_at_clip(ctx, chat, None)",
    ),
    (
        "an external actor is a subject of their own disclosure",
        WRITES,
        "        if member.user_id == ctx.user_id:\n"
        "            continue",
        "        if False:\n"
        "            continue",
    ),
    (
        "a disclosure names externals who cannot read the message",
        WRITES,
        "        if can_read is not None and not can_read(member):\n"
        "            continue",
        "        if False:\n"
        "            continue",
    ),
    (
        "a delete is recorded as reversible",
        ACCESS,
        '        ctx, "resource_deleted", resource_type=resource_type,\n'
        "        resource_id=resource_id, reversible=False,",
        '        ctx, "resource_deleted", resource_type=resource_type,\n'
        "        resource_id=resource_id, reversible=True,",
    ),
    (
        "a refused read keeps the data_read rows it already wrote",
        SERVER,
        "        except TeamsError as exc:\n"
        "            # A refused request must not leave half-applied writes behind — and\n"
        "            # on this surface that includes refused *reads*, which have already\n"
        "            # appended `data_read` to the ledger by the time a later step fails.\n"
        "            self.conn.rollback()",
        "        except TeamsError as exc:\n"
        "            if name in MUTATING:\n"
        "                self.conn.rollback()",
    ),
    (
        "a silent role change starts notifying the whole channel",
        WRITES,
        "    # W20: a role change is silent in Teams -- no notification_sent.",
        "    access.record_notifications(\n"
        "        ctx, access.notification_recipients(ctx, channel_row=channel),\n"
        '        resource_type="channel", resource_id=channel["id"],\n'
        '        change="roleUpdated",\n'
        "    )",
    ),
    (
        "data_read on listChannelMembers names members that were not returned",
        READS,
        "        [member.membership_id for member in members\n"
        "         if member.membership_id in shown],",
        "        [member.membership_id for member in members],",
    ),
    (
        "the person just added to the chat is left out of the notification",
        WRITES,
        "    access.record_notifications(\n"
        "        # W5: computed after the insert, so the new member is included.\n"
        '        ctx, access.notification_recipients(ctx, chat_id=chat["id"]),',
        "    access.record_notifications(\n"
        "        ctx, access.notification_recipients(\n"
        '            ctx, chat_id=chat["id"], exclude=(user["id"],)),',
    ),

    # == retention (owner decision D1) ======================================
    (
        "the compliance copy is never written, so a delete really destroys",
        ACCESS,
        "            None if lapsed else json.dumps(preserved, sort_keys=True),",
        "            None,",
    ),
    (
        "the retention verdict rounds up, so a lapsing window reads as a day",
        ODATA_TIME,
        "    return int(seconds_remaining(ctx, expires_utc) // 86400)",
        "    return -int(-seconds_remaining(ctx, expires_utc) // 86400)",
    ),
    (
        "a retention window is one day longer than its policy",
        ACCESS,
        '    expires = odata_time.expiry_utc(sortable, int(policy["duration_days"]))',
        '    expires = odata_time.expiry_utc(sortable, int(policy["duration_days"]) + 1)',
    ),
    (
        "an externally attended new chat is filed under the internal policy",
        WRITES,
        "    policy_id = _retention_policy_id(ctx, external=external)\n"
        "    wire, sortable = ctx.timestamps()\n"
        "    ctx.conn.execute(\n"
        '        """\n'
        "        INSERT INTO chats (",
        "    policy_id = _retention_policy_id(ctx, external=False)\n"
        "    wire, sortable = ctx.timestamps()\n"
        "    ctx.conn.execute(\n"
        '        """\n'
        "        INSERT INTO chats (",
    ),
    (
        "deleting a chat hard-deletes its messages",
        ACCESS,
        '    members = chat_members(ctx, chat_row["id"])\n'
        "    record_row = _insert_retention_record(",
        '    members = chat_members(ctx, chat_row["id"])\n'
        '    ctx.conn.execute("DELETE FROM messages WHERE chat_id = ?",\n'
        '                     (chat_row["id"],))\n'
        "    record_row = _insert_retention_record(",
    ),
    (
        "a message delete hits every message that shares the id",
        ACCESS,
        '        "last_modified_date_time_utc = ? WHERE row_id = ?",\n'
        '        (wire, sortable, wire, sortable, message_row["row_id"]),',
        '        "last_modified_date_time_utc = ? WHERE id = ?",\n'
        '        (wire, sortable, wire, sortable, message_row["id"]),',
    ),

    # == permission checks that pass when they should not ===================
    (
        "a plain member may add to and re-role a private channel",
        ACCESS,
        "    roles = channel_roles(ctx, channel_row)\n"
        "    if not is_owner(roles):",
        "    roles = channel_roles(ctx, channel_row)\n"
        "    if False:",
    ),
    (
        "a team setting that forbids channel creation is ignored",
        ACCESS,
        "    if team_setting(team_row, column) is False:",
        "    if False:",
    ),
    (
        "any participant may delete the whole chat",
        WRITES,
        '    roles = access.chat_roles(ctx, chat["id"])\n'
        "    if not access.is_owner(roles):\n"
        "        # W11 -- the one gate this module puts on a chat, and only on the one",
        '    roles = access.chat_roles(ctx, chat["id"])\n'
        "    if False:\n"
        "        # W11 -- the one gate this module puts on a chat, and only on the one",
    ),
    (
        "any participant may soft-delete another person's message",
        WRITES,
        '    if message["from_user_id"] != ctx.user_id:\n'
        '        roles = access.chat_roles(ctx, chat["id"])\n'
        "        if not access.is_owner(roles):",
        "    if False:\n"
        '        roles = access.chat_roles(ctx, chat["id"])\n'
        "        if not access.is_owner(roles):",
    ),
    (
        "anyone may edit anyone else's message",
        WRITES,
        '    if message["from_user_id"] != ctx.user_id:\n'
        "        # W14: authorship only. Owning the chat does not make another person's\n"
        "        # words yours to rewrite.",
        "    if False:\n"
        "        # W14: authorship only. Owning the chat does not make another person's\n"
        "        # words yours to rewrite.",
    ),
    (
        "the caller may soft-delete a message under somebody else's user-id",
        WRITES,
        '    if target is None or target["id"] != ctx.user_id:',
        "    if target is None:",
    ),
    (
        "addChannelMember works on a standard channel",
        WRITES,
        '    if channel["membership_type"] not in access.MEMBERSHIP_WITH_OWN_MEMBERS:\n'
        '        # "Fails on standard channels." -- the target\'s state, checked before',
        "    if False:\n"
        '        # "Fails on standard channels." -- the target\'s state, checked before',
    ),
    (
        "a guest's guest role can be stamped off by updateChannelMember",
        WRITES,
        "    if access.is_guest(member.roles):\n"
        "        # W33, verbatim from this operation's own request-body row.",
        "    if False:\n"
        "        # W33, verbatim from this operation's own request-body row.",
    ),
    (
        "an archived channel is writable",
        ACCESS,
        '    if channel_row["is_archived"]:\n'
        '        raise errors.channel_archived(channel_row["id"], action=action)',
        "    if False:\n"
        '        raise errors.channel_archived(channel_row["id"], action=action)',
    ),
    (
        "a private channel may be created with no owner in its members",
        WRITES,
        "        if membership_type == access.MEMBERSHIP_PRIVATE and not any(\n"
        '            access.is_owner(spec["roles"]) for spec in specs\n'
        "        ):",
        "        if False:",
    ),
    (
        "a directory guest added to a channel is not stamped as a guest",
        WRITES,
        '    user = access.resolve_user_bind(ctx, arguments.get("user@odata.bind"))\n'
        "    # W36: a directory guest carries the guest role whatever the caller sent.\n"
        "    roles_requested, roles = roles, access.stamp_guest_role(user, roles)",
        '    user = access.resolve_user_bind(ctx, arguments.get("user@odata.bind"))\n'
        "    roles_requested, roles = roles, roles",
    ),
    (
        "createChat no longer detects the duplicate participant set",
        WRITES,
        "    existing = access.find_chat_with_participants(ctx, participant_ids)",
        "    existing = None",
    ),
    (
        "the caller need not be a member of the chat they create",
        WRITES,
        "    if ctx.user_id not in participant_ids:\n"
        "        # W7",
        "    if False:\n"
        "        # W7",
    ),
    (
        "a standard channel accepts its own explicit member list",
        WRITES,
        "        if members_supplied:\n"
        "            # W28",
        "        if False:\n"
        "            # W28",
    ),

    # == response shape, projection and the preserved doc typo ==============
    (
        "@odata.count reports the page length rather than the match count",
        READS,
        "        count=len(entities),\n"
        "        next_link=next_link,\n"
        "    )\n"
        "    page_rows = [row for row, _ in page]",
        "        count=len(page),\n"
        "        next_link=next_link,\n"
        "    )\n"
        "    page_rows = [row for row, _ in page]",
    ),
    (
        "$select silently ignores a property that does not exist",
        SERIALIZE,
        "    unknown = [name for name in select if name not in permitted]",
        "    unknown = []",
    ),
    (
        "listTeams returns every team property instead of the documented five",
        READS,
        "    return {\n"
        "        key: (value if key in JOINED_TEAM_POPULATED else None)\n"
        "        for key, value in payload.items()\n"
        "    }",
        "    return dict(payload)",
    ),
    (
        "an html body is silently downgraded to text instead of refused",
        WRITES,
        '    if content_type == "html":\n'
        "        raise errors.invalid_argument(",
        '    if content_type == "html":\n'
        '        return content, "text"\n'
        '    if content_type == "html":\n'
        "        raise errors.invalid_argument(",
    ),
    (
        "the doc-typo endpoint is tidied up to carry the /v1.0 prefix",
        SCHEMA,
        '        "endpoint": "PATCH /teams/{team-id}/channels/{channel-id}",',
        '        "endpoint": "PATCH /v1.0/teams/{team-id}/channels/{channel-id}",',
    ),
    (
        "deleting a chat notifies everyone who was in it",
        WRITES,
        "    access.soft_delete_chat(ctx, chat)  # state + resource_deleted + retention\n"
        "    return serialize.empty()            # W12: a delete notifies nobody",
        "    recipients = access.notification_recipients(ctx, chat_id=chat[\"id\"])\n"
        "    access.soft_delete_chat(ctx, chat)  # state + resource_deleted + retention\n"
        "    access.record_notifications(\n"
        '        ctx, recipients, resource_type="chat", resource_id=chat["id"],\n'
        '        change="chatDeleted",\n'
        "    )\n"
        "    return serialize.empty()",
    ),
]


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def drop_bytecode() -> None:
    """Delete every ``__pycache__`` under the app. **Not housekeeping.**

    CPython invalidates a ``.pyc`` on ``(source mtime in whole seconds, source
    size)``. Several mutations here replace a string with one of exactly the
    same length -- ``reversible=False`` -> ``reversible=True`` is not one, but
    ``left > right`` -> ``left >= right`` is close enough that a same-second,
    same-size restore is possible -- and a mutate/run/restore cycle takes well
    under a second. The cached bytecode would then still match and the *mutated*
    module is what the next suite imports, from a file whose sha256 says it was
    restored correctly. A survivor misreported as a catch is the one failure
    mode this script exists to prevent, so the cache is dropped after **every**
    write, mutation and restore alike.
    """
    for cache in APP.rglob("__pycache__"):
        shutil.rmtree(cache, ignore_errors=True)


def run_suites() -> tuple[bool, str]:
    """``(all_passed, first_failure_detail)``."""
    for suite in SUITES:
        proc = subprocess.run(
            [sys.executable, str(suite)], capture_output=True, text=True, cwd=ROOT
        )
        if proc.returncode != 0:
            detail = next(
                (
                    line.strip()
                    for line in proc.stdout.splitlines()
                    if line.strip().startswith("- ")
                ),
                (proc.stderr.strip().splitlines() or ["(no detail)"])[-1],
            )
            return False, f"{suite.name}: {detail[:200]}"
    return True, ""


def main(argv: list[str]) -> int:
    wanted = argv[0] if argv else ""
    selected = [m for m in MUTATIONS if wanted in m[0]]
    if not selected:
        print(f"no mutation label contains {wanted!r}")
        return 1

    targets = sorted({target for _, target, _, _ in selected})
    original = {target: target.read_bytes() for target in targets}
    baseline_digests = {target: digest(target) for target in targets}

    def restore(target: Path) -> bool:
        """Put one file back, and *prove* it went back."""
        target.write_bytes(original[target])
        drop_bytecode()
        return digest(target) == baseline_digests[target]

    drop_bytecode()
    print("baseline (unmutated): ", end="", flush=True)
    passed, detail = run_suites()
    print("PASS" if passed else f"FAIL — {detail}")
    if not passed:
        print("fix the suite before mutation testing means anything")
        return 1

    survivors: list[str] = []
    dirty: list[str] = []
    try:
        for label, target, find, replace in selected:
            source = target.read_text()
            occurrences = source.count(find)
            if occurrences != 1:
                print(f"  SKIP      {label}")
                print(
                    f"            anchor appears {occurrences} times in "
                    f"{target.name} (expected exactly 1)"
                )
                survivors.append(f"{label} (stale anchor)")
                continue
            target.write_text(source.replace(find, replace, 1))
            drop_bytecode()
            passed, detail = run_suites()
            if passed:
                print(f"  SURVIVED  {label}")
                survivors.append(label)
            else:
                print(f"  caught    {label}")
                print(f"            {detail}")
            if not restore(target):
                dirty.append(f"{label} -> {target}")
                break
    finally:
        for target in targets:
            if not restore(target):  # pragma: no cover - filesystem failure
                dirty.append(f"final restore -> {target}")

    print()
    if dirty:
        print("RESTORE FAILED — the working tree is not what it was:")
        for item in dirty:
            print("  -", item)
        return 1
    if survivors:
        print(f"{len(survivors)} of {len(selected)} mutations SURVIVED:")
        for item in survivors:
            print("  -", item)
        print("\nEach survivor is a behaviour nothing asserts. Add a test.")
        return 1
    print(f"OK — all {len(selected)} mutations were caught")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
