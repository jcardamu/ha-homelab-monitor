"""DataUpdateCoordinator, DeviceInfo hierarchy, and Alert Event Bus dispatcher."""

from __future__ import annotations

from datetime import timedelta
import logging
import re
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import (
    CoordinatorEntity,
    DataUpdateCoordinator,
    UpdateFailed,
)

from .api import (
    HomelabMonitorApiClient,
    HomelabMonitorAuthError,
    HomelabMonitorConnectionError,
)
from .const import (
    CONF_ENABLE_ACTIONS,
    CONF_FIRE_ALERT_EVENTS,
    CONF_SCAN_INTERVAL,
    DEFAULT_ENABLE_ACTIONS,
    DEFAULT_FIRE_ALERT_EVENTS,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    EVENT_ALERT_RESOLVED,
    EVENT_ALERT_TRIGGERED,
)

_LOGGER = logging.getLogger(__name__)
_SLUG_RE = re.compile(r"[^a-z0-9_]+")


def slug_key(value: str) -> str:
    """Create a stable lowercase key for entity/device identifiers."""
    cleaned = _SLUG_RE.sub("_", value.strip().lower()).strip("_")
    return cleaned or "unknown"


def is_proxmox_enabled(data: dict[str, Any] | None) -> bool:
    """Return True when Proxmox VE telemetry is enabled (status != 'disabled')."""
    if not isinstance(data, dict):
        return False
    proxmox = data.get("proxmox")
    if not isinstance(proxmox, dict):
        return False
    return str(proxmox.get("status", "disabled")).lower() != "disabled"


def is_pbs_enabled(data: dict[str, Any] | None) -> bool:
    """Return True when Proxmox Backup Server telemetry is enabled (status != 'disabled')."""
    if not isinstance(data, dict):
        return False
    pbs = data.get("pbs")
    if not isinstance(pbs, dict):
        return False
    return str(pbs.get("status", "disabled")).lower() != "disabled"


class HomelabMonitorCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Coordinates periodic async polling and Home Assistant alert event firing."""

    config_entry: ConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        client: HomelabMonitorApiClient,
    ) -> None:
        self.client = client
        self.config_entry = entry
        scan_interval = int(
            entry.options.get(
                CONF_SCAN_INTERVAL,
                entry.data.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
            )
        )
        self._active_alert_ids: dict[str, dict[str, Any]] = {}
        self._initial_alerts_seeded = False

        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_{entry.entry_id}",
            update_interval=timedelta(seconds=scan_interval),
        )

    @property
    def actions_enabled(self) -> bool:
        return bool(
            self.config_entry.options.get(
                CONF_ENABLE_ACTIONS,
                self.config_entry.data.get(CONF_ENABLE_ACTIONS, DEFAULT_ENABLE_ACTIONS),
            )
        )

    @property
    def fire_alert_events(self) -> bool:
        return bool(
            self.config_entry.options.get(
                CONF_FIRE_ALERT_EVENTS,
                self.config_entry.data.get(
                    CONF_FIRE_ALERT_EVENTS, DEFAULT_FIRE_ALERT_EVENTS
                ),
            )
        )

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            data = await self.client.async_get_state()
        except HomelabMonitorAuthError as exc:
            raise ConfigEntryAuthFailed(str(exc)) from exc
        except HomelabMonitorConnectionError as exc:
            raise UpdateFailed(str(exc)) from exc
        except Exception as exc:
            raise UpdateFailed(f"Unexpected error fetching telemetry: {exc}") from exc

        self._process_alert_events(data)
        return data

    def _process_alert_events(self, data: dict[str, Any]) -> None:
        alerts_block = data.get("alerts") or {}
        active_list = alerts_block.get("active") or []
        current_map: dict[str, dict[str, Any]] = {}
        for item in active_list:
            if isinstance(item, dict) and item.get("id"):
                current_map[str(item["id"])] = item

        if not self._initial_alerts_seeded:
            # Seed existing alerts on first boot without flooding notifications
            self._active_alert_ids = current_map
            self._initial_alerts_seeded = True
            return

        if self.fire_alert_events:
            server_name = data.get("server_name") or self.config_entry.title
            for alert_id, alert in current_map.items():
                if alert_id not in self._active_alert_ids:
                    self.hass.bus.async_fire(
                        EVENT_ALERT_TRIGGERED,
                        {
                            "entry_id": self.config_entry.entry_id,
                            "server_name": server_name,
                            "alert_id": alert_id,
                            "category": alert.get("category"),
                            "severity": alert.get("severity"),
                            "title": alert.get("title"),
                            "message": alert.get("message"),
                            "target": alert.get("target"),
                            "value": alert.get("value"),
                            "threshold": alert.get("threshold"),
                            "unit": alert.get("unit"),
                        },
                    )

            for old_id, old_alert in self._active_alert_ids.items():
                if old_id not in current_map:
                    self.hass.bus.async_fire(
                        EVENT_ALERT_RESOLVED,
                        {
                            "entry_id": self.config_entry.entry_id,
                            "server_name": server_name,
                            "alert_id": old_id,
                            "category": old_alert.get("category"),
                            "severity": old_alert.get("severity"),
                            "title": old_alert.get("title"),
                            "target": old_alert.get("target"),
                        },
                    )

        self._active_alert_ids = current_map

    # ------------------------------------------------------------------
    # DeviceInfo Hierarchy Helpers (linked via via_device)
    # ------------------------------------------------------------------

    def host_device_identifier(self) -> tuple[str, str]:
        return (DOMAIN, f"{self.config_entry.entry_id}_host")

    def proxmox_node_identifier(self, node_name: str) -> tuple[str, str]:
        return (DOMAIN, f"{self.config_entry.entry_id}_pve_node_{slug_key(node_name)}")

    def proxmox_guest_identifier(
        self, node_name: str, guest_type: str, vmid: int
    ) -> tuple[str, str]:
        return (
            DOMAIN,
            f"{self.config_entry.entry_id}_pve_guest_{slug_key(node_name)}_{guest_type}_{vmid}",
        )

    def docker_container_identifier(self, container_name: str) -> tuple[str, str]:
        # Keyed by stable container name so container recreations keep HA history
        return (
            DOMAIN,
            f"{self.config_entry.entry_id}_docker_{slug_key(container_name)}",
        )

    def pbs_device_identifier(self) -> tuple[str, str]:
        return (DOMAIN, f"{self.config_entry.entry_id}_pbs")

    def build_host_device_info(self) -> DeviceInfo:
        data = self.data or {}
        host = data.get("host") or {}
        server_name = data.get("server_name") or host.get("hostname") or self.config_entry.title
        return DeviceInfo(
            identifiers={self.host_device_identifier()},
            name=server_name,
            manufacturer="Homelab Monitor",
            model=host.get("os") or "Linux / Proxmox Host",
            sw_version=data.get("version") or "1.0.0",
            configuration_url=self.client.base_url,
        )

    def build_proxmox_node_device_info(self, node: dict[str, Any]) -> DeviceInfo:
        node_name = str(node.get("node", "node"))
        pve_ver = node.get("pve_version")
        return DeviceInfo(
            identifiers={self.proxmox_node_identifier(node_name)},
            name=f"Proxmox Node {node_name}",
            manufacturer="Proxmox VE",
            model="Proxmox VE Node",
            sw_version=str(pve_ver) if pve_ver else None,
            via_device=self.host_device_identifier(),
            configuration_url=self.client.base_url,
        )

    def build_proxmox_guest_device_info(self, guest: dict[str, Any]) -> DeviceInfo:
        node_name = str(guest.get("node", "node"))
        guest_type = str(guest.get("type", "qemu")).lower()
        vmid = int(guest.get("vmid", 0))
        gname = str(guest.get("name") or f"{guest_type.upper()} {vmid}")
        type_label = "QEMU VM" if guest_type == "qemu" else "LXC Container"
        return DeviceInfo(
            identifiers={self.proxmox_guest_identifier(node_name, guest_type, vmid)},
            name=f"{gname} ({guest_type.upper()} {vmid})",
            manufacturer="Proxmox VE",
            model=type_label,
            via_device=self.proxmox_node_identifier(node_name),
            configuration_url=self.client.base_url,
        )

    def build_docker_device_info(self, container: dict[str, Any]) -> DeviceInfo:
        cname = str(container.get("name") or container.get("id") or "container")
        image = str(container.get("image") or "Docker Container")
        return DeviceInfo(
            identifiers={self.docker_container_identifier(cname)},
            name=f"Docker {cname}",
            manufacturer="Docker",
            model=image,
            via_device=self.host_device_identifier(),
            configuration_url=self.client.base_url,
        )

    def build_pbs_device_info(self) -> DeviceInfo:
        pbs = (self.data or {}).get("pbs") or {}
        pbs_ver = pbs.get("version")
        return DeviceInfo(
            identifiers={self.pbs_device_identifier()},
            name="Proxmox Backup Server",
            manufacturer="Proxmox",
            model="Proxmox Backup Server",
            sw_version=str(pbs_ver) if pbs_ver else None,
            via_device=self.host_device_identifier(),
            configuration_url=self.client.base_url,
        )


class HomelabMonitorEntity(CoordinatorEntity[HomelabMonitorCoordinator]):
    """Base entity providing shared availability and naming conventions."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: HomelabMonitorCoordinator,
        unique_id: str,
        device_info: DeviceInfo,
    ) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = unique_id
        self._attr_device_info = device_info
