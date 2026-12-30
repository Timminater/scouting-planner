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
        self.overlaps = set()
        self.data = planner.change(
            self.data, action, p, "alice", self.now, Z, shared_rooms=self.overlaps
        )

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

    def test_split_protects_already_started_moved_booking(self):
        for action in ("cancel", "edit"):
            self.setUp()
            sid = self.book()
            old = self.data["series"][sid]["spec"]
            self.add(
                "edit",
                id=sid,
                key="2027-01-22",
                scope="one",
                **dict(
                    old,
                    start="2027-01-10T18:00",
                    end="2027-01-10T20:00",
                    extra_minutes={self.a: 60},
                ),
            )
            self.now = epoch("2027-01-10T20:15")
            before = self.at("2027-01-10T20:00", "2027-01-10T21:00")[0]
            self.add(
                action,
                id=sid,
                key="2027-01-15",
                scope="future",
                **dict(old, start="2027-01-15T17:00", end="2027-01-15T19:00"),
            )
            after = self.at("2027-01-10T20:00", "2027-01-10T21:00")
            self.assertEqual(len(after), 1)
            for k in ("id", "key", "start", "ends"):
                self.assertEqual(before[k], after[0][k])
            self.add(
                "extend",
                id=sid,
                key="2027-01-22",
                room=self.a,
                expected_end=before["ends"][self.a],
            )

    def test_forward_moved_booking_after_cancellation_boundary(self):
        sid = self.book()
        old = self.data["series"][sid]["spec"]
        self.add(
            "edit",
            id=sid,
            key="2027-01-08",
            scope="one",
            **dict(old, start="2027-01-20T18:00", end="2027-01-20T19:00"),
        )
        self.add("cancel", id=sid, key="2027-01-15", scope="future")
        self.assertEqual(self.at("2027-01-19T00:00", "2027-01-21T00:00"), [])

    def test_cannot_cancel_on_exact_start_second(self):
        sid = self.book()
        self.now = epoch("2027-01-08T19:00")
        with self.assertRaisesRegex(planner.Invalid, "lopende boeking"):
            self.add("cancel", id=sid, key="2027-01-08", scope="future")

    def test_selected_moved_date_is_real_cancellation_boundary(self):
        for key, moved, remaining in [
            ("2027-01-22", "2027-01-10", ["2027-01-08"]),
            ("2027-01-08", "2027-01-25", ["2027-01-15", "2027-01-22"]),
        ]:
            self.setUp()
            sid = self.book()
            old = self.data["series"][sid]["spec"]
            self.add(
                "edit",
                id=sid,
                key=key,
                scope="one",
                **dict(old, start=moved + "T19:00", end=moved + "T20:00"),
            )
            self.add("cancel", id=sid, key=key, scope="future")
            self.assertEqual(
                [e["key"] for e in self.at("2027-01-01T00:00", "2027-02-04T00:00")],
                remaining,
            )

    def test_autumn_extra_hour_uses_real_elapsed_minutes(self):
        self.book("2027-10-24T00:45", "2027-10-24T01:45", extra_minutes={self.a: 120})
        event = self.at("2027-10-31T00:00", "2027-10-31T05:00")[0]
        self.assertEqual(event["ends"][self.a] - event["end"], 7200)
        end = datetime.fromtimestamp(event["ends"][self.a], Z)
        self.assertEqual((end.hour, end.minute, end.fold), (2, 45, 1))

    def test_monthly_shortcuts_preserve_all_nearby_dates(self):
        starts = [
            ("date", 1),
            ("date", 31),
            ("weekday", 4),
            ("weekday", 25),
            ("last", 25),
        ]
        for rule, n in starts:
            for other_rule, m in starts:
                a, b = planner.date(2027, 1, n), planner.date(2027, 1, m)
                shifts = planner.monthly_shifts(
                    {"month_rule": rule}, a, {"month_rule": other_rule}, b
                )
                for i in range(1, 49):
                    x = planner.month_date(a, i, n, rule)
                    for j in (i - 1, i, i + 1):
                        y = planner.month_date(b, j, m, other_rule)
                        if abs((y - x).days) <= 1:
                            self.assertIn((y - x).days, shifts)

    def test_month_end_overnight_still_reported(self):
        self.book("2027-01-31T22:00", "2027-02-01T00:30", repeat="monthly")
        self.book("2027-02-01T00:05", "2027-02-01T00:45", repeat="monthly")
        self.assertEqual(self.overlaps, {"Zaal"})

    def test_dst_extra_minutes_late_overlaps(self):
        for repeat in ("weekly", "biweekly", "monthly"):
            self.setUp()
            self.book(
                "2027-01-03T00:45", "2027-01-03T01:45", extra_minutes={self.a: 60}
            )
            self.book(
                "2027-01-31T03:05",
                "2027-01-31T04:05",
                repeat=repeat,
                month_rule="last",
            )
            self.assertEqual(self.overlaps, {"Zaal"})

    def test_room_revision_guards_archive_and_edit(self):
        old = planner.revision(self.data["rooms"][self.a])
        self.add("room", id=self.a, name="Anders", idle=14)
        for action in ("room", "archive"):
            with self.assertRaises(planner.Stale):
                self.add(action, id=self.a, name="Zaal", idle=13, rev=old)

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

    def test_far_future_multiroom_overlap_only_reports_shared_room(self):
        self.book()
        self.book(
            "2047-01-04T20:00",
            "2047-01-04T22:00",
            rooms={self.a: 18, self.b: 18},
            weekly=False,
        )
        self.assertEqual(self.overlaps, {"Zaal"})
        self.assertEqual(len(self.at("2047-01-04T20:00", "2047-01-04T21:00")), 2)

    def test_legacy_exclusive_and_shared_bookings_can_overlap_rentals(self):
        self.book(shared=True, rooms={self.a: 18, self.b: 16})
        self.book(shared=False, rooms={self.b: 19})
        self.assertEqual(self.overlaps, {"Keuken"})
        self.book(shared=False, kind="verhuur", rooms={self.a: 15, self.b: 16})
        self.assertEqual(self.overlaps, {"Zaal", "Keuken"})
        self.assertEqual(len(self.at("2027-01-08T19:00", "2027-01-08T21:00")), 3)

    def test_edit_and_create_without_legacy_field_allow_overlap(self):
        sid = self.book(shared=False)
        payload = self.data["series"][sid]["spec"].copy()
        del payload["shared"]
        self.add("create", **payload)
        self.assertEqual(self.overlaps, {"Zaal"})
        self.add("edit", id=sid, key="2027-01-08", **payload)
        self.assertEqual(self.overlaps, {"Zaal"})
        self.add(
            "edit",
            id=sid,
            key="2027-01-15",
            scope="future",
            **dict(payload, start="2027-01-15T19:00", end="2027-01-15T20:00"),
        )
        self.assertEqual(self.overlaps, set())

    def test_overlap_reporting_is_scoped_to_the_edited_date(self):
        self.book(weekly=False)
        sid = self.book()
        self.assertEqual(self.overlaps, {"Zaal"})
        payload = dict(
            self.data["series"][sid]["spec"],
            start="2027-01-15T18:00",
            end="2027-01-15T20:00",
        )
        self.add("edit", id=sid, key="2027-01-15", **payload)
        self.assertEqual(self.overlaps, set())
        self.book("2027-01-15T20:00", "2027-01-15T21:00", weekly=False)
        self.assertEqual(self.overlaps, set())

    def test_long_booking_and_adjacent_follower(self):
        self.book("2027-01-08T17:00", "2027-01-08T23:00", weekly=False)
        self.book("2027-01-08T18:00", "2027-01-08T19:00", weekly=False)
        self.book("2027-01-08T20:00", "2027-01-08T21:00", weekly=False)
        self.assertEqual(self.overlaps, {"Zaal"})

    def test_monthly_uses_last_day_in_short_months_and_keeps_wall_time(self):
        self.book(
            "2027-01-31T19:00", "2027-01-31T21:00", repeat="monthly", until="2027-04-30"
        )
        self.assertEqual(
            [
                datetime.fromtimestamp(e["start"], Z).isoformat(timespec="minutes")
                for e in self.at("2027-01-01T00:00", "2027-06-01T00:00")
            ],
            [
                "2027-01-31T19:00+01:00",
                "2027-02-28T19:00+01:00",
                "2027-03-31T19:00+02:00",
                "2027-04-30T19:00+02:00",
            ],
        )

    def test_first_monday_and_inclusive_end(self):
        self.book(
            "2027-01-04T19:00",
            "2027-01-04T21:00",
            repeat="monthly",
            month_rule="weekday",
            until="2027-04-05",
        )
        events = self.at("2027-01-01T00:00", "2027-06-01T00:00")
        self.assertEqual(
            [e["key"] for e in events],
            ["2027-01-04", "2027-02-01", "2027-03-01", "2027-04-05"],
        )
        self.assertEqual(events[-1]["start"], epoch("2027-04-05T19:00"))
        self.book("2027-04-05T19:00", "2027-04-05T20:00", weekly=False)
        self.assertEqual(self.overlaps, {"Zaal"})

    def test_first_monday_meets_other_fortnight_only_in_april(self):
        self.book("2027-01-11T19:00", "2027-01-11T21:00", repeat="biweekly")
        self.book(
            "2027-01-04T20:00",
            "2027-01-04T22:00",
            repeat="monthly",
            month_rule="weekday",
        )
        self.assertEqual(self.overlaps, {"Zaal"})

    def test_fourth_and_last_monday_are_distinct(self):
        for rule, room in [("weekday", self.a), ("last", self.b)]:
            self.book(
                "2027-01-25T19:00",
                "2027-01-25T21:00",
                repeat="monthly",
                month_rule=rule,
                rooms={room: 18},
            )
        self.assertEqual(
            [
                (e["month_rule"], e["key"])
                for e in self.at("2027-03-01T00:00", "2027-04-01T00:00")
            ],
            [("weekday", "2027-03-22"), ("last", "2027-03-29")],
        )

    def test_monthly_weekday_split_preserves_later_cancellation(self):
        sid = self.book(
            "2027-01-04T19:00",
            "2027-01-04T21:00",
            repeat="monthly",
            month_rule="weekday",
        )
        self.add("cancel", id=sid, key="2027-03-01")
        edited = dict(
            self.data["series"][sid]["spec"],
            start="2027-02-09T20:00",
            end="2027-02-09T22:00",
        )
        self.add("edit", id=sid, key="2027-02-01", scope="future", **edited)
        self.data = json.loads(json.dumps(self.data))
        self.assertEqual(
            [e["start"] for e in self.at("2027-01-01T00:00", "2027-05-01T00:00")],
            [
                epoch("2027-01-04T19:00"),
                epoch("2027-02-09T20:00"),
                epoch("2027-04-13T20:00"),
            ],
        )

    def test_last_sunday_skips_missing_spring_hour(self):
        self.book(
            "2027-01-31T02:10", "2027-01-31T04:10", repeat="monthly", month_rule="last"
        )
        self.assertEqual(
            [e["key"] for e in self.at("2027-02-01T00:00", "2027-06-01T00:00")],
            ["2027-02-28", "2027-04-25", "2027-05-30"],
        )

    def test_editing_monthly_series_keeps_preferred_day_and_future_exception(self):
        sid = self.book("2027-01-31T19:00", "2027-01-31T21:00", repeat="monthly")
        self.add("cancel", id=sid, key="2027-03-31")
        edited = dict(
            self.data["series"][sid]["spec"],
            start="2027-02-28T20:00",
            end="2027-02-28T22:00",
        )
        self.add("edit", id=sid, key="2027-02-28", scope="future", **edited)
        self.assertEqual(
            [
                datetime.fromtimestamp(e["start"], Z).isoformat(timespec="minutes")[:16]
                for e in self.at("2027-01-01T00:00", "2027-06-01T00:00")
            ],
            [
                "2027-01-31T19:00",
                "2027-02-28T20:00",
                "2027-04-30T20:00",
                "2027-05-31T20:00",
            ],
        )

    def test_biweekly_occurrences_and_later_monthly_overlap(self):
        self.book("2027-01-06T19:00", "2027-01-06T21:00", repeat="biweekly")
        self.assertEqual(
            [e["key"] for e in self.at("2027-01-01T00:00", "2027-02-01T00:00")],
            ["2027-01-06", "2027-01-20"],
        )
        # March is the first monthly slot that lands on this fortnightly Wednesday.
        self.book("2027-01-31T20:00", "2027-01-31T22:00", repeat="monthly")
        self.assertEqual(self.overlaps, {"Zaal"})

    def test_weekly_series_stored_before_repeat_field_uses_its_original_cutoff(self):
        sid = self.book("2027-01-09T19:00", "2027-01-09T21:00")
        item = self.data["series"][sid]
        del item["repeat"]
        item.update(anchor="2027-01-08", until="2027-01-15")
        events = self.at("2027-01-01T00:00", "2027-02-01T00:00")
        self.assertEqual([e["key"] for e in events], ["2027-01-08", "2027-01-15"])
        self.assertEqual(events[-1]["until"], "2027-01-16")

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

    def test_extra_time_only_overlaps_the_selected_room(self):
        self.book(rooms={self.a: 18, self.b: 16}, extra_minutes={self.b: 60})
        self.book("2027-01-08T21:00", "2027-01-08T22:00", weekly=False)
        self.assertEqual(self.overlaps, set())
        self.book(
            "2027-01-08T21:59",
            "2027-01-08T22:30",
            rooms={self.b: 19},
            weekly=False,
        )
        self.assertEqual(self.overlaps, {"Keuken"})
        self.book(
            "2027-01-08T22:00",
            "2027-01-08T22:30",
            rooms={self.b: 19},
            weekly=False,
        )

    def test_extra_minutes_on_one_date_and_future_dates(self):
        sid = self.book(rooms={self.a: 18, self.b: 16}, extra_minutes={self.b: 60})
        original = self.data["series"][sid]["spec"]
        for date, scope, extra in [
            ("2027-01-15", "one", {}),
            ("2027-01-22", "future", {self.b: 90}),
        ]:
            edited = dict(
                original,
                start=date + "T19:00",
                end=date + "T21:00",
                extra_minutes=extra,
            )
            self.add("edit", id=sid, key=date, scope=scope, **edited)
        self.data = json.loads(json.dumps(self.data))
        events = self.at("2027-01-01T00:00", "2027-02-01T00:00")
        self.assertEqual(
            [(e["ends"][self.b] - e["end"]) // 60 for e in events], [60, 0, 90, 90]
        )
        self.assertTrue(all(e["ends"][self.a] == e["end"] for e in events))

    def test_extra_minutes_after_midnight_and_manual_extension(self):
        sid = self.book(
            "2027-01-08T21:00",
            "2027-01-08T23:45",
            rooms={self.a: 18, self.b: 16},
            extra_minutes={self.b: 45},
        )
        self.now = epoch("2027-01-09T00:10")
        planned = epoch("2027-01-09T00:30")
        self.add("extend", id=sid, key="2027-01-08", room=self.b, expected_end=planned)
        event = self.at("2027-01-09T00:45", "2027-01-09T01:10")[0]
        self.assertEqual(event["planned_ends"][self.b], planned)
        self.assertEqual(event["ends"][self.b], planned + 1800)
        self.assertEqual(event["ends"][self.a], epoch("2027-01-08T23:45"))
        with self.assertRaisesRegex(planner.Invalid, "geen actieve"):
            self.add(
                "extend",
                id=sid,
                key="2027-01-08",
                room=self.a,
                expected_end=event["end"],
            )

    def test_extra_minutes_report_later_monthly_overlaps(self):
        self.book(
            "2027-01-11T21:30",
            "2027-01-11T22:30",
            repeat="biweekly",
            rooms={self.a: 18, self.b: 18},
        )
        self.book(
            "2027-01-04T19:00",
            "2027-01-04T21:00",
            rooms={self.a: 18, self.b: 18},
            extra_minutes={self.b: 60},
            repeat="monthly",
            month_rule="weekday",
        )
        self.assertEqual(self.overlaps, {"Keuken"})

    def test_extra_minutes_validation_and_legacy_series(self):
        for value in (
            None,
            {self.b: 60},
            {self.a: -1},
            {self.a: 721},
            {self.a: 1.5},
            {self.a: True},
        ):
            with self.subTest(value=value), self.assertRaises(planner.Invalid):
                self.book(extra_minutes=value)
        sid = self.book()
        del self.data["series"][sid]["spec"]["extra_minutes"]
        event = self.at("2027-01-08T20:00", "2027-01-08T21:00")[0]
        self.assertEqual(event["extra_minutes"], {})
        self.assertEqual(event["planned_ends"], {self.a: event["end"]})

    def test_extension_limit_is_twelve_hours_after_planned_end(self):
        sid = self.book(
            "2027-01-08T07:00",
            "2027-01-08T17:30",
            weekly=False,
            extra_minutes={self.a: 60},
        )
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
        self.add(
            "extend",
            id=sid,
            key="2027-01-10",
            room=self.a,
            expected_end=epoch("2027-01-10T11:00"),
        )
        self.assertEqual(self.overlaps, {"Zaal"})

    def test_dst_and_inclusive_last_day(self):
        self.book("2027-03-21T19:00", "2027-03-21T21:00", until="2027-04-04")
        rows = self.at("2027-03-20T00:00", "2027-04-12T00:00")
        self.assertEqual(
            [datetime.fromtimestamp(e["start"], Z).hour for e in rows], [19, 19, 19]
        )
        self.assertEqual(rows[1]["start"] - rows[0]["start"], 167 * 3600)

    def test_midnight_and_late_exception_overlap(self):
        sid = self.book("2027-01-08T23:30", "2027-01-09T01:00")
        old = self.data["series"][sid]["spec"]
        self.add(
            "edit",
            id=sid,
            key="2027-01-22",
            scope="one",
            **{**old, "start": "2037-12-01T23:00", "end": "2037-12-02T01:00"},
        )
        self.book("2037-12-02T00:00", "2037-12-02T01:15", weekly=False)
        self.assertEqual(self.overlaps, {"Zaal"})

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
            id=sid,
            key="2027-01-08",
            room=self.a,
            expected_end=epoch("2027-01-08T21:00"),
        )
        for action in ("release", "cancel", "room"):
            with self.assertRaisesRegex(planner.Invalid, "alleen verlengen"):
                planner.change(
                    self.data, action, selection, None, self.now, Z, panel=True
                )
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
            "extend",
            id=sid,
            key="2027-01-08",
            room=self.a,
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
        self.add(
            "edit", id=sid, key="2027-01-15", scope="future", until="2027-01-29", **old
        )
        starts = [
            datetime.fromtimestamp(e["start"], Z).date().isoformat()
            for e in self.at("2027-01-01T00:00", "2027-03-01T00:00")
        ]
        self.assertEqual(
            starts, ["2027-01-08", "2027-01-15", "2027-01-22", "2027-01-29"]
        )
        with self.assertRaisesRegex(planner.Invalid, "vóór deze datum"):
            sid = list(self.data["series"])[-1]
            self.add(
                "edit",
                id=sid,
                key="2027-01-22",
                scope="future",
                until="2027-01-01",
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
        self.book("2027-02-05T20:00", "2027-02-05T22:00", weekly=False)
        self.assertEqual(self.overlaps, {"Zaal"})


if __name__ == "__main__":
    unittest.main()
