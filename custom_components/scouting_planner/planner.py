"""Local, serializable room calendar. All recurrence arithmetic uses local wall time."""

from copy import deepcopy
from datetime import date, datetime, time, timedelta
from hashlib import sha256
import json
from math import isfinite
import re
from uuid import uuid4

DAY = timedelta(days=1)
WEEK = 7 * DAY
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
    value = stamp.replace(tzinfo=zone).timestamp()
    require(
        datetime.fromtimestamp(value, zone).replace(tzinfo=None) == stamp,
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


def spec(data, p, zone):
    rooms = field(p, "rooms")
    require(isinstance(rooms, dict) and rooms, "Selecteer minimaal één ruimte.")
    for room, goal in rooms.items():
        require(
            room in data["rooms"] and not data["rooms"][room]["archived"],
            "Deze ruimte is buiten gebruik.",
        )
        temperature(goal)
    start, end = wall(field(p, "start")), wall(field(p, "end"))
    require(
        instant(end, zone) > instant(start, zone),
        "De eindtijd moet na de starttijd liggen.",
    )
    require(field(p, "kind") in ("opkomst", "verhuur"), "Onbekend boekingstype.")
    require(type(field(p, "shared")) is bool, "Kies exclusief of gedeeld gebruik.")
    return dict(
        title=label(field(p, "title")),
        kind=p["kind"],
        start=start.isoformat(timespec="minutes"),
        end=end.isoformat(timespec="minutes"),
        rooms=dict(rooms),
        shared=p["shared"],
    )


def weekly_fits(b):
    require(
        wall(b["end"]) - wall(b["start"]) < WEEK,
        "Een wekelijkse activiteit moet korter dan een week duren.",
    )


def on_slot(s, key):
    delta = (key - day(s["anchor"])).days
    return (
        delta >= 0
        and (delta == 0 or s["weekly"] and delta % 7 == 0)
        and (not s["until"] or key <= day(s["until"]))
    )


def event(s, key, zone):
    if not on_slot(s, key):
        return None
    change = s["exceptions"].get(key.isoformat(), {})
    if change is None:
        return None
    b = change.get("spec", s["spec"])
    shift = timedelta() if "spec" in change else key - day(s["anchor"])
    try:
        start = instant(wall(b["start"]) + shift, zone)
        end = instant(wall(b["end"]) + shift, zone)
    except Invalid:  # A weekly occurrence inside the missing spring hour.
        return None
    ends = {r: change.get("ends", {}).get(r, end) for r in b["rooms"]}
    return dict(
        **{k: b[k] for k in ("title", "kind", "shared")},
        rooms=dict(b["rooms"]),
        id=s["id"],
        key=key.isoformat(),
        start=start,
        end=end,
        ends=ends,
        weekly=s["weekly"],
        until=s["until"],
        owner=s["owner"],
    )


def events(data, lo, hi, zone):
    first = datetime.fromtimestamp(lo, zone).date()
    last = datetime.fromtimestamp(hi, zone).date()
    rows = []
    for s in data["series"].values():
        anchor = day(s["anchor"])
        b = s["spec"]
        duration = wall(b["end"]).date() - wall(b["start"]).date()
        offset = wall(b["start"]).date() - anchor
        lower = first - duration - offset - DAY
        upper = last - offset
        keys = {day(k) for k in s["exceptions"]}
        key = anchor + WEEK * max(0, (lower - anchor).days // 7)
        if s["until"]:
            upper = min(upper, day(s["until"]))
        while key <= upper and on_slot(s, key):
            keys.add(key)
            if not s["weekly"]:
                break
            key += WEEK
        for key in keys:
            e = event(s, key, zone)
            if e and e["start"] < hi and max(e["ends"].values()) > lo:
                rows.append(e)
    return sorted(rows, key=lambda e: (e["start"], e["id"], e["key"]))


def windows(data, zone, extra=()):
    # Weekly geometry repeats between a series boundary and the next exception.
    # Checking a fortnight at every boundary also covers one missing DST occurrence.
    anchors = set(extra)
    for s in data["series"].values():
        base = wall(s["spec"]["start"]).date()
        offset = base - day(s["anchor"])
        anchors.add(base)
        if s["until"]:
            anchors.add(day(s["until"]) + offset)
        for key, exc in s["exceptions"].items():
            anchors.add(day(key) + offset)
            if exc and "spec" in exc:
                anchors.add(wall(exc["spec"]["start"]).date())
    for a in sorted(anchors):
        yield (
            instant(datetime.combine(a - DAY, time()), zone),
            instant(datetime.combine(a + 16 * DAY, time()), zone),
        )


def future_windows(data, zone, now):
    """Windows that still matter: today's fortnight plus every later boundary.

    Past occurrences cannot change any more, so history does not slow down a check.
    """
    today = datetime.fromtimestamp(now, zone).date()
    return ((lo, hi) for lo, hi in windows(data, zone, [today]) if hi > now)


def conflicts(data, zone, now, edited=None, key=None, shared_rooms=None):
    for lo, hi in future_windows(data, zone, now):
        occupied = {}
        for e in events(data, lo, hi, zone):
            for r in e["rooms"]:
                if e["ends"][r] <= e["start"]:
                    continue
                active = [x for x in occupied.get(r, []) if x["ends"][r] > e["start"]]
                for x in active:
                    if not (x["shared"] and e["shared"]):
                        moment = datetime.fromtimestamp(e["start"], zone).strftime(
                            "%d-%m-%Y %H:%M"
                        )
                        raise Invalid(
                            f"{data['rooms'][r]['name']} is op {moment} dubbel geboekt: "
                            f"‘{x['title']}’ en ‘{e['title']}’. Sta bij beide boekingen "
                            "delen toe of kies een andere tijd."
                        )
                    if shared_rooms is not None and any(
                        row["id"] == edited and (key is None or row["key"] == key)
                        for row in (x, e)
                    ):
                        shared_rooms.add(data["rooms"][r]["name"])
                occupied[r] = [*active, e]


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
        require(instant(wall(b["end"]), zone) > now, "Deze activiteit is afgelopen.")
        sid = uid()
        weekly = p.get("weekly", False)
        require(type(weekly) is bool, "Kies een geldige herhaling.")
        if weekly:
            weekly_fits(b)
        anchor = b["start"][:10]
        until = p.get("until") if weekly else None
        require(
            not until or day(until) >= day(anchor),
            "De laatste opkomst ligt vóór de eerste.",
        )
        d["series"][sid] = dict(
            id=sid,
            owner=user,
            weekly=weekly,
            anchor=anchor,
            until=until or None,
            spec=b,
            exceptions={},
        )
        conflicts(d, zone, now, sid, shared_rooms=shared_rooms)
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
                action == "release" or new_end - e["end"] <= MAX_EXTENSION,
                "Je kunt maximaal 12 uur verlengen.",
            )
            change_one.setdefault("ends", {})[r] = new_end
            conflicts(d, zone, now)
        else:
            require(
                e["start"] >= now, "Een lopende boeking kun je verlengen of vrijgeven."
            )
            scope = p.get("scope", "one")
            require(scope in ("one", "future"), "Onbekende wijzigingskeuze.")
            future = scope == "future" and s["weekly"]
            if action == "edit":
                b = spec(d, p, zone)
                require(
                    instant(wall(b["start"]), zone) >= now,
                    "Kies een toekomstige begintijd.",
                )
                if future:
                    weekly_fits(b)
            if future:
                rest = {k: v for k, v in s["exceptions"].items() if day(k) > key}
                if action == "edit":
                    until = p.get("until", s["until"]) or None
                    require(
                        not until or day(until) >= key,
                        "De laatste opkomst ligt vóór deze datum.",
                    )
                    sid = uid()
                    # Keep keys on the original weekly cadence, even if the weekday moves.
                    d["series"][sid] = dict(
                        id=sid,
                        owner=s["owner"],
                        weekly=True,
                        anchor=key.isoformat(),
                        until=until,
                        spec=b,
                        exceptions=rest,
                    )
                s["until"] = (key - DAY).isoformat()
                s["exceptions"] = {
                    k: v for k, v in s["exceptions"].items() if day(k) < key
                }
            else:
                s["exceptions"][p["key"]] = {"spec": b} if action == "edit" else None
            if action == "edit":
                conflicts(
                    d,
                    zone,
                    now,
                    sid if future else s["id"],
                    None if future else p["key"],
                    shared_rooms,
                )
    else:
        raise Invalid("Onbekende actie.")
    d["version"] += 1
    return d
