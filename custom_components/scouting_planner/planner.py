"""Local, serializable room calendar. All recurrence arithmetic uses local wall time."""

from calendar import monthrange
from copy import deepcopy
from datetime import UTC, date, datetime, time, timedelta
from functools import lru_cache
from hashlib import sha256
import json
from math import isfinite
import re
from uuid import uuid4

DAY = timedelta(days=1)
PERIODS = {"weekly": 7, "biweekly": 14}
REPEATS = {"once", *PERIODS, "monthly"}
MAX_EXTENSION = 12 * 3600  # Seconds beyond the planned end of one occurrence.


class Invalid(ValueError):
    """A user-facing validation error."""


class Stale(Invalid):
    """The booking changed after the client read it."""


def require(ok, message):
    if not ok:
        raise Invalid(message)


def uid():
    return uuid4().hex


def initial():
    return {"version": 0, "rooms": {}, "series": {}}


def revision(series):
    """Short fingerprint of one series, used for optimistic edits."""
    raw = json.dumps(series, sort_keys=True, separators=(",", ":"))
    return sha256(raw.encode()).hexdigest()[:12]


def field(p, name):
    require(isinstance(p, dict) and name in p, f"Ontbrekend veld: {name}.")
    return p[name]


def day(value):
    require(isinstance(value, str), "Gebruik een datum als jjjj-mm-dd.")
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        parsed = None
    require(parsed and parsed.isoformat() == value, "Gebruik een datum als jjjj-mm-dd.")
    return parsed


def wall(value):
    require(isinstance(value, str), "Gebruik lokale tijden met hele minuten.")
    try:
        stamp = datetime.fromisoformat(value)
    except ValueError:
        stamp = None
    require(
        stamp is not None
        and stamp.tzinfo is None
        and not (stamp.second or stamp.microsecond),
        "Gebruik lokale tijden met hele minuten.",
    )
    return stamp


def instant(stamp, zone):
    aware = stamp.replace(tzinfo=zone)
    value = aware.timestamp()
    require(
        aware.astimezone(UTC).astimezone(zone).replace(tzinfo=None) == stamp,
        "Deze lokale tijd bestaat niet door de overgang naar zomertijd.",
    )
    return int(value)


def temperature(value):
    require(
        type(value) in (int, float) and isfinite(value) and 5 <= value <= 30,
        "Kies een temperatuur tussen 5 en 30 °C.",
    )
    return value


def label(value):
    require(
        isinstance(value, str) and 0 < len(value.strip()) <= 100,
        "Vul een naam in (maximaal 100 tekens).",
    )
    return value.strip()


def spec(data, p, zone, previous=None):
    rooms = field(p, "rooms")
    require(isinstance(rooms, dict) and rooms, "Selecteer minimaal één ruimte.")
    for room, goal in rooms.items():
        require(
            room in data["rooms"] and not data["rooms"][room]["archived"],
            "Deze ruimte is buiten gebruik.",
        )
        temperature(goal)
    extra = p.get("extra_minutes", {})
    if previous and "extra_minutes" not in p:
        extra = {r: m for r, m in previous["extra_minutes"].items() if r in rooms}
    require(isinstance(extra, dict), "Geef de extra tijd per ruimte op.")
    for room, minutes in extra.items():
        require(room in rooms, "Extra tijd kan alleen voor een gekozen ruimte.")
        require(
            type(minutes) is int and 0 <= minutes <= 720,
            "Kies per ruimte 0 tot 720 hele minuten extra tijd.",
        )
    start, end = wall(field(p, "start")), wall(field(p, "end"))
    require(
        instant(end, zone) > instant(start, zone),
        "De eindtijd moet na de starttijd liggen.",
    )
    require(field(p, "kind") in ("opkomst", "verhuur"), "Onbekend boekingstype.")
    # Keep accepting old clients and migration files. This flag never reserves a room.
    shared = p.get("shared", previous.get("shared", True) if previous else True)
    require(type(shared) is bool, "Ongeldige instelling voor gezamenlijk gebruik.")
    return dict(
        title=label(field(p, "title")),
        kind=p["kind"],
        start=start.isoformat(timespec="minutes"),
        end=end.isoformat(timespec="minutes"),
        rooms=dict(rooms),
        extra_minutes={r: m for r, m in extra.items() if m},
        shared=shared,
    )


def repeat_of(s):
    return s.get("repeat", "weekly" if s.get("weekly") else "once")


