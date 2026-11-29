from homeassistant.components.sensor import SensorEntity
from homeassistant.core import callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from .runtime import DOMAIN, SIGNAL


async def async_setup_entry(hass, entry, async_add_entities):
    runtime = hass.data[DOMAIN]
    known = set()

    @callback
    def discover():
        new = set(runtime.status) - known
        known.update(new)
        async_add_entities(RoomProgram(runtime, r) for r in new)

    entry.async_on_unload(async_dispatcher_connect(hass, SIGNAL, discover))
    discover()


class RoomProgram(SensorEntity):
    _attr_should_poll = False
    _attr_icon = "mdi:calendar-clock"

    def __init__(self, runtime, r):
        self.runtime = runtime
        self.room = r
        self._attr_unique_id = "room_program_" + r

    @property
    def name(self):
        return "Ruimteprogramma " + self.runtime.data["rooms"][self.room]["name"]

    @property
    def available(self):
        return self.room in self.runtime.status

    @property
    def native_value(self):
        return self.runtime.status.get(self.room, {}).get("mode")

    @property
    def extra_state_attributes(self):
        return self.runtime.status.get(self.room, {})

    async def async_added_to_hass(self):
        self.async_on_remove(
            async_dispatcher_connect(self.hass, SIGNAL, self.async_write_ha_state)
        )
