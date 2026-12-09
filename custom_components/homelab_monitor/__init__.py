"""Home Assistant integration entrypoint for Homelab Proxmox & Docker Monitor."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import HomelabMonitorActionError, HomelabMonitorApiClient, HomelabMonitorError
from .const import (
    ATTR_ACTION,
    ATTR_BROADCAST,
    ATTR_CONTAINER_ID,
    ATTR_ENTRY_ID,
    ATTR_GUEST_TYPE,
    ATTR_MAC_ADDRESS,
    ATTR_NODE,
    ATTR_PORT,
    ATTR_VMID,
    CONF_API_KEY,
    CONF_URL,
    CONF_VERIFY_SSL,
    DEFAULT_VERIFY_SSL,
    DOMAIN,
    PLATFORMS,
    SERVICE_DOCKER_ACTION,
    SERVICE_PROXMOX_ACTION,
    SERVICE_REFRESH_TELEMETRY,
    SERVICE_WAKE_ON_LAN,
)
from .coordinator import HomelabMonitorCoordinator

_LOGGER = logging.getLogger(__name__)

SERVICE_REFRESH_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_ENTRY_ID): cv.string,
    }
)

SERVICE_DOCKER_ACTION_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_CONTAINER_ID): cv.string,
        vol.Required(ATTR_ACTION): vol.In(["start", "stop", "restart"]),
    }
)

SERVICE_PROXMOX_ACTION_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_NODE): cv.string,
        vol.Required(ATTR_GUEST_TYPE): vol.In(["qemu", "lxc"]),
        vol.Required(ATTR_VMID): vol.All(vol.Coerce(int), vol.Range(min=1)),
        vol.Required(ATTR_ACTION): vol.In(["start", "shutdown", "stop", "reboot"]),
    }
)

SERVICE_WOL_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_MAC_ADDRESS): cv.string,
        vol.Optional(ATTR_BROADCAST, default="255.255.255.255"): cv.string,
        vol.Optional(ATTR_PORT, default=9): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=65535)
        ),
    }
)


def _resolve_coordinator(
    hass: HomeAssistant, entry_id: str | None
) -> HomelabMonitorCoordinator:
    domain_data: dict[str, HomelabMonitorCoordinator] = hass.data.get(DOMAIN, {})
    if not domain_data:
        raise HomeAssistantError("No Homelab Monitor instances are currently configured.")
    if entry_id:
        coord = domain_data.get(entry_id)
        if coord is None:
            raise HomeAssistantError(f"Homelab Monitor entry '{entry_id}' not found.")
        return coord
    return next(iter(domain_data.values()))


def _async_register_services(hass: HomeAssistant) -> None:
    if hass.services.has_service(DOMAIN, SERVICE_REFRESH_TELEMETRY):
        return

    async def handle_refresh(call: ServiceCall) -> None:
        coord = _resolve_coordinator(hass, call.data.get(ATTR_ENTRY_ID))
        try:
            await coord.client.async_refresh_telemetry()
            await coord.async_request_refresh()
        except HomelabMonitorError as exc:
            raise HomeAssistantError(str(exc)) from exc

    async def handle_docker_action(call: ServiceCall) -> None:
        coord = _resolve_coordinator(hass, call.data.get(ATTR_ENTRY_ID))
        if not coord.actions_enabled:
            raise HomeAssistantError("Control actions are disabled in integration options.")
        try:
            await coord.client.async_docker_action(
                call.data[ATTR_CONTAINER_ID],
                call.data[ATTR_ACTION],
            )
            await coord.async_request_refresh()
        except (HomelabMonitorActionError, HomelabMonitorError) as exc:
            raise HomeAssistantError(str(exc)) from exc

    async def handle_proxmox_action(call: ServiceCall) -> None:
        coord = _resolve_coordinator(hass, call.data.get(ATTR_ENTRY_ID))
        if not coord.actions_enabled:
            raise HomeAssistantError("Control actions are disabled in integration options.")
        try:
            await coord.client.async_proxmox_action(
                node=call.data[ATTR_NODE],
                guest_type=call.data[ATTR_GUEST_TYPE],
                vmid=call.data[ATTR_VMID],
                action=call.data[ATTR_ACTION],
            )
            await coord.async_request_refresh()
        except (HomelabMonitorActionError, HomelabMonitorError) as exc:
            raise HomeAssistantError(str(exc)) from exc

    async def handle_wake_on_lan(call: ServiceCall) -> None:
        coord = _resolve_coordinator(hass, call.data.get(ATTR_ENTRY_ID))
        if not coord.actions_enabled:
            raise HomeAssistantError("Control actions are disabled in integration options.")
        try:
            await coord.client.async_wake_on_lan(
                mac_address=call.data[ATTR_MAC_ADDRESS],
                broadcast=call.data[ATTR_BROADCAST],
                port=call.data[ATTR_PORT],
            )
        except (HomelabMonitorActionError, HomelabMonitorError) as exc:
            raise HomeAssistantError(str(exc)) from exc

    hass.services.async_register(
        DOMAIN,
        SERVICE_REFRESH_TELEMETRY,
        handle_refresh,
        schema=SERVICE_REFRESH_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_DOCKER_ACTION,
        handle_docker_action,
        schema=SERVICE_DOCKER_ACTION_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_PROXMOX_ACTION,
        handle_proxmox_action,
        schema=SERVICE_PROXMOX_ACTION_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_WAKE_ON_LAN,
        handle_wake_on_lan,
        schema=SERVICE_WOL_SCHEMA,
    )


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Homelab Proxmox & Docker Monitor from a config entry."""
    url = str(entry.data[CONF_URL])
    api_key = str(entry.data[CONF_API_KEY])
    verify_ssl = bool(
        entry.options.get(
            CONF_VERIFY_SSL,
            entry.data.get(CONF_VERIFY_SSL, DEFAULT_VERIFY_SSL),
        )
    )

    session = async_get_clientsession(hass, verify_ssl=verify_ssl)
    client = HomelabMonitorApiClient(session=session, base_url=url, api_key=api_key)
    coordinator = HomelabMonitorCoordinator(hass=hass, entry=entry, client=client)

    await coordinator.async_config_entry_first_refresh()

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    _async_register_services(hass)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload integration when options (polling interval, SSL, actions) change."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry and clean up services when last entry is removed."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        domain_data: dict[str, Any] = hass.data.get(DOMAIN, {})
        domain_data.pop(entry.entry_id, None)
        if not domain_data:
            hass.data.pop(DOMAIN, None)
            for service_name in (
                SERVICE_REFRESH_TELEMETRY,
                SERVICE_DOCKER_ACTION,
                SERVICE_PROXMOX_ACTION,
                SERVICE_WAKE_ON_LAN,
            ):
                if hass.services.has_service(DOMAIN, service_name):
                    hass.services.async_remove(DOMAIN, service_name)
    return unload_ok
