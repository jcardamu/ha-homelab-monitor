"""Button platform for safe control actions (Refresh, Docker, Proxmox VM/LXC)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.button import ButtonDeviceClass, ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .api import HomelabMonitorActionError, HomelabMonitorError
from .const import DOMAIN, PROTECTED_DEFAULT_CONTAINERS
from .coordinator import (
    HomelabMonitorCoordinator,
    HomelabMonitorEntity,
    is_proxmox_enabled,
    slug_key,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up safe action buttons for Host, Proxmox guests, and Docker containers."""
    coordinator: HomelabMonitorCoordinator = hass.data[DOMAIN][entry.entry_id]
    known_ids: set[str] = set()

    @callback
    def _async_discover_entities() -> None:
        data = coordinator.data or {}
        caps = data.get("capabilities") or {}
        actions_allowed = coordinator.actions_enabled and bool(caps.get("enabled", True))
        allow_docker = actions_allowed and bool(caps.get("allow_docker", True))
        allow_proxmox = actions_allowed and bool(caps.get("allow_proxmox", True))
        protected_ctrs = {
            str(x).lower() for x in (caps.get("protected_containers") or [])
        } | set(PROTECTED_DEFAULT_CONTAINERS)
        protected_guests = {
            str(x).lower() for x in (caps.get("protected_guests") or [])
        }

        new_entities: list[ButtonEntity] = []
        entry_id = entry.entry_id

        # 1. Host telemetry refresh button
        refresh_uid = f"{entry_id}_host_refresh_telemetry"
        if refresh_uid not in known_ids:
            known_ids.add(refresh_uid)
            new_entities.append(HostRefreshButton(coordinator, refresh_uid))

        # 2. Proxmox VM / LXC buttons (Start, Reboot, Shutdown) — only when PVE is enabled
        if allow_proxmox and is_proxmox_enabled(data):
            for guest in (data.get("proxmox") or {}).get("guests") or []:
                if not isinstance(guest, dict) or not guest.get("node") or not guest.get("vmid"):
                    continue
                node_name = str(guest["node"])
                gtype = str(guest.get("type", "qemu")).lower()
                vmid = int(guest["vmid"])
                gname = str(guest.get("name") or "")
                if str(vmid) in protected_guests or gname.lower() in protected_guests:
                    continue
                for action in ("start", "reboot", "shutdown"):
                    uid = f"{entry_id}_pve_guest_{slug_key(node_name)}_{gtype}_{vmid}_btn_{action}"
                    if uid not in known_ids:
                        known_ids.add(uid)
                        new_entities.append(
                            ProxmoxGuestActionButton(coordinator, uid, guest, action)
                        )

        # 3. Docker Container buttons (Start, Restart, Stop — skipping protected containers)
        if allow_docker:
            for container in (data.get("docker") or {}).get("containers") or []:
                if not isinstance(container, dict) or not container.get("name"):
                    continue
                cname = str(container["name"])
                cid = str(container.get("id") or cname)
                if cname.lower() in protected_ctrs or cid.lower() in protected_ctrs:
                    continue
                for action in ("start", "restart", "stop"):
                    uid = f"{entry_id}_docker_{slug_key(cname)}_btn_{action}"
                    if uid not in known_ids:
                        known_ids.add(uid)
                        new_entities.append(
                            DockerContainerActionButton(coordinator, uid, container, action)
                        )

        if new_entities:
            async_add_entities(new_entities)

    _async_discover_entities()
    entry.async_on_unload(coordinator.async_add_listener(_async_discover_entities))


class HostRefreshButton(HomelabMonitorEntity, ButtonEntity):
    """Triggers an immediate telemetry refresh on the backend."""

    _attr_translation_key = "host_refresh"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:refresh"

    def __init__(self, coordinator: HomelabMonitorCoordinator, unique_id: str) -> None:
        super().__init__(coordinator, unique_id, coordinator.build_host_device_info())

    async def async_press(self) -> None:
        try:
            await self.coordinator.client.async_refresh_telemetry()
            await self.coordinator.async_request_refresh()
        except HomelabMonitorError as exc:
            raise HomeAssistantError(str(exc)) from exc


class ProxmoxGuestActionButton(HomelabMonitorEntity, ButtonEntity):
    """Action button (Start, Reboot, Shutdown) for a Proxmox QEMU VM or LXC container."""

    def __init__(
        self,
        coordinator: HomelabMonitorCoordinator,
        unique_id: str,
        guest: dict[str, Any],
        action: str,
    ) -> None:
        super().__init__(
            coordinator, unique_id, coordinator.build_proxmox_guest_device_info(guest)
        )
        self._node_name = str(guest["node"])
        self._guest_type = str(guest.get("type", "qemu")).lower()
        self._vmid = int(guest["vmid"])
        self._action = action

        if action == "start":
            self._attr_translation_key = "guest_start"
            self._attr_icon = "mdi:play"
        elif action == "reboot":
            self._attr_translation_key = "guest_reboot"
            self._attr_device_class = ButtonDeviceClass.RESTART
            self._attr_icon = "mdi:restart"
        else:
            self._attr_translation_key = "guest_shutdown"
            self._attr_icon = "mdi:power"

    async def async_press(self) -> None:
        try:
            await self.coordinator.client.async_proxmox_action(
                node=self._node_name,
                guest_type=self._guest_type,
                vmid=self._vmid,
                action=self._action,
            )
            await self.coordinator.async_request_refresh()
        except (HomelabMonitorActionError, HomelabMonitorError) as exc:
            raise HomeAssistantError(str(exc)) from exc


class DockerContainerActionButton(HomelabMonitorEntity, ButtonEntity):
    """Action button (Start, Restart, Stop) for a Docker container."""

    def __init__(
        self,
        coordinator: HomelabMonitorCoordinator,
        unique_id: str,
        container: dict[str, Any],
        action: str,
    ) -> None:
        super().__init__(
            coordinator, unique_id, coordinator.build_docker_device_info(container)
        )
        self._container_name = str(container["name"])
        self._action = action

        if action == "start":
            self._attr_translation_key = "docker_start"
            self._attr_icon = "mdi:play"
        elif action == "restart":
            self._attr_translation_key = "docker_restart"
            self._attr_device_class = ButtonDeviceClass.RESTART
            self._attr_icon = "mdi:restart"
        else:
            self._attr_translation_key = "docker_stop"
            self._attr_icon = "mdi:stop"

    async def async_press(self) -> None:
        # Resolve current container ID by stable name (survives container rebuilds)
        target_id = self._container_name
        for c in ((self.coordinator.data or {}).get("docker") or {}).get("containers") or []:
            if isinstance(c, dict) and c.get("name") == self._container_name and c.get("id"):
                target_id = str(c["id"])
                break
        try:
            await self.coordinator.client.async_docker_action(target_id, self._action)
            await self.coordinator.async_request_refresh()
        except (HomelabMonitorActionError, HomelabMonitorError) as exc:
            raise HomeAssistantError(str(exc)) from exc