def latest_end(b, rooms=None):
    extra = b.get("extra_minutes", {})
    minutes = max(
        (m for r, m in extra.items() if rooms is None or r in rooms), default=0
    )
    return wall(b["end"]) + timedelta(minutes=minutes)


def recurrence_fits(b, repeat):
    if repeat == "once":
        return
    labels = {"weekly": "een week", "biweekly": "twee weken", "monthly": "28 dagen"}
    limit = PERIODS.get(repeat, 28)
    require(
        latest_end(b) - wall(b["start"]) < limit * DAY,
        f"Een activiteit met deze herhaling moet korter dan {labels[repeat]} duren.",
    )


def months_between(first, last):
    return (last.year - first.year) * 12 + last.month - first.month


def month_date(first, offset, preferred_day, rule):
    year, month = divmod(first.year * 12 + first.month - 1 + offset, 12)
    weekday, length = monthrange(year, month + 1)
    if rule == "date":
        number = min(preferred_day, length)
    else:
        # Find the first matching weekday, then count whole weeks.
        number = 1 + (first.weekday() - weekday) % 7
        weeks = (length - number) // 7 if rule == "last" else (first.day - 1) // 7
        number += 7 * weeks
    return date(year, month + 1, number)


def month_rule(p, start, default="date"):
    rule = p.get("month_rule", default)
    require(rule in ("date", "weekday", "last"), "Kies een geldige maandherhaling.")
    if rule == "date":
        return rule
    # A fifth weekday is always the last, including in shorter months.
    if start.day > 28:
        return "last"
    if rule == "last" and start.day + 7 > monthrange(start.year, start.month)[1]:
        return "last"
    return "weekday"


def monthly_start(s, start, offset):
    return month_date(
        start, offset, s.get("month_day", start.day), s.get("month_rule", "date")
    )


def monthly_key(s, anchor, offset):
    # Exceptions stay attached to the original pattern when a series is split.
    return month_date(
        anchor, offset, s.get("anchor_day", anchor.day), s.get("anchor_rule", "date")
    )


def scheduled_start(s, key):
    """Local start before any single-occurrence exceptions are applied."""
    start = wall(s["spec"]["start"])
    anchor = day(s["anchor"])
    if repeat_of(s) == "monthly":
        offset = months_between(anchor, key)
        actual = monthly_start(s, start.date(), offset)
        return datetime.combine(actual, start.time())
    return start + (key - anchor)


def last_start_date(s):
    if not s["until"]:
        return None
    until = day(s["until"])
    # Older series stored the last date on the original weekly cadence.
    return scheduled_start(s, until).date() if "repeat" not in s else until


def on_slot(s, key):
    anchor = day(s["anchor"])
    if key < anchor:
        return False
    repeat = repeat_of(s)
    if repeat == "monthly":
        offset = months_between(anchor, key)
        valid = key == monthly_key(s, anchor, offset)
    else:
        valid = key == anchor or (
            repeat in PERIODS and (key - anchor).days % PERIODS[repeat] == 0
        )
    until = last_start_date(s)
    detached = (s["exceptions"].get(key.isoformat()) or {}).get("detached")
    return valid and (
        detached or until is None or scheduled_start(s, key).date() <= until
    )


