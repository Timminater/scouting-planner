"""Overstaphulp voor de zes ruimtes van Scouting Sjorring."""

import argparse
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from hashlib import sha256
import json
from math import isfinite
import os
from pathlib import Path
import re
import sys
import time
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4
from zoneinfo import ZoneInfo

SCHEMA = 1
API = "scouting_planner/scheduler_migration"
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
ROOMS = {
    "Welpenzaal": "climate.remoteio_welpentaboe_verwarming_welpenzaal",
    "Tussenzaal": "climate.remoteio_kaboutertaboe_verwarming_tussenzaal",
    "Kabouterzaal": "climate.remoteio_kaboutertaboe_verwarming_kabouterzaal",
    "Keuken": "climate.keuken_radiator_2",
    "Welpentaboe": "climate.welpentaboe_heater",
    "Kaboutertaboe": "climate.kaboutertaboe_heater",
}
LEGACY = [
    "climate.tussenzaal_heater",
    "climate.welpenzaal_heater_1",
    "climate.welpenzaal_heater_2",
]


class Rejected(ValueError):
    """An observed mismatch or rejected command."""


class ConnectionLost(Exception):
    """The outcome of a write may be unknown."""


def require(ok, message):
    if not ok:
        raise Rejected(message)


def digest(value):
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(encoded.encode()).hexdigest()


