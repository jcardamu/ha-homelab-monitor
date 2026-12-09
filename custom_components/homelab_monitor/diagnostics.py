"""Diagnostics support with automatic secret redaction for Homelab Monitor."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntry

from .const import CONF_API_KEY, DOMAIN
from .coordinator import HomelabMonitorCoordinator

TO_REDACT: set[str] = {
    CONF_API_KEY,
    "token",
    "token_secret",
    "authorization",
    "password",
    "bearer_token",
    "bot_token",
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    """Return redacted diagnostics for a Homelab Monitor config entry."""
    coordinator: HomelabMonitorCoordinator = hass.data[DOMAIN][entry.entry_id]
    return async_redact_data(
        {
            "entry": {
                "entry_id": entry.entry_id,
                "title": entry.title,
                "data": dict(entry.data),
                "options": dict(entry.options),
            },
            "coordinator": {
                "last_update_success": coordinator.last_update_success,
                "update_interval_seconds": (
                    coordinator.update_interval.total_seconds()
                    if coordinator.update_interval
                    else None
                ),
            },
            "telemetry": coordinator.data,
        },
        TO_REDACT,
    )


async def async_get_device_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry, device: DeviceEntry
) -> dict[str, Any]:
    """Return redacted diagnostics scoped to a specific device."""
    full = await async_get_config_entry_diagnostics(hass, entry)
    full["device"] = {
        "id": device.id,
        "name": device.name,
        "model": device.model,
        "manufacturer": device.manufacturer,
        "identifiers": [list(ident) for ident in device.identifiers],
    }
    return full
