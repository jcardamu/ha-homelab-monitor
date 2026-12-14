"""Binary Sensor platform for Homelab Proxmox & Docker Monitor."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .coordinator import (
    HomelabMonitorCoordinator,
    HomelabMonitorEntity,
    is_pbs_enabled,
    is_proxmox_enabled,
    slug_key,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up binary sensors for Host health, Proxmox nodes/guests, and Docker containers."""
    coordinator: HomelabMonitorCoordinator = hass.data[DOMAIN][entry.entry_id]
    known_ids: set[str] = set()

    @callback
    def _async_discover_entities() -> None:
        data = coordinator.data or {}
        new_entities: list[BinarySensorEntity] = []
        entry_id = entry.entry_id

        # 1. Host problem sensors
        health_uid = f"{entry_id}_host_health_problem"
        if health_uid not in known_ids:
            known_ids.add(health_uid)
            new_entities.append(HostHealthProblemBinarySensor(coordinator, health_uid))

        temp_uid = f"{entry_id}_host_temp_problem"
        if temp_uid not in known_ids:
            known_ids.add(temp_uid)
            new_entities.append(HostTempProblemBinarySensor(coordinator, temp_uid))

        # 2 & 3. Proxmox VE Node connectivity & Guest running state (only when PVE is enabled)
        if is_proxmox_enabled(data):
            for node in (data.get("proxmox") or {}).get("nodes") or []:
                if not isinstance(node, dict) or not node.get("node"):
                    continue
                node_name = str(node["node"])
                uid = f"{entry_id}_pve_node_{slug_key(node_name)}_online"
                if uid not in known_ids:
                    known_ids.add(uid)
                    new_entities.append(ProxmoxNodeOnlineBinarySensor(coordinator, uid, node))

            for guest in (data.get("proxmox") or {}).get("guests") or []:
                if not isinstance(guest, dict) or not guest.get("node") or not guest.get("vmid"):
                    continue
                node_name = str(guest["node"])
                gtype = str(guest.get("type", "qemu")).lower()
                vmid = int(guest["vmid"])
                uid = f"{entry_id}_pve_guest_{slug_key(node_name)}_{gtype}_{vmid}_running"
                if uid not in known_ids:
                    known_ids.add(uid)
                    new_entities.append(ProxmoxGuestRunningBinarySensor(coordinator, uid, guest))

        # 4. Docker Container running + health problem
        for container in (data.get("docker") or {}).get("containers") or []:
            if not isinstance(container, dict) or not container.get("name"):
                continue
            cname = str(container["name"])
            run_uid = f"{entry_id}_docker_{slug_key(cname)}_running"
            if run_uid not in known_ids:
                known_ids.add(run_uid)
                new_entities.append(
                    DockerContainerRunningBinarySensor(coordinator, run_uid, container)
                )
            prob_uid = f"{entry_id}_docker_{slug_key(cname)}_problem"
            if prob_uid not in known_ids:
                known_ids.add(prob_uid)
                new_entities.append(
                    DockerContainerProblemBinarySensor(coordinator, prob_uid, container)
                )

        # 5. Proxmox Backup Server (PBS) — only when PBS is enabled (status != "disabled")
        if is_pbs_enabled(data):
            pbs_online_uid = f"{entry_id}_pbs_online"
            if pbs_online_uid not in known_ids:
                known_ids.add(pbs_online_uid)
                new_entities.append(PbsOnlineBinarySensor(coordinator, pbs_online_uid))

            pbs_smart_uid = f"{entry_id}_pbs_smart_problem"
            if pbs_smart_uid not in known_ids:
                known_ids.add(pbs_smart_uid)
                new_entities.append(PbsSmartProblemBinarySensor(coordinator, pbs_smart_uid))

            pbs_backup_uid = f"{entry_id}_pbs_backup_failure"
            if pbs_backup_uid not in known_ids:
                known_ids.add(pbs_backup_uid)
                new_entities.append(PbsBackupFailureBinarySensor(coordinator, pbs_backup_uid))

        if new_entities:
            async_add_entities(new_entities)

    _async_discover_entities()
    entry.async_on_unload(coordinator.async_add_listener(_async_discover_entities))


