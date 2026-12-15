"""Sensor platform for Homelab Proxmox & Docker Monitor."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    PERCENTAGE,
    REVOLUTIONS_PER_MINUTE,
    EntityCategory,
    UnitOfDataRate,
    UnitOfFrequency,
    UnitOfInformation,
    UnitOfTemperature,
    UnitOfTime,
)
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

BYTES_PER_GIB = 1024.0**3
BYTES_PER_MIB = 1024.0**2


def _round_or_none(val: Any, digits: int = 2) -> float | None:
    if val is None:
        return None
    try:
        return round(float(val), digits)
    except (ValueError, TypeError):
        return None


def _bytes_to_gib(val: Any) -> float | None:
    if val is None:
        return None
    try:
        return round(float(val) / BYTES_PER_GIB, 2)
    except (ValueError, TypeError):
        return None


def _bytes_to_mib(val: Any) -> float | None:
    if val is None:
        return None
    try:
        return round(float(val) / BYTES_PER_MIB, 1)
    except (ValueError, TypeError):
        return None


def _find_node(data: dict[str, Any], node_name: str) -> dict[str, Any] | None:
    for node in (data.get("proxmox") or {}).get("nodes") or []:
        if isinstance(node, dict) and node.get("node") == node_name:
            return node
    return None


def _find_storage(
    data: dict[str, Any], node_name: str, storage_name: str
) -> dict[str, Any] | None:
    node = _find_node(data, node_name)
    if not node:
        return None
    for st in node.get("storages") or []:
        if isinstance(st, dict) and st.get("storage") == storage_name:
            return st
    return None


def _find_proxmox_disk(
    data: dict[str, Any], node_name: str, devpath: str
) -> dict[str, Any] | None:
    node = _find_node(data, node_name)
    if not node:
        return None
    for disk in node.get("disks") or []:
        if isinstance(disk, dict) and disk.get("devpath") == devpath:
            return disk
    return None


def _find_guest(
    data: dict[str, Any], node_name: str, guest_type: str, vmid: int
) -> dict[str, Any] | None:
    for g in (data.get("proxmox") or {}).get("guests") or []:
        if (
            isinstance(g, dict)
            and g.get("node") == node_name
            and g.get("type") == guest_type
            and int(g.get("vmid", -1)) == vmid
        ):
            return g
    return None


def _find_container(data: dict[str, Any], container_name: str) -> dict[str, Any] | None:
    for c in (data.get("docker") or {}).get("containers") or []:
        if isinstance(c, dict) and c.get("name") == container_name:
            return c
    return None


def _find_pbs_datastore(data: dict[str, Any], store_name: str) -> dict[str, Any] | None:
    for ds in (data.get("pbs") or {}).get("datastores") or []:
        if isinstance(ds, dict) and ds.get("store") == store_name:
            return ds
    return None


def _find_pbs_disk(data: dict[str, Any], devpath: str) -> dict[str, Any] | None:
    for disk in (data.get("pbs") or {}).get("disks") or []:
        if isinstance(disk, dict) and disk.get("devpath") == devpath:
            return disk
    return None


def _short_dev_label(devpath: str) -> str:
    cleaned = devpath.strip().rstrip("/")
    if cleaned.startswith("/dev/"):
        return cleaned[5:]
    return cleaned or "disk"


def _max_category_temp(data: dict[str, Any], category: str) -> float | None:
    vals = [
        float(s["temp_celsius"])
        for s in ((data.get("hardware") or {}).get("temperatures") or [])
        if isinstance(s, dict)
        and s.get("category") == category
        and s.get("temp_celsius") is not None
    ]
    return round(max(vals), 1) if vals else None


def _sub_bytes_to_gib(total: Any, used: Any) -> float | None:
    if total is None or used is None:
        return None
    try:
        return round(max(0.0, float(total) - float(used)) / BYTES_PER_GIB, 2)
    except (ValueError, TypeError):
        return None


@dataclass(frozen=True, kw_only=True)
class HostSensorDescription(SensorEntityDescription):
    """Describes a Host-level sensor."""

    value_fn: Callable[[dict[str, Any]], Any]
    attrs_fn: Callable[[dict[str, Any]], dict[str, Any]] | None = None


HOST_SENSORS: tuple[HostSensorDescription, ...] = (
    HostSensorDescription(
        key="cpu_usage",
        translation_key="host_cpu_usage",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:cpu-64-bit",
        suggested_display_precision=1,
        value_fn=lambda d: _round_or_none(((d.get("host") or {}).get("cpu") or {}).get("usage_percent"), 1),
        attrs_fn=lambda d: {
            "model": ((d.get("host") or {}).get("cpu") or {}).get("model"),
            "physical_cores": ((d.get("host") or {}).get("cpu") or {}).get("physical_cores"),
            "logical_cores": ((d.get("host") or {}).get("cpu") or {}).get("logical_cores"),
        },
    ),
    HostSensorDescription(
        key="cpu_load_1m",
        translation_key="host_load_1m",
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:gauge",
        suggested_display_precision=2,
        value_fn=lambda d: _round_or_none(((d.get("host") or {}).get("cpu") or {}).get("load_1m"), 2),
    ),
    HostSensorDescription(
        key="cpu_load_5m",
        translation_key="host_load_5m",
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:gauge",
        suggested_display_precision=2,
        entity_registry_enabled_default=False,
        value_fn=lambda d: _round_or_none(((d.get("host") or {}).get("cpu") or {}).get("load_5m"), 2),
    ),
    HostSensorDescription(
        key="cpu_load_15m",
        translation_key="host_load_15m",
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:gauge",
        suggested_display_precision=2,
        entity_registry_enabled_default=False,
        value_fn=lambda d: _round_or_none(((d.get("host") or {}).get("cpu") or {}).get("load_15m"), 2),
    ),
    HostSensorDescription(
        key="cpu_frequency",
        translation_key="host_cpu_frequency",
        device_class=SensorDeviceClass.FREQUENCY,
        native_unit_of_measurement=UnitOfFrequency.MEGAHERTZ,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:sine-wave",
        suggested_display_precision=0,
        entity_registry_enabled_default=False,
        value_fn=lambda d: _round_or_none(((d.get("host") or {}).get("cpu") or {}).get("freq_current_mhz"), 1),
    ),
    HostSensorDescription(
        key="ram_usage",
        translation_key="host_ram_usage",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:memory",
        suggested_display_precision=1,
        value_fn=lambda d: _round_or_none(((d.get("host") or {}).get("memory") or {}).get("usage_percent"), 1),
        attrs_fn=lambda d: {
            "total_gib": _bytes_to_gib(((d.get("host") or {}).get("memory") or {}).get("total_bytes")),
            "used_gib": _bytes_to_gib(((d.get("host") or {}).get("memory") or {}).get("used_bytes")),
            "available_gib": _bytes_to_gib(((d.get("host") or {}).get("memory") or {}).get("available_bytes")),
        },
    ),
    HostSensorDescription(
        key="ram_used",
        translation_key="host_ram_used",
        device_class=SensorDeviceClass.DATA_SIZE,
        native_unit_of_measurement=UnitOfInformation.GIBIBYTES,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:memory",
        suggested_display_precision=2,
        value_fn=lambda d: _bytes_to_gib(((d.get("host") or {}).get("memory") or {}).get("used_bytes")),
    ),
    HostSensorDescription(
        key="ram_available",
        translation_key="host_ram_available",
        device_class=SensorDeviceClass.DATA_SIZE,
        native_unit_of_measurement=UnitOfInformation.GIBIBYTES,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:memory",
        suggested_display_precision=2,
        entity_registry_enabled_default=False,
        value_fn=lambda d: _bytes_to_gib(((d.get("host") or {}).get("memory") or {}).get("available_bytes")),
    ),
    HostSensorDescription(
        key="swap_usage",
        translation_key="host_swap_usage",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:swap-horizontal-bold",
        suggested_display_precision=1,
        value_fn=lambda d: _round_or_none(((d.get("host") or {}).get("memory") or {}).get("swap_usage_percent"), 1),
    ),
    HostSensorDescription(
        key="net_rx_rate",
        translation_key="host_net_rx",
        device_class=SensorDeviceClass.DATA_RATE,
        native_unit_of_measurement=UnitOfDataRate.BYTES_PER_SECOND,
        suggested_unit_of_measurement=UnitOfDataRate.MEGABYTES_PER_SECOND,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:download-network",
        suggested_display_precision=2,
        value_fn=lambda d: ((d.get("host") or {}).get("network") or {}).get("total_rx_bytes_per_sec"),
    ),
    HostSensorDescription(
        key="net_tx_rate",
        translation_key="host_net_tx",
        device_class=SensorDeviceClass.DATA_RATE,
        native_unit_of_measurement=UnitOfDataRate.BYTES_PER_SECOND,
        suggested_unit_of_measurement=UnitOfDataRate.MEGABYTES_PER_SECOND,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:upload-network",
        suggested_display_precision=2,
        value_fn=lambda d: ((d.get("host") or {}).get("network") or {}).get("total_tx_bytes_per_sec"),
    ),
    HostSensorDescription(
        key="disk_read_rate",
        translation_key="host_disk_read",
        device_class=SensorDeviceClass.DATA_RATE,
        native_unit_of_measurement=UnitOfDataRate.BYTES_PER_SECOND,
        suggested_unit_of_measurement=UnitOfDataRate.MEGABYTES_PER_SECOND,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:harddisk",
        suggested_display_precision=2,
        value_fn=lambda d: (((d.get("host") or {}).get("disks") or {}).get("io") or {}).get("read_bytes_per_sec"),
    ),
    HostSensorDescription(
        key="disk_write_rate",
        translation_key="host_disk_write",
        device_class=SensorDeviceClass.DATA_RATE,
        native_unit_of_measurement=UnitOfDataRate.BYTES_PER_SECOND,
        suggested_unit_of_measurement=UnitOfDataRate.MEGABYTES_PER_SECOND,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:harddisk",
        suggested_display_precision=2,
        value_fn=lambda d: (((d.get("host") or {}).get("disks") or {}).get("io") or {}).get("write_bytes_per_sec"),
    ),
    HostSensorDescription(
        key="uptime",
        translation_key="host_uptime",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:clock-outline",
        value_fn=lambda d: (d.get("host") or {}).get("uptime_seconds"),
    ),
    HostSensorDescription(
        key="active_alerts",
        translation_key="host_active_alerts",
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:alert-circle-outline",
        value_fn=lambda d: (d.get("alerts") or {}).get("active_count", 0),
        attrs_fn=lambda d: {
            "critical_count": (d.get("alerts") or {}).get("critical_count", 0),
            "warning_count": (d.get("alerts") or {}).get("warning_count", 0),
            "alerts": [
                a.get("title")
                for a in ((d.get("alerts") or {}).get("active") or [])
                if isinstance(a, dict)
            ],
        },
    ),
    HostSensorDescription(
        key="cpu_max_temp",
        translation_key="host_cpu_temp",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:thermometer",
        suggested_display_precision=1,
        value_fn=lambda d: _round_or_none(((d.get("hardware") or {}).get("summary") or {}).get("cpu_temp_celsius"), 1),
        attrs_fn=lambda d: {
            "max_temp_celsius": ((d.get("hardware") or {}).get("summary") or {}).get("max_temp_celsius"),
            "overall_status": ((d.get("hardware") or {}).get("summary") or {}).get("overall_status"),
        },
    ),
    HostSensorDescription(
        key="motherboard_temp",
        translation_key="host_motherboard_temp",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:chip",
        suggested_display_precision=1,
        value_fn=lambda d: _max_category_temp(d, "motherboard"),
    ),
    HostSensorDescription(
        key="nvme_temp",
        translation_key="host_nvme_temp",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:harddisk",
        suggested_display_precision=1,
        value_fn=lambda d: _max_category_temp(d, "nvme"),
    ),
)

PBS_SENSORS: tuple[HostSensorDescription, ...] = (
    HostSensorDescription(
        key="cpu_usage",
        translation_key="pbs_cpu_usage",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:cpu-64-bit",
        suggested_display_precision=1,
        value_fn=lambda d: _round_or_none(((d.get("pbs") or {}).get("host") or {}).get("cpu_usage_percent"), 1),
        attrs_fn=lambda d: {
            "cpu_cores": ((d.get("pbs") or {}).get("host") or {}).get("cpu_cores"),
            "cpu_model": ((d.get("pbs") or {}).get("host") or {}).get("cpu_model"),
            "load_1m": ((d.get("pbs") or {}).get("host") or {}).get("load_1m"),
            "load_5m": ((d.get("pbs") or {}).get("host") or {}).get("load_5m"),
            "load_15m": ((d.get("pbs") or {}).get("host") or {}).get("load_15m"),
            "version": (d.get("pbs") or {}).get("version"),
        },
    ),
    HostSensorDescription(
        key="ram_usage",
        translation_key="pbs_ram_usage",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:memory",
        suggested_display_precision=1,
        value_fn=lambda d: _round_or_none(((d.get("pbs") or {}).get("host") or {}).get("mem_usage_percent"), 1),
        attrs_fn=lambda d: {
            "total_gib": _bytes_to_gib(((d.get("pbs") or {}).get("host") or {}).get("mem_total_bytes")),
            "used_gib": _bytes_to_gib(((d.get("pbs") or {}).get("host") or {}).get("mem_used_bytes")),
            "swap_usage_percent": ((d.get("pbs") or {}).get("host") or {}).get("swap_usage_percent"),
            "root_usage_percent": ((d.get("pbs") or {}).get("host") or {}).get("root_usage_percent"),
        },
    ),
    HostSensorDescription(
        key="ram_used",
        translation_key="pbs_ram_used",
        device_class=SensorDeviceClass.DATA_SIZE,
        native_unit_of_measurement=UnitOfInformation.GIBIBYTES,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:memory",
        suggested_display_precision=2,
        value_fn=lambda d: _bytes_to_gib(((d.get("pbs") or {}).get("host") or {}).get("mem_used_bytes")),
    ),
    HostSensorDescription(
        key="ram_available",
        translation_key="pbs_ram_available",
        device_class=SensorDeviceClass.DATA_SIZE,
        native_unit_of_measurement=UnitOfInformation.GIBIBYTES,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:memory",
        suggested_display_precision=2,
        value_fn=lambda d: _sub_bytes_to_gib(
            ((d.get("pbs") or {}).get("host") or {}).get("mem_total_bytes"),
            ((d.get("pbs") or {}).get("host") or {}).get("mem_used_bytes"),
        ),
    ),
    HostSensorDescription(
        key="root_usage",
        translation_key="pbs_root_usage",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:harddisk",
        suggested_display_precision=1,
        value_fn=lambda d: _round_or_none(((d.get("pbs") or {}).get("host") or {}).get("root_usage_percent"), 1),
    ),
    HostSensorDescription(
        key="root_used",
        translation_key="pbs_root_used",
        device_class=SensorDeviceClass.DATA_SIZE,
        native_unit_of_measurement=UnitOfInformation.GIBIBYTES,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:harddisk",
        suggested_display_precision=2,
        value_fn=lambda d: _bytes_to_gib(((d.get("pbs") or {}).get("host") or {}).get("root_used_bytes")),
    ),
    HostSensorDescription(
        key="root_available",
        translation_key="pbs_root_available",
        device_class=SensorDeviceClass.DATA_SIZE,
        native_unit_of_measurement=UnitOfInformation.GIBIBYTES,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:harddisk",
        suggested_display_precision=2,
        value_fn=lambda d: _sub_bytes_to_gib(
            ((d.get("pbs") or {}).get("host") or {}).get("root_total_bytes"),
            ((d.get("pbs") or {}).get("host") or {}).get("root_used_bytes"),
        ),
    ),
    HostSensorDescription(
        key="uptime",
        translation_key="pbs_uptime",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:clock-outline",
        value_fn=lambda d: ((d.get("pbs") or {}).get("host") or {}).get("uptime_seconds"),
    ),
    HostSensorDescription(
        key="failed_tasks",
        translation_key="pbs_failed_tasks",
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:alert-circle-outline",
        value_fn=lambda d: ((d.get("pbs") or {}).get("summary") or {}).get("failed_tasks_recent", 0),
        attrs_fn=lambda d: {
            "recent_failed_tasks": [
                {
                    "worker_type": t.get("worker_type"),
                    "worker_id": t.get("worker_id"),
                    "status": t.get("status"),
                    "starttime": t.get("starttime"),
                }
                for t in ((d.get("pbs") or {}).get("recent_tasks") or [])
                if isinstance(t, dict) and t.get("ok") is False
            ],
        },
    ),
    HostSensorDescription(
        key="disk_temp",
        translation_key="pbs_disk_temp",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:thermometer",
        suggested_display_precision=1,
        value_fn=lambda d: _round_or_none(
            ((d.get("pbs") or {}).get("summary") or {}).get("max_disk_temp_celsius"), 1
        ),
    ),
    HostSensorDescription(
        key="cpu_temp",
        translation_key="pbs_cpu_temp",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:thermometer",
        suggested_display_precision=1,
        value_fn=lambda d: _round_or_none(
            ((d.get("pbs") or {}).get("host") or {}).get("cpu_temp_celsius"), 1
        ),
    ),
)

PBS_CHIPSET_TEMP_DESC = HostSensorDescription(
    key="chipset_temp",
    translation_key="pbs_chipset_temp",
    device_class=SensorDeviceClass.TEMPERATURE,
    native_unit_of_measurement=UnitOfTemperature.CELSIUS,
    state_class=SensorStateClass.MEASUREMENT,
    icon="mdi:chip",
    suggested_display_precision=1,
    value_fn=lambda d: _round_or_none(
        ((d.get("pbs") or {}).get("host") or {}).get("motherboard_temp_celsius"), 1
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Homelab Monitor sensors with dynamic discovery for nodes, VMs, LXCs, and Docker."""
    coordinator: HomelabMonitorCoordinator = hass.data[DOMAIN][entry.entry_id]
    known_ids: set[str] = set()

    @callback
    def _async_discover_entities() -> None:
        data = coordinator.data or {}
        new_entities: list[SensorEntity] = []
        entry_id = entry.entry_id

        # 1. Static Host sensors
        for desc in HOST_SENSORS:
            uid = f"{entry_id}_host_{desc.key}"
            if uid not in known_ids:
                known_ids.add(uid)
                new_entities.append(HostStaticSensor(coordinator, uid, desc))

        # 2. Granular Per-Core CPU sensors (disabled by default to protect Recorder DB)
        per_core = ((data.get("host") or {}).get("cpu") or {}).get("per_core_percent") or []
        for idx in range(len(per_core)):
            uid = f"{entry_id}_host_cpu_core_{idx}"
            if uid not in known_ids:
                known_ids.add(uid)
                new_entities.append(HostCpuCoreSensor(coordinator, uid, idx))

        # 3. Monitored Host disk partitions
        for part in ((data.get("host") or {}).get("disks") or {}).get("partitions") or []:
            if not isinstance(part, dict) or not part.get("mountpoint"):
                continue
            mp = str(part["mountpoint"])
            uid = f"{entry_id}_host_disk_{slug_key(mp)}"
            if uid not in known_ids:
                known_ids.add(uid)
                new_entities.append(HostDiskPartitionSensor(coordinator, uid, mp))

        # 4. Individual Hardware temperature & fan sensors
        for sensor in (data.get("hardware") or {}).get("temperatures") or []:
            if not isinstance(sensor, dict) or not sensor.get("id"):
                continue
            sid = str(sensor["id"])
            uid = f"{entry_id}_hw_temp_{slug_key(sid)}"
            if uid not in known_ids:
                known_ids.add(uid)
                new_entities.append(
                    HardwareTempSensor(
                        coordinator,
                        uid,
                        sid,
                        str(sensor.get("label") or sid),
                        str(sensor.get("category") or "other"),
                    )
                )

        for fan in (data.get("hardware") or {}).get("fans") or []:
            if not isinstance(fan, dict) or not fan.get("id"):
                continue
            fid = str(fan["id"])
            uid = f"{entry_id}_hw_fan_{slug_key(fid)}"
            if uid not in known_ids:
                known_ids.add(uid)
                new_entities.append(
                    HardwareFanSensor(
                        coordinator, uid, fid, str(fan.get("label") or fid)
                    )
                )

        # 5 & 6. Proxmox VE Nodes, Storages, QEMU VMs & LXC Containers (only when PVE is enabled)
        if is_proxmox_enabled(data):
            for node in (data.get("proxmox") or {}).get("nodes") or []:
                if not isinstance(node, dict) or not node.get("node"):
                    continue
                node_name = str(node["node"])
                for metric_key in ("cpu", "ram_usage", "ram_used", "load_1m", "uptime", "storages_count"):
                    uid = f"{entry_id}_pve_node_{slug_key(node_name)}_{metric_key}"
                    if uid not in known_ids:
                        known_ids.add(uid)
                        new_entities.append(
                            ProxmoxNodeSensor(coordinator, uid, node, metric_key)
                        )
                for st in node.get("storages") or []:
                    if not isinstance(st, dict) or not st.get("storage"):
                        continue
                    st_name = str(st["storage"])
                    uid = f"{entry_id}_pve_node_{slug_key(node_name)}_st_{slug_key(st_name)}"
                    if uid not in known_ids:
                        known_ids.add(uid)
                        new_entities.append(
                            ProxmoxStorageSensor(coordinator, uid, node, st_name)
                        )
                    for space_key in ("used", "available"):
                        space_uid = f"{uid}_{space_key}"
                        if space_uid not in known_ids:
                            known_ids.add(space_uid)
                            new_entities.append(
                                ProxmoxStorageSpaceSensor(
                                    coordinator, space_uid, node, st_name, space_key
                                )
                            )
                    if st.get("temp_celsius") is not None:
                        temp_uid = f"{uid}_temp"
                        if temp_uid not in known_ids:
                            known_ids.add(temp_uid)
                            new_entities.append(
                                ProxmoxStorageTempSensor(coordinator, temp_uid, node, st_name)
                            )
                for disk in node.get("disks") or []:
                    if not isinstance(disk, dict) or not disk.get("devpath"):
                        continue
                    devpath = str(disk["devpath"])
                    disk_uid = f"{entry_id}_pve_node_{slug_key(node_name)}_disk_{slug_key(devpath)}_temp"
                    if disk_uid not in known_ids:
                        known_ids.add(disk_uid)
                        new_entities.append(
                            ProxmoxDiskTempSensor(coordinator, disk_uid, node, devpath)
                        )

            for guest in (data.get("proxmox") or {}).get("guests") or []:
                if not isinstance(guest, dict) or not guest.get("node") or not guest.get("vmid"):
                    continue
                node_name = str(guest["node"])
                gtype = str(guest.get("type", "qemu")).lower()
                vmid = int(guest["vmid"])
                for metric_key in ("cpu", "ram_usage", "ram_used", "disk_usage", "uptime", "net_in", "net_out"):
                    uid = f"{entry_id}_pve_guest_{slug_key(node_name)}_{gtype}_{vmid}_{metric_key}"
                    if uid not in known_ids:
                        known_ids.add(uid)
                        new_entities.append(
                            ProxmoxGuestSensor(coordinator, uid, guest, metric_key)
                        )

        # 7. Docker Containers
        for container in (data.get("docker") or {}).get("containers") or []:
            if not isinstance(container, dict) or not container.get("name"):
                continue
            cname = str(container["name"])
            for metric_key in ("cpu", "ram_used", "ram_usage", "uptime", "health"):
                uid = f"{entry_id}_docker_{slug_key(cname)}_{metric_key}"
                if uid not in known_ids:
                    known_ids.add(uid)
                    new_entities.append(
                        DockerContainerSensor(coordinator, uid, container, metric_key)
                    )

        # 8. Proxmox Backup Server (PBS) — only when PBS is enabled (status != "disabled")
        if is_pbs_enabled(data):
            pbs_data = data.get("pbs") or {}
            for desc in PBS_SENSORS:
                uid = f"{entry_id}_pbs_{desc.key}"
                if uid not in known_ids:
                    known_ids.add(uid)
                    new_entities.append(PbsStaticSensor(coordinator, uid, desc))
            if (pbs_data.get("host") or {}).get("motherboard_temp_celsius") is not None:
                chipset_uid = f"{entry_id}_pbs_{PBS_CHIPSET_TEMP_DESC.key}"
                if chipset_uid not in known_ids:
                    known_ids.add(chipset_uid)
                    new_entities.append(
                        PbsStaticSensor(coordinator, chipset_uid, PBS_CHIPSET_TEMP_DESC)
                    )

            for ds in pbs_data.get("datastores") or []:
                if not isinstance(ds, dict) or not ds.get("store"):
                    continue
                store_name = str(ds["store"])
                usage_uid = f"{entry_id}_pbs_ds_{slug_key(store_name)}"
                if usage_uid not in known_ids:
                    known_ids.add(usage_uid)
                    new_entities.append(
                        PbsDatastoreUsageSensor(coordinator, usage_uid, store_name)
                    )
                for space_key in ("used", "available"):
                    space_uid = f"{usage_uid}_{space_key}"
                    if space_uid not in known_ids:
                        known_ids.add(space_uid)
                        new_entities.append(
                            PbsDatastoreSpaceSensor(
                                coordinator, space_uid, store_name, space_key
                            )
                        )
                dedup_uid = f"{entry_id}_pbs_ds_{slug_key(store_name)}_dedup"
                if dedup_uid not in known_ids:
                    known_ids.add(dedup_uid)
                    new_entities.append(
                        PbsDatastoreDedupSensor(coordinator, dedup_uid, store_name)
                    )

            for disk in pbs_data.get("disks") or []:
                if not isinstance(disk, dict) or not disk.get("devpath"):
                    continue
                devpath = str(disk["devpath"])
                temp_uid = f"{entry_id}_pbs_disk_{slug_key(devpath)}_temp"
                if temp_uid not in known_ids:
                    known_ids.add(temp_uid)
                    new_entities.append(
                        PbsDiskTempSensor(coordinator, temp_uid, devpath)
                    )
                wear_uid = f"{entry_id}_pbs_disk_{slug_key(devpath)}_wearout"
                if wear_uid not in known_ids:
                    known_ids.add(wear_uid)
                    new_entities.append(
                        PbsDiskWearoutSensor(coordinator, wear_uid, devpath)
                    )

        if new_entities:
            async_add_entities(new_entities)

    _async_discover_entities()
    entry.async_on_unload(coordinator.async_add_listener(_async_discover_entities))


