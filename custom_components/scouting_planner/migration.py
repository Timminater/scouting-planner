"""Validate and stage a Scheduler import without mutating the live runtime."""

from copy import deepcopy
from datetime import datetime
from hashlib import sha256
import json
from uuid import UUID, uuid5

from .planner import (
    DAY,
    change,
    day,
    events,
    instant,
    last_start_date,
    repeat_of,
    require,
    scheduled_start,
)

NAMESPACE = UUID("dc8a7a62-deac-4ead-931d-f5ff38d52e12")


def fingerprint(value):
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(raw.encode()).hexdigest()


def stage_import(data, migration_id, rooms, bookings, user, now, zone):
    require(str(UUID(migration_id)) == migration_id, "Ongeldige migratie-ID.")
    require(len(rooms) == 6, "Bevestig precies zes ruimtes.")
    require(bool(bookings), "Kies minimaal één boeking voor import.")
    digest = fingerprint([rooms, bookings])
    previous = data.get("scheduler_imports", {}).get(migration_id)
    if previous is not None:
        require(
            previous["digest"] == digest,
            "Deze migratie-ID hoort bij een ander importplan.",
        )
        return data, previous

    candidate = deepcopy(data)
    resolved = {}
    for room in rooms:
        climate = room["climate"]
        require(
            climate and climate not in resolved,
            "Kies één unieke thermostaat per ruimte.",
        )
        for room_id, existing in candidate["rooms"].items():
            if existing["name"].casefold() != room["name"].strip().casefold():
                continue
            require(
                not existing["archived"] and existing["climate"] in ("", climate),
                f"Controleer de bestaande koppeling voor {room['name']}.",
            )
            break
        else:
            room_id = None
        old_ids = candidate["rooms"].keys()
        candidate = change(candidate, "room", {**room, "id": room_id}, user, now, zone)
        if room_id is None:
            room_id = next(iter(candidate["rooms"].keys() - old_ids))
        resolved[climate] = room_id

    baseline = {}
    for booking in bookings:
        key = booking["source"]
        require(
            isinstance(key, str) and key and len(key) <= 300, "Ongeldige bronsleutel."
        )
        require(key not in baseline, "Dubbele bronsleutel in het migratieplan.")
        identity = str(uuid5(NAMESPACE, key))
        goal = {resolved[climate]: value for climate, value in booking["rooms"].items()}
        owner = booking.get("owner") or user
        spec = {**booking, "rooms": goal}
        if "extra_minutes" in booking:
            extra = booking["extra_minutes"]
            require(
                isinstance(extra, dict) and extra.keys() <= booking["rooms"].keys(),
                "Extra tijd kan alleen voor een gekozen thermostaat.",
            )
            spec["extra_minutes"] = {resolved[c]: m for c, m in extra.items()}
        booking_digest = fingerprint([spec, owner])
        source_index = candidate.get("scheduler_sources", {})
        if identity in source_index:
            original = source_index[identity]
            require(
                original["digest"] == booking_digest,
                f"Boeking uit bron {key} is al geïmporteerd. Wijzig haar in de planner.",
            )
            baseline[key] = original["series"]
            continue
        old_ids = candidate["series"].keys()
        candidate = change(candidate, "create", spec, owner, now, zone)
        new_id = next(iter(candidate["series"].keys() - old_ids))
        series = candidate["series"].pop(new_id)
        series["id"] = identity
        candidate["series"][identity] = series
        candidate.setdefault("scheduler_sources", {})[identity] = {
            "digest": booking_digest,
            "series": identity,
        }
        baseline[key] = identity

    record = {"digest": digest, "rooms": resolved, "series": baseline}
    record["switches"] = sorted(
        {key.split("/", 1)[0] for key in baseline if key.startswith("switch.")}
    )
    candidate.setdefault("scheduler_imports", {})[migration_id] = record
    candidate["version"] = data["version"] + 1
    return candidate, record


def planning_delta(data, baseline, now, zone):
    """List changed upcoming occurrences and changed series without a 30-day cutoff."""
    current = {sid: fingerprint(series) for sid, series in data["series"].items()}
    changed = {sid for sid, digest in current.items() if baseline.get(sid) != digest}
    near = []
    horizon = now + 30 * DAY.total_seconds()
    for item in events(data, now, horizon, zone):
        if item["id"] in changed:
            near.append(
                {
                    "naam": item["title"],
                    "begin": datetime.fromtimestamp(item["start"], zone).isoformat(),
                    "ruimtes": [data["rooms"][room]["name"] for room in item["rooms"]],
                    "einde_per_ruimte": {
                        data["rooms"][room]["name"]: datetime.fromtimestamp(
                            end, zone
                        ).isoformat()
                        for room, end in item["ends"].items()
                    },
                }
            )
    # Include changed upcoming recurring series even when their first row is beyond 30 days.
    series, cancelled = [], []
    for sid in sorted(changed):
        item = data["series"][sid]
        for key, exception in item["exceptions"].items():
            if exception is not None:
                continue
            scheduled = scheduled_start(item, day(key))
            try:
                stamp = instant(scheduled, zone)
            except ValueError:
                continue
            if now <= stamp < horizon:
                cancelled.append(
                    {
                        "naam": item["spec"]["title"],
                        "begin": datetime.fromtimestamp(stamp, zone).isoformat(),
                    }
                )
        if repeat_of(item) == "once":
            continue
        until = last_start_date(item)
        series.append(
            {
                "naam": item["spec"]["title"],
                "vanaf": item["spec"]["start"],
                "tot": until.isoformat() if until else None,
            }
        )
    return {
        "komende_30_dagen": near,
        "afgezegd_komende_30_dagen": cancelled,
        "gewijzigde_reeksen": series,
    }