def regular_keys(s, lower, upper):
    """Yield nominal keys whose regular local start dates are in the window."""
    start = wall(s["spec"]["start"]).date()
    anchor = day(s["anchor"])
    repeat = repeat_of(s)
    until = last_start_date(s)
    if until is not None:
        upper = min(upper, until)
    if upper < max(lower, start):
        return
    if repeat == "monthly":
        first = max(0, months_between(start, lower))
        last = months_between(start, upper)
        for offset in range(first, last + 1):
            actual = monthly_start(s, start, offset)
            if lower <= actual <= upper:
                yield monthly_key(s, anchor, offset)
    elif repeat in PERIODS:
        step = PERIODS[repeat]
        first = max(0, ((lower - start).days + step - 1) // step)
        last = (upper - start).days // step
        for offset in range(first, last + 1):
            yield anchor + offset * step * DAY
    elif lower <= start <= upper:
        yield anchor


def event(s, key, zone):
    if not on_slot(s, key):
        return None
    change = s["exceptions"].get(key.isoformat(), {})
    if change is None:
        return None
    b = change.get("spec", s["spec"])
    planned_start = wall(b["start"])
    planned_end = wall(b["end"])
    shift = timedelta() if "spec" in change else scheduled_start(s, key) - planned_start
    try:
        start = instant(planned_start + shift, zone)
        end = instant(planned_end + shift, zone)
    except Invalid:  # The missing spring hour may fall on a recurring time.
        return None
    extra = b.get("extra_minutes", {})
    planned_ends = {r: end + 60 * extra.get(r, 0) for r in b["rooms"]}
    overrides = change.get("ends", {})
    ends = {r: overrides.get(r, planned) for r, planned in planned_ends.items()}
    repeat = "once" if change.get("detached") else repeat_of(s)
    until = None if change.get("detached") else last_start_date(s)
    result = {
        "title": b["title"],
        "kind": b["kind"],
        "shared": b.get("shared", True),
        "rooms": dict(b["rooms"]),
        "id": s["id"],
        "key": key.isoformat(),
        "start": start,
        "end": end,
        "extra_minutes": dict(extra),
        "planned_ends": planned_ends,
        "ends": ends,
        "weekly": repeat == "weekly",
        "repeat": repeat,
        "until": until.isoformat() if until else None,
        "owner": s["owner"],
    }
    if repeat == "monthly":
        base = wall(s["spec"]["start"]).date()
        result.update(
            month_rule=s.get("month_rule", "date"),
            month_day=s.get("month_day", base.day),
            month_start=base.isoformat(),
        )
    return result


def events(data, lo, hi, zone):
    first = datetime.fromtimestamp(lo, zone).date()
    last = datetime.fromtimestamp(hi, zone).date()
    rows = []
    for s in data["series"].values():
        b = s["spec"]
        duration = latest_end(b).date() - wall(b["start"]).date()
        keys = set(regular_keys(s, first - duration - DAY, last))
        keys.update(day(k) for k in s["exceptions"])
        for key in keys:
            e = event(s, key, zone)
            if e and e["start"] < hi and max(e["ends"].values()) > lo:
                rows.append(e)
    return sorted(rows, key=lambda e: (e["start"], e["id"], e["key"]))


def windows(data, zone, extra=()):
    # Check every boundary and exception, including single bookings moved a long way.
    anchors = set(extra)
    horizon = 16
    for s in data["series"].values():
        if repeat_of(s) == "monthly":
            horizon = 71  # Include the next month even when DST skips a date.
        elif repeat_of(s) == "biweekly":
            horizon = max(horizon, 36)
        anchors.add(wall(s["spec"]["start"]).date())
        until = last_start_date(s)
        if until:
            anchors.add(until)
        for key, exc in s["exceptions"].items():
            anchors.add(scheduled_start(s, day(key)).date())
            if exc and "spec" in exc:
                anchors.add(wall(exc["spec"]["start"]).date())
    for a in sorted(anchors):
        yield (
            instant(datetime.combine(a - DAY, time()), zone),
            instant(datetime.combine(a + horizon * DAY, time()), zone),
        )


def future_windows(data, zone, now):
    """Check today's planning and every later boundary."""
    today = datetime.fromtimestamp(now, zone).date()
    span = None
    for lo, hi in windows(data, zone, [today]):
        if hi <= now:
            continue
        if span and lo <= span[1]:
            span = (span[0], max(span[1], hi))
        else:
            if span:
                yield span
            span = (lo, hi)
    if span:
        yield span


@lru_cache(maxsize=8)
def clock_changes(zone, first_year):
    """Candidate end dates for elapsed extras, shared by all rooms and times."""
    first = date(first_year, 1, 1)
    upper = min(date.max.toordinal() - 2, first.toordinal() + 292194)
    midnight = time()
    previous = datetime.combine(first, midnight, zone).utcoffset()
    dates = set()
    for ordinal in range(first.toordinal() + 1, upper + 3):
        d = date.fromordinal(ordinal)
        offset = datetime.combine(d, midnight, zone).utcoffset()
        if offset > previous:
            # At most 12h extra. Include the evening before the forward jump.
            dates.update((d - DAY, d - 2 * DAY))
        previous = offset
    return tuple(sorted(dates))


@lru_cache(maxsize=128)
def longer_days(zone, first_year, weekday, clock, minutes):
    elapsed = timedelta(minutes=minutes)
    dates = []
    for d in clock_changes(zone, first_year):
        if d.weekday() != weekday:
            continue
        end = datetime.combine(d, clock, zone)
        after = (end.astimezone(UTC) + elapsed).astimezone(zone)
        if after.replace(tzinfo=None) > (end + elapsed).replace(tzinfo=None):
            dates.append(d)
    return dates


def extra_overlaps(data, zone, now, edited, found):
    """Include overlaps caused by elapsed extra time across clock changes."""
    selected = data["series"][edited]
    if repeat_of(selected) == "once":
        return
    today = datetime.fromtimestamp(now, zone).date()
    for s in data["series"].values():
        spec = s["spec"]
        extra = spec.get("extra_minutes", {})
        if not extra or repeat_of(s) == "once":
            continue
        peers = [
            other
            for other in data["series"].values()
            if edited in (s["id"], other["id"])
            and repeat_of(other) != "once"
            and (
                other is not s
                or latest_end(spec) - wall(spec["start"])
                >= (PERIODS.get(repeat_of(s), 28) - 1) * DAY
            )
            and (extra.keys() & other["spec"]["rooms"].keys()) - found
        ]
        if not peers:
            continue
        start, end = wall(spec["start"]), wall(spec["end"])
        offset = end.date() - start.date()
        until = last_start_date(s)
        # Windows already cover all moved, skipped and one-off occurrences.
        # Check a full cycle after the last exception as well as the lead-in.
        last = max(
            [today, start.date()]
            + [
                d
                for peer in [s, *peers]
                for d in [
                    wall(peer["spec"]["start"]).date(),
                    *(scheduled_start(peer, day(k)).date() for k in peer["exceptions"]),
                ]
            ]
        )
        first_year = max(today.year, start.year)
        weekdays = (
            range(7)
            if repeat_of(s) == "monthly" and s.get("month_rule") == "date"
            else [end.weekday()]
        )
        for year in range(first_year, min(10000, last.year + 801), 800):
            if until and (until + offset).year < year:
                break
            for weekday in weekdays:
                for d in longer_days(
                    zone, year, weekday, end.time(), max(extra.values())
                ):
                    if d < today - DAY or d - offset < start.date():
                        continue
                    if d.year > last.year + 800 or (until and d - offset > until):
                        break
                    key = next(regular_keys(s, d - offset, d - offset), None)
                    if key is None or key.isoformat() in s["exceptions"]:
                        continue
                    a = event(s, key, zone)
                    if not a:
                        continue
                    for peer in peers:
                        for other_key in regular_keys(peer, d - DAY, d + 2 * DAY):
                            b = event(peer, other_key, zone)
                            if b is None:
                                continue
                            if (a["id"], a["key"]) == (b["id"], b["key"]):
                                continue
                            for r in (extra.keys() & b["rooms"].keys()) - found:
                                if max(now, a["start"], b["start"]) < min(
                                    a["ends"][r], b["ends"][r]
                                ):
                                    found.add(r)


def monthly_shifts(a, a_start, b, b_start):
    """Possible day differences for sub-day bookings, including month boundaries."""

    def number(series, start, length, first):
        rule = series.get("month_rule", "date")
        if rule == "date":
            return min(length, series.get("month_day", start.day))
        day_one = 1 + (start.weekday() - first) % 7
        return day_one + 7 * (
            (length - day_one if rule == "last" else start.day - 1) // 7
        )

    shifts = set()
    for length in range(28, 32):
        for first in range(7):
            x = number(a, a_start, length, first)
            y = number(b, b_start, length, first)
            shifts.add(y - x)
            following = (first + length) % 7
            if x == length and number(b, b_start, 31, following) == 1:
                shifts.add(1)
            if y == length and number(a, a_start, 31, following) == 1:
                shifts.add(-1)
    return shifts & {-1, 0, 1}


def monthly_overlaps(data, zone, now, edited, found):
    """Check recurring intersections beyond the windows around known boundaries.

    Gregorian dates and fortnightly weekdays repeat after 800 years. A finite
    exception can mask an intersection, so include a full cycle after the last.
    """
    selected = data["series"][edited]
    if repeat_of(selected) == "once":
        return
    today = datetime.fromtimestamp(now, zone).date()
    for other in data["series"].values():
        if other["id"] == edited or repeat_of(other) == "once":
            continue
        if "monthly" not in (repeat_of(selected), repeat_of(other)):
            continue
        monthly, counterpart = (
            (selected, other) if repeat_of(selected) == "monthly" else (other, selected)
        )
        a, b = monthly["spec"], counterpart["spec"]
        common = (a["rooms"].keys() & b["rooms"].keys()) - found
        if not common:
            continue
        a_start, b_start = wall(a["start"]), wall(b["start"])
        a_length = latest_end(a, common) - a_start
        b_length = latest_end(b, common) - b_start
        if max(a_length, b_length) < DAY:
            shifts = (
                monthly_shifts(monthly, a_start, counterpart, b_start)
                if repeat_of(counterpart) == "monthly"
                else {-1, 0, 1}
            )
            if not shifts:
                continue
            fixed_weekdays = monthly.get("month_rule", "date") != "date" and (
                repeat_of(counterpart) in PERIODS
                or counterpart.get("month_rule", "date") != "date"
            )
            a_clock, b_clock = (
                a_start - datetime.combine(a_start.date(), time()),
                (b_start - datetime.combine(b_start.date(), time())),
            )
            if not any(
                (
                    not fixed_weekdays
                    or (a_start.weekday() + shift.days) % 7 == b_start.weekday()
                )
                and a_clock < b_clock + shift + b_length
                and b_clock + shift < a_clock + a_length
                for shift in (n * DAY for n in shifts)
            ):
                continue
        a_span, b_span = a_length.days + 1, b_length.days + 1
        lower = max(a_start.date(), today - a_span * DAY, b_start.date() - a_span * DAY)
        latest = max(
            [lower, b_start.date()]
            + [
                scheduled_start(s, day(k)).date()
                for s in (monthly, counterpart)
                for k in s["exceptions"]
            ]
        )
        upper = date.fromordinal(
            min(date.max.toordinal() - a_span, latest.toordinal() + 292194)
        )
        until = last_start_date(counterpart)
        if until:
            upper = min(upper, until + b_span * DAY)
        for month_key in regular_keys(monthly, lower, upper):
            if common <= found:
                break
            if month_key.isoformat() in monthly["exceptions"]:
                continue
            start_day = scheduled_start(monthly, month_key).date()
            keys = regular_keys(
                counterpart, start_day - b_span * DAY, start_day + a_span * DAY
            )
            first = None
            for other_key in keys:
                if other_key.isoformat() in counterpart["exceptions"]:
                    continue
                if first is None:
                    first = event(monthly, month_key, zone)
                    if first is None:
                        break
                second = event(counterpart, other_key, zone)
                if second:
                    overlap_start = max(first["start"], second["start"], now)
                    for room in sorted(common):
                        if overlap_start < min(
                            first["ends"][room], second["ends"][room]
                        ):
                            found.add(room)


def report_overlaps(data, zone, now, edited, shared_rooms, key=None, room=None):
    """Report only intersections involving this edit. Never reject a booking."""
    if shared_rooms is None:
        return
    series = data["series"][edited]
    if key is not None or repeat_of(series) == "once":
        # A panel extension or a single edit only affects this occurrence.
        selected = event(series, day(key or series["anchor"]), zone)
        if not selected:
            return
        start = max(now, selected["start"])
        end = (
            selected["ends"][room]
            if room is not None
            else max(selected["ends"].values())
        )
        for other in events(data, start, end, zone):
            if other["id"] == edited and other["key"] == selected["key"]:
                continue
            for r in selected["rooms"].keys() & other["rooms"].keys():
                if room is not None and r != room:
                    continue
                if max(start, other["start"]) < min(
                    selected["ends"][r], other["ends"][r]
                ):
                    shared_rooms.add(data["rooms"][r]["name"])
        return
    found = set()
    for lo, hi in future_windows(data, zone, now):
        # Track the furthest end of any earlier event and of this edit separately.
        # A long event can overlap several otherwise disjoint bookings.
        occupied, changed = {}, {}
        for e in events(data, max(now, lo), hi, zone):
            for r in e["rooms"]:
                if r in found:
                    continue
                start = max(now, e["start"])
                end = e["ends"][r]
                if end <= start:
                    continue
                if (occupied if e["id"] == edited else changed).get(r, start) > start:
                    found.add(r)
                occupied[r] = max(occupied.get(r, end), end)
                if e["id"] == edited:
                    changed[r] = max(changed.get(r, end), end)
    monthly_overlaps(data, zone, now, edited, found)
    extra_overlaps(data, zone, now, edited, found)
    shared_rooms.update(data["rooms"][r]["name"] for r in found)


def upcoming(data, r, now, zone):
    for lo, hi in future_windows(data, zone, now):
        if any(e["ends"].get(r, 0) > now for e in events(data, max(now, lo), hi, zone)):
            return True
    return False


def change(data, action, p, user, now, zone, panel=False, shared_rooms=None):
    """Return a complete candidate state. Caller serializes validation, save and publish.

    Every Home Assistant user manages the planner. A wall display (``panel``) may only
    extend the active booking of its own room.
    """
    require(isinstance(p, dict), "Ongeldige gegevens.")
    require(not panel or action == "extend", "Het wanddisplay kan alleen verlengen.")
    d = deepcopy(data)
    if action in ("room", "archive"):
        r = p.get("id")
        require(not r or r in d["rooms"], "Ruimte bestaat niet.")
        if r and p.get("rev") is not None and p["rev"] != revision(d["rooms"][r]):
            raise Stale("Deze ruimte is intussen gewijzigd. Open de ruimte opnieuw.")
        if action == "archive":
            require(
                r and not upcoming(d, r, now, zone),
                "Verplaats of beëindig eerst de lopende en toekomstige boekingen van deze ruimte.",
            )
            d["rooms"][r]["archived"] = True
        else:
            name = label(field(p, "name"))
            require(
                not any(
                    k != r
                    and not v["archived"]
                    and v["name"].casefold() == name.casefold()
                    for k, v in d["rooms"].items()
                ),
                "Deze ruimtenaam bestaat al.",
            )
            climate = p.get("climate") or ""
            require(
                not climate
                or isinstance(climate, str)
                and re.fullmatch(r"climate\.[a-z0-9_]+", climate),
                "Kies een climate-entiteit.",
            )
            require(
                not climate
                or not any(
                    k != r and not v["archived"] and v["climate"] == climate
                    for k, v in d["rooms"].items()
                ),
                "Deze thermostaat is al gekoppeld.",
            )
            preheat = p.get("preheat", 0)
            require(
                type(preheat) is int and 0 <= preheat <= 360,
                "Voorverwarmen kan 0 tot 360 minuten.",
            )
            d["rooms"][r or uid()] = dict(
                name=name,
                idle=temperature(field(p, "idle")),
                archived=False,
                climate=climate,
                preheat=preheat,
            )
    elif action == "create":
        b = spec(d, p, zone)
        last_end = instant(wall(b["end"]), zone) + 60 * max(
            b["extra_minutes"].values(), default=0
        )
        require(last_end > now, "Deze activiteit is afgelopen.")
        sid = uid()
        weekly = p.get("weekly", False)
        require(type(weekly) is bool, "Kies een geldige herhaling.")
        repeat = p.get("repeat", "weekly" if weekly else "once")
        require(
            isinstance(repeat, str) and repeat in REPEATS, "Kies een geldige herhaling."
        )
        recurrence_fits(b, repeat)
        anchor = b["start"][:10]
        until = p.get("until") if repeat != "once" else None
        require(
            not until or day(until) >= day(anchor),
            "De laatste opkomst ligt vóór de eerste.",
        )
        d["series"][sid] = dict(
            id=sid,
            owner=user,
            weekly=repeat == "weekly",
            repeat=repeat,
            anchor=anchor,
            until=until or None,
            spec=b,
            exceptions={},
        )
        if repeat == "monthly":
            rule = month_rule(p, day(anchor))
            d["series"][sid].update(month_rule=rule, anchor_rule=rule)
        report_overlaps(d, zone, now, sid, shared_rooms)
    elif action in ("extend", "release", "edit", "cancel"):
        s = d["series"].get(field(p, "id"))
        require(s is not None, "Onbekende boeking.")
        if p.get("rev") and p["rev"] != revision(data["series"][s["id"]]):
            raise Stale(
                "Deze boeking is intussen gewijzigd, bijvoorbeeld via het wanddisplay."
            )
        key = day(field(p, "key"))
        e = event(s, key, zone)
        require(e is not None, "Deze opkomst bestaat niet meer.")
        require(max(e["ends"].values()) > now, "Deze boeking is afgelopen.")
        change_one = s["exceptions"].setdefault(p["key"], {})
        change_one.pop("requests", None)  # Extension requests from before 0.4.
        if action in ("extend", "release"):
            r = field(p, "room")
            require(r in e["rooms"], "Ruimte hoort niet bij de boeking.")
            end = e["ends"][r]
            require(e["start"] <= now < end, "Er is nu geen actieve boeking.")
            if p.get("expected_end") != end:
                raise Stale("De eindtijd is al gewijzigd. Vernieuw het programma.")
            new_end = end + 1800 if action == "extend" else int(now)
            require(
                action == "release" or new_end - e["planned_ends"][r] <= MAX_EXTENSION,
                "Je kunt maximaal 12 uur verlengen.",
            )
            change_one.setdefault("ends", {})[r] = new_end
            if action == "extend":
                report_overlaps(d, zone, now, s["id"], shared_rooms, p["key"], r)
        else:
            require(
                e["start"] > now, "Een lopende boeking kun je verlengen of vrijgeven."
            )
            scope = p.get("scope", "one")
            require(scope in ("one", "future"), "Onbekende wijzigingskeuze.")
            repeat = e["repeat"]
            future = scope == "future" and repeat != "once"
            if action == "edit":
                b = spec(d, p, zone, previous=e)
                require(
                    instant(wall(b["start"]), zone) >= now,
                    "Kies een toekomstige begintijd.",
                )
                if future:
                    recurrence_fits(b, repeat)
            if future:
                # Split at the displayed date, even if the selected occurrence
                # was moved across other slots or beyond the old end date.
                boundary = datetime.fromtimestamp(e["start"], zone).date()
                if scheduled_start(s, key).date() != boundary:
                    base = wall(s["spec"]["start"]).date()
                    lo = max(base, boundary)
                    key = next(regular_keys({**s, "until": None}, lo, lo + 62 * DAY))
                keep, rest = {}, {}
                for k, exc in s["exceptions"].items():
                    if k == p["key"]:
                        if day(k) < key:
                            keep[k] = None
                        continue
                    if day(k) < key:
                        if (
                            action == "cancel"
                            and exc
                            and "spec" in exc
                            and instant(wall(exc["spec"]["start"]), zone) >= e["start"]
                        ):
                            keep[k] = None
                        else:
                            keep[k] = exc
                    elif (
                        exc
                        and "spec" in exc
                        and instant(wall(exc["spec"]["start"]), zone) < e["start"]
                    ):
                        # Preserve the ID, original key, room ends and any manual changes.
                        keep[k] = {**exc, "detached": True}
                        rest[k] = (
                            None  # The moved occurrence already exists on the old side.
                        )
                    elif day(k) > key:
                        rest[k] = exc
                if action == "edit":
                    until = p.get("until", e["until"]) or None
                    require(
                        not until or day(until) >= wall(b["start"]).date(),
                        "De laatste opkomst ligt vóór deze datum.",
                    )
                    sid = uid()
                    # Preserve nominal keys so future one-off changes follow the split.
                    new_series = dict(
                        id=sid,
                        owner=s["owner"],
                        weekly=repeat == "weekly",
                        repeat=repeat,
                        anchor=key.isoformat(),
                        until=until,
                        spec=b,
                        exceptions=rest,
                    )
                    if repeat == "monthly":
                        nominal = day(s["anchor"])
                        old_start, new_start = (
                            wall(s["spec"]["start"]),
                            wall(b["start"]),
                        )
                        new_series["anchor_day"] = s.get("anchor_day", nominal.day)
                        new_series["anchor_rule"] = s.get("anchor_rule", "date")
                        old_rule = s.get("month_rule", "date")
                        new_series["month_rule"] = month_rule(
                            p, new_start.date(), old_rule
                        )
                        new_series["month_day"] = (
                            s.get("month_day", old_start.day)
                            if old_rule == "date"
                            and new_start.date() == scheduled_start(s, key).date()
                            else new_start.day
                        )
                    d["series"][sid] = new_series
                split_date = scheduled_start(s, key).date() if "repeat" in s else key
                s["until"] = (split_date - DAY).isoformat()
                s["exceptions"] = keep
            else:
                s["exceptions"][p["key"]] = (
                    {
                        "spec": b,
                        **({"detached": True} if change_one.get("detached") else {}),
                    }
                    if action == "edit"
                    else None
                )
            if action == "edit":
                report_overlaps(
                    d,
                    zone,
                    now,
                    sid if future else s["id"],
                    shared_rooms,
                    None if future else p["key"],
                )
    else:
        raise Invalid("Onbekende actie.")
    d["version"] += 1
    return d