class HostHealthProblemBinarySensor(HomelabMonitorEntity, BinarySensorEntity):
    """Indicates whether the host has any active warning/critical alerts or collector errors."""

    _attr_translation_key = "host_health_problem"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_icon = "mdi:server-security"

    def __init__(self, coordinator: HomelabMonitorCoordinator, unique_id: str) -> None:
        super().__init__(coordinator, unique_id, coordinator.build_host_device_info())

    @property
    def is_on(self) -> bool:
        data = self.coordinator.data or {}
        if "health_problem" in data:
            return bool(data["health_problem"])
        alerts = data.get("alerts") or {}
        return int(alerts.get("active_count", 0) or 0) > 0

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        data = self.coordinator.data or {}
        alerts = data.get("alerts") or {}
        return {
            "active_count": alerts.get("active_count", 0),
            "critical_count": alerts.get("critical_count", 0),
            "warning_count": alerts.get("warning_count", 0),
            "active_alerts": [
                {
                    "id": a.get("id"),
                    "severity": a.get("severity"),
                    "title": a.get("title"),
                    "target": a.get("target"),
                }
                for a in (alerts.get("active") or [])
                if isinstance(a, dict)
            ],
        }


class HostTempProblemBinarySensor(HomelabMonitorEntity, BinarySensorEntity):
    """Indicates thermal threshold warning/critical status on CPU, motherboard, or NVMe/SATA."""

    _attr_translation_key = "host_temp_problem"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_icon = "mdi:thermometer-alert"

    def __init__(self, coordinator: HomelabMonitorCoordinator, unique_id: str) -> None:
        super().__init__(coordinator, unique_id, coordinator.build_host_device_info())

    @property
    def is_on(self) -> bool:
        data = self.coordinator.data or {}
        if "temperature_problem" in data:
            return bool(data["temperature_problem"])
        hw_sum = (data.get("hardware") or {}).get("summary") or {}
        return hw_sum.get("overall_status") in ("warn", "crit")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        hw_sum = ((self.coordinator.data or {}).get("hardware") or {}).get("summary") or {}
        return {
            "cpu_temp_celsius": hw_sum.get("cpu_temp_celsius"),
            "max_temp_celsius": hw_sum.get("max_temp_celsius"),
            "overall_status": hw_sum.get("overall_status"),
        }


class ProxmoxNodeOnlineBinarySensor(HomelabMonitorEntity, BinarySensorEntity):
    """Connectivity state of a Proxmox VE node."""

    _attr_translation_key = "node_online"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_icon = "mdi:server-network"

    def __init__(
        self,
        coordinator: HomelabMonitorCoordinator,
        unique_id: str,
        node: dict[str, Any],
    ) -> None:
        super().__init__(
            coordinator, unique_id, coordinator.build_proxmox_node_device_info(node)
        )
        self._node_name = str(node["node"])

    @property
    def is_on(self) -> bool:
        for node in ((self.coordinator.data or {}).get("proxmox") or {}).get("nodes") or []:
            if isinstance(node, dict) and node.get("node") == self._node_name:
                return str(node.get("status", "")).lower() == "online"
        return False


