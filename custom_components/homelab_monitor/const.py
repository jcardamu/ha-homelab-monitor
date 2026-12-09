"""Constants for the Homelab Proxmox & Docker Monitor integration."""

from __future__ import annotations

from homeassistant.const import Platform

DOMAIN = "homelab_monitor"

PLATFORMS: list[Platform] = [
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
]

CONF_API_KEY = "api_key"
CONF_URL = "url"
CONF_VERIFY_SSL = "verify_ssl"
CONF_SCAN_INTERVAL = "scan_interval"
CONF_ENABLE_ACTIONS = "enable_actions"
CONF_FIRE_ALERT_EVENTS = "fire_alert_events"

DEFAULT_NAME = "Homelab Monitor"
DEFAULT_SCAN_INTERVAL = 15
MIN_SCAN_INTERVAL = 5
MAX_SCAN_INTERVAL = 300
DEFAULT_VERIFY_SSL = False
DEFAULT_ENABLE_ACTIONS = True
DEFAULT_FIRE_ALERT_EVENTS = True

API_TIMEOUT_SECONDS = 12
ACTION_TIMEOUT_SECONDS = 25

EVENT_ALERT_TRIGGERED = f"{DOMAIN}_alert_triggered"
EVENT_ALERT_RESOLVED = f"{DOMAIN}_alert_resolved"

SERVICE_REFRESH_TELEMETRY = "refresh_telemetry"
SERVICE_DOCKER_ACTION = "docker_action"
SERVICE_PROXMOX_ACTION = "proxmox_action"
SERVICE_WAKE_ON_LAN = "wake_on_lan"

ATTR_ENTRY_ID = "entry_id"
ATTR_CONTAINER_ID = "container_id"
ATTR_NODE = "node"
ATTR_GUEST_TYPE = "guest_type"
ATTR_VMID = "vmid"
ATTR_ACTION = "action"
ATTR_MAC_ADDRESS = "mac_address"
ATTR_BROADCAST = "broadcast"
ATTR_PORT = "port"

PROTECTED_DEFAULT_CONTAINERS: frozenset[str] = frozenset(
    {"proxmox-monitor", "proxmox-monitor-socket-proxy"}
)
