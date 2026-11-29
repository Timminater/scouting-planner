"""Local, serializable room calendar. All recurrence arithmetic uses local wall time."""

from copy import deepcopy
from datetime import date, datetime, time, timedelta
from math import isfinite
import re
from uuid import uuid4

DAY = timedelta(days=1)
WEEK = 7 * DAY


class Invalid(ValueError):
    """A user-facing validation error."""


def require(ok, message):
    if not ok:
        raise Invalid(message)


def uid():
    return uuid4().hex


def initial():
    return {"version": 0, "rooms": {}, "series": {}, "roles": {}}


def day(value):
    parsed = date.fromisoformat(value)
    require(parsed.isoformat() == value, "Gebruik een datum als jjjj-mm-dd.")
    return parsed


def wall(value):
    stamp = datetime.fromisoformat(value)
    require(
        stamp.tzinfo is None and not (stamp.second or stamp.microsecond),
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
    rooms = p["rooms"]
    require(isinstance(rooms, dict) and rooms, "Selecteer minimaal één ruimte.")
    for room, goal in rooms.items():
        require(
            room in data["rooms"] and not data["rooms"][room]["archived"],
            "Deze ruimte is buiten gebruik.",
        )
        temperature(goal)
    start, end = wall(p["start"]), wall(p["end"])
    require(
        instant(end, zone) > instant(start, zone),
        "De eindtijd moet na de starttijd liggen.",
    )
    require(p["kind"] in ("opkomst", "verhuur"), "Onbekend boekingstype.")
    require(type(p["shared"]) is bool, "Kies exclusief of gedeeld gebruik.")
    return dict(
        title=label(p["title"]),
        kind=p["kind"],
        start=start.isoformat(timespec="minutes"),
        end=end.isoformat(timespec="minutes"),
        rooms=dict(rooms),
        shared=p["shared"],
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
        **{k: b[k] for k in ("title", "kind", "shared", "rooms")},
        id=s["id"],
        key=key.isoformat(),
        start=start,
        end=end,
        ends=ends,
        weekly=s["weekly"],
        until=s["until"],
        owner=s["owner"],
        requests=change.get("requests", []),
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


def conflicts(data, zone, edited=None, key=None, shared_rooms=None):
    for lo, hi in windows(data, zone):
        occupied = {}
        for e in events(data, lo, hi, zone):
            for r, goal in e["rooms"].items():
                if e["ends"][r] <= e["start"]:
                    continue
                active = [x for x in occupied.get(r, []) if x["ends"][r] > e["start"]]
                for x in active:
                    if not (x["shared"] and e["shared"] and x["rooms"][r] == goal):
                        moment = datetime.fromtimestamp(e["start"], zone).strftime(
                            "%d-%m-%Y %H:%M"
                        )
                        raise Invalid(
                            f"{data['rooms'][r]['name']} is al geboekt op {moment}. Delen vereist twee gedeelde boekingen met dezelfde temperatuur."
                        )
                    if shared_rooms is not None and any(
                        row["id"] == edited and (key is None or row["key"] == key)
                        for row in (x, e)
                    ):
                        shared_rooms.add(data["rooms"][r]["name"])
                occupied[r] = [*active, e]


def upcoming(data, r, now, zone):
    today = datetime.fromtimestamp(now, zone).date()
    for lo, hi in windows(data, zone, [today]):
        if hi > now and any(
            e["ends"].get(r, 0) > now for e in events(data, max(now, lo), hi, zone)
        ):
            return True
    return False


def change(data, action, p, user, admin, now, zone, panel=False, shared_rooms=None):
    """Return a complete candidate state. Caller serializes validation, save and publish."""
    d = deepcopy(data)
    role = "coord" if admin else d["roles"].get(user, "viewer")
    if action == "role":
        require(
            admin and p["role"] in ("lead", "tenant", "viewer"),
            "Alleen beheer kan toegang instellen.",
        )
        d["roles"][label(p["user"])] = p["role"]
    elif action in ("room", "archive"):
        require(admin, "Alleen beheer kan ruimtes wijzigen.")
        r = p.get("id")
        require(not r or r in d["rooms"], "Ruimte bestaat niet.")
        if action == "archive":
            require(
                r and not upcoming(d, r, now, zone),
                "Verplaats of beëindig eerst de lopende en toekomstige boekingen van deze ruimte.",
            )
            d["rooms"][r]["archived"] = True
        else:
            name = label(p["name"])
            require(
                not any(
                    k != r
                    and not v["archived"]
                    and v["name"].casefold() == name.casefold()
                    for k, v in d["rooms"].items()
                ),
                "Deze ruimtenaam bestaat al.",
            )
            climate = p.get("climate", "")
            require(
                not climate or re.fullmatch(r"climate\.[a-z0-9_]+", climate),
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
                idle=temperature(p["idle"]),
                archived=False,
                climate=climate,
                preheat=preheat,
            )
    elif action == "create":
        b = spec(d, p, zone)
        require(
            admin or role == ("tenant" if b["kind"] == "verhuur" else "lead"),
            "Geen toegang voor dit boekingstype.",
        )
        require(instant(wall(b["end"]), zone) > now, "Deze activiteit is afgelopen.")
        sid = uid()
        weekly = p.get("weekly", False)
        require(type(weekly) is bool, "Kies een geldige herhaling.")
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
            until=until,
            spec=b,
            exceptions={},
        )
        conflicts(d, zone, sid, shared_rooms=shared_rooms)
    else:
        s = d["series"].get(p["id"])
        require(s is not None, "Onbekende boeking.")
        key = day(p["key"])
        e = event(s, key, zone)
        require(e is not None, "Deze opkomst bestaat niet meer.")
        require(
            admin
            or (panel and action == "extend")
            or (user == s["owner"] and role in ("lead", "tenant")),
            "Geen toegang tot deze boeking.",
        )
        require(max(e["ends"].values()) > now, "Deze boeking is afgelopen.")
        change_one = s["exceptions"].setdefault(p["key"], {})
        if action in ("extend", "request", "deny", "release"):
            r = p["room"]
            require(r in e["rooms"], "Ruimte hoort niet bij de boeking.")
            end = e["ends"][r]
            require(e["start"] <= now < end, "Er is nu geen actieve boeking.")
            pending = change_one.setdefault("requests", [])
            if action == "request":
                require(role == "tenant", "Alleen een huurder vraagt verlenging aan.")
                if r not in pending:
                    pending.append(r)
            elif action == "deny":
                require(admin, "Alleen beheer kan een aanvraag afwijzen.")
                if r in pending:
                    pending.remove(r)
            else:
                require(
                    admin or panel or role == "lead",
                    "Vraag de beheerder om verlenging.",
                )
                require(
                    p.get("expected_end") == end,
                    "De eindtijd is al gewijzigd. Vernieuw het programma.",
                )
                new_end = end + 1800 if action == "extend" else int(now)
                require(
                    action == "release" or new_end - e["start"] <= 43200,
                    "Maximaal 12 uur vanaf de start.",
                )
                change_one.setdefault("ends", {})[r] = new_end
                if r in pending:
                    pending.remove(r)
                conflicts(d, zone)
        elif action in ("edit", "cancel"):
            require(
                admin or role == "lead",
                "Alleen leiding of beheer kan de planning wijzigen.",
            )
            require(
                e["start"] >= now, "Een lopende boeking kun je verlengen of vrijgeven."
            )
            future = p.get("scope") == "future" and s["weekly"]
            require(
                p.get("scope", "one") in ("one", "future"), "Onbekende wijzigingskeuze."
            )
            if action == "edit":
                b = spec(d, p, zone)
                require(
                    instant(wall(b["start"]), zone) >= now,
                    "Kies een toekomstige begintijd.",
                )
                require(
                    admin or b["kind"] == "opkomst",
                    "Geen toegang voor dit boekingstype.",
                )
            if future:
                rest = {k: v for k, v in s["exceptions"].items() if day(k) > key}
                if action == "edit":
                    sid = uid()
                    # Keep keys on the original weekly cadence, even if the weekday moves.
                    d["series"][sid] = dict(
                        id=sid,
                        owner=s["owner"],
                        weekly=True,
                        anchor=key.isoformat(),
                        until=s["until"],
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
                    sid if future else s["id"],
                    None if future else p["key"],
                    shared_rooms,
                )
        else:
            raise Invalid("Onbekende actie.")
    d["version"] += 1
    return d
