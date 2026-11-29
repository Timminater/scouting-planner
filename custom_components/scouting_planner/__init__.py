"""Scouting's independent room calendar."""

from pathlib import Path

import voluptuous as vol
from homeassistant.components import frontend, websocket_api
from homeassistant.components.http import StaticPathConfig
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_track_utc_time_change
from homeassistant.loader import async_get_integration
from homeassistant.util import dt as dt_util

from .runtime import DOMAIN, Runtime

PLATFORMS = ["sensor"]
CARD_PATH = "/scouting-planner/card.js"


async def async_setup(hass, config):
    await hass.http.async_register_static_paths(
        [
            StaticPathConfig(
                CARD_PATH,
                str(Path(__file__).parent / "frontend" / "card.js"),
                False,
            )
        ]
    )
    websocket_api.async_register_command(hass, ws_view)
    websocket_api.async_register_command(hass, ws_change)
    websocket_api.async_register_command(hass, ws_scheduler_migration)
    return True


async def async_setup_entry(hass, entry):
    integration = await async_get_integration(hass, DOMAIN)
    card_url = f"{CARD_PATH}?v={integration.version}"
    zone = await dt_util.async_get_time_zone(hass.config.time_zone)
    runtime = Runtime(hass, entry, zone)
    stored = await runtime.store.async_load()
    if stored is not None:
        runtime.data = stored
    hass.data[DOMAIN] = runtime
    await runtime.tick(dt_util.utcnow())
    entry.async_on_unload(async_track_utc_time_change(hass, runtime.tick, second=0))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    async def settings_changed(hass, entry):
        await runtime.tick(dt_util.utcnow())

    entry.async_on_unload(entry.add_update_listener(settings_changed))

    async def extend(call):
        user_id = call.context.user_id
        user = await hass.auth.async_get_user(user_id) if user_id else None
        try:
            await runtime.mutate(
                "extend",
                dict(call.data),
                user_id,
                bool(user and user.is_admin),
                panel=user_id is None,
            )
        except (ValueError, KeyError, TypeError) as err:
            raise HomeAssistantError(str(err)) from err

    hass.services.async_register(
        DOMAIN,
        "extend",
        extend,
        schema=vol.Schema(
            {
                vol.Required("id"): str,
                vol.Required("key"): str,
                vol.Required("room"): str,
                vol.Required("expected_end"): vol.Coerce(int),
            }
        ),
    )
    frontend.add_extra_js_url(hass, card_url)
    entry.async_on_unload(lambda: frontend.remove_extra_js_url(hass, card_url))
    return True


async def async_unload_entry(hass, entry):
    if await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        hass.services.async_remove(DOMAIN, "extend")
        hass.data.pop(DOMAIN, None)
        return True
    return False


@websocket_api.websocket_command(
    {
        vol.Required("type"): DOMAIN + "/view",
        vol.Required("start"): str,
        vol.Required("days"): vol.In([1, 7]),
    }
)
@websocket_api.async_response
async def ws_view(hass, connection, msg):
    try:
        result = hass.data[DOMAIN].view(
            msg["start"], msg["days"], connection.user.id, connection.user.is_admin
        )
        connection.send_result(msg["id"], result)
    except (KeyError, ValueError, TypeError, OverflowError) as err:
        connection.send_error(msg["id"], "invalid_request", str(err))


@websocket_api.websocket_command(
    {
        vol.Required("type"): DOMAIN + "/change",
        vol.Required("action"): str,
        vol.Required("payload"): dict,
        vol.Required("version"): int,
        vol.Optional("preview", default=False): bool,
    }
)
@websocket_api.async_response
async def ws_change(hass, connection, msg):
    try:
        result = await hass.data[DOMAIN].mutate(
            msg["action"],
            msg["payload"],
            connection.user.id,
            connection.user.is_admin,
            msg["version"],
            preview=msg["preview"],
        )
        connection.send_result(msg["id"], result)
    except (KeyError, ValueError, TypeError, OverflowError) as err:
        connection.send_error(msg["id"], "invalid_request", str(err))


@websocket_api.websocket_command(
    {
        vol.Required("type"): DOMAIN + "/scheduler_migration",
        vol.Required("operation"): vol.In(("status", "import", "control", "delta")),
        vol.Optional("payload", default=dict): dict,
    }
)
@websocket_api.async_response
async def ws_scheduler_migration(hass, connection, msg):
    if not connection.user.is_admin:
        connection.send_error(msg["id"], "unauthorized", "Alleen voor HA-beheerders.")
        return
    runtime = hass.data.get(DOMAIN)
    if runtime is None:
        connection.send_error(
            msg["id"], "unavailable", "De Ruimteplanner is nog niet geladen."
        )
        return
    try:
        result = await runtime.scheduler_migration(
            msg["operation"], msg["payload"], connection.user.id
        )
    except (KeyError, ValueError, TypeError, AttributeError, OverflowError) as err:
        connection.send_error(msg["id"], "invalid_request", str(err))
    else:
        connection.send_result(msg["id"], result)
