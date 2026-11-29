"""Validate and stage a Scheduler import without mutating the live runtime."""

from copy import deepcopy
from datetime import datetime
from hashlib import sha256
import json
from uuid import UUID, uuid5

from .planner import DAY, change, day, events, instant, require, wall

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
        candidate = change(
            candidate, "room", {**room, "id": room_id}, user, True, now, zone
        )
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
        candidate = change(candidate, "create", spec, owner, True, now, zone)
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
        start = wall(item["spec"]["start"])
        for key, exception in item["exceptions"].items():
            if exception is not None:
                continue
            scheduled = start + (day(key) - day(item["anchor"]))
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
        if not item["weekly"]:
            continue
        series.append(
            {
                "naam": item["spec"]["title"],
                "vanaf": item["spec"]["start"],
                "tot": item["until"],
            }
        )
    return {
        "komende_30_dagen": near,
        "afgezegd_komende_30_dagen": cancelled,
        "gewijzigde_reeksen": series,
    }
