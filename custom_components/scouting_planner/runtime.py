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
    repeat_of,
    require,
    revision,
    windows,
)

DOMAIN = "scouting_planner"
SIGNAL = DOMAIN + "_update"
WRITE_TIMEOUT = 20
CONFIRM_SECONDS = 2
MAX_ATTEMPTS = 3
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
        self._attempts = {}
        self._generation = 0
        self._desired = {}
        self.stopped = False

    @property
    def control(self):
        return not self.stopped and self.entry.options.get(
            "control", self.entry.data.get("control", False)
        )

    def scheduler_conflict(self, entity):
        """Check registered migration switches and live scheduler targets."""
        known = set(self.entry.options.get("scheduler_switches", ()))
        for record in self.data.get("scheduler_imports", {}).values():
            if entity in record["rooms"]:
                known.update(record.get("switches", []))
        for key in known:
            switch = self.hass.states.get(key)
            if switch is None or switch.state != "off":
                return key
        states = self.hass.states
        switches = (
            states.async_all("switch")
            if hasattr(states, "async_all")
            else [s for k, s in states.items() if k.startswith("switch.")]
        )
        for switch in switches:
            name = getattr(switch, "entity_id", "")
            attrs = getattr(switch, "attributes", {})
            if not name.startswith("switch.schedule_") or switch.state != "on":
                continue
            targets = attrs.get("entities") or attrs.get("entity_id")
            if not targets or entity in targets:
                return name
        return None

    def manual_activation_error(self):
        if self.data.get("scheduler_imports"):
            return "use_migration"
        for room_id, room in self.data["rooms"].items():
            entity = room["climate"]
            if not entity or room["archived"]:
                continue
            live = self.hass.states.get(entity)
            if self.scheduler_conflict(entity):
                return "scheduler_active"
            if (
                not live
                or live.state not in ("heat", "auto")
                or self.status.get(room_id, {}).get("active")
            ):
                return "check_thermostats"
        return None

    async def drain(self):
        """Barrier for already dispatched service calls before changing owners."""
        async with self.control_lock:
            pass

    def summary(self):
        """Small payload for live subscribers: plan revision and room states."""
        return {
            "version": self.data["version"],
            "control": self.control,
            "status": {
                r: {
                    "target": s["target"],
                    "actual": s.get("actual"),
                    "warning": s.get("warning"),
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
            rooms={r: {**v, "rev": revision(v)} for r, v in self.data["rooms"].items()},
            events=rows,
            timezone=str(self.zone),
            **self.summary(),  # version and room status
        )

    async def mutate(self, action, payload, user, panel=False, preview=False):
        # change() copies its input. Published calendar snapshots are immutable.
        # Let control/rollback run even while a long preview is being calculated.
        snapshot = self.data
        now = int(dt_util.utcnow().timestamp())
        shared_rooms = set()
        candidate = await self.hass.async_add_executor_job(
            change, snapshot, action, payload, user, now, self.zone, panel, shared_rooms
        )
        async with self.lock:
            if snapshot is not self.data:
                # Replay on the latest state under the lock. Revision and end
                # checks still reject two writers changing the same occurrence.
                shared_rooms = set()
                now = int(dt_util.utcnow().timestamp())
                candidate = await self.hass.async_add_executor_job(
                    change,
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
            if self.control and action == "room":
                entity = payload.get("climate")
                if entity:
                    require(
                        not self.scheduler_conflict(entity),
                        "Controleer eerst de actieve Scheduler-regels.",
                    )
            await self.store.async_save(candidate)
            self.data = candidate
            writes = self._refresh(int(dt_util.utcnow().timestamp()))
        await self._apply(writes)
        return {"version": self.data["version"], "shared_rooms": sorted(shared_rooms)}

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
                candidate, record = await self.hass.async_add_executor_job(
                    stage_import,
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
                        self.entry,
                        options={
                            **self.entry.options,
                            "control": enabled,
                            **(
                                {"scheduler_switches": payload["switches"]}
                                if enabled
                                else {}
                            ),
                        },
                    )
                writes = self._refresh(now)
            elif operation != "status":
                raise Invalid("Onbekende migratieactie.")
        await self._apply(writes)
        if operation == "control" and not enabled:
            await self.drain()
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
        require(
            set(record.get("switches", [])) <= set(switches),
            "Er ontbreken Scheduler-schakelaars van de import.",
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
        self._generation += 1
        self._desired = {}
        control = self.control
        if not control:
            self._attempts.clear()
            self._errors.clear()
        if control and not self._control_active:
            # Switching from simulation to control applies every current program once.
            self.control_state = {}
        self._control_active = control
        local = datetime.fromtimestamp(now, self.zone).date()
        lo = instant(datetime.combine(local, time()), self.zone)
        hi = instant(datetime.combine(local + DAY, time()), self.zone)
        # Allow four upcoming dates even if one occurrence is skipped for DST.
        horizon_by_repeat = {"biweekly": 71, "monthly": 156}
        horizon = max(
            (
                horizon_by_repeat.get(repeat_of(s), 36)
                for s in self.data["series"].values()
            ),
            default=36,
        )
        scanned_through = instant(
            datetime.combine(local + horizon * DAY, time()), self.zone
        )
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
            end += max(21, horizon - 36) * 86400
            if end <= scanned_through:
                continue
            for event in events(self.data, max(scanned_through, start), end, self.zone):
                if event["start"] < scanned_through:
                    continue
                # Keep the surrounding events to label overlaps in sparse rooms too.
                rows.append(event)
                for room_id in event["rooms"].keys() & pending.keys():
                    if len(pending[room_id]) < 4:
                        pending[room_id].append(event)
            scanned_through = end
        future, writes = {}, []
        for r, upcoming in pending.items():
            room = self.data["rooms"][r]
            slots = [e for e in rows if r in e["rooms"]]
            current = [e for e in slots if e["start"] <= now < e["ends"][r]]
            current.sort(key=lambda e: (e["start"], -e["rooms"][r], e["id"], e["key"]))
            nxt = upcoming[0] if upcoming else None
            preheat = bool(nxt) and nxt["start"] - now <= room["preheat"] * 60
            entity = room["climate"]
            live = self.hass.states.get(entity) if entity else None
            previous = self.control_state.get(r)
            if previous and previous.get("entity", entity) != entity:
                previous = None
                self._errors.pop(r, None)
                self._attempts.pop(r, None)
            # Include all simultaneous bookings in preheat, even beyond display slot four.
            first = max(
                (e for e in slots if preheat and e["start"] == nxt["start"]),
                key=lambda e: e["rooms"][r],
                default=None,
            )
            state, value = step(
                previous,
                [
                    {
                        "ref": e["id"] + "/" + e["key"],
                        "goal": e["rooms"][r],
                        "start": e["start"],
                    }
                    for e in current
                ],
                {"ref": first["id"] + "/" + first["key"], "goal": first["rooms"][r]}
                if first
                else None,
                room["idle"],
            )
            state = {**state, "entity": entity}
            attrs = live.attributes if live else {}
            goal = clamp(state["goal"], attrs)
            actual = attrs.get("temperature")
            warning = (
                f"Doel aangepast aan thermostaat ({goal:g} °C)"
                if state["goal"] != goal
                else None
            )
            if control and entity:
                error = self._blocked(entity, live)
                if error:
                    self._errors[r] = error
                    self._attempts.pop(r, None)
                elif value is not None:
                    if r not in self._errors:
                        self._errors[r] = "Wacht op bevestiging"
                    self._desired[r] = (state, goal)
                    writes.append((self._generation, r, entity, goal, state))
                else:
                    self.control_state[r] = state
                    self._errors.pop(r, None)
                    self._attempts.pop(r, None)
            else:
                self.control_state[r] = state
                self._errors.pop(r, None)
                self._attempts.pop(r, None)
            if (
                len(current) > 1
                and control
                and value is None
                and isinstance(actual, (int, float))
            ):
                goal = actual

            def slot(e, r=r, attrs=attrs):
                # Wall entities expose booking type, never a private rental title.
                title = e["title"] if e["kind"] == "opkomst" else "Verhuur"
                return dict(
                    id=e["id"],
                    key=e["key"],
                    kind=e["kind"],
                    title=title,
                    start=e["start"],
                    end=e["ends"][r],
                    planned_end=e["planned_ends"][r],
                    goal=clamp(e["rooms"][r], attrs),
                )

            result = dict(
                room_id=r,
                target=goal,
                actual=actual,
                warning=warning,
                control=bool(control and entity),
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
                        "start": event["start"],
                        "end": event["ends"][r],
                        # The wall display labels only actual overlaps in this room.
                        "shared": any(
                            other is not event
                            and other["start"] < event["ends"][r]
                            and event["start"] < other["ends"][r]
                            for other in slots
                        ),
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
            result["panel_state"] = self._panel_state(result)
            future[r] = result
        self.status = future
        async_dispatcher_send(self.hass, SIGNAL)
        return writes

    @staticmethod
    def _panel_state(status):
        if not status["control"]:
            return "simulatie"
        if status.get("control_error") == "Wacht op bevestiging":
            return "wachten"
        return "fout" if status.get("control_error") else "besturing"

    def _blocked(self, entity, live):
        if live is None or live.state in ("unknown", "unavailable"):
            return "Thermostaat onbereikbaar"
        if live.state not in ("heat", "auto"):
            return (
                "Alleen ventilatie"
                if live.state == "fan_only"
                else "Verwarming staat uit"
            )
        if self.scheduler_conflict(entity):
            return "Controleer Scheduler"
        return None

    async def _apply(self, writes):
        if not writes:
            return
        async with self.control_lock:
            await asyncio.gather(*(self._write(*write) for write in writes))
            self.control_store.async_delay_save(lambda: self.control_state, 5)
            for status in self.status.values():
                status["panel_state"] = self._panel_state(status)
            async_dispatcher_send(self.hass, SIGNAL)

    async def _write(self, generation, r, entity, value, state):
        def current():
            room = self.data["rooms"].get(r)
            return (
                self.control
                and self._desired.get(r) == (state, value)
                and room
                and not room["archived"]
                and room["climate"] == entity
            )

        # Only the newest batch can start an action. A call already sent can
        # still acknowledge the same goal after an unrelated planner refresh.
        if (
            generation != self._generation
            or not current()
            or self.control_state.get(r) == state
        ):
            return
        live = self.hass.states.get(entity)
        error = self._blocked(entity, live)
        if error:
            self._fail(r, state, error)
            return

        def confirmed():
            device = self.hass.states.get(entity)
            if not device or device.state not in ("heat", "auto"):
                return False
            actual = device.attributes.get("temperature")
            step_size = device.attributes.get("target_temp_step") or 0.1
            return (
                isinstance(actual, (int, float)) and abs(actual - value) < step_size / 2
            )

        if not confirmed():
            request = (state, value)
            previous, count, last = self._attempts.get(r, (None, 0, 0))
            now = int(dt_util.utcnow().timestamp())
            if previous != request:
                count = 0
            elif count >= MAX_ATTEMPTS or now - last < 30:
                return
            self._attempts[r] = (request, count + 1, now)
            # A different phase arriving mid-call must re-evaluate the device.
            self.control_state.pop(r, None)
            self._errors[r] = self.status[r]["control_error"] = "Wacht op bevestiging"
            self.status[r]["panel_state"] = "wachten"
            async_dispatcher_send(self.hass, SIGNAL)
            try:
                async with asyncio.timeout(WRITE_TIMEOUT):
                    await self.hass.services.async_call(
                        "climate",
                        "set_temperature",
                        {"entity_id": entity, "temperature": value},
                        blocking=True,
                    )
                    for _ in range(int(CONFIRM_SECONDS * 10)):
                        if not current() or confirmed():
                            break
                        await asyncio.sleep(0.1)
            except Exception as err:
                if current():
                    self._fail(r, state, "Instellen mislukt", err)
                return
            if not current():
                return
            if not confirmed():
                self._fail(r, state, "Geen bevestiging van thermostaat")
                return
        self.control_state[r] = state
        self._attempts.pop(r, None)
        self._errors.pop(r, None)
        self._warned.pop(r, None)
        self.status[r]["actual"] = self.hass.states.get(entity).attributes[
            "temperature"
        ]
        self.status[r].pop("control_error", None)

    def _fail(self, r, state, message, err=None):
        if self._attempts.get(r, (None, 0))[1] >= MAX_ATTEMPTS:
            message += " (3 pogingen)"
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