class ProxmoxGuestRunningBinarySensor(HomelabMonitorEntity, BinarySensorEntity):
    """Running state of a Proxmox QEMU VM or LXC container."""

    _attr_translation_key = "guest_running"
    _attr_device_class = BinarySensorDeviceClass.RUNNING

    def __init__(
        self,
        coordinator: HomelabMonitorCoordinator,
        unique_id: str,
        guest: dict[str, Any],
    ) -> None:
        super().__init__(
            coordinator, unique_id, coordinator.build_proxmox_guest_device_info(guest)
        )
        self._node_name = str(guest["node"])
        self._guest_type = str(guest.get("type", "qemu")).lower()
        self._vmid = int(guest["vmid"])
        self._attr_icon = (
            "mdi:desktop-tower" if self._guest_type == "qemu" else "mdi:package-variant"
        )

    def _find_guest(self) -> dict[str, Any] | None:
        for g in ((self.coordinator.data or {}).get("proxmox") or {}).get("guests") or []:
            if (
                isinstance(g, dict)
                and g.get("node") == self._node_name
                and g.get("type") == self._guest_type
                and int(g.get("vmid", -1)) == self._vmid
            ):
                return g
        return None

    @property
    def is_on(self) -> bool:
        g = self._find_guest()
        return str(g.get("status", "")).lower() == "running" if g else False

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        g = self._find_guest()
        if not g:
            return None
        return {
            "status": g.get("status"),
            "vmid": self._vmid,
            "node": self._node_name,
            "type": self._guest_type,
            "ips": g.get("ips") or [],
        }


class DockerContainerRunningBinarySensor(HomelabMonitorEntity, BinarySensorEntity):
    """Running state of a Docker container."""

    _attr_translation_key = "docker_running"
    _attr_device_class = BinarySensorDeviceClass.RUNNING
    _attr_icon = "mdi:docker"

    def __init__(
        self,
        coordinator: HomelabMonitorCoordinator,
        unique_id: str,
        container: dict[str, Any],
    ) -> None:
        super().__init__(
            coordinator, unique_id, coordinator.build_docker_device_info(container)
        )
        self._container_name = str(container["name"])

    def _find_container(self) -> dict[str, Any] | None:
        for c in ((self.coordinator.data or {}).get("docker") or {}).get("containers") or []:
            if isinstance(c, dict) and c.get("name") == self._container_name:
                return c
        return None

    @property
    def is_on(self) -> bool:
        c = self._find_container()
        return str(c.get("state", "")).lower() == "running" if c else False

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        c = self._find_container()
        if not c:
            return None
        return {
            "container_id": c.get("id"),
            "image": c.get("image"),
            "state": c.get("state"),
            "status_text": c.get("status_text"),
            "health": c.get("health"),
        }


class DockerContainerProblemBinarySensor(HomelabMonitorEntity, BinarySensorEntity):
    """Problem state for unhealthy or crash-looping/restarting Docker containers."""

    _attr_translation_key = "docker_problem"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:alert-octagon-outline"

    def __init__(
        self,
        coordinator: HomelabMonitorCoordinator,
        unique_id: str,
        container: dict[str, Any],
    ) -> None:
        super().__init__(
            coordinator, unique_id, coordinator.build_docker_device_info(container)
        )
        self._container_name = str(container["name"])

    @property
    def is_on(self) -> bool:
        for c in ((self.coordinator.data or {}).get("docker") or {}).get("containers") or []:
            if isinstance(c, dict) and c.get("name") == self._container_name:
                state = str(c.get("state", "")).lower()
                health = str(c.get("health", "")).lower()
                is_critical = bool(c.get("critical", False))
                return (
                    health == "unhealthy"
                    or state in ("restarting", "dead")
                    or (is_critical and state != "running")
                )
        return False


class PbsOnlineBinarySensor(HomelabMonitorEntity, BinarySensorEntity):
    """Connectivity state of Proxmox Backup Server."""

    _attr_translation_key = "pbs_online"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_icon = "mdi:backup-restore"

    def __init__(self, coordinator: HomelabMonitorCoordinator, unique_id: str) -> None:
        super().__init__(coordinator, unique_id, coordinator.build_pbs_device_info())

    @property
    def is_on(self) -> bool:
        pbs = (self.coordinator.data or {}).get("pbs") or {}
        return str(pbs.get("status", "")).lower() == "ok"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        pbs = (self.coordinator.data or {}).get("pbs") or {}
        summary = pbs.get("summary") or {}
        return {
            "status": pbs.get("status"),
            "version": pbs.get("version"),
            "error": pbs.get("error"),
            "datastores_total": summary.get("datastores_total", 0),
            "datastores_active": summary.get("datastores_active", 0),
        }


