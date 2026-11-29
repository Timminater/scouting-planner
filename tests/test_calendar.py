import importlib.util
import json
from datetime import datetime
from pathlib import Path
import unittest
from zoneinfo import ZoneInfo

source = (
    Path(__file__).resolve().parents[1]
    / "custom_components/scouting_planner/planner.py"
)
loader = importlib.util.spec_from_file_location("planner", source)
planner = importlib.util.module_from_spec(loader)
loader.loader.exec_module(planner)
Z = ZoneInfo("Europe/Amsterdam")


def epoch(value):
    return planner.instant(planner.wall(value), Z)


class CalendarTests(unittest.TestCase):
    def setUp(self):
        self.data = planner.initial()
        self.now = epoch("2027-01-01T12:00")
        self.add("room", name="Zaal", idle=14)
        self.a = next(iter(self.data["rooms"]))
        self.add("room", name="Keuken", idle=12)
        self.b = list(self.data["rooms"])[1]

    def add(self, action, **p):
        self.data = planner.change(self.data, action, p, "alice", True, self.now, Z)

    def book(self, start="2027-01-08T19:00", end="2027-01-08T21:00", **p):
        self.add(
            "create",
            **dict(
                dict(
                    start=start,
                    end=end,
                    kind="opkomst",
                    title="Welpen",
                    rooms={self.a: 18},
                    shared=False,
                    weekly=True,
                ),
                **p,
            ),
        )
        return list(self.data["series"])[-1]

    def at(self, start, end):
        return planner.events(self.data, epoch(start), epoch(end), Z)

    def test_dynamic_room_identity_archiving_and_restore(self):
        self.book(weekly=False)
        self.add("room", id=self.a, name="Grote zaal", idle=15)
        self.assertEqual(list(self.data["rooms"])[0], self.a)
        with self.assertRaisesRegex(planner.Invalid, "toekomstige"):
            self.add("archive", id=self.a)
        self.now = epoch("2027-01-09T12:00")
        self.add("archive", id=self.a)
        self.assertTrue(self.data["rooms"][self.a]["archived"])
        self.assertIn(
            self.a, self.at("2027-01-08T19:15", "2027-01-08T20:00")[0]["rooms"]
        )
        self.add("room", id=self.a, name="Grote zaal", idle=14)
        self.assertFalse(self.data["rooms"][self.a]["archived"])

    def test_unbounded_future_conflict_multiroom_is_atomic(self):
        self.book()
        before = json.dumps(self.data)
        with self.assertRaisesRegex(planner.Invalid, "al geboekt"):
            self.book(
                "2047-01-04T20:00",
                "2047-01-04T22:00",
                rooms={self.a: 18, self.b: 18},
                weekly=False,
            )
        self.assertEqual(json.dumps(self.data), before)

    def test_shared_room_requires_equal_temperature_and_consent(self):
        self.book(shared=True, rooms={self.a: 18, self.b: 16})
        self.book(shared=True, rooms={self.b: 16})
        for shared, goal in [(False, 16), (True, 17)]:
            with self.assertRaises(planner.Invalid):
                self.book(shared=shared, rooms={self.b: goal})

    def test_split_preserves_cancelled_and_moved_week(self):
        sid = self.book(rooms={self.a: 18, self.b: 17})
        self.add("cancel", id=sid, key="2027-01-22", scope="one")
        old = self.data["series"][sid]["spec"]
        self.add(
            "edit",
            id=sid,
            key="2027-01-29",
            scope="one",
            **{**old, "start": "2027-02-02T19:00", "end": "2027-02-02T20:00"},
        )
        self.add(
            "edit",
            id=sid,
            key="2027-01-15",
            scope="future",
            **{
                **old,
                "start": "2027-01-16T18:00",
                "end": "2027-01-16T20:00",
                "rooms": {self.b: 19},
            },
        )
        self.data = json.loads(json.dumps(self.data))
        dates = [
            (datetime.fromtimestamp(e["start"], Z).date().isoformat(), len(e["rooms"]))
            for e in self.at("2027-01-01T00:00", "2027-02-08T00:00")
        ]
        self.assertEqual(
            dates,
            [
                ("2027-01-08", 2),
                ("2027-01-16", 1),
                ("2027-02-02", 2),
                ("2027-02-06", 1),
            ],
        )

    def test_extension_is_per_room_and_retries_cannot_add_time(self):
        sid = self.book(rooms={self.a: 18, self.b: 16})
        self.now = epoch("2027-01-08T20:00")
        p = dict(
            id=sid,
            key="2027-01-08",
            room=self.a,
            expected_end=epoch("2027-01-08T21:00"),
        )
        self.add("extend", **p)
        with self.assertRaisesRegex(planner.Invalid, "al gewijzigd"):
            self.add("extend", **p)
        e = self.at("2027-01-08T21:10", "2027-01-08T21:20")[0]
        self.assertEqual(
            e["ends"], {self.a: p["expected_end"] + 1800, self.b: p["expected_end"]}
        )

    def test_extension_limit_and_following_booking(self):
        sid = self.book("2027-01-08T07:00", "2027-01-08T18:30", weekly=False)
        self.now = epoch("2027-01-08T18:15")
        p = dict(
            id=sid,
            key="2027-01-08",
            room=self.a,
            expected_end=epoch("2027-01-08T18:30"),
        )
        self.add("extend", **p)
        with self.assertRaisesRegex(planner.Invalid, "12 uur"):
            self.add("extend", **{**p, "expected_end": p["expected_end"] + 1800})
        sid = self.book("2027-01-09T10:00", "2027-01-09T11:00", weekly=False)
        self.book("2027-01-09T11:15", "2027-01-09T12:15", weekly=False)
        self.now = epoch("2027-01-09T10:30")
        with self.assertRaisesRegex(planner.Invalid, "al geboekt"):
            self.add(
                "extend",
                id=sid,
                key="2027-01-09",
                room=self.a,
                expected_end=epoch("2027-01-09T11:00"),
            )

    def test_dst_and_inclusive_last_day(self):
        self.book("2027-03-21T19:00", "2027-03-21T21:00", until="2027-04-04")
        rows = self.at("2027-03-20T00:00", "2027-04-12T00:00")
        self.assertEqual(
            [datetime.fromtimestamp(e["start"], Z).hour for e in rows], [19, 19, 19]
        )
        self.assertEqual(rows[1]["start"] - rows[0]["start"], 167 * 3600)

    def test_midnight_and_late_exception_conflict(self):
        sid = self.book("2027-01-08T23:30", "2027-01-09T01:00")
        old = self.data["series"][sid]["spec"]
        self.add(
            "edit",
            id=sid,
            key="2027-01-22",
            scope="one",
            **{**old, "start": "2037-12-01T23:00", "end": "2037-12-02T01:00"},
        )
        with self.assertRaisesRegex(planner.Invalid, "al geboekt"):
            self.book("2037-12-02T00:00", "2037-12-02T01:15", weekly=False)

    def test_archive_finds_moved_exception_after_series_ended(self):
        sid = self.book(until="2027-01-15")
        old = self.data["series"][sid]["spec"]
        self.add(
            "edit",
            id=sid,
            key="2027-01-15",
            scope="one",
            **{
                **old,
                "start": "2028-03-01T19:00",
                "end": "2028-03-01T21:00",
                "rooms": {self.b: 18},
            },
        )
        self.now = epoch("2028-01-01T12:00")
        self.add("archive", id=self.a)
        with self.assertRaisesRegex(planner.Invalid, "toekomstige"):
            self.add("archive", id=self.b)
        self.add("cancel", id=sid, key="2027-01-15", scope="one")
        self.add("archive", id=self.b)

    def test_rental_request_needs_approval_and_only_extends_selected_room(self):
        self.add("role", user="huurder", role="tenant")
        payload = dict(
            title="Verhuur",
            kind="verhuur",
            start="2027-01-02T10:00",
            end="2027-01-02T12:00",
            shared=False,
            rooms={self.a: 19, self.b: 16},
        )

        def tenant(action, p):
            return planner.change(self.data, action, p, "huurder", False, self.now, Z)

        self.data = tenant("create", payload)
        sid = next(iter(self.data["series"]))
        self.now = epoch("2027-01-02T11:00")
        end = epoch(payload["end"])
        selection = dict(id=sid, key="2027-01-02", room=self.a, expected_end=end)
        self.data = tenant("request", selection)
        with self.assertRaises(planner.Invalid):
            tenant("extend", selection)
        self.add("extend", **selection)
        active = planner.event(
            self.data["series"][sid], planner.day(selection["key"]), Z
        )
        self.assertEqual(active["requests"], [])
        self.assertEqual(active["ends"], {self.a: end + 1800, self.b: end})

    def test_roles_checked_by_backend(self):
        p = {"name": "Andere ruimte", "idle": 12}
        with self.assertRaises(planner.Invalid):
            planner.change(self.data, "room", p, "visitor", False, self.now, Z)
        sid = self.book()
        self.add("role", user="stranger", role="lead")
        with self.assertRaises(planner.Invalid):
            planner.change(
                self.data,
                "cancel",
                {"id": sid, "key": "2027-01-08"},
                "stranger",
                False,
                self.now,
                Z,
            )


if __name__ == "__main__":
    unittest.main()
