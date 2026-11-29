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
        self.data = planner.change(self.data, action, p, "alice", self.now, Z)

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
        with self.assertRaisesRegex(planner.Invalid, "dubbel geboekt"):
            self.book(
                "2047-01-04T20:00",
                "2047-01-04T22:00",
                rooms={self.a: 18, self.b: 18},
                weekly=False,
            )
        self.assertEqual(json.dumps(self.data), before)

    def test_sharing_needs_consent_of_both_but_not_equal_temperature(self):
        self.book(shared=True, rooms={self.a: 18, self.b: 16})
        self.book(shared=True, rooms={self.b: 19})
        with self.assertRaisesRegex(planner.Invalid, "dubbel geboekt"):
            self.book(shared=False, rooms={self.b: 16})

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

    def test_extension_limit_is_twelve_hours_after_planned_end(self):
        sid = self.book("2027-01-08T07:00", "2027-01-08T18:30", weekly=False)
        self.now = epoch("2027-01-08T18:15")
        end = epoch("2027-01-08T18:30")
        for _ in range(24):
            self.add("extend", id=sid, key="2027-01-08", room=self.a, expected_end=end)
            end += 1800
        self.assertEqual(end, epoch("2027-01-09T06:30"))
        with self.assertRaisesRegex(planner.Invalid, "12 uur"):
            self.add("extend", id=sid, key="2027-01-08", room=self.a, expected_end=end)
        sid = self.book("2027-01-10T10:00", "2027-01-10T11:00", weekly=False)
        self.book("2027-01-10T11:15", "2027-01-10T12:15", weekly=False)
        self.now = epoch("2027-01-10T10:30")
        with self.assertRaisesRegex(planner.Invalid, "dubbel geboekt"):
            self.add(
                "extend",
                id=sid,
                key="2027-01-10",
                room=self.a,
                expected_end=epoch("2027-01-10T11:00"),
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
        with self.assertRaisesRegex(planner.Invalid, "dubbel geboekt"):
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

    def test_wall_display_may_only_extend(self):
        sid = self.book(weekly=False)
        self.now = epoch("2027-01-08T20:00")
        selection = dict(
            id=sid, key="2027-01-08", room=self.a, expected_end=epoch("2027-01-08T21:00")
        )
        for action in ("release", "cancel", "room"):
            with self.assertRaisesRegex(planner.Invalid, "alleen verlengen"):
                planner.change(self.data, action, selection, None, self.now, Z, panel=True)
        self.data = planner.change(
            self.data, "extend", selection, None, self.now, Z, panel=True
        )
        e = self.at("2027-01-08T20:00", "2027-01-08T20:01")[0]
        self.assertEqual(e["ends"][self.a], selection["expected_end"] + 1800)

    def test_stale_revision_is_refused(self):
        sid = self.book()
        old = planner.revision(self.data["series"][sid])
        self.now = epoch("2027-01-08T20:00")
        self.add(
            "extend", id=sid, key="2027-01-08", room=self.a,
            expected_end=epoch("2027-01-08T21:00"),
        )
        with self.assertRaises(planner.Stale):
            self.add("cancel", id=sid, key="2027-01-15", scope="one", rev=old)
        fresh = planner.revision(self.data["series"][sid])
        self.add("cancel", id=sid, key="2027-01-15", scope="one", rev=fresh)
        self.assertEqual(self.at("2027-01-15T00:00", "2027-01-16T00:00"), [])

    def test_future_edit_can_set_last_date(self):
        sid = self.book()
        old = {
            **self.data["series"][sid]["spec"],
            "start": "2027-01-15T19:00",
            "end": "2027-01-15T21:00",
        }
        self.add("edit", id=sid, key="2027-01-15", scope="future", until="2027-01-29", **old)
        starts = [
            datetime.fromtimestamp(e["start"], Z).date().isoformat()
            for e in self.at("2027-01-01T00:00", "2027-03-01T00:00")
        ]
        self.assertEqual(starts, ["2027-01-08", "2027-01-15", "2027-01-22", "2027-01-29"])
        with self.assertRaisesRegex(planner.Invalid, "vóór deze datum"):
            sid = list(self.data["series"])[-1]
            self.add(
                "edit", id=sid, key="2027-01-22", scope="future", until="2027-01-01",
                **{**old, "start": "2027-01-22T19:00", "end": "2027-01-22T21:00"},
            )

    def test_weekly_activity_must_be_shorter_than_a_week(self):
        with self.assertRaisesRegex(planner.Invalid, "korter dan een week"):
            self.book("2027-01-08T19:00", "2027-01-15T19:00")
        self.book("2027-01-08T19:00", "2027-01-15T19:00", weekly=False)

    def test_history_does_not_block_or_slow_new_bookings(self):
        # A conflict in the past (e.g. from data before a rule change) is no longer checked.
        sid = self.book(weekly=False)
        legacy = json.loads(json.dumps(self.data["series"][sid]))
        legacy["id"] = "legacy"
        self.data["series"]["legacy"] = legacy
        self.now = epoch("2027-02-01T12:00")
        self.book("2027-02-05T19:00", "2027-02-05T21:00", weekly=False)
        with self.assertRaisesRegex(planner.Invalid, "‘Welpen’ en ‘Welpen’"):
            self.book("2027-02-05T20:00", "2027-02-05T22:00", weekly=False)


if __name__ == "__main__":
    unittest.main()
