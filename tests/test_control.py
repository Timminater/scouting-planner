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
    for active, preheat in timeline:
        state, value = control.step(
            state,
            [{"ref": ref, "goal": goal} for ref, goal in active],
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

    def test_after_overlap_longer_first_booking_gets_its_setpoint_again(self):
        writes, _ = run(
            [([("A", 18)], None), ([("A", 18), ("B", 18)], None), ([("A", 18)], None)]
        )
        # Even with the same planned value, the room returns to A's setpoint, which
        # undoes a manual change made during the overlap.
        self.assertEqual(writes, [18, None, 18])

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
        self.assertEqual(state["seg"], ["overlap", "A", "B"])

    def test_planned_temperature_change_is_written(self):
        writes, _ = run([([("A", 18)], None), ([("A", 20)], None)])
        self.assertEqual(writes, [18, 20])
        writes, _ = run([([], None), ([], None)], idle=12)
        self.assertEqual(writes, [12, None])

    def test_third_group_joining_and_leaving_stays_in_hold(self):
        writes, _ = run(
            [
                ([("A", 18)], None),
                ([("A", 18), ("B", 18)], None),
                ([("A", 18), ("B", 18), ("C", 22)], None),
                ([("B", 18), ("C", 22)], None),
                ([("C", 22)], None),
            ]
        )
        self.assertEqual(writes, [18, None, None, None, 22])

    def test_clamp_respects_thermostat_limits(self):
        attrs = {"min_temp": 7, "max_temp": 28, "target_temp_step": 0.5}
        self.assertEqual(control.clamp(18.3, attrs), 18.5)
        self.assertEqual(control.clamp(5, attrs), 7)
        self.assertEqual(control.clamp(30, attrs), 28)
        self.assertEqual(control.clamp(18.3, {}), 18.3)


if __name__ == "__main__":
    unittest.main()