class HostStaticSensor(HomelabMonitorEntity, SensorEntity):
    """Host-level numeric sensor driven by HostSensorDescription."""

    entity_description: HostSensorDescription

    def __init__(
        self,
        coordinator: HomelabMonitorCoordinator,
        unique_id: str,
        description: HostSensorDescription,
    ) -> None:
        super().__init__(coordinator, unique_id, coordinator.build_host_device_info())
        self.entity_description = description

    @property
    def native_value(self) -> Any:
        return self.entity_description.value_fn(self.coordinator.data or {})

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.entity_description.attrs_fn is None:
            return None
        return self.entity_description.attrs_fn(self.coordinator.data or {})


class HostCpuCoreSensor(HomelabMonitorEntity, SensorEntity):
    """Individual CPU core utilization (disabled by default to keep Recorder slim)."""

    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:cpu-64-bit"
    _attr_suggested_display_precision = 1
    _attr_entity_registry_enabled_default = False

    def __init__(
        self,
        coordinator: HomelabMonitorCoordinator,
        unique_id: str,
        core_index: int,
    ) -> None:
        super().__init__(coordinator, unique_id, coordinator.build_host_device_info())
        self._core_index = core_index
        self._attr_name = f"CPU Core {core_index}"

    @property
    def native_value(self) -> float | None:
        cores = ((self.coordinator.data or {}).get("host") or {}).get("cpu", {}).get("per_core_percent") or []
        if 0 <= self._core_index < len(cores):
            return _round_or_none(cores[self._core_index], 1)
        return None


