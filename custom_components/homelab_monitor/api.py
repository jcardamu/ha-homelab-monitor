"""Async aiohttp client for the Homelab Proxmox & Docker Monitor backend."""

from __future__ import annotations

import asyncio
from typing import Any
from urllib.parse import quote

import aiohttp

from .const import ACTION_TIMEOUT_SECONDS, API_TIMEOUT_SECONDS


class HomelabMonitorError(Exception):
    """Base exception for Homelab Monitor API errors."""


class HomelabMonitorAuthError(HomelabMonitorError):
    """Raised when the API Key is missing, invalid, or revoked (HTTP 401/403)."""


class HomelabMonitorConnectionError(HomelabMonitorError):
    """Raised when the backend cannot be reached or returns an invalid response."""


class HomelabMonitorActionError(HomelabMonitorError):
    """Raised when a control action is rejected by the backend."""


class HomelabMonitorApiClient:
    """Non-blocking aiohttp API client using Home Assistant's managed session."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        base_url: str,
        api_key: str,
    ) -> None:
        self._session = session
        self._base_url = base_url.strip().rstrip("/")
        self._api_key = api_key.strip()

    @property
    def base_url(self) -> str:
        return self._base_url

    def _headers(self, *, json_body: bool = False) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Accept": "application/json",
        }
        if json_body:
            headers["Content-Type"] = "application/json"
        return headers

    async def _request_json(
        self,
        method: str,
        path: str,
        *,
        payload: dict[str, Any] | None = None,
        timeout_seconds: int = API_TIMEOUT_SECONDS,
        allow_404: bool = False,
    ) -> dict[str, Any] | None:
        url = f"{self._base_url}{path}"
        timeout = aiohttp.ClientTimeout(total=timeout_seconds)
        try:
            async with self._session.request(
                method,
                url,
                headers=self._headers(json_body=payload is not None),
                json=payload,
                timeout=timeout,
            ) as resp:
                if resp.status == 401:
                    raise HomelabMonitorAuthError("Invalid or revoked API key (401)")
                if allow_404 and resp.status == 404:
                    return None
                if resp.status == 403:
                    detail = await self._extract_error_message(resp)
                    if path.endswith("/action") or path.endswith("/wol"):
                        raise HomelabMonitorActionError(detail)
                    raise HomelabMonitorAuthError(detail)
                if resp.status >= 400:
                    detail = await self._extract_error_message(resp)
                    if method == "POST":
                        raise HomelabMonitorActionError(detail)
                    raise HomelabMonitorConnectionError(
                        f"Backend returned HTTP {resp.status}: {detail}"
                    )
                data = await resp.json(content_type=None)
                if not isinstance(data, dict):
                    raise HomelabMonitorConnectionError("Unexpected non-object JSON payload")
                return data
        except (HomelabMonitorAuthError, HomelabMonitorActionError, HomelabMonitorConnectionError):
            raise
        except asyncio.TimeoutError as exc:
            raise HomelabMonitorConnectionError(
                f"Timed out connecting to {self._base_url}"
            ) from exc
        except aiohttp.ClientSSLError as exc:
            raise HomelabMonitorConnectionError(
                f"SSL certificate verification failed for {self._base_url}: {exc}"
            ) from exc
        except aiohttp.ClientError as exc:
            raise HomelabMonitorConnectionError(
                f"Connection error communicating with {self._base_url}: {exc}"
            ) from exc
        except ValueError as exc:
            raise HomelabMonitorConnectionError("Invalid JSON response from backend") from exc

    @staticmethod
    async def _extract_error_message(resp: aiohttp.ClientResponse) -> str:
        try:
            data = await resp.json(content_type=None)
            if isinstance(data, dict):
                err = data.get("error")
                if isinstance(err, dict) and err.get("message"):
                    return str(err["message"])
                if data.get("detail"):
                    return str(data["detail"])
        except Exception:
            pass
        return f"HTTP {resp.status}"

    async def async_get_state(self) -> dict[str, Any]:
        """Fetch consolidated Home Assistant state (with fallback to /api/v1/snapshot)."""
        state = await self._request_json("GET", "/api/v1/ha/state", allow_404=True)
        if state is not None:
            return state

        # Backwards-compatible fallback for older backend builds without /api/v1/ha/state
        snap = await self._request_json("GET", "/api/v1/snapshot")
        assert snap is not None
        caps = await self._request_json("GET", "/api/v1/actions/capabilities", allow_404=True)
        alerts = snap.get("alerts") or {}
        hw_summary = (snap.get("hardware") or {}).get("summary") or {}
        temp_problem = hw_summary.get("overall_status") in ("warn", "crit")
        health_problem = (
            int(alerts.get("critical_count", 0) or 0) > 0
            or int(alerts.get("warning_count", 0) or 0) > 0
            or temp_problem
        )
        snap["instance_id"] = snap.get("server_name", self._base_url)
        snap["health_problem"] = health_problem
        snap["temperature_problem"] = temp_problem
        snap["capabilities"] = caps or {
            "enabled": False,
            "allow_docker": False,
            "allow_proxmox": False,
            "allow_wol": False,
            "protected_containers": [],
            "protected_guests": [],
        }
        return snap

    async def async_refresh_telemetry(self) -> dict[str, Any]:
        """Request immediate backend re-collection."""
        res = await self._request_json(
            "POST", "/api/v1/actions/refresh", allow_404=True
        )
        if res is not None:
            return res
        return await self.async_get_state()

    async def async_docker_action(self, container_id: str, action: str) -> dict[str, Any]:
        """Execute start/stop/restart on a Docker container."""
        safe_id = quote(container_id.strip(), safe="")
        res = await self._request_json(
            "POST",
            f"/api/v1/docker/containers/{safe_id}/action",
            payload={"action": action, "confirm": True},
            timeout_seconds=ACTION_TIMEOUT_SECONDS,
        )
        assert res is not None
        return res

    async def async_proxmox_action(
        self, node: str, guest_type: str, vmid: int, action: str
    ) -> dict[str, Any]:
        """Execute start/shutdown/stop/reboot on a Proxmox QEMU VM or LXC."""
        safe_node = quote(node.strip(), safe="")
        safe_type = quote(guest_type.strip().lower(), safe="")
        res = await self._request_json(
            "POST",
            f"/api/v1/proxmox/nodes/{safe_node}/{safe_type}/{int(vmid)}/action",
            payload={"action": action, "confirm": True},
            timeout_seconds=ACTION_TIMEOUT_SECONDS,
        )
        assert res is not None
        return res

    async def async_wake_on_lan(
        self, mac_address: str, broadcast: str = "255.255.255.255", port: int = 9
    ) -> dict[str, Any]:
        """Send Wake-on-LAN magic packet via backend."""
        res = await self._request_json(
            "POST",
            "/api/v1/host/wol",
            payload={
                "mac_address": mac_address.strip(),
                "broadcast": broadcast.strip() or "255.255.255.255",
                "port": int(port),
            },
            timeout_seconds=API_TIMEOUT_SECONDS,
        )
        assert res is not None
        return res