def save(path, value):
    temporary = path.with_name("." + path.name + "." + uuid4().hex + ".tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


@contextmanager
def locked(path):
    """Release the OS lock on interruption, including after a process crash."""
    with path.open("a+b") as stream:
        try:
            if os.name == "nt":
                import msvcrt

                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as err:
            raise Rejected(
                "Een andere uitvoering gebruikt dit migratiebestand."
            ) from err
        yield


class HomeAssistant:
    def __init__(self, url, token):
        from websockets.sync.client import connect

        parts = urlsplit(url)
        require(
            parts.scheme in ("http", "https")
            and parts.hostname
            and not (parts.username or parts.password or parts.query or parts.fragment)
            and parts.path in ("", "/"),
            "Geef het basisadres van Home Assistant op.",
        )
        endpoint = urlunsplit(
            (
                "wss" if parts.scheme == "https" else "ws",
                parts.netloc,
                "/api/websocket",
                "",
                "",
            )
        )
        self.sequence = 0
        try:
            self.socket = connect(
                endpoint,
                open_timeout=10,
                close_timeout=2,
                max_size=16 * 1024 * 1024,
                proxy=None,
            )
        except Exception:
            raise ConnectionLost(
                "Verbinding met Home Assistant openen mislukt."
            ) from None
        try:
            require(
                self._receive()["type"] == "auth_required", "Onverwachte HA-aanmelding."
            )
            self._send({"type": "auth", "access_token": token})
            require(
                self._receive()["type"] == "auth_ok",
                "Home Assistant heeft het token afgewezen.",
            )
        except BaseException:
            self.close()
            raise

    def _send(self, message):
        try:
            self.socket.send(json.dumps(message))
        except Exception:
            raise ConnectionLost("Verbinding met Home Assistant onderbroken.") from None

    def _receive(self):
        try:
            return json.loads(self.socket.recv(timeout=25))
        except Exception:
            raise ConnectionLost(
                "Geen geldig antwoord van Home Assistant. Controleer status."
            ) from None

    def request(self, command, **fields):
        self.sequence += 1
        self._send({"type": command, "id": self.sequence, **fields})
        reply = self._receive()
        if reply.get("id") != self.sequence or reply.get("type") != "result":
            raise ConnectionLost(
                "Onverwacht antwoord van Home Assistant. Controleer status."
            )
        if not reply.get("success"):
            raise Rejected(
                reply.get("error", {}).get(
                    "message", "Home Assistant wees de actie af."
                )
            )
        return reply.get("result")

    def close(self):
        self.socket.close()


def definitions(schedules):
    rows = {}
    for row in schedules:
        entity = row["entity_id"]
        require(
            entity not in rows
            and entity.startswith("switch.")
            and type(row["enabled"]) is bool
            and isinstance(row["timeslots"], list),
            "Scheduler gaf een onbekend of dubbel schema terug.",
        )
        rows[entity] = {
            key: value
            for key, value in row.items()
            if key not in {"enabled", "timestamps", "next_entries"}
        }
    return rows


def slots(rule):
    return [action for slot in rule["timeslots"] for action in slot["actions"]]


def targets(rule):
    return {
        action.get("entity_id")
        for action in slots(rule)
        if isinstance(action.get("entity_id"), str)
    }


def temperature_action(action):
    return (
        action.get("service") == "climate.set_temperature"
        and isinstance(action.get("entity_id"), str)
        and isinstance(action.get("service_data"), dict)
        and set(action["service_data"]) == {"temperature"}
        and type(action["service_data"]["temperature"]) in (int, float)
        and isfinite(action["service_data"]["temperature"])
    )


def clock(value):
    value = value or ""
    if re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d(?::00)?", value):
        return value[:5]
    return None


def suggestions(rule, rooms, first_day):
    """Drafts show heating times, which the reviewer replaces with occupation times."""
    weekdays = set(rule.get("weekdays") or ["daily"])
    if "workday" in weekdays or rule.get("repeat_type", "repeat") != "repeat":
        return []
    if "daily" in weekdays:
        weekdays = set(DAYS)
    elif "weekend" in weekdays:
        weekdays = (weekdays - {"weekend"}) | {"sat", "sun"}
    first = (
        max(first_day, date.fromisoformat(rule["start_date"]))
        if rule.get("start_date")
        else first_day
    )
    result = []
    for index, slot in enumerate(rule["timeslots"]):
        begin, end = clock(slot["start"]), clock(slot.get("stop"))
        actions = slot["actions"]
        if (
            not begin
            or not end
            or not actions
            or not all(map(temperature_action, actions))
        ):
            continue
        goals = {}
        for action in actions:
            entity = action["entity_id"]
            if entity in rooms:
                goals.setdefault(entity, set()).add(
                    action["service_data"]["temperature"]
                )
        if not goals or any(len(values) != 1 for values in goals.values()):
            continue
        for offset, weekday in enumerate(DAYS):
            if weekday not in weekdays:
                continue
            start = first + timedelta(days=(offset - first.weekday()) % 7)
            until = rule.get("end_date")
            if until and start > date.fromisoformat(until):
                continue
            stop = start + timedelta(days=end <= begin)
            result.append(
                {
                    "source": f"{rule['entity_id']}/{index}/{weekday}",
                    "title": rule.get("name") or rule["entity_id"],
                    "kind": "verhuur"
                    if "verhuur" in (rule.get("name") or "").lower()
                    else "opkomst",
                    "start": f"{start}T{begin}",
                    "end": f"{stop}T{end}",
                    "owner": None,
                    "weekly": True,
                    "until": until,
                    "shared": False,
                    "rooms": {
                        entity: next(iter(values)) for entity, values in goals.items()
                    },
                }
            )
    return result


class Migration:
    def __init__(self, ha, url, path, verify_timeout=30):
        self.ha = ha
        self.url = url.rstrip("/")
        self.path = path
        self.recovery = path.with_name(path.stem + ".herstel.json")
        self.verify_timeout = verify_timeout

    def planner(self, operation="status", **payload):
        return self.ha.request(API, operation=operation, payload=payload)

    def scheduler(self):
        return self.ha.request("scheduler")

    def states(self):
        return {row["entity_id"]: row for row in self.ha.request("get_states")}

    def make_plan(self):
        require(not self.path.exists(), "Het migratiebestand bestaat al.")
        current = self.planner()
        schedules = self.scheduler()
        states = self.states()
        definitions(schedules)
        first = datetime.now(ZoneInfo(current["timezone"])).date() + timedelta(days=1)
        rules = {}
        for rule in schedules:
            entity = rule["entity_id"]
            state = states.get(entity, {}).get("state")
            if not rule["enabled"] or state == "completed":
                continue
            rules[entity] = {
                "besluit": None,
                "beoordeling": "",
                "boekingen": [],
                "voorstellen": suggestions(rule, set(ROOMS.values()), first),
            }
        data = {
            "schema": SCHEMA,
            "id": str(uuid4()),
            "url": self.url,
            "entry_id": current["entry_id"],
            "goedgekeurd": False,
            "scheduler": schedules,
            "oude_thermostaten": LEGACY.copy(),
            "regels": rules,
            "ruimtes": [
                dict(name=name, climate=entity, idle=None, preheat=0, mode="heat")
                for name, entity in ROOMS.items()
            ],
        }
        save(self.path, data)
        return {"migratiebestand": str(self.path), "te_beoordelen_regels": len(rules)}

    def read_plan(self):
        plan = load(self.path)
        require(
            plan["schema"] == SCHEMA and plan["url"] == self.url,
            "Het migratiebestand hoort bij een ander HA-adres of versie.",
        )
        return plan

    def check_instance(self, plan, current):
        require(
            current["entry_id"] == plan["entry_id"],
            "Dit is een andere Ruimteplanner-instantie.",
        )

    def configuration(self, plan):
        require(
            plan["goedgekeurd"] is True,
            "Keur het ingevulde migratiebestand eerst goed.",
        )
        rooms = plan["ruimtes"]
        entities = {room["climate"] for room in rooms}
        require(
            len(entities) == len(rooms) == 6, "Kies zes verschillende thermostaten."
        )
        for room in rooms:
            require(
                type(room["idle"]) in (int, float) and room["mode"] in ("heat", "auto"),
                f"Bevestig de basistemperatuur en verwarmingsmodus van {room['name']}.",
            )
        old = set(plan["oude_thermostaten"])
        require(
            all(
                re.fullmatch(r"climate\.[a-z0-9_]+", entity)
                for entity in old | entities
            )
            and not (old & entities),
            "Oude en nieuwe thermostaten moeten gescheiden zijn.",
        )
        sources = definitions(plan["scheduler"])
        selected = set()
        bookings = []
        for entity, row in sorted(plan["regels"].items()):
            decision = row["besluit"]
            require(
                decision in ("overzetten", "vervallen", "behouden")
                and row["beoordeling"].strip(),
                f"Beoordeel eerst {entity}.",
            )
            source = sources[entity]
            if decision == "behouden":
                require(
                    not (targets(source) & (entities | old)) and not row["boekingen"],
                    f"{entity} stuurt een gemigreerde thermostaat aan of bevat importboekingen.",
                )
                continue
            require(
                slots(source)
                and all(
                    isinstance(a.get("entity_id"), str)
                    and a["entity_id"] in (entities | old)
                    and a.get("service") == "climate.set_temperature"
                    for a in slots(source)
                ),
                f"{entity} heeft ook andere acties of doelen. Splits of beoordeel die buiten het script.",
            )
            selected.add(entity)
            require(
                bool(row["boekingen"]) == (decision == "overzetten"),
                f"Controleer de importboekingen van {entity}.",
            )
            for booking in row["boekingen"]:
                require(
                    booking["source"].startswith(entity + "/"),
                    f"Ongeldige bronsleutel voor {entity}.",
                )
                bookings.append(booking)
        require(
            selected and bookings,
            "Kies minimaal één regel en boeking voor de migratie.",
        )
        return rooms, bookings, selected

    def check_scheduler(self, plan, switches_off=()):
        before = {row["entity_id"]: row["enabled"] for row in plan["scheduler"]}
        schedules = self.scheduler()
        live = {row["entity_id"]: row["enabled"] for row in schedules}
        require(
            definitions(schedules) == definitions(plan["scheduler"]),
            "De Scheduler-schema’s zijn gewijzigd. Controleer de verschillen vóór de omschakeling.",
        )
        for entity, enabled in before.items():
            if entity not in switches_off:
                require(
                    live[entity] == enabled,
                    f"De Scheduler-stand van {entity} is gewijzigd.",
                )
        return live

    def check_reviewed(self, plan):
        states = self.states()
        for row in plan["scheduler"]:
            entity = row["entity_id"]
            if row["enabled"] and states.get(entity, {}).get("state") != "completed":
                require(
                    entity in plan["regels"],
                    f"Een actief schema is nog niet beoordeeld: {entity}.",
                )

    def import_plan(self):
        plan = self.read_plan()
        current = self.planner()
        self.check_instance(plan, current)
        self.check_scheduler(plan)
        self.check_reviewed(plan)
        rooms, bookings, _ = self.configuration(plan)
        return self.planner(
            "import",
            id=plan["id"],
            version=current["version"],
            rooms=rooms,
            bookings=bookings,
        )

    def thermostat_snapshot(self, rooms, current, check_mode=False):
        states = self.states()
        by_climate = {entity: room for room, entity in current["bindings"].items()}
        result = {}
        for room in rooms:
            entity = room["climate"]
            actual = states.get(entity, {})
            program = current["rooms"].get(by_climate.get(entity), {})
            attrs = actual.get("attributes", {})
            target = actual.get("state"), attrs.get("temperature")
            expected = program.get("target")
            if check_mode:
                require(
                    target[0] == room["mode"] and type(target[1]) in (int, float),
                    f"{entity} is onbereikbaar of heeft een afwijkende verwarmingsmodus.",
                )
                require(
                    not program.get("active"),
                    f"{room['name']} heeft een lopende boeking.",
                )
                require(
                    type(expected) in (int, float)
                    and attrs.get("min_temp", expected)
                    <= expected
                    <= attrs.get("max_temp", expected),
                    f"{room['name']} heeft geen geldig doel voor deze thermostaat.",
                )
            result[entity] = {
                "mode": target[0],
                "doel": target[1],
                "plannerdoel": expected,
                "fout": program.get("control_error"),
                "verwachte_mode": room["mode"],
            }
        return result

    def wait_until(self, check, message):
        deadline = time.monotonic() + self.verify_timeout
        while not check():
            if time.monotonic() >= deadline:
                raise Rejected(message)
            time.sleep(1)

    def switch(self, entity, enabled):
        self.ha.request(
            "call_service",
            domain="switch",
            service="turn_on" if enabled else "turn_off",
            target={"entity_id": entity},
        )

        def confirmed():
            match = [row for row in self.scheduler() if row["entity_id"] == entity]
            if not match or match[0]["enabled"] != enabled:
                return False
            state = self.states().get(entity, {}).get("state")
            return (
                state not in (None, "off", "unknown", "unavailable", "completed")
                if enabled
                else state == "off"
            )

        self.wait_until(
            confirmed,
            f"Home Assistant heeft de nieuwe stand van {entity} niet bevestigd.",
        )

    def journal(self, plan):
        entry = load(self.recovery)
        require(
            entry["schema"] == SCHEMA
            and entry["id"] == plan["id"]
            and entry["entry_id"] == plan["entry_id"]
            and entry["url"] == self.url,
            "Het herstelbestand hoort bij een andere migratie.",
        )
        return entry

    def activate(self):
        plan = self.read_plan()
        rooms, bookings, selected = self.configuration(plan)
        current = self.planner()
        self.check_instance(plan, current)
        record = current["imports"].get(plan["id"])
        require(
            record and record["digest"] == digest([rooms, bookings]),
            "Importeer eerst precies dit goedgekeurde plan.",
        )
        require(
            current["bindings"]
            == {room_id: climate for climate, room_id in record["rooms"].items()},
            "Controleer de gewijzigde thermostaatkoppelingen in de planner.",
        )
        journal = self.journal(plan) if self.recovery.exists() else None
        if journal and journal["fase"] == "terugkeren":
            raise Rejected("Voltooi eerst de terugkeer met rollback.")
        if not journal or journal["fase"] == "teruggekeerd":
            require(not current["control"], "Zet de planner eerst op simulatie.")
            live = self.check_scheduler(plan)
            self.check_reviewed(plan)
            target = self.thermostat_snapshot(rooms, current, check_mode=True)
            require(
                all(live[entity] for entity in selected),
                "Er is een geselecteerde Scheduler-regel die al uit staat.",
            )
            journal = {
                "schema": SCHEMA,
                "id": plan["id"],
                "entry_id": plan["entry_id"],
                "url": self.url,
                "plan_hash": digest(plan),
                "fase": "omschakelen",
                "oorspronkelijk": {key: live[key] for key in sorted(selected)},
                "scheduler": plan["scheduler"],
                "thermostaten": target,
                "ruimtes": rooms,
                "baseline": current["series"],
                "pogingen": [],
                "bevestigd_uit": [],
            }
            save(self.recovery, journal)
        else:
            require(
                journal["plan_hash"] == digest(plan),
                "Het migratiebestand is gewijzigd. Gebruik rollback met het bestaande herstelbestand.",
            )

        def verify_goals():
            nonlocal latest
            latest = self.planner()
            snapshots = self.thermostat_snapshot(rooms, latest)
            return latest["control"] and all(
                not row["fout"]
                and row["mode"] == row["verwachte_mode"]
                and type(row["plannerdoel"]) in (int, float)
                and row["doel"] == row["plannerdoel"]
                for row in snapshots.values()
            )

        latest = current
        # A completed cutover is read-only. A manual setpoint is normal here.
        # Even a failed validation must never enter the recovery path below.
        if journal["fase"] == "actief":
            live = self.check_scheduler(plan, journal["pogingen"])
            require(
                current["control"] and not any(live[entity] for entity in selected),
                "Besturing wijkt af. Gebruik status of kies expliciet rollback.",
            )
            observed = self.thermostat_snapshot(rooms, current)
            return {
                "fase": "actief",
                "thermostaten": observed,
                "handmatige_controle": [
                    entity
                    for entity, item in observed.items()
                    if item["fout"]
                    or item["mode"] != item["verwachte_mode"]
                    or item["doel"] != item["plannerdoel"]
                ],
            }
        try:
            live = self.check_scheduler(plan, journal["pogingen"])
            if not current["control"]:
                self.thermostat_snapshot(rooms, current, check_mode=True)
                for entity in sorted(selected):
                    if entity not in journal["pogingen"]:
                        journal["pogingen"].append(entity)
                        save(self.recovery, journal)
                    if live[entity]:
                        self.switch(entity, False)
                    if entity not in journal["bevestigd_uit"]:
                        journal["bevestigd_uit"].append(entity)
                        save(self.recovery, journal)
                live = self.check_scheduler(plan, selected)
                require(
                    not any(live[entity] for entity in selected),
                    "Scheduler is nog actief.",
                )
                self.planner(
                    "control",
                    enabled=True,
                    id=plan["id"],
                    version=current["version"],
                    modes={room["climate"]: room["mode"] for room in rooms},
                    switches=sorted(selected),
                )
            live = self.check_scheduler(plan, selected)
            require(
                not any(live[entity] for entity in selected), "Scheduler is nog actief."
            )
            self.wait_until(
                verify_goals, "De zes thermostaatdoelen zijn niet bevestigd."
            )
            live = self.check_scheduler(plan, selected)
            require(
                not any(live[entity] for entity in selected),
                "Scheduler is opnieuw actief.",
            )
        except Rejected as err:
            if journal["pogingen"]:
                restored = self.restore(plan, journal)
                raise Rejected(
                    f"{err} Herstelstatus: {restored['fase']}. "
                    f"Handmatige controle: {restored['handmatige_controle']}."
                ) from err
            raise
        journal["fase"] = "actief"
        save(self.recovery, journal)
        return {
            "fase": "actief",
            "thermostaten": self.thermostat_snapshot(rooms, latest),
        }

    def rollback(self):
        plan = self.read_plan()
        require(
            self.recovery.exists(), "Er is nog geen herstelbestand voor deze migratie."
        )
        journal = self.journal(plan)
        if journal["fase"] == "teruggekeerd":
            return self.status()
        return self.restore(plan, journal)

    def restore(self, plan, journal):
        current = self.planner()
        self.check_instance(plan, current)
        save(self.recovery, {**journal, "fase": "terugkeren"})
        self.planner("control", enabled=False)
        require(
            not self.planner()["control"], "Plannerbesturing kon niet worden gestopt."
        )
        schedules = self.scheduler()
        existing = definitions(schedules)
        original = definitions(journal["scheduler"])
        live = {row["entity_id"]: row["enabled"] for row in schedules}
        pending = []
        for entity in reversed(journal["pogingen"]):
            if existing.get(entity) != original.get(entity):
                pending.append(f"{entity}: schema ontbreekt of is gewijzigd.")
                continue
            try:
                if live[entity] != journal["oorspronkelijk"][entity]:
                    self.switch(entity, journal["oorspronkelijk"][entity])
            except Rejected as err:
                pending.append(f"{entity}: {err}")
        live = {row["entity_id"]: row["enabled"] for row in self.scheduler()}
        wrong = [
            entity
            for entity in journal["pogingen"]
            if live.get(entity) != journal["oorspronkelijk"][entity]
        ]
        if wrong and not pending:
            pending.extend(
                f"{entity}: oorspronkelijke schakelstand ontbreekt." for entity in wrong
            )
        observed = self.thermostat_snapshot(journal["ruimtes"], self.planner())
        review = [
            entity
            for entity, row in observed.items()
            if row["mode"] != row["verwachte_mode"]
            or row["doel"] is None
            or row["doel"] != journal["thermostaten"][entity]["doel"]
        ]
        journal["fase"] = "terugkeren" if pending else "teruggekeerd"
        save(self.recovery, journal)
        return {
            "fase": journal["fase"],
            "thermostaten": observed,
            "handmatige_controle": pending + review,
            "boekingen": self.planner("delta", baseline=journal["baseline"]),
        }

    def status(self):
        plan = self.read_plan()
        current = self.planner()
        self.check_instance(plan, current)
        schedules = {row["entity_id"]: row["enabled"] for row in self.scheduler()}
        journal = self.journal(plan) if self.recovery.exists() else None
        switches = journal["oorspronkelijk"] if journal else plan["regels"]
        result = {
            "fase": journal["fase"] if journal else "voorbereiding",
            "import_aanwezig": plan["id"] in current["imports"],
            "plannerbesturing": current["control"],
            "scheduler": {entity: schedules.get(entity) for entity in switches},
            "thermostaten": self.thermostat_snapshot(plan["ruimtes"], current),
        }
        if journal:
            result["bevestigd_uit_tijdens_omschakeling"] = journal["bevestigd_uit"]
            result["boekingen"] = self.planner("delta", baseline=journal["baseline"])
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "actie", choices=("plan", "import", "activate", "status", "rollback")
    )
    parser.add_argument("--ha", required=True, help="Basisadres van Home Assistant")
    parser.add_argument("--bestand", required=True, type=Path)
    parser.add_argument(
        "--bevestig", action="store_true", help="Bevestig de omschakeling of terugkeer"
    )
    args = parser.parse_args()
    if args.actie in ("activate", "rollback") and not args.bevestig:
        parser.error("Gebruik --bevestig om de besturing om te schakelen.")
    token = os.environ.get("SCOUTING_HA_TOKEN")
    if not token:
        parser.error("Stel SCOUTING_HA_TOKEN in met een Home Assistant-beheertoken.")
    actions = {
        "plan": "make_plan",
        "import": "import_plan",
        "activate": "activate",
        "status": "status",
        "rollback": "rollback",
    }
    ha = None
    try:
        with locked(args.bestand.with_name(args.bestand.name + ".lock")):
            ha = HomeAssistant(args.ha, token)
            migration = Migration(ha, args.ha, args.bestand)
            result = getattr(migration, actions[args.actie])()
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 1 if result.get("fase") == "terugkeren" else 0
    except ConnectionLost as err:
        print(
            f"{err} Lees de werkelijke standen terug met status voordat je verdergaat.",
            file=sys.stderr,
        )
        return 2
    except (ValueError, KeyError, TypeError, OSError, ImportError) as err:
        print(f"Migratie gestopt: {err}", file=sys.stderr)
        return 1
    finally:
        if ha is not None:
            ha.close()


if __name__ == "__main__":
    raise SystemExit(main())