class PbsSmartProblemBinarySensor(HomelabMonitorEntity, BinarySensorEntity):
    """Indicates a S.M.A.R.T. health failure or critical disk temperature on PBS."""

    _attr_translation_key = "pbs_smart_problem"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_icon = "mdi:harddisk-remove"

    def __init__(self, coordinator: HomelabMonitorCoordinator, unique_id: str) -> None:
        super().__init__(coordinator, unique_id, coordinator.build_pbs_device_info())

    def _unhealthy_disks(self) -> list[dict[str, Any]]:
        pbs = (self.coordinator.data or {}).get("pbs") or {}
        bad: list[dict[str, Any]] = []
        for disk in pbs.get("disks") or []:
            if not isinstance(disk, dict):
                continue
            health = str(disk.get("health") or "").strip().upper()
            temp_status = str(disk.get("temp_status") or "").strip().lower()
            health_bad = bool(health) and health not in ("PASSED", "OK", "UNKNOWN")
            if health_bad or temp_status == "crit":
                bad.append(
                    {
                        "devpath": disk.get("devpath"),
                        "model": disk.get("model"),
                        "health": disk.get("health"),
                        "temp_celsius": disk.get("temp_celsius"),
                        "temp_status": disk.get("temp_status"),
                    }
                )
        return bad

    @property
    def is_on(self) -> bool:
        if self._unhealthy_disks():
            return True
        pbs = (self.coordinator.data or {}).get("pbs") or {}
        summary = pbs.get("summary") or {}
        disks_total = int(summary.get("disks_total", 0) or 0)
        disks_healthy = int(summary.get("disks_healthy", 0) or 0)
        return disks_total > 0 and disks_healthy < disks_total

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        pbs = (self.coordinator.data or {}).get("pbs") or {}
        summary = pbs.get("summary") or {}
        return {
            "disks_total": summary.get("disks_total", 0),
            "disks_healthy": summary.get("disks_healthy", 0),
            "max_disk_temp_celsius": summary.get("max_disk_temp_celsius"),
            "unhealthy_disks": self._unhealthy_disks(),
        }


class PbsBackupFailureBinarySensor(HomelabMonitorEntity, BinarySensorEntity):
    """Indicates recent failed backup/verify/gc tasks on Proxmox Backup Server."""

    _attr_translation_key = "pbs_backup_failure"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_icon = "mdi:alert-octagon-outline"

    def __init__(self, coordinator: HomelabMonitorCoordinator, unique_id: str) -> None:
        super().__init__(coordinator, unique_id, coordinator.build_pbs_device_info())

    def _failed_tasks(self) -> list[dict[str, Any]]:
        pbs = (self.coordinator.data or {}).get("pbs") or {}
        return [
            {
                "worker_type": t.get("worker_type"),
                "worker_id": t.get("worker_id"),
                "status": t.get("status"),
                "starttime": t.get("starttime"),
            }
            for t in (pbs.get("recent_tasks") or [])
            if isinstance(t, dict) and t.get("ok") is False
        ]

    @property
    def is_on(self) -> bool:
        pbs = (self.coordinator.data or {}).get("pbs") or {}
        summary = pbs.get("summary") or {}
        if int(summary.get("failed_tasks_recent", 0) or 0) > 0:
            return True
        return len(self._failed_tasks()) > 0

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        pbs = (self.coordinator.data or {}).get("pbs") or {}
        summary = pbs.get("summary") or {}
        return {
            "failed_tasks_recent": summary.get("failed_tasks_recent", 0),
            "failed_tasks": self._failed_tasks(),
        }
