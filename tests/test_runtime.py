"""Runtime behaviour against a fake thermostat, without a Home Assistant install."""

from datetime import datetime
import importlib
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
            attributes={"temperature": 10, "min_temp": 5, "max_temp": 30, "target_temp_step": 0.5},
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
