import asyncio
import json
import logging
from datetime import datetime, time

from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .migration import fingerprint, planning_delta, stage_import
from .planner import (
    DAY,
    Invalid,
    change,
    day,
    events,
    initial,
    instant,
    require,
    windows,
)

DOMAIN = "scouting_planner"
SIGNAL = DOMAIN + "_update"
_LOGGER = logging.getLogger(__name__)


class Runtime:
    def __init__(self, hass, entry, zone):
        self.hass = hass
        self.entry = entry
        self.zone = zone
        self.store = Store(hass, 1, DOMAIN + "." + entry.entry_id)
        self.lock = asyncio.Lock()
        self.data = initial()
        self.status = {}

    @property
    def control(self):
        return self.entry.options.get("control", self.entry.data.get("control", False))

    def view(self, start, days, user, admin):
        if days not in (1, 7):
            raise Invalid("Kies een dag of week.")
        first = day(start)
        lo = instant(datetime.combine(first, time()), self.zone)
        hi = instant(datetime.combine(first + days * DAY, time()), self.zone)
        role = "coord" if admin else self.data["roles"].get(user, "viewer")
        rows = events(self.data, lo, hi, self.zone)
        for e in rows:
            e["mine"] = e.pop("owner") == user
            if not admin and (role in ("viewer", "tenant") and not e["mine"]):
                e["title"] = "Bezet"
            if not admin and not e["mine"]:
                e["requests"] = []
        return dict(
            rooms={
                r: {k: v for k, v in room.items() if admin or k != "climate"}
                for r, room in self.data["rooms"].items()
            },
            events=rows,
            role=role,
            roles=self.data["roles"] if admin else {},
            version=self.data["version"],
            timezone=str(self.zone),
            control=self.control,
        )

    async def mutate(
        self, action, payload, user, admin, version=None, panel=False, preview=False
    ):
        async with self.lock:
            if version is not None and self.data["version"] != version:
                raise Invalid(
                    "De planning is intussen gewijzigd. Vernieuw en probeer opnieuw."
                )
            now = int(dt_util.utcnow().timestamp())
            shared_rooms = set() if preview else None
            candidate = change(
                self.data,
                action,
                payload,
                user,
                admin,
                now,
                self.zone,
                panel,
                shared_rooms,
            )
            if preview:
                return {"shared_rooms": sorted(shared_rooms)}
            await self.store.async_save(candidate)
            self.data = candidate
            await self._refresh(now)

    async def tick(self, stamp):
        async with self.lock:
            await self._refresh(int(stamp.timestamp()))

    async def scheduler_migration(self, operation, payload, user):
        async with self.lock:
            now = int(dt_util.utcnow().timestamp())
            if operation == "import":
                require(not self.control, "Zet de planner eerst op simulatie.")
                candidate, record = stage_import(
                    self.data,
                    payload["id"],
                    payload["rooms"],
                    payload["bookings"],
                    user,
                    now,
                    self.zone,
                )
                if candidate is not self.data:
                    require(
                        payload["version"] == self.data["version"],
                        "De planning is intussen gewijzigd. Controleer het plan opnieuw.",
                    )
                    for owner in {row.get("owner") for row in payload["bookings"]} - {
                        None,
                        "",
                    }:
                        require(
                            await self.hass.auth.async_get_user(owner),
                            f"Home Assistant-gebruiker {owner} bestaat niet.",
                        )
                    await self.store.async_save(candidate)
                    self.data = candidate
                    await self._refresh(now)
                return {"import": record, "version": self.data["version"]}
            if operation == "delta":
                return planning_delta(self.data, payload["baseline"], now, self.zone)
            if operation == "control":
                enabled = payload["enabled"]
                require(type(enabled) is bool, "Geef een geldige besturingsstand.")
                if enabled:
                    require(
                        payload["version"] == self.data["version"],
                        "De planning is intussen gewijzigd.",
                    )
                    await self._refresh(now, apply_control=False)
                    self._check_cutover(payload)
                if self.control != enabled:
                    self.hass.config_entries.async_update_entry(
                        self.entry, options={**self.entry.options, "control": enabled}
                    )
                await self._refresh(now)
            elif operation != "status":
                raise Invalid("Onbekende migratieactie.")
            bindings = {
                room_id: room["climate"]
                for room_id, room in self.data["rooms"].items()
                if not room["archived"] and room["climate"]
            }
            return {
                "entry_id": self.entry.entry_id,
                "timezone": str(self.zone),
                "version": self.data["version"],
                "control": self.control,
                "bindings": bindings,
                "rooms": self.status,
                "imports": self.data.get("scheduler_imports", {}),
                "series": {
                    key: fingerprint(value)
                    for key, value in self.data["series"].items()
                },
            }

    def _check_cutover(self, payload):
        record = self.data.get("scheduler_imports", {}).get(payload["id"])
        require(record is not None, "Importeer eerst het migratieplan.")
        bindings = {
            room["climate"]: room_id
            for room_id, room in self.data["rooms"].items()
            if not room["archived"] and room["climate"]
        }
        require(
            record["rooms"] == bindings, "De thermostaatkoppelingen zijn gewijzigd."
        )
        require(set(payload["modes"]) == set(bindings), "Verwarmingsmodi ontbreken.")
        for entity_id, room_id in bindings.items():
            state = self.hass.states.get(entity_id)
            mode = payload["modes"][entity_id]
            require(
                mode in ("heat", "auto") and state and state.state == mode,
                f"Controleer verwarmingsmodus van {entity_id}.",
            )
            require(not self.status[room_id]["active"], "Er is een lopende boeking.")
        switches = payload["switches"]
        require(
            isinstance(switches, list) and switches,
            "Geef de uitgeschakelde Scheduler-regels op.",
        )
        for entity_id in switches:
            state = self.hass.states.get(entity_id)
            require(
                entity_id.startswith("switch.") and state and state.state == "off",
                f"Scheduler-schakelaar {entity_id} staat niet uit.",
            )

    async def _refresh(self, now, apply_control=True):
        local = datetime.fromtimestamp(now, self.zone).date()
        lo = instant(datetime.combine(local, time()), self.zone)
        hi = instant(datetime.combine(local + DAY, time()), self.zone)
        # Five weeks cover four occurrences of an ordinary weekly recurrence.
        scanned_through = instant(datetime.combine(local + 36 * DAY, time()), self.zone)
        rows = events(self.data, lo, scanned_through, self.zone)
        pending = {
            r: [e for e in rows if r in e["rooms"] and e["start"] > now][:4]
            for r, room in self.data["rooms"].items()
            if not room["archived"]
        }
        # Future series boundaries and exceptions cover sparse schedules outside that window.
        for start, end in windows(self.data, self.zone):
            if all(len(slots) == 4 for slots in pending.values()):
                break
            end += 21 * 86400
            if end <= scanned_through:
                continue
            for event in events(self.data, max(scanned_through, start), end, self.zone):
                if event["start"] < scanned_through:
                    continue
                for room_id in event["rooms"].keys() & pending.keys():
                    if len(pending[room_id]) < 4:
                        pending[room_id].append(event)
            scanned_through = end
        future = {}
        for r, upcoming in pending.items():
            room = self.data["rooms"][r]
            slots = [e for e in rows if r in e["rooms"]]
            current = [e for e in slots if e["start"] <= now < e["ends"][r]]
            nxt = upcoming[0] if upcoming else None
            preheat = nxt and nxt["start"] - now <= room["preheat"] * 60
            source = current[0] if current else nxt if preheat else None
            goal = source["rooms"][r] if source else room["idle"]

            def slot(e):
                # Wall entities expose booking type, never a private rental title.
                title = e["title"] if e["kind"] == "opkomst" else "Verhuur"
                return dict(
                    id=e["id"],
                    key=e["key"],
                    kind=e["kind"],
                    title=title,
                    start=e["start"],
                    end=e["ends"][r],
                    goal=e["rooms"][r],
                )

            result = dict(
                room_id=r,
                target=goal,
                mode="actief" if current else "voorverwarmen" if preheat else "basis",
                active=[slot(e) for e in current],
                next=slot(nxt) if nxt else None,
                today=[slot(e) for e in slots if e["start"] < hi and e["ends"][r] > lo],
            )

            def schedule_line(slot):
                start = datetime.fromtimestamp(slot["start"], self.zone).strftime(
                    "%H:%M"
                )
                end = datetime.fromtimestamp(slot["end"], self.zone).strftime("%H:%M")
                return f"{start}–{end} {slot['title']} · {slot['goal']:g} °C"

            result["today_text"] = "\n".join(map(schedule_line, result["today"]))
            result["active_json"] = json.dumps(
                result["active"], ensure_ascii=False, separators=(",", ":")
            )
            result["upcoming_json"] = json.dumps(
                [
                    {
                        "time": (
                            datetime.fromtimestamp(event["start"], self.zone).strftime(
                                "%d-%m %H:%M"
                            )
                            + "-"
                            + datetime.fromtimestamp(
                                event["ends"][r], self.zone
                            ).strftime("%H:%M")
                        ),
                        "title": " ".join(event["title"].split())
                        if event["kind"] == "opkomst"
                        else "Verhuur",
                    }
                    for event in upcoming
                ],
                ensure_ascii=False,
                separators=(",", ":"),
            )
            result["next_text"] = (
                (
                    datetime.fromtimestamp(nxt["start"], self.zone).strftime("%d-%m ")
                    + schedule_line(result["next"])
                )
                if nxt
                else ""
            )
            entity = room["climate"]
            if apply_control and self.control and entity:
                state = self.hass.states.get(entity)
                if state is None or state.state in ("unknown", "unavailable"):
                    result["control_error"] = "Thermostaat onbereikbaar"
                elif state.attributes.get("temperature") != goal:
                    try:
                        await self.hass.services.async_call(
                            "climate",
                            "set_temperature",
                            {"entity_id": entity, "temperature": goal},
                            blocking=True,
                        )
                    except Exception as err:
                        _LOGGER.warning("Instellen van %s mislukt: %s", entity, err)
                        result["control_error"] = "Instellen mislukt"
            future[r] = result
        self.status = future
        from homeassistant.helpers.dispatcher import async_dispatcher_send

        async_dispatcher_send(self.hass, SIGNAL)