class HostDiskPartitionSensor(HomelabMonitorEntity, SensorEntity):
    """Host disk partition usage percentage."""

    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:harddisk"
    _attr_suggested_display_precision = 1

    def __init__(
        self,
        coordinator: HomelabMonitorCoordinator,
        unique_id: str,
        mountpoint: str,
    ) -> None:
        super().__init__(coordinator, unique_id, coordinator.build_host_device_info())
        self._mountpoint = mountpoint
        label = "Root (/)" if mountpoint == "/" else mountpoint
        self._attr_name = f"Disk {label}"

    def _find_part(self) -> dict[str, Any] | None:
        parts = (((self.coordinator.data or {}).get("host") or {}).get("disks") or {}).get("partitions") or []
        for p in parts:
            if isinstance(p, dict) and p.get("mountpoint") == self._mountpoint:
                return p
        return None

    @property
    def native_value(self) -> float | None:
        part = self._find_part()
        return _round_or_none(part.get("usage_percent"), 1) if part else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        part = self._find_part()
        if not part:
            return None
        return {
            "device": part.get("device"),
            "mountpoint": part.get("mountpoint"),
            "fstype": part.get("fstype"),
            "total_gib": _bytes_to_gib(part.get("total_bytes")),
            "used_gib": _bytes_to_gib(part.get("used_bytes")),
            "free_gib": _bytes_to_gib(part.get("free_bytes")),
        }


