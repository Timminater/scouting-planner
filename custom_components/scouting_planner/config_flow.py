import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback


class PlannerFlow(config_entries.ConfigFlow, domain="scouting_planner"):
    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return PlannerOptions()

    async def async_step_user(self, user_input=None):
        await self.async_set_unique_id("scouting_planner")
        self._abort_if_unique_id_configured()
        if user_input is not None:
            return self.async_create_entry(
                title="Scouting Ruimteplanner", data=user_input
            )
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({vol.Required("control", default=False): bool}),
        )


class PlannerOptions(config_entries.OptionsFlow):
    async def async_step_init(self, user_input=None):
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)
        entry = self.config_entry
        enabled = entry.options.get("control", entry.data.get("control", False))
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema({vol.Required("control", default=enabled): bool}),
        )
