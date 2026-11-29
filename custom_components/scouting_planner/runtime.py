import asyncio
import json
import logging
from datetime import datetime, time

from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .control import clamp, step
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
    revision,
    windows,
)

DOMAIN = "scouting_planner"
SIGNAL = DOMAIN + "_update"
WRITE_TIMEOUT = 20
_LOGGER = logging.getLogger(__name__)


class Runtime:
    def __init__(self, hass, entry, zone):
        self.hass = hass
        self.entry = entry
        self.zone = zone
        self.store = Store(hass, 1, DOMAIN + "." + entry.entry_id)
        # Last applied program segment per room, kept across restarts so a restart
        # does not overwrite a temperature someone set on the wall display.
        self.control_store = Store(hass, 1, DOMAIN + "." + entry.entry_id + ".control")
        self.lock = asyncio.Lock()
        self.control_lock = asyncio.Lock()
        self.data = initial()
        self.status = {}
        self.control_state = {}
        self._control_active = None
        self._errors = {}
        self._warned = {}

    @property
    def control(self):
        return self.entry.options.get("control", self.entry.data.get("control", False))

    def summary(self):
        """Small payload for live subscribers: plan revision and room states."""
        return {
            "version": self.data["version"],
            "status": {
                r: {
                    "target": s["target"],
                    "mode": s["mode"],
                    "error": s.get("control_error"),
                }
                for r, s in self.status.items()
            },
        }

    def view(self, start, days, names=None):
        require(type(days) is int and 1 <= days <= 42, "Kies 1 tot 42 dagen.")
        first = day(start)
        lo = instant(datetime.combine(first, time()), self.zone)
        hi = instant(datetime.combine(first + days * DAY, time()), self.zone)
        rows = events(self.data, lo, hi, self.zone)
        revs = {}
        for e in rows:
            if e["id"] not in revs:
                revs[e["id"]] = revision(self.data["series"][e["id"]])
            e["rev"] = revs[e["id"]]
            e["owner_name"] = (names or {}).get(e.pop("owner"), "")
        return dict(
            rooms=self.data["rooms"],
            events=rows,
            timezone=str(self.zone),
            control=self.control,
            **self.summary(),  # version and room status
        )

    async def mutate(self, action, payload, user, panel=False, preview=False):
        async with self.lock:
            now = int(dt_util.utcnow().timestamp())
            shared_rooms = set() if preview else None
            candidate = change(
                self.data,
                action,
                payload,
                user,
                now,
                self.zone,
                panel,
                shared_rooms,
            )
            if preview:
                return {"shared_rooms": sorted(shared_rooms)}
            await self.store.async_save(candidate)
            self.data = candidate
            writes = self._refresh(now)
        await self._apply(writes)
        return {"version": self.data["version"]}

    async def tick(self, stamp):
        async with self.lock:
            writes = self._refresh(int(stamp.timestamp()))
        await self._apply(writes)

    async def scheduler_migration(self, operation, payload, user):
        writes = []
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
                    self._refresh(now)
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
                    self._refresh(now)
                    self._check_cutover(payload)
                if self.control != enabled:
                    self.hass.config_entries.async_update_entry(
                        self.entry, options={**self.entry.options, "control": enabled}
                    )
                writes = self._refresh(now)
            elif operation != "status":
                raise Invalid("Onbekende migratieactie.")
        await self._apply(writes)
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
                key: fingerprint(value) for key, value in self.data["series"].items()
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

    def _refresh(self, now):
        """Recompute room programs and publish them. Returns pending thermostat writes.

        Runs under ``self.lock`` and never waits on a thermostat; ``_apply`` does that.
        """
        control = self.control
        if control and not self._control_active:
            # Switching from simulation to control applies every current program once.
            self.control_state = {}
        self._control_active = control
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
        future, writes = {}, []
        for r, upcoming in pending.items():
            room = self.data["rooms"][r]
            slots = [e for e in rows if r in e["rooms"]]
            current = [e for e in slots if e["start"] <= now < e["ends"][r]]
            nxt = upcoming[0] if upcoming else None
            preheat = bool(nxt) and nxt["start"] - now <= room["preheat"] * 60
            state, value = step(
                self.control_state.get(r),
                [{"ref": e["id"] + "/" + e["key"], "goal": e["rooms"][r]} for e in current],
                {"ref": nxt["id"] + "/" + nxt["key"], "goal": nxt["rooms"][r]}
                if preheat
                else None,
                room["idle"],
            )
            entity = room["climate"]
            if value is not None and control and entity:
                writes.append((r, entity, value, state))
            else:
                self.control_state[r] = state
                if not (control and entity):
                    self._errors.pop(r, None)
            goal = state["goal"]
            if len(current) > 1 and control and entity:
                # During an overlap the thermostat keeps what is set, possibly by hand.
                live = self.hass.states.get(entity)
                if live is not None and isinstance(
                    live.attributes.get("temperature"), (int, float)
                ):
                    goal = live.attributes["temperature"]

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
                    planned_end=e["end"],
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
            if r in self._errors:
                result["control_error"] = self._errors[r]
            future[r] = result
        self.status = future
        async_dispatcher_send(self.hass, SIGNAL)
        return writes

    async def _apply(self, writes):
        """Send pending setpoints outside the planning lock, in parallel."""
        if not writes:
            return
        async with self.control_lock:
            await asyncio.gather(*(self._write(*write) for write in writes))
        self.control_store.async_delay_save(lambda: self.control_state, 5)
        async_dispatcher_send(self.hass, SIGNAL)

    async def _write(self, r, entity, value, state):
        live = self.hass.states.get(entity)
        if live is None or live.state in ("unknown", "unavailable"):
            self._fail(r, state, "Thermostaat onbereikbaar")
            return
        value = clamp(value, live.attributes)
        if live.attributes.get("temperature") != value:
            try:
                async with asyncio.timeout(WRITE_TIMEOUT):
                    await self.hass.services.async_call(
                        "climate",
                        "set_temperature",
                        {"entity_id": entity, "temperature": value},
                        blocking=True,
                    )
            except Exception as err:  # noqa: BLE001 - any integration error is reported per room
                self._fail(r, state, "Instellen mislukt", err)
                return
        # Only a confirmed write completes the segment; failures retry every minute.
        self.control_state[r] = state
        self._errors.pop(r, None)
        self._warned.pop(r, None)
        if r in self.status:
            self.status[r].pop("control_error", None)

    def _fail(self, r, state, message, err=None):
        self._errors[r] = message
        if r in self.status:
            self.status[r]["control_error"] = message
        if self._warned.get(r) != state["seg"]:
            self._warned[r] = state["seg"]
            _LOGGER.warning(
                "%s voor %s: %s",
                message,
                self.data["rooms"].get(r, {}).get("name", r),
                err or "geen verbinding",
            )