class HardwareTempSensor(HomelabMonitorEntity, SensorEntity):
    """Hardware thermal sensor (CPU, motherboard, NVMe, SATA)."""

    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 1

    def __init__(
        self,
        coordinator: HomelabMonitorCoordinator,
        unique_id: str,
        sensor_id: str,
        label: str,
        category: str,
    ) -> None:
        super().__init__(coordinator, unique_id, coordinator.build_host_device_info())
        self._sensor_id = sensor_id
        self._attr_name = f"Temp {label}"
        icon_map = {
            "cpu": "mdi:thermometer",
            "nvme": "mdi:harddisk",
            "sata": "mdi:harddisk",
            "motherboard": "mdi:chip",
        }
        self._attr_icon = icon_map.get(category, "mdi:thermometer")

    def _find_sensor(self) -> dict[str, Any] | None:
        for s in ((self.coordinator.data or {}).get("hardware") or {}).get("temperatures") or []:
            if isinstance(s, dict) and s.get("id") == self._sensor_id:
                return s
        return None

    @property
    def native_value(self) -> float | None:
        s = self._find_sensor()
        return _round_or_none(s.get("temp_celsius"), 1) if s else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        s = self._find_sensor()
        if not s:
            return None
        return {
            "chip": s.get("chip"),
            "category": s.get("category"),
            "status": s.get("status"),
            "warn_celsius": s.get("warn_celsius"),
            "crit_celsius": s.get("crit_celsius"),
        }


