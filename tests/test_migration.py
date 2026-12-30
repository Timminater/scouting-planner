"""Regression tests for the import transaction and the cutover recovery journal."""

from copy import deepcopy
import asyncio
from datetime import datetime, timedelta
import importlib
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4
from zoneinfo import ZoneInfo

from tools import migrate_scheduler as script

# Load the pure domain modules independently of Home Assistant's entry point.
package = ModuleType("migration_test_component")
package.__path__ = [
    str(Path(__file__).resolve().parents[1] / "custom_components/scouting_planner")
]
sys.modules[package.__name__] = package
planner = importlib.import_module(package.__name__ + ".planner")
domain = importlib.import_module(package.__name__ + ".migration")
ZONE = ZoneInfo("Europe/Amsterdam")
URL = "https://ha.example.test"
HEATERS = list(script.ROOMS.values())


def rule(name, weekdays, goals, start="16:00:00", stop="21:00:00", enabled=True):
    return {
        "entity_id": f"switch.schedule_{name.lower()}",
        "name": name,
        "enabled": enabled,
        "weekdays": weekdays,
        "repeat_type": "repeat",
        "next_entries": [0],
        "timeslots": [
            {
                "start": start,
                "stop": stop,
                "conditions": [],
                "actions": [
                    {
                        "entity_id": entity,
                        "service": "climate.set_temperature",
                        "service_data": {"temperature": value},
                    }
                    for entity, value in goals.items()
                ],
            }
        ],
    }


class FakeHA:
    def __init__(self):
        self.now = int(datetime.now(ZONE).timestamp())
        self.data = planner.initial()
        self.thermostats = dict.fromkeys(HEATERS, 12)
        self.rules = [
            rule("Welpen", ["fri"], {HEATERS[0]: 18, HEATERS[1]: 17}),
            rule(
                "BSO", ["mon", "tue", "thu"], {HEATERS[3]: 17}, "11:25:00", "17:59:00"
            ),
            rule(
                "Nacht", ["daily"], dict.fromkeys(HEATERS, 12), "03:00:00", "06:00:00"
            ),
            rule("Pivo", ["fri"], {HEATERS[1]: 18}, enabled=False),
        ]
        self.control = False
        self.fail_at = None
        self.fail_before = False
        self.wrong_goal = False
        self.writes = []

    def begin_write(self, key):
        if key == self.fail_at and self.fail_before:
            self.fail_at = None
            raise script.ConnectionLost(key)
        self.writes.append(key)

    def end_write(self, key):
        if key == self.fail_at and not self.fail_before:
            self.fail_at = None
            raise script.ConnectionLost(key)

    def request(self, command, **fields):
        if command == "scheduler":
            return deepcopy(self.rules)
        if command == "get_states":
            return [
                {"entity_id": e, "state": "heat", "attributes": {"temperature": target}}
                for e, target in self.thermostats.items()
            ] + [
                {
                    "entity_id": row["entity_id"],
                    "state": "on" if row["enabled"] else "off",
                    "attributes": {},
                }
                for row in self.rules
            ]
        if command == "call_service":
            entity = fields["target"]["entity_id"]
            enabled = fields["service"] == "turn_on"
            key = (entity, enabled)
            self.begin_write(key)
            if enabled and self.control:
                raise AssertionError(
                    "Scheduler opnieuw geactiveerd terwijl de planner nog schrijft"
                )
            next(row for row in self.rules if row["entity_id"] == entity)["enabled"] = (
                enabled
            )
            self.end_write(key)
            return None
        assert command == script.API
        operation, payload = fields["operation"], fields["payload"]
        if operation == "import":
            self.begin_write(("import", True))
            candidate, record = domain.stage_import(
                self.data,
                payload["id"],
                payload["rooms"],
                payload["bookings"],
                "admin",
                self.now,
                ZONE,
            )
            if candidate is not self.data:
                assert payload["version"] == self.data["version"]
                self.data = candidate
            self.end_write(("import", True))
            return {"import": record, "version": self.data["version"]}
        if operation == "delta":
            return domain.planning_delta(self.data, payload["baseline"], self.now, ZONE)
        if operation == "control":
            enabled = payload["enabled"]
            self.begin_write(("planner", enabled))
            if enabled:
                assert not any(row["enabled"] for row in self.rules)
                assert payload["version"] == self.data["version"]
                if not self.wrong_goal:
                    for row in self.data["rooms"].values():
                        self.thermostats[row["climate"]] = row["idle"]
            self.control = enabled
            self.end_write(("planner", enabled))
        return {
            "entry_id": "planner-entry",
            "timezone": str(ZONE),
            "version": self.data["version"],
            "control": self.control,
            "bindings": {
                key: room["climate"] for key, room in self.data["rooms"].items()
            },
            "rooms": {
                key: {"active": [], "target": room["idle"]}
                for key, room in self.data["rooms"].items()
            },
            "series": {
                key: domain.fingerprint(value)
                for key, value in self.data["series"].items()
            },
            "imports": self.data.get("scheduler_imports", {}),
        }


class MigrationTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.path = Path(work.name) / "migratie.json"
        self.ha = FakeHA()
        self.migration = script.Migration(self.ha, URL, self.path, verify_timeout=0)

    def reviewed(self):
        self.migration.make_plan()
        plan = script.load(self.path)
        plan["goedgekeurd"] = True
        for room in plan["ruimtes"]:
            room.update(idle=14)
        for row in plan["regels"].values():
            row["beoordeling"] = "Bevestigd voor de test"
            row["besluit"] = "overzetten"
            row["boekingen"] = row["voorstellen"]
        night = plan["regels"]["switch.schedule_nacht"]
        night.update(besluit="vervallen", boekingen=[])
        script.save(self.path, plan)
        return plan

    def test_plan_and_import_multiday_multiroom_retry_preserves_edits(self):
        plan = self.reviewed()
        self.assertEqual(self.ha.writes, [])
        self.assertEqual(len(plan["regels"]["switch.schedule_bso"]["boekingen"]), 3)
        self.migration.import_plan()
        self.assertEqual(len(self.ha.data["series"]), 4)
        multiroom = next(
            row
            for row in self.ha.data["series"].values()
            if row["spec"]["title"] == "Welpen"
        )
        self.assertEqual(len(multiroom["spec"]["rooms"]), 2)
        multiroom["spec"]["title"] = "Welpen aangepast"
        self.migration.import_plan()
        self.assertEqual(multiroom["spec"]["title"], "Welpen aangepast")
        self.assertEqual(len(self.ha.data["series"]), 4)
        self.assertFalse(self.ha.control)

    def test_activate_again_only_reports_manual_change_or_rule_drift(self):
        self.reviewed()
        self.migration.import_plan()
        self.migration.activate()
        self.ha.thermostats[HEATERS[0]] = 19.5
        writes = list(self.ha.writes)
        report = self.migration.activate()
        self.assertIn(HEATERS[0], report["handmatige_controle"])
        self.ha.rules[0]["timeslots"][0]["actions"][0]["service_data"][
            "temperature"
        ] = 16
        with self.assertRaises(script.Rejected):
            self.migration.activate()
        self.assertEqual(self.ha.writes, writes)
        self.assertTrue(self.ha.control)

    def test_extra_time_translated_to_internal_room_id(self):
        plan = self.reviewed()
        item = plan["regels"]["switch.schedule_welpen"]["boekingen"][0]
        item["extra_minutes"] = {HEATERS[0]: 45}
        script.save(self.path, plan)
        self.migration.import_plan()
        room = next(
            k for k, v in self.ha.data["rooms"].items() if v["climate"] == HEATERS[0]
        )
        spec = next(
            v["spec"]
            for v in self.ha.data["series"].values()
            if v["spec"]["title"] == "Welpen"
        )
        self.assertEqual(spec["extra_minutes"], {room: 45})

    def test_distinct_sources_can_share_a_room_on_import(self):
        plan = self.reviewed()
        row = plan["regels"]["switch.schedule_welpen"]["boekingen"]
        row.append(dict(row[0], source=row[0]["source"] + "/overlap", title="Botsing"))
        script.save(self.path, plan)
        self.migration.import_plan()
        self.assertIn(
            "Botsing", [s["spec"]["title"] for s in self.ha.data["series"].values()]
        )

    def test_invalid_temperature_still_rejects_complete_import(self):
        plan = self.reviewed()
        row = plan["regels"]["switch.schedule_welpen"]["boekingen"]
        row.append(
            dict(
                row[0],
                source=row[0]["source"] + "/invalid",
                rooms={next(iter(row[0]["rooms"])): 42},
            )
        )
        script.save(self.path, plan)
        before = domain.fingerprint(self.ha.data)
        with self.assertRaisesRegex(planner.Invalid, "temperatuur"):
            self.migration.import_plan()
        self.assertEqual(domain.fingerprint(self.ha.data), before)

    def test_source_ids_are_preserved_in_a_fresh_migration_plan(self):
        plan = self.reviewed()
        self.migration.import_plan()
        self.assertEqual(len(self.ha.data["scheduler_sources"]), 4)
        before = deepcopy(self.ha.data["series"])
        plan["id"] = str(uuid4())
        script.save(self.path, plan)
        self.migration.import_plan()
        self.assertEqual(self.ha.data["series"], before)

    def test_changed_source_stops_activation_before_any_switch_action(self):
        self.reviewed()
        self.migration.import_plan()
        self.ha.rules[0]["timeslots"][0]["stop"] = "21:30:00"
        with self.assertRaisesRegex(script.Rejected, "Scheduler-schema"):
            self.migration.activate()
        self.assertEqual(self.ha.writes, [("import", True)])

    def test_unknown_active_rule_cannot_be_omitted(self):
        plan = self.reviewed()
        del plan["regels"]["switch.schedule_bso"]
        script.save(self.path, plan)
        with self.assertRaisesRegex(script.Rejected, "nog niet beoordeeld"):
            self.migration.import_plan()

    def test_other_action_cannot_be_switched_off_with_heating(self):
        self.ha.rules[0]["timeslots"][0]["actions"].append(
            {"entity_id": "switch.buitenlicht", "service": "switch.turn_on"}
        )
        self.reviewed()
        with self.assertRaisesRegex(script.Rejected, "andere acties"):
            self.migration.import_plan()

    def test_resume_interrupted_import(self):
        self.reviewed()
        self.ha.fail_at = ("import", True)
        with self.assertRaises(script.ConnectionLost):
            self.migration.import_plan()
        self.migration.import_plan()
        self.assertEqual(len(self.ha.data["series"]), 4)

    def test_resume_before_or_after_each_cutover_write(self):
        writes = [
            (f"switch.schedule_{name}", False) for name in ("bso", "nacht", "welpen")
        ]
        writes.append(("planner", True))
        for before in (False, True):
            for cut in writes:
                with self.subTest(before=before, cut=cut):
                    self.ha = self.migration.ha = FakeHA()
                    self.path.unlink(missing_ok=True)
                    self.migration.recovery.unlink(missing_ok=True)
                    self.reviewed()
                    self.migration.import_plan()
                    self.ha.fail_at, self.ha.fail_before = cut, before
                    with self.assertRaises(script.ConnectionLost):
                        self.migration.activate()
                    actual = self.migration.status()
                    self.assertEqual(actual["fase"], "omschakelen")
                    self.assertEqual(self.migration.activate()["fase"], "actief")
                    self.assertTrue(self.ha.control)
                    self.assertEqual(self.ha.writes, [("import", True), *writes])
                    self.assertEqual(self.migration.rollback()["fase"], "teruggekeerd")
                    self.assertFalse(self.ha.control)
                    self.assertEqual(
                        [row["enabled"] for row in self.ha.rules],
                        [True, True, True, False],
                    )

    def test_failed_temperature_confirmation_restores_original_switches(self):
        self.reviewed()
        self.migration.import_plan()
        self.ha.wrong_goal = True
        with self.assertRaisesRegex(script.Rejected, "Herstelstatus: teruggekeerd"):
            self.migration.activate()
        self.assertFalse(self.ha.control)
        self.assertEqual(
            [row["enabled"] for row in self.ha.rules], [True, True, True, False]
        )

    def test_rollback_connection_loss_then_retry_and_report_delta(self):
        self.reviewed()
        self.migration.import_plan()
        self.migration.activate()
        room = next(iter(self.ha.data["rooms"]))
        start = (
            datetime.fromtimestamp(self.ha.now, ZONE).date() + timedelta(days=4)
        ).isoformat()
        booking = {
            "title": "Nieuwe huur",
            "kind": "verhuur",
            "start": start + "T07:00",
            "end": start + "T08:00",
            "rooms": {room: 16},
            "weekly": False,
            "shared": False,
        }
        self.ha.data = planner.change(
            self.ha.data, "create", booking, "admin", self.ha.now, ZONE
        )
        before = domain.fingerprint(self.ha.data)
        self.ha.fail_at = ("planner", False)
        with self.assertRaises(script.ConnectionLost):
            self.migration.rollback()
        self.assertFalse(any(row["enabled"] for row in self.ha.rules))
        result = self.migration.rollback()
        self.assertEqual(result["fase"], "teruggekeerd")
        self.assertIn(
            "Nieuwe huur",
            [item["naam"] for item in result["boekingen"]["komende_30_dagen"]],
        )
        self.assertEqual(domain.fingerprint(self.ha.data), before)

    def test_rollback_stops_planner_and_reports_edited_scheduler_rule(self):
        self.reviewed()
        self.migration.import_plan()
        self.migration.activate()
        self.ha.rules[0]["timeslots"][0]["stop"] = "22:00"
        result = self.migration.rollback()
        self.assertEqual(result["fase"], "terugkeren")
        self.assertFalse(self.ha.control)
        self.assertFalse(self.ha.rules[0]["enabled"])
        self.assertTrue(self.ha.rules[1]["enabled"])
        self.assertIn(
            "schema ontbreekt of is gewijzigd", result["handmatige_controle"][0]
        )

    def test_os_lock_is_reusable_after_exception(self):
        path = self.path.with_suffix(".lock")
        with self.assertRaises(RuntimeError):
            with script.locked(path):
                raise RuntimeError("interrupted")
        with script.locked(path):
            self.assertTrue(path.exists())


class RuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def test_import_and_cutover_check_live_switch_mode_and_calendar_revision(
        self,
    ):
        now = datetime(2027, 2, 2, 12, tzinfo=ZONE)
        store = SimpleNamespace(
            async_save=AsyncMock(), async_delay_save=lambda *_: None
        )
        ha_modules = {
            "homeassistant.helpers.storage": SimpleNamespace(Store=lambda *_: store),
            "homeassistant.helpers.dispatcher": SimpleNamespace(
                async_dispatcher_send=lambda *_: None
            ),
            "homeassistant.util": SimpleNamespace(
                dt=SimpleNamespace(utcnow=lambda: now)
            ),
        }
        entry = SimpleNamespace(entry_id="test", options={}, data={})
        states = {
            heater: SimpleNamespace(state="heat", attributes={"temperature": 12})
            for heater in HEATERS
        }
        switch = "switch.schedule_welpen"
        states[switch] = SimpleNamespace(state="on")

        async def call(domain, service, data, *, blocking):
            self.assertEqual(
                (domain, service, blocking), ("climate", "set_temperature", True)
            )
            states[data["entity_id"]].attributes["temperature"] = data["temperature"]

        hass = SimpleNamespace(
            states=states,
            async_add_executor_job=asyncio.to_thread,
            services=SimpleNamespace(async_call=AsyncMock(side_effect=call)),
            config_entries=SimpleNamespace(
                async_update_entry=lambda entry, *, options: setattr(
                    entry, "options", options
                )
            ),
        )
        with patch.dict(sys.modules, ha_modules):
            runtime = importlib.import_module(package.__name__ + ".runtime").Runtime(
                hass, entry, ZONE
            )
            migration_id = str(uuid4())
            rooms = [
                dict(name=name, climate=entity, idle=14)
                for name, entity in script.ROOMS.items()
            ]
            bookings = script.suggestions(
                rule("Welpen", ["fri"], {HEATERS[0]: 18}), HEATERS, now.date()
            )
            payload = dict(id=migration_id, rooms=rooms, bookings=bookings, version=0)
            await runtime.scheduler_migration("import", payload, "admin")
            store.async_save.assert_awaited_once()
            self.assertFalse(runtime.control)
            hass.services.async_call.assert_not_awaited()
            room_id = next(
                key
                for key, room in runtime.data["rooms"].items()
                if room["climate"] == HEATERS[0]
            )
            upcoming = json.loads(runtime.status[room_id]["upcoming_json"])
            self.assertEqual(len(upcoming), 4)
            self.assertEqual(
                [item["time"].split(" ")[0] for item in upcoming],
                ["05-02", "12-02", "19-02", "26-02"],
            )
            cutover = dict(
                id=migration_id,
                version=0,
                enabled=True,
                switches=[switch],
                modes=dict.fromkeys(HEATERS, "heat"),
            )
            with self.assertRaisesRegex(planner.Invalid, "intussen gewijzigd"):
                await runtime.scheduler_migration("control", cutover, "admin")
            cutover["version"] = 1
            with self.assertRaisesRegex(planner.Invalid, "staat niet uit"):
                await runtime.scheduler_migration("control", cutover, "admin")
            states[switch].state = "off"
            states[HEATERS[0]].state = "off"
            with self.assertRaisesRegex(planner.Invalid, "verwarmingsmodus"):
                await runtime.scheduler_migration("control", cutover, "admin")
            states[HEATERS[0]].state = "heat"
            result = await runtime.scheduler_migration("control", cutover, "admin")
            self.assertTrue(result["control"])
            self.assertTrue(
                all(
                    states[heater].attributes["temperature"] == 14 for heater in HEATERS
                )
            )
            await runtime.scheduler_migration("control", {"enabled": False}, "admin")
            self.assertFalse(runtime.control)
            self.assertEqual(len(runtime.data["series"]), 1)
            other_room = next(
                key
                for key, room in runtime.data["rooms"].items()
                if room["climate"] == HEATERS[1]
            )
            runtime.data = planner.change(
                runtime.data,
                "create",
                {
                    "title": "Particuliere naam",
                    "kind": "verhuur",
                    "start": "2027-07-01T14:00",
                    "end": "2027-07-01T16:00",
                    "rooms": {other_room: 18},
                    "shared": False,
                    "weekly": False,
                },
                "admin",
                int(now.timestamp()),
                ZONE,
            )
            await runtime.tick(now)
            self.assertEqual(
                json.loads(runtime.status[other_room]["upcoming_json"]),
                [
                    {
                        "time": "01-07 14:00-16:00",
                        "title": "Verhuur",
                        "shared": False,
                        "start": int(datetime(2027, 7, 1, 14, tzinfo=ZONE).timestamp()),
                        "end": int(datetime(2027, 7, 1, 16, tzinfo=ZONE).timestamp()),
                    }
                ],
            )


if __name__ == "__main__":
    unittest.main()
