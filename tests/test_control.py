import importlib.util
from pathlib import Path
import unittest

source = (
    Path(__file__).resolve().parents[1]
    / "custom_components/scouting_planner/control.py"
)
loader = importlib.util.spec_from_file_location("control", source)
control = importlib.util.module_from_spec(loader)
loader.loader.exec_module(control)


def run(timeline, idle=14):
    """Feed (active, preheat) moments through the state machine; return the writes."""
    state, writes = None, []
    starts = {}
    for tick, (active, preheat) in enumerate(timeline):
        starts = {ref: starts.get(ref, tick) for ref, _ in active}
        state, value = control.step(
            state,
            [{"ref": ref, "goal": goal, "start": starts[ref]} for ref, goal in active],
            {"ref": preheat[0], "goal": preheat[1]} if preheat else None,
            idle,
        )
        writes.append(value)
    return writes, state


class ControlTests(unittest.TestCase):
    def test_overlap_keeps_current_setpoint_then_follows_remaining_booking(self):
        writes, state = run(
            [
                ([], None),  # idle
                ([("A", 18)], None),  # A starts
                ([("A", 18), ("B", 21)], None),  # B joins: keep what is set
                ([("A", 18), ("B", 21)], None),  # still overlapping
                ([("B", 21)], None),  # A leaves: switch to B
                ([], None),  # B leaves: base temperature
            ]
        )
        self.assertEqual(writes, [14, 18, None, None, 21, 14])
        self.assertEqual(state, {"seg": ["idle"], "goal": 14})

    def test_shorter_follower_leaving_preserves_manual_setpoint(self):
        writes, _ = run(
            [([("A", 18)], None), ([("A", 18), ("B", 18)], None), ([("A", 18)], None)]
        )
        self.assertEqual(writes, [18, None, None])

    def test_manual_change_survives_within_one_booking_and_preheat(self):
        writes, _ = run(
            [
                ([], ("A", 19)),  # preheat writes A's setpoint early
                ([("A", 19)], None),  # start of A: no second write
                ([("A", 19)], None),
            ]
        )
        self.assertEqual(writes, [19, None, None])

    def test_simultaneous_start_from_idle_uses_highest_setpoint(self):
        writes, state = run([([], None), ([("A", 17), ("B", 20)], None)])
        self.assertEqual(writes, [14, 20])
        self.assertEqual(state["seg"], ["book", "B"])

    def test_planned_temperature_change_is_written(self):
        writes, _ = run([([("A", 18)], None), ([("A", 20)], None)])
        self.assertEqual(writes, [18, 20])
        writes, _ = run([([], None), ([], None)], idle=12)
        self.assertEqual(writes, [12, None])

    def test_third_group_waits_while_second_takes_over(self):
        writes, _ = run(
            [
                ([("A", 18)], None),
                ([("A", 18), ("B", 19)], None),
                ([("C", 22), ("A", 18), ("B", 19)], None),
                ([("C", 22), ("B", 19)], None),
                ([("C", 22)], None),
            ]
        )
        self.assertEqual(writes, [18, None, None, 19, 22])

    def test_cold_start_uses_earliest_then_warmest_of_simultaneous_starts(self):
        active = [
            {"ref": "C", "start": 110, "goal": 22},
            {"ref": "A", "start": 100, "goal": 17},
            {"ref": "B", "start": 100, "goal": 19},
        ]
        state, value = control.step(None, active, None, 13)
        self.assertEqual((state["seg"], value), (["book", "B"], 19))
        state, value = control.step(state, active[:2], None, 13)
        self.assertEqual((state["seg"], value), (["book", "A"], 17))

    def test_upgrade_preserves_manual_override_if_old_goal_still_correct(self):
        active = [
            {"ref": "A", "start": 3, "goal": 17},
            {"ref": "B", "start": 5, "goal": 20},
        ]
        old = {"seg": ["overlap", "A", "B"], "goal": 17}
        state, value = control.step(old, active, None, 13)
        self.assertEqual((state["seg"], value), (["book", "A"], None))
        self.assertEqual(control.step(dict(old, goal=20), active, None, 13)[1], 17)

    def test_clamp_respects_thermostat_limits(self):
        attrs = {"min_temp": 7, "max_temp": 28, "target_temp_step": 0.5}
        self.assertEqual(control.clamp(18.3, attrs), 18.5)
        self.assertEqual(control.clamp(5, attrs), 7)
        self.assertEqual(control.clamp(30, attrs), 28)
        self.assertEqual(control.clamp(18.3, {}), 18.3)


if __name__ == "__main__":
    unittest.main()