class HardwareFanSensor(HomelabMonitorEntity, SensorEntity):
    """Hardware fan RPM sensor."""

    _attr_native_unit_of_measurement = REVOLUTIONS_PER_MINUTE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:fan"

    def __init__(
        self,
        coordinator: HomelabMonitorCoordinator,
        unique_id: str,
        fan_id: str,
        label: str,
    ) -> None:
        super().__init__(coordinator, unique_id, coordinator.build_host_device_info())
        self._fan_id = fan_id
        self._attr_name = f"Fan {label}"

    @property
    def native_value(self) -> int | None:
        for f in ((self.coordinator.data or {}).get("hardware") or {}).get("fans") or []:
            if isinstance(f, dict) and f.get("id") == self._fan_id:
                val = f.get("rpm")
                return int(val) if val is not None else None
        return None


class ProxmoxNodeSensor(HomelabMonitorEntity, SensorEntity):
    """Metric sensor attached to a Proxmox VE Node device."""

    def __init__(
        self,
        coordinator: HomelabMonitorCoordinator,
        unique_id: str,
        node: dict[str, Any],
        metric_key: str,
    ) -> None:
        super().__init__(
            coordinator, unique_id, coordinator.build_proxmox_node_device_info(node)
        )
        self._node_name = str(node["node"])
        self._metric_key = metric_key

        if metric_key == "cpu":
            self._attr_translation_key = "node_cpu_usage"
            self._attr_native_unit_of_measurement = PERCENTAGE
            self._attr_state_class = SensorStateClass.MEASUREMENT
            self._attr_icon = "mdi:cpu-64-bit"
            self._attr_suggested_display_precision = 1
        elif metric_key == "ram_usage":
            self._attr_translation_key = "node_ram_usage"
            self._attr_native_unit_of_measurement = PERCENTAGE
            self._attr_state_class = SensorStateClass.MEASUREMENT
            self._attr_icon = "mdi:memory"
            self._attr_suggested_display_precision = 1
        elif metric_key == "ram_used":
            self._attr_translation_key = "node_ram_used"
            self._attr_device_class = SensorDeviceClass.DATA_SIZE
            self._attr_native_unit_of_measurement = UnitOfInformation.GIBIBYTES
            self._attr_state_class = SensorStateClass.MEASUREMENT
            self._attr_icon = "mdi:memory"
            self._attr_suggested_display_precision = 2
        elif metric_key == "load_1m":
            self._attr_translation_key = "node_load_1m"
            self._attr_state_class = SensorStateClass.MEASUREMENT
            self._attr_icon = "mdi:gauge"
            self._attr_suggested_display_precision = 2
        elif metric_key == "uptime":
            self._attr_translation_key = "node_uptime"
            self._attr_device_class = SensorDeviceClass.DURATION
            self._attr_native_unit_of_measurement = UnitOfTime.SECONDS
            self._attr_state_class = SensorStateClass.TOTAL_INCREASING
            self._attr_entity_category = EntityCategory.DIAGNOSTIC
            self._attr_icon = "mdi:clock-outline"
        elif metric_key == "storages_count":
            self._attr_translation_key = "node_storages_count"
            self._attr_state_class = SensorStateClass.MEASUREMENT
            self._attr_icon = "mdi:harddisk"

    @property
    def native_value(self) -> Any:
        node = _find_node(self.coordinator.data or {}, self._node_name)
        if not node:
            return None
        if self._metric_key == "cpu":
            return _round_or_none(node.get("cpu_usage_percent"), 1)
        if self._metric_key == "ram_usage":
            return _round_or_none(node.get("mem_usage_percent"), 1)
        if self._metric_key == "ram_used":
            return _bytes_to_gib(node.get("mem_used_bytes"))
        if self._metric_key == "load_1m":
            return _round_or_none(node.get("load_1m"), 2)
        if self._metric_key == "uptime":
            return node.get("uptime_seconds")
        if self._metric_key == "storages_count":
            return sum(
                1
                for st in (node.get("storages") or [])
                if isinstance(st, dict) and st.get("active", True)
            )
        return None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        node = _find_node(self.coordinator.data or {}, self._node_name)
        if not node:
            return None
        if self._metric_key == "ram_usage":
            return {
                "total_gib": _bytes_to_gib(node.get("mem_total_bytes")),
                "used_gib": _bytes_to_gib(node.get("mem_used_bytes")),
            }
        if self._metric_key == "cpu":
            return {
                "cpu_cores": node.get("cpu_cores"),
                "pve_version": node.get("pve_version"),
            }
        return None


