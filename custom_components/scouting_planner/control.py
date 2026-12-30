"""Edge-triggered thermostat program, free of Home Assistant imports so it is testable.

The planner only writes a setpoint when the room enters a new program segment or when
the planned temperature of the current segment changes. In between, a temperature that
someone set on the wall display stays in place.

Segments per room:
- ``["idle"]``: no booking, the base temperature applies.
- ``["book", ref]``: the leading booking, including preheat. Joining or leaving
  followers do not affect manual changes. Only a change of leader or goal does.
"""


def step(previous, active, preheat, idle):
    """Return ``(state, value)``. ``value`` is the setpoint to write, or None.

    ``active`` lists ``{"ref", "goal", "start"}`` for the bookings running now, ``preheat`` is the
    upcoming booking inside its preheat window (or None), ``idle`` the base temperature.
    """
    if active:
        leader = min(active, key=lambda a: (a["start"], -a["goal"], a["ref"]))
        seg, goal = ["book", leader["ref"]], leader["goal"]
    elif preheat:
        seg, goal = ["book", preheat["ref"]], preheat["goal"]
    else:
        seg, goal = ["idle"], idle
    state = {"seg": seg, "goal": goal}
    if previous and previous["goal"] == goal:
        old = previous["seg"]
        # 0.4.1 persisted the entire group of overlapping bookings.
        if old == seg or (old[0] == "overlap" and active and seg[1] in old[1:]):
            return state, None
    return state, goal


def clamp(value, attributes):
    """Fit a setpoint to the limits and step size the thermostat reports."""
    step_size = attributes.get("target_temp_step")
    if step_size:
        value = round(round(value / step_size) * step_size, 2)
    low, high = attributes.get("min_temp"), attributes.get("max_temp")
    if low is not None:
        value = max(value, low)
    if high is not None:
        value = min(value, high)
    return value
