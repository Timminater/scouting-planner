"""Edge-triggered thermostat program, free of Home Assistant imports so it is testable.

The planner only writes a setpoint when the room enters a new program segment or when
the planned temperature of the current segment changes. In between, a temperature that
someone set on the wall display stays in place.

Segments per room:
- ``["idle"]``: no booking, the base temperature applies.
- ``["book", ref]``: one booking, including its preheat time before the start.
- ``["overlap", ref, ...]``: two or more bookings at once. When a booking that is still
  active already controlled the room, the current setpoint stays untouched. After the
  overlap the room switches to the setpoint of the booking that continues.
"""


def step(previous, active, preheat, idle):
    """Return ``(state, value)``. ``value`` is the setpoint to write, or None.

    ``active`` lists ``{"ref", "goal"}`` for the bookings running now, ``preheat`` is the
    upcoming booking inside its preheat window (or None), ``idle`` the base temperature.
    """
    if len(active) >= 2:
        refs = sorted(a["ref"] for a in active)
        seg = ["overlap", *refs]
        if (
            previous
            and previous["seg"][0] != "idle"
            and set(previous["seg"][1:]) & set(refs)
        ):
            return {"seg": seg, "goal": previous["goal"]}, None
        goal = max(a["goal"] for a in active)
        return {"seg": seg, "goal": goal}, goal
    if active:
        seg, goal = ["book", active[0]["ref"]], active[0]["goal"]
    elif preheat:
        seg, goal = ["book", preheat["ref"]], preheat["goal"]
    else:
        seg, goal = ["idle"], idle
    if previous and previous["seg"] == seg and previous["goal"] == goal:
        return previous, None
    return {"seg": seg, "goal": goal}, goal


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