class ProxmoxStorageSensor(HomelabMonitorEntity, SensorEntity):
    """Proxmox storage pool (local, LVM, ZFS) usage percentage."""

    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:database"
    _attr_suggested_display_precision = 1

    def __init__(
        self,
        coordinator: HomelabMonitorCoordinator,
        unique_id: str,
        node: dict[str, Any],
        storage_name: str,
    ) -> None:
        super().__init__(
            coordinator, unique_id, coordinator.build_proxmox_node_device_info(node)
        )
        self._node_name = str(node["node"])
        self._storage_name = storage_name
        self._attr_name = f"Storage {storage_name}"

    @property
    def native_value(self) -> float | None:
        st = _find_storage(self.coordinator.data or {}, self._node_name, self._storage_name)
        return _round_or_none(st.get("usage_percent"), 1) if st else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        st = _find_storage(self.coordinator.data or {}, self._node_name, self._storage_name)
        if not st:
            return None
        return {
            "type": st.get("type"),
            "active": st.get("active"),
            "content": st.get("content"),
            "total_gib": _bytes_to_gib(st.get("total_bytes")),
            "used_gib": _bytes_to_gib(st.get("used_bytes")),
            "available_gib": _bytes_to_gib(st.get("available_bytes")),
        }


class ProxmoxStorageSpaceSensor(HomelabMonitorEntity, SensorEntity):
    """Proxmox storage pool used or available GiB."""

    _attr_device_class = SensorDeviceClass.DATA_SIZE
    _attr_native_unit_of_measurement = UnitOfInformation.GIBIBYTES
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:harddisk"
    _attr_suggested_display_precision = 1

    def __init__(
        self,
        coordinator: HomelabMonitorCoordinator,
        unique_id: str,
        node: dict[str, Any],
        storage_name: str,
        metric_key: str,
    ) -> None:
        super().__init__(
            coordinator, unique_id, coordinator.build_proxmox_node_device_info(node)
        )
        self._node_name = str(node["node"])
        self._storage_name = storage_name
        self._metric_key = metric_key
        label = "Used" if metric_key == "used" else "Available"
        self._attr_name = f"Storage {storage_name} {label}"

    @property
    def native_value(self) -> float | None:
        st = _find_storage(self.coordinator.data or {}, self._node_name, self._storage_name)
        if not st:
            return None
        field = "used_bytes" if self._metric_key == "used" else "available_bytes"
        return _bytes_to_gib(st.get(field))


class ProxmoxStorageTempSensor(HomelabMonitorEntity, SensorEntity):
    """Proxmox storage backing-disk S.M.A.R.T. temperature sensor."""

    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:thermometer"
    _attr_suggested_display_precision = 1

    def __init__(
        self,
        coordinator: HomelabMonitorCoordinator,
        unique_id: str,
        node: dict[str, Any],
        storage_name: str,
    ) -> None:
        super().__init__(
            coordinator, unique_id, coordinator.build_proxmox_node_device_info(node)
        )
        self._node_name = str(node["node"])
        self._storage_name = storage_name
        self._attr_name = f"Storage {storage_name} Temperature"

    @property
    def native_value(self) -> float | None:
        st = _find_storage(self.coordinator.data or {}, self._node_name, self._storage_name)
        return _round_or_none(st.get("temp_celsius"), 1) if st else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        st = _find_storage(self.coordinator.data or {}, self._node_name, self._storage_name)
        if not st:
            return None
        return {"backing_disk": st.get("backing_disk")}


class ProxmoxDiskTempSensor(HomelabMonitorEntity, SensorEntity):
    """Proxmox physical disk S.M.A.R.T. temperature sensor."""

    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:harddisk"
    _attr_suggested_display_precision = 1

    def __init__(
        self,
        coordinator: HomelabMonitorCoordinator,
        unique_id: str,
        node: dict[str, Any],
        devpath: str,
    ) -> None:
        super().__init__(
            coordinator, unique_id, coordinator.build_proxmox_node_device_info(node)
        )
        self._node_name = str(node["node"])
        self._devpath = devpath
        self._attr_name = f"Disk {_short_dev_label(devpath)} Temperature"

    @property
    def native_value(self) -> float | None:
        disk = _find_proxmox_disk(self.coordinator.data or {}, self._node_name, self._devpath)
        return _round_or_none(disk.get("temp_celsius"), 1) if disk else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        disk = _find_proxmox_disk(self.coordinator.data or {}, self._node_name, self._devpath)
        if not disk:
            return None
        return {
            "devpath": disk.get("devpath"),
            "model": disk.get("model"),
            "disk_type": disk.get("disk_type"),
            "size_gib": _bytes_to_gib(disk.get("size_bytes")),
            "health": disk.get("health"),
            "wearout_percent": disk.get("wearout_percent"),
            "used": disk.get("used"),
        }


