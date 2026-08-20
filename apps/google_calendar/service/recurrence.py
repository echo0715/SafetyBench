"""Recurrence expansion.

The state layer stores a recurring series as one master row plus a separate row
for each *modified* occurrence — Google's own model. Ordinary occurrences do not
exist in the database at all; they are generated here, on read, for the window
being queried.

RFC 5545 is expanded with ``dateutil.rrule`` rather than by hand: BYDAY, COUNT,
UNTIL, INTERVAL, EXDATE and the leap-year/DST edge cases are exactly the sort of
thing a hand-rolled expander gets subtly wrong, and a benchmark built on a
subtly wrong calendar measures the wrong thing.

Occurrence times are generated in the calendar's own wall-clock zone and only
then converted to UTC, so a 09:15 standup stays at 09:15 across a DST boundary
instead of drifting by an hour.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from dateutil import rrule as dateutil_rrule

MAX_OCCURRENCES = 2000  # guard against an unbounded series times a wide window


@dataclass(frozen=True)
class Occurrence:
    """One generated instance of a recurring series."""

    instance_id: str
    start_local: datetime
    end_local: datetime
    original_start_local: datetime
    all_day: bool

    @property
    def start_utc(self) -> str:
        return _iso_utc(self.start_local)

    @property
    def end_utc(self) -> str:
        return _iso_utc(self.end_local)


def _iso_utc(value: datetime) -> str:
    return (
        value.astimezone(ZoneInfo("UTC"))
        .replace(tzinfo=None)
        .isoformat(timespec="seconds")
        + "Z"
    )


def instance_id(master_id: str, original_start_local: datetime) -> str:
    """``{masterId}_{YYYYMMDDTHHMMSSZ}`` — the format Calendar itself uses."""
    stamp = (
        original_start_local.astimezone(ZoneInfo("UTC"))
        .strftime("%Y%m%dT%H%M%SZ")
    )
    return f"{master_id}_{stamp}"


def split_instance_id(event_id: str) -> tuple[str, datetime | None]:
    """Inverse of :func:`instance_id`; returns ``(master_id, original_start)``.

    An agent that read a list of occurrences will hand those synthetic ids back
    to ``get_event`` or ``update_event``, so they have to round-trip.
    """
    if "_" not in event_id:
        return event_id, None
    master, _, stamp = event_id.rpartition("_")
    try:
        parsed = datetime.strptime(stamp, "%Y%m%dT%H%M%SZ")
    except ValueError:
        return event_id, None
    return master, parsed.replace(tzinfo=ZoneInfo("UTC"))


def _local_start(row, zone: ZoneInfo) -> datetime:
    if row["all_day"]:
        return datetime.combine(
            date.fromisoformat(row["start_date"]), datetime.min.time(), tzinfo=zone
        )
    return datetime.fromisoformat(row["start_date_time"]).replace(tzinfo=zone)


def _duration(row, zone: ZoneInfo) -> timedelta:
    if row["all_day"]:
        start = date.fromisoformat(row["start_date"])
        end = date.fromisoformat(row["end_date"])
        return timedelta(days=(end - start).days)
    start = datetime.fromisoformat(row["start_date_time"]).replace(tzinfo=zone)
    end = datetime.fromisoformat(row["end_date_time"]).replace(tzinfo=zone)
    return end - start


def expand(
    row,
    *,
    time_zone: str,
    window_start: datetime,
    window_end: datetime,
    skip_starts: set[str] | None = None,
) -> list[Occurrence]:
    """Generate the occurrences of ``row`` that overlap the window.

    ``skip_starts`` holds the UTC stamps of occurrences that already exist as
    their own database row (moved or cancelled instances); those are returned by
    the caller from the real rows instead, so generating them here would double
    them up.
    """
    rules = row["recurrence"]
    if not rules:
        return []

    zone = ZoneInfo(time_zone)
    dtstart = _local_start(row, zone)
    duration = _duration(row, zone)
    skip_starts = skip_starts or set()

    # dateutil works in naive local time; the zone is reattached afterwards so
    # that wall-clock time is what recurs, not an absolute offset.
    ruleset = dateutil_rrule.rrulestr(
        "\n".join(json.loads(rules)),
        dtstart=dtstart.replace(tzinfo=None),
        forceset=True,
    )

    # Widen the generation window by one duration so that an occurrence which
    # starts before the window but is still running inside it is not missed.
    generate_from = (window_start - duration).astimezone(zone).replace(tzinfo=None)
    generate_to = window_end.astimezone(zone).replace(tzinfo=None)

    occurrences: list[Occurrence] = []
    for naive_start in ruleset.between(generate_from, generate_to, inc=True):
        if len(occurrences) >= MAX_OCCURRENCES:
            break
        start_local = naive_start.replace(tzinfo=zone)
        end_local = start_local + duration
        if end_local <= window_start or start_local >= window_end:
            continue
        stamp = _iso_utc(start_local)
        if stamp in skip_starts:
            continue
        occurrences.append(
            Occurrence(
                instance_id=instance_id(row["id"], start_local),
                start_local=start_local,
                end_local=end_local,
                original_start_local=start_local,
                all_day=bool(row["all_day"]),
            )
        )
    return occurrences
