"""Scouting's independent room calendar."""

import logging
from pathlib import Path

import voluptuous as vol
from homeassistant.components import frontend, websocket_api
from homeassistant.components.http import StaticPathConfig
from homeassistant.core import callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.event import async_track_utc_time_change
from homeassistant.loader import async_get_integration
from homeassistant.util import dt as dt_util

from .planner import Invalid, Stale
from .runtime import DOMAIN, SIGNAL, Runtime

PLATFORMS = ["sensor"]
CARD_PATH = "/scouting-planner/card.js"
ACTIONS = ("room", "archive", "create", "edit", "cancel", "extend", "release")
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
_LOGGER = logging.getLogger(__name__)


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
    websocket_api.async_register_command(hass, ws_subscribe)
    websocket_api.async_register_command(hass, ws_scheduler_migration)
    return True


async def async_setup_entry(hass, entry):
    integration = await async_get_integration(hass, DOMAIN)
    card_url = f"{CARD_PATH}?v={integration.version}"
    zone = await dt_util.async_get_time_zone(hass.config.time_zone)
    runtime = Runtime(hass, entry, zone)
    stored = await runtime.store.async_load()
    if stored is not None:
        stored.pop("roles", None)  # Roles were removed in 0.4: every HA user manages.
        runtime.data = stored
    runtime.control_state = await runtime.control_store.async_load() or {}
    runtime._control_active = runtime.control
    hass.data[DOMAIN] = runtime
    await runtime.tick(dt_util.utcnow())
    entry.async_on_unload(async_track_utc_time_change(hass, runtime.tick, second=0))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    async def settings_changed(hass, entry):
        await runtime.tick(dt_util.utcnow())
        if not runtime.control:
            await runtime.drain()

    entry.async_on_unload(entry.add_update_listener(settings_changed))

    async def extend(call):
        user_id = call.context.user_id
        try:
            await runtime.mutate(
                "extend", dict(call.data), user_id, panel=user_id is None
            )
        except Invalid as err:
            raise ServiceValidationError(str(err)) from err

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
        runtime = hass.data[DOMAIN]
        runtime.stopped = True
        await runtime.drain()
        hass.services.async_remove(DOMAIN, "extend")
        hass.data.pop(DOMAIN, None)
        return True
    return False


def _runtime(hass, connection, msg):
    runtime = hass.data.get(DOMAIN)
    if runtime is None:
        connection.send_error(
            msg["id"], "unavailable", "De Ruimteplanner is nog niet geladen."
        )
    return runtime


def _send_failure(connection, msg, err):
    if isinstance(err, Stale):
        connection.send_error(msg["id"], "stale", str(err))
    elif isinstance(err, Invalid):
        connection.send_error(msg["id"], "invalid", str(err))
    else:
        _LOGGER.debug("Ongeldige aanvraag %s: %r", msg.get("type"), err)
        connection.send_error(
            msg["id"], "invalid_request", "Ongeldige aanvraag. Vernieuw de pagina."
        )


@websocket_api.websocket_command(
    {
        vol.Required("type"): DOMAIN + "/view",
        vol.Required("start"): str,
        vol.Required("days"): vol.All(int, vol.Range(min=1, max=42)),
    }
)
@websocket_api.async_response
async def ws_view(hass, connection, msg):
    runtime = _runtime(hass, connection, msg)
    if runtime is None:
        return
    names = {user.id: user.name for user in await hass.auth.async_get_users()}
    try:
        result = runtime.view(msg["start"], msg["days"], names)
    except (KeyError, ValueError, TypeError, OverflowError) as err:
        _send_failure(connection, msg, err)
    else:
        connection.send_result(msg["id"], result)


@websocket_api.websocket_command(
    {
        vol.Required("type"): DOMAIN + "/change",
        vol.Required("action"): vol.In(ACTIONS),
        vol.Required("payload"): dict,
        vol.Optional("version"): int,  # Sent by cards before 0.4; edits now use "rev".
        vol.Optional("preview", default=False): bool,
    }
)
@websocket_api.async_response
async def ws_change(hass, connection, msg):
    runtime = _runtime(hass, connection, msg)
    if runtime is None:
        return
    try:
        if (
            msg["action"] in ("edit", "cancel", "archive")
            or (msg["action"] == "room" and msg["payload"].get("id"))
        ) and not msg["payload"].get("rev"):
            raise Stale("Deze weergave is verouderd. Vernieuw de pagina.")
        result = await runtime.mutate(
            msg["action"],
            msg["payload"],
            connection.user.id,
            preview=msg["preview"],
        )
    except (KeyError, ValueError, TypeError, OverflowError) as err:
        _send_failure(connection, msg, err)
    else:
        connection.send_result(msg["id"], result)


@websocket_api.websocket_command({vol.Required("type"): DOMAIN + "/subscribe"})
@callback
def ws_subscribe(hass, connection, msg):
    """Push the plan revision and room states after every recalculation."""
    if _runtime(hass, connection, msg) is None:
        return

    @callback
    def forward():
        runtime = hass.data.get(DOMAIN)
        if runtime is not None:
            connection.send_message(
                websocket_api.event_message(msg["id"], runtime.summary())
            )

    connection.subscriptions[msg["id"]] = async_dispatcher_connect(
        hass, SIGNAL, forward
    )
    connection.send_result(msg["id"])
    forward()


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
    runtime = _runtime(hass, connection, msg)
    if runtime is None:
        return
    try:
        result = await runtime.scheduler_migration(
            msg["operation"], msg["payload"], connection.user.id
        )
    except (KeyError, ValueError, TypeError, AttributeError, OverflowError) as err:
        connection.send_error(msg["id"], "invalid_request", str(err))
    else:
        connection.send_result(msg["id"], result)