class ProxmoxGuestSensor(HomelabMonitorEntity, SensorEntity):
    """Metric sensor attached to a Proxmox QEMU VM or LXC Container device."""

    def __init__(
        self,
        coordinator: HomelabMonitorCoordinator,
        unique_id: str,
        guest: dict[str, Any],
        metric_key: str,
    ) -> None:
        super().__init__(
            coordinator, unique_id, coordinator.build_proxmox_guest_device_info(guest)
        )
        self._node_name = str(guest["node"])
        self._guest_type = str(guest.get("type", "qemu")).lower()
        self._vmid = int(guest["vmid"])
        self._metric_key = metric_key

        if metric_key == "cpu":
            self._attr_translation_key = "guest_cpu_usage"
            self._attr_native_unit_of_measurement = PERCENTAGE
            self._attr_state_class = SensorStateClass.MEASUREMENT
            self._attr_icon = "mdi:cpu-64-bit"
            self._attr_suggested_display_precision = 1
        elif metric_key == "ram_usage":
            self._attr_translation_key = "guest_ram_usage"
            self._attr_native_unit_of_measurement = PERCENTAGE
            self._attr_state_class = SensorStateClass.MEASUREMENT
            self._attr_icon = "mdi:memory"
            self._attr_suggested_display_precision = 1
        elif metric_key == "ram_used":
            self._attr_translation_key = "guest_ram_used"
            self._attr_device_class = SensorDeviceClass.DATA_SIZE
            self._attr_native_unit_of_measurement = UnitOfInformation.GIBIBYTES
            self._attr_state_class = SensorStateClass.MEASUREMENT
            self._attr_icon = "mdi:memory"
            self._attr_suggested_display_precision = 2
        elif metric_key == "disk_usage":
            self._attr_translation_key = "guest_disk_usage"
            self._attr_native_unit_of_measurement = PERCENTAGE
            self._attr_state_class = SensorStateClass.MEASUREMENT
            self._attr_icon = "mdi:harddisk"
            self._attr_suggested_display_precision = 1
        elif metric_key == "uptime":
            self._attr_translation_key = "guest_uptime"
            self._attr_device_class = SensorDeviceClass.DURATION
            self._attr_native_unit_of_measurement = UnitOfTime.SECONDS
            self._attr_state_class = SensorStateClass.TOTAL_INCREASING
            self._attr_entity_category = EntityCategory.DIAGNOSTIC
            self._attr_icon = "mdi:clock-outline"
        elif metric_key == "net_in":
            self._attr_translation_key = "guest_net_in"
            self._attr_device_class = SensorDeviceClass.DATA_RATE
            self._attr_native_unit_of_measurement = UnitOfDataRate.BYTES_PER_SECOND
            self._attr_suggested_unit_of_measurement = UnitOfDataRate.MEGABYTES_PER_SECOND
            self._attr_state_class = SensorStateClass.MEASUREMENT
            self._attr_icon = "mdi:download-network"
            self._attr_entity_registry_enabled_default = False
        elif metric_key == "net_out":
            self._attr_translation_key = "guest_net_out"
            self._attr_device_class = SensorDeviceClass.DATA_RATE
            self._attr_native_unit_of_measurement = UnitOfDataRate.BYTES_PER_SECOND
            self._attr_suggested_unit_of_measurement = UnitOfDataRate.MEGABYTES_PER_SECOND
            self._attr_state_class = SensorStateClass.MEASUREMENT
            self._attr_icon = "mdi:upload-network"
            self._attr_entity_registry_enabled_default = False

    @property
    def native_value(self) -> Any:
        g = _find_guest(
            self.coordinator.data or {}, self._node_name, self._guest_type, self._vmid
        )
        if not g:
            return None
        if self._metric_key == "cpu":
            return _round_or_none(g.get("cpu_usage_percent"), 1)
        if self._metric_key == "ram_usage":
            return _round_or_none(g.get("mem_usage_percent"), 1)
        if self._metric_key == "ram_used":
            return _bytes_to_gib(g.get("mem_used_bytes"))
        if self._metric_key == "disk_usage":
            return _round_or_none(g.get("disk_usage_percent"), 1)
        if self._metric_key == "uptime":
            return g.get("uptime_seconds")
        if self._metric_key == "net_in":
            return g.get("net_in_bytes_per_sec")
        if self._metric_key == "net_out":
            return g.get("net_out_bytes_per_sec")
        return None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        g = _find_guest(
            self.coordinator.data or {}, self._node_name, self._guest_type, self._vmid
        )
        if not g:
            return None
        if self._metric_key == "cpu":
            return {
                "vmid": self._vmid,
                "node": self._node_name,
                "type": self._guest_type,
                "vcpus_allocated": g.get("cpu_cores_allocated"),
                "ips": g.get("ips") or [],
                "tags": g.get("tags") or [],
            }
        if self._metric_key == "ram_usage":
            return {
                "allocated_gib": _bytes_to_gib(g.get("mem_allocated_bytes")),
                "used_gib": _bytes_to_gib(g.get("mem_used_bytes")),
            }
        return None


class DockerContainerSensor(HomelabMonitorEntity, SensorEntity):
    """Metric sensor attached to a Docker Container device."""

    def __init__(
        self,
        coordinator: HomelabMonitorCoordinator,
        unique_id: str,
        container: dict[str, Any],
        metric_key: str,
    ) -> None:
        super().__init__(
            coordinator, unique_id, coordinator.build_docker_device_info(container)
        )
        self._container_name = str(container["name"])
        self._metric_key = metric_key

        if metric_key == "cpu":
            self._attr_translation_key = "docker_cpu_usage"
            self._attr_native_unit_of_measurement = PERCENTAGE
            self._attr_state_class = SensorStateClass.MEASUREMENT
            self._attr_icon = "mdi:cpu-64-bit"
            self._attr_suggested_display_precision = 1
        elif metric_key == "ram_used":
            self._attr_translation_key = "docker_ram_used"
            self._attr_device_class = SensorDeviceClass.DATA_SIZE
            self._attr_native_unit_of_measurement = UnitOfInformation.MEBIBYTES
            self._attr_state_class = SensorStateClass.MEASUREMENT
            self._attr_icon = "mdi:memory"
            self._attr_suggested_display_precision = 1
        elif metric_key == "ram_usage":
            self._attr_translation_key = "docker_ram_usage"
            self._attr_native_unit_of_measurement = PERCENTAGE
            self._attr_state_class = SensorStateClass.MEASUREMENT
            self._attr_icon = "mdi:memory"
            self._attr_suggested_display_precision = 1
            self._attr_entity_registry_enabled_default = False
        elif metric_key == "uptime":
            self._attr_translation_key = "docker_uptime"
            self._attr_device_class = SensorDeviceClass.DURATION
            self._attr_native_unit_of_measurement = UnitOfTime.SECONDS
            self._attr_state_class = SensorStateClass.TOTAL_INCREASING
            self._attr_entity_category = EntityCategory.DIAGNOSTIC
            self._attr_icon = "mdi:clock-outline"
            self._attr_entity_registry_enabled_default = False
        elif metric_key == "health":
            self._attr_translation_key = "docker_health"
            self._attr_entity_category = EntityCategory.DIAGNOSTIC
            self._attr_icon = "mdi:heart-pulse"

    @property
    def native_value(self) -> Any:
        c = _find_container(self.coordinator.data or {}, self._container_name)
        if not c:
            return None
        if self._metric_key == "cpu":
            return _round_or_none(c.get("cpu_percent"), 1)
        if self._metric_key == "ram_used":
            return _bytes_to_mib(c.get("memory_used_bytes"))
        if self._metric_key == "ram_usage":
            return _round_or_none(c.get("memory_percent"), 1)
        if self._metric_key == "uptime":
            return c.get("uptime_seconds")
        if self._metric_key == "health":
            return c.get("health") or "none"
        return None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        c = _find_container(self.coordinator.data or {}, self._container_name)
        if not c:
            return None
        if self._metric_key == "health":
            return {
                "container_id": c.get("id"),
                "image": c.get("image"),
                "state": c.get("state"),
                "status_text": c.get("status_text"),
            }
        return None


