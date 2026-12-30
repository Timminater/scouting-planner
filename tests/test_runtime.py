"""Runtime behaviour against a fake thermostat, without a Home Assistant install."""

import asyncio
from datetime import datetime
import importlib
import json
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

ZONE = ZoneInfo("Europe/Amsterdam")
package = ModuleType("runtime_test_component")
package.__path__ = [
    str(Path(__file__).resolve().parents[1] / "custom_components/scouting_planner")
]
sys.modules[package.__name__] = package


def at(text):
    return datetime.fromisoformat(text).replace(tzinfo=ZONE)


class RuntimeControlTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.now = at("2027-01-08T12:00")
        self.saved = []
        store = SimpleNamespace(
            async_save=AsyncMock(),
            async_delay_save=lambda fn, _delay: self.saved.append(fn()),
        )
        modules = {
            "homeassistant.helpers.storage": SimpleNamespace(Store=lambda *_: store),
            "homeassistant.helpers.dispatcher": SimpleNamespace(
                async_dispatcher_send=lambda *_: None
            ),
            "homeassistant.util": SimpleNamespace(
                dt=SimpleNamespace(utcnow=lambda: self.now)
            ),
        }
        self.patcher = patch.dict(sys.modules, modules)
        self.patcher.start()
        sys.modules.pop(package.__name__ + ".runtime", None)
        runtime_module = importlib.import_module(package.__name__ + ".runtime")
        self.thermostat = SimpleNamespace(
            state="heat",
            attributes={
                "temperature": 10,
                "min_temp": 5,
                "max_temp": 30,
                "target_temp_step": 0.5,
            },
        )
        self.fail = False
        self.calls = []

        async def call(domain, service, data, *, blocking):
            self.calls.append(data["temperature"])
            if self.fail:
                raise RuntimeError("radio timeout")
            self.thermostat.attributes["temperature"] = data["temperature"]

        self.hass = SimpleNamespace(
            states={"climate.zaal": self.thermostat},
            async_add_executor_job=asyncio.to_thread,
            services=SimpleNamespace(async_call=call),
        )
        entry = SimpleNamespace(entry_id="t", options={"control": True}, data={})
        self.runtime = runtime_module.Runtime(self.hass, entry, ZONE)
        await self.runtime.mutate(
            "room", {"name": "Zaal", "idle": 14, "climate": "climate.zaal"}, "tim"
        )
        self.room = next(iter(self.runtime.data["rooms"]))

    async def asyncTearDown(self):
        self.patcher.stop()

    async def book(self, title, start, end, goal):
        await self.runtime.mutate(
            "create",
            dict(
                title=title,
                kind="opkomst",
                start=start,
                end=end,
                rooms={self.room: goal},
                shared=True,
                weekly=False,
            ),
            "tim",
        )

    async def tick(self, text):
        self.now = at(text)
        await self.runtime.tick(self.now)
        return self.runtime.status[self.room]

    async def test_waiting_command_discarded_on_simulation_or_new_program(self):
        await self.book("A", "2027-01-08T18:00", "2027-01-08T19:00", 18)
        rt = self.runtime
        async with rt.control_lock:
            pending = asyncio.create_task(self.tick("2027-01-08T18:00"))
            await asyncio.sleep(0)
            rt.entry.options["control"] = False
            await self.tick("2027-01-08T18:01")
            self.assertFalse(rt.summary()["control"])
            self.assertEqual(rt.status[self.room]["panel_state"], "simulatie")
        await pending
        self.assertEqual(self.calls, [14])

    async def test_rollback_waits_for_service_and_invalidates_completion(self):
        started, release = asyncio.Event(), asyncio.Event()

        async def service(domain, action, data, **kw):
            started.set()
            await release.wait()
            self.thermostat.attributes["temperature"] = 18

        self.hass.services.async_call = service
        self.hass.config_entries = SimpleNamespace(
            async_update_entry=lambda entry, options: setattr(entry, "options", options)
        )
        await self.book("A", "2027-01-08T18:00", "2027-01-08T19:00", 18)
        first = asyncio.create_task(self.tick("2027-01-08T18:00"))
        await started.wait()
        rt = self.runtime
        rollback = asyncio.create_task(
            rt.scheduler_migration("control", {"enabled": False}, "admin")
        )
        await asyncio.sleep(0)
        self.assertFalse(rollback.done())
        self.assertFalse(rt.control)
        release.set()
        await asyncio.gather(first, rollback)
        self.assertFalse(rt.control)

    async def test_pending_rebind_cannot_write_old_thermostat(self):
        await self.book("A", "2027-01-08T18:00", "2027-01-08T19:00", 18)
        rt = self.runtime
        other = self.hass.states["climate.other"] = SimpleNamespace(
            state="heat", attributes={"temperature": 11}
        )
        devices = []

        async def service(domain, action, data, **kw):
            devices.append(data["entity_id"])
            other.attributes["temperature"] = data["temperature"]

        self.hass.services.async_call = service
        async with rt.control_lock:
            first = asyncio.create_task(self.tick("2027-01-08T18:00"))
            await asyncio.sleep(0)
            second = asyncio.create_task(
                rt.mutate(
                    "room",
                    dict(id=self.room, name="Zaal", idle=14, climate="climate.other"),
                    "tim",
                )
            )
            async with asyncio.timeout(2):
                while rt.data["rooms"][self.room]["climate"] != "climate.other":
                    await asyncio.sleep(0.001)
        await asyncio.gather(first, second)
        self.assertEqual(devices, ["climate.other"])
        self.assertEqual(other.attributes["temperature"], 18)

    async def test_delayed_echo_survives_unrelated_refresh(self):
        await self.book("A", "2027-01-08T18:00", "2027-01-08T19:00", 18)
        called = asyncio.Event()

        async def service(*args, **kw):
            called.set()

        self.hass.services.async_call = AsyncMock(side_effect=service)
        first = asyncio.create_task(self.tick("2027-01-08T18:00"))
        await called.wait()
        second = asyncio.create_task(self.tick("2027-01-08T18:00"))
        await asyncio.sleep(0.01)
        self.thermostat.attributes["temperature"] = 18
        await asyncio.gather(first, second)
        self.assertEqual(self.hass.services.async_call.await_count, 1)
        self.assertEqual(self.runtime.status[self.room]["panel_state"], "besturing")
        self.assertNotIn("control_error", self.runtime.status[self.room])

    async def test_two_concurrent_edits_keep_first_and_refuse_stale(self):
        await self.book("A", "2027-01-08T18:00", "2027-01-08T19:00", 18)
        rt = self.runtime
        e = rt.view("2027-01-08", 1)["events"][0]
        spec = rt.data["series"][e["id"]]["spec"]
        result = await asyncio.gather(
            *[
                rt.mutate(
                    "edit",
                    dict(spec, title=label, id=e["id"], key=e["key"], rev=e["rev"]),
                    label,
                )
                for label in ["A1", "A2"]
            ],
            return_exceptions=True,
        )
        self.assertEqual(sum(isinstance(r, dict) for r in result), 1)
        self.assertEqual(sum(type(r).__name__ == "Stale" for r in result), 1)

    async def test_unconfirmed_retries_limited_then_late_ack_and_manual(self):
        await self.book("A", "2027-01-08T18:00", "2027-01-08T20:00", 18)
        call = self.hass.services.async_call = AsyncMock()
        with patch.object(sys.modules[self.runtime.__module__], "CONFIRM_SECONDS", 0):
            for m in range(5):
                status = await self.tick(f"2027-01-08T18:0{m}")
                self.assertIn("Geen bevestiging", status["control_error"])
                self.assertEqual(status["panel_state"], "fout")
        self.assertEqual(call.await_count, 3)
        self.thermostat.attributes["temperature"] = 18.01
        self.assertNotIn("control_error", await self.tick("2027-01-08T18:05"))
        self.thermostat.attributes["temperature"] = 17
        await self.tick("2027-01-08T18:06")
        self.assertEqual(call.await_count, 3)

    async def test_new_binding_initialises_even_when_segment_same(self):
        other = SimpleNamespace(state="heat", attributes={"temperature": 22})
        self.hass.states["climate.other"] = other

        async def service(domain, action, data, **kw):
            self.assertEqual(data["entity_id"], "climate.other")
            other.attributes["temperature"] = data["temperature"]

        self.hass.services.async_call = service
        await self.runtime.mutate(
            "room",
            dict(id=self.room, name="Zaal", idle=14, climate="climate.other"),
            "tim",
        )
        self.assertEqual(other.attributes["temperature"], 14)

    async def test_fan_is_preserved_and_supported_goal_shown(self):
        self.thermostat.state = "fan_only"
        self.thermostat.attributes["max_temp"] = 20
        await self.book("A", "2027-01-08T18:00", "2027-01-08T19:00", 22)
        status = await self.tick("2027-01-08T18:00")
        self.assertEqual((status["target"], status["active"][0]["goal"]), (20, 20))
        self.assertIn("ventilatie", status["control_error"])
        self.assertEqual(self.calls, [14])
        self.thermostat.state = "heat"
        await self.tick("2027-01-08T18:01")
        self.assertEqual(self.calls, [14, 20])

    async def test_options_flow_requires_safe_activation_and_preserves_switches(self):
        class MockFlow:
            def __init_subclass__(cls, **kwargs):
                pass

            def async_create_entry(self, **kw):
                return {"type": "approved", **kw}

            def async_show_form(self, **kw):
                return {"type": "form", **kw}

        modules = {
            "voluptuous": SimpleNamespace(
                Schema=lambda x: x, Required=lambda name, **kw: name
            ),
            "homeassistant": SimpleNamespace(
                config_entries=SimpleNamespace(
                    OptionsFlow=MockFlow, ConfigFlow=MockFlow
                )
            ),
            "homeassistant.core": SimpleNamespace(callback=lambda x: x),
        }
        with patch.dict(sys.modules, modules):
            flow = importlib.import_module(
                package.__name__ + ".config_flow"
            ).PlannerOptions()
            rt = self.runtime
            flow.config_entry = rt.entry
            flow.hass = SimpleNamespace(data={"scouting_planner": rt})
            switch = "switch.schedule_scouts"
            rt.entry.options = {"control": False, "scheduler_switches": [switch]}

            async def enable():
                return await flow.async_step_init({"control": True})

            self.assertEqual((await enable())["errors"]["base"], "scheduler_active")
            self.hass.states[switch] = SimpleNamespace(state="on")
            self.assertEqual((await enable())["errors"]["base"], "scheduler_active")
            self.hass.states[switch].state = "off"
            self.thermostat.state = "fan_only"
            self.assertEqual((await enable())["errors"]["base"], "check_thermostats")
            self.thermostat.state = "heat"
            self.assertTrue((await enable())["data"]["control"])
            rt.data["scheduler_imports"] = {"x": {"rooms": {"climate.zaal": self.room}}}
            self.assertEqual((await enable())["errors"]["base"], "use_migration")
            rt.entry.options["control"] = True
            disabled = await flow.async_step_init({"control": False})
            self.assertEqual(
                disabled["data"], {"control": False, "scheduler_switches": [switch]}
            )

    async def test_scheduler_blocks_normal_activation_and_writes(self):
        rt = self.runtime
        self.assertIsNone(rt.manual_activation_error())
        key = "switch.schedule_welpen"
        self.hass.states[key] = SimpleNamespace(
            entity_id=key, state="on", attributes={"entities": ["climate.zaal"]}
        )
        self.assertEqual(rt.manual_activation_error(), "scheduler_active")
        await self.book("A", "2027-01-08T18:00", "2027-01-08T19:00", 18)
        status = await self.tick("2027-01-08T18:00")
        self.assertIn("Scheduler", status["control_error"])
        self.assertEqual(self.calls, [14])
        self.hass.states[key].state = "off"
        self.assertEqual(rt.manual_activation_error(), "check_thermostats")
        rt.data["scheduler_imports"] = {"x": {"rooms": {}}}
        self.assertEqual(rt.manual_activation_error(), "use_migration")

    async def test_simultaneous_preheat_chooses_hottest_in_both_orders(self):
        await self.runtime.mutate(
            "room",
            dict(
                id=self.room, name="Zaal", idle=14, climate="climate.zaal", preheat=30
            ),
            "tim",
        )
        for day, temps in (("08", [16, 20]), ("09", [20, 16])):
            for i, temp in enumerate(temps):
                await self.book(
                    str(i), f"2027-01-{day}T18:00", f"2027-01-{day}T19:00", temp
                )
            status = await self.tick(f"2027-01-{day}T17:30")
            self.assertEqual(status["target"], 20)
            await self.tick(f"2027-01-{day}T18:00")
            self.assertEqual(self.thermostat.attributes["temperature"], 20)
            await self.tick(f"2027-01-{day}T19:00")

    async def test_manual_change_and_overlap_follow_the_rules(self):
        self.assertEqual(self.calls, [14])  # Control on: base temperature applied once.
        await self.book("Welpen", "2027-01-08T18:00", "2027-01-08T20:00", 18)
        await self.book("Scouts", "2027-01-08T19:00", "2027-01-08T21:30", 20)
        await self.tick("2027-01-08T18:00")
        self.assertEqual(self.calls, [14, 18])
        self.thermostat.attributes["temperature"] = 21  # Raised on the wall display.
        await self.tick("2027-01-08T18:30")
        await self.tick("2027-01-08T19:00")  # Scouts join: keep 21.
        status = await self.tick("2027-01-08T19:30")
        self.assertEqual(self.calls, [14, 18])
        self.assertEqual((status["mode"], status["target"]), ("actief", 21))
        status = await self.tick("2027-01-08T20:00")  # Welpen leave: Scouts' setpoint.
        self.assertEqual(self.calls, [14, 18, 20])
        self.assertEqual(status["target"], 20)
        await self.tick("2027-01-08T21:30")
        self.assertEqual(self.calls, [14, 18, 20, 14])

    async def test_view_lists_bookings_with_revision_owner_and_status(self):
        await self.book("Welpen", "2027-01-08T18:00", "2027-01-08T20:00", 18)
        view = self.runtime.view("2026-12-28", 42, {"tim": "Tim"})
        self.assertEqual(view["version"], self.runtime.data["version"])
        self.assertEqual(view["status"][self.room]["mode"], "basis")
        event = view["events"][0]
        self.assertEqual((event["title"], event["owner_name"]), ("Welpen", "Tim"))
        self.assertEqual(len(event["rev"]), 12)
        self.assertNotIn("owner", event)

    async def test_room_programs_use_their_own_planned_end(self):
        await self.runtime.mutate("room", {"name": "Keuken", "idle": 13}, "tim")
        kitchen = list(self.runtime.data["rooms"])[-1]
        await self.runtime.mutate(
            "create",
            dict(
                title="Verkenners",
                kind="opkomst",
                start="2027-01-08T19:00",
                end="2027-01-08T21:00",
                rooms={self.room: 18, kitchen: 19},
                extra_minutes={kitchen: 60},
                repeat="weekly",
            ),
            "tim",
        )
        upcoming = json.loads(self.runtime.status[kitchen]["upcoming_json"])
        self.assertEqual(upcoming[0]["time"], "08-01 19:00-22:00")
        await self.tick("2027-01-08T19:00")
        hall = await self.tick("2027-01-08T21:00")
        self.assertEqual((hall["mode"], hall["target"]), ("basis", 14))
        self.assertEqual(self.calls, [14, 18, 14])
        status = self.runtime.status[kitchen]
        self.assertEqual((status["mode"], status["target"]), ("actief", 19))
        slot = json.loads(status["active_json"])[0]
        self.assertEqual(slot["planned_end"], at("2027-01-08T22:00").timestamp())
        self.assertEqual(slot["end"], slot["planned_end"])
        await self.tick("2027-01-08T22:00")
        self.assertEqual(self.runtime.status[kitchen]["mode"], "basis")

    async def test_wall_display_gets_four_upcoming_monthly_bookings(self):
        await self.runtime.mutate(
            "create",
            dict(
                title="Welpen",
                kind="opkomst",
                start="2027-01-31T19:00",
                end="2027-01-31T21:00",
                rooms={self.room: 18},
                repeat="monthly",
            ),
            "tim",
        )
        status = await self.tick("2027-01-31T21:01")
        programme = json.loads(status["upcoming_json"])
        self.assertEqual(
            [slot["time"] for slot in programme],
            [
                "28-02 19:00-21:00",
                "31-03 19:00-21:00",
                "30-04 19:00-21:00",
                "31-05 19:00-21:00",
            ],
        )

    async def test_failed_write_is_reported_and_retried_without_repeating_success(self):
        await self.book("Welpen", "2027-01-08T18:00", "2027-01-08T20:00", 18.3)
        self.fail = True
        status = await self.tick("2027-01-08T18:00")
        self.assertEqual(status["control_error"], "Instellen mislukt")
        await self.tick("2027-01-08T18:01")
        self.fail = False
        status = await self.tick("2027-01-08T18:02")
        self.assertNotIn("control_error", status)
        await self.tick("2027-01-08T18:03")
        # 18.3 °C is rounded to the thermostat's 0.5 step and sent until it succeeds.
        self.assertEqual(self.calls, [14, 18.5, 18.5, 18.5])
        self.assertEqual(self.saved[-1][self.room]["seg"][0], "book")


if __name__ == "__main__":
    unittest.main()