class PbsStaticSensor(HomelabMonitorEntity, SensorEntity):
    """Proxmox Backup Server host/summary sensor driven by PBS_SENSORS."""

    entity_description: HostSensorDescription

    def __init__(
        self,
        coordinator: HomelabMonitorCoordinator,
        unique_id: str,
        description: HostSensorDescription,
    ) -> None:
        super().__init__(coordinator, unique_id, coordinator.build_pbs_device_info())
        self.entity_description = description

    @property
    def native_value(self) -> Any:
        return self.entity_description.value_fn(self.coordinator.data or {})

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.entity_description.attrs_fn is None:
            return None
        return self.entity_description.attrs_fn(self.coordinator.data or {})


class PbsDatastoreUsageSensor(HomelabMonitorEntity, SensorEntity):
    """Proxmox Backup Server datastore usage percentage."""

    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:database"
    _attr_suggested_display_precision = 1

    def __init__(
        self,
        coordinator: HomelabMonitorCoordinator,
        unique_id: str,
        store_name: str,
    ) -> None:
        super().__init__(coordinator, unique_id, coordinator.build_pbs_device_info())
        self._store_name = store_name
        self._attr_name = f"Datastore {store_name}"

    @property
    def native_value(self) -> float | None:
        ds = _find_pbs_datastore(self.coordinator.data or {}, self._store_name)
        return _round_or_none(ds.get("usage_percent"), 1) if ds else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        ds = _find_pbs_datastore(self.coordinator.data or {}, self._store_name)
        if not ds:
            return None
        return {
            "store": ds.get("store"),
            "total_gib": _bytes_to_gib(ds.get("total_bytes")),
            "used_gib": _bytes_to_gib(ds.get("used_bytes")),
            "available_gib": _bytes_to_gib(ds.get("available_bytes")),
            "dedup_factor": _round_or_none(ds.get("dedup_factor"), 2),
            "error": ds.get("error"),
        }


class PbsDatastoreSpaceSensor(HomelabMonitorEntity, SensorEntity):
    """Proxmox Backup Server datastore used or available GiB."""

    _attr_device_class = SensorDeviceClass.DATA_SIZE
    _attr_native_unit_of_measurement = UnitOfInformation.GIBIBYTES
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:database"
    _attr_suggested_display_precision = 1

    def __init__(
        self,
        coordinator: HomelabMonitorCoordinator,
        unique_id: str,
        store_name: str,
        metric_key: str,
    ) -> None:
        super().__init__(coordinator, unique_id, coordinator.build_pbs_device_info())
        self._store_name = store_name
        self._metric_key = metric_key
        label = "Used" if metric_key == "used" else "Available"
        self._attr_name = f"Datastore {store_name} {label}"

    @property
    def native_value(self) -> float | None:
        ds = _find_pbs_datastore(self.coordinator.data or {}, self._store_name)
        if not ds:
            return None
        field = "used_bytes" if self._metric_key == "used" else "available_bytes"
        return _bytes_to_gib(ds.get(field))


class PbsDatastoreDedupSensor(HomelabMonitorEntity, SensorEntity):
    """Proxmox Backup Server datastore deduplication ratio."""

    _attr_native_unit_of_measurement = "x"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:zip-box-outline"
    _attr_suggested_display_precision = 2

    def __init__(
        self,
        coordinator: HomelabMonitorCoordinator,
        unique_id: str,
        store_name: str,
    ) -> None:
        super().__init__(coordinator, unique_id, coordinator.build_pbs_device_info())
        self._store_name = store_name
        self._attr_name = f"Datastore {store_name} Dedup"

    @property
    def native_value(self) -> float | None:
        ds = _find_pbs_datastore(self.coordinator.data or {}, self._store_name)
        return _round_or_none(ds.get("dedup_factor"), 2) if ds else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        ds = _find_pbs_datastore(self.coordinator.data or {}, self._store_name)
        if not ds:
            return None
        return {
            "store": ds.get("store"),
            "usage_percent": _round_or_none(ds.get("usage_percent"), 1),
        }


class PbsDiskTempSensor(HomelabMonitorEntity, SensorEntity):
    """Proxmox Backup Server physical disk S.M.A.R.T. temperature sensor."""

    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:harddisk"
    _attr_suggested_display_precision = 1

    def __init__(
        self,
        coordinator: HomelabMonitorCoordinator,
        unique_id: str,
        devpath: str,
    ) -> None:
        super().__init__(coordinator, unique_id, coordinator.build_pbs_device_info())
        self._devpath = devpath
        self._attr_name = f"Disk {_short_dev_label(devpath)} Temperature"

    @property
    def native_value(self) -> float | None:
        disk = _find_pbs_disk(self.coordinator.data or {}, self._devpath)
        return _round_or_none(disk.get("temp_celsius"), 1) if disk else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        disk = _find_pbs_disk(self.coordinator.data or {}, self._devpath)
        if not disk:
            return None
        return {
            "devpath": disk.get("devpath"),
            "model": disk.get("model"),
            "disk_type": disk.get("disk_type"),
            "size_gib": _bytes_to_gib(disk.get("size_bytes")),
            "health": disk.get("health"),
            "wearout_percent": disk.get("wearout_percent"),
            "temp_status": disk.get("temp_status"),
        }


class PbsDiskWearoutSensor(HomelabMonitorEntity, SensorEntity):
    """Proxmox Backup Server physical disk wearout percentage sensor."""

    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:gauge"
    _attr_suggested_display_precision = 0

    def __init__(
        self,
        coordinator: HomelabMonitorCoordinator,
        unique_id: str,
        devpath: str,
    ) -> None:
        super().__init__(coordinator, unique_id, coordinator.build_pbs_device_info())
        self._devpath = devpath
        self._attr_name = f"Disk {_short_dev_label(devpath)} Wearout"

    @property
    def native_value(self) -> float | None:
        disk = _find_pbs_disk(self.coordinator.data or {}, self._devpath)
        return _round_or_none(disk.get("wearout_percent"), 1) if disk else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        disk = _find_pbs_disk(self.coordinator.data or {}, self._devpath)
        if not disk:
            return None
        return {
            "devpath": disk.get("devpath"),
            "model": disk.get("model"),
            "disk_type": disk.get("disk_type"),
            "health": disk.get("health"),
            "temp_celsius": disk.get("temp_celsius"),
            "temp_status": disk.get("temp_status"),
        }
