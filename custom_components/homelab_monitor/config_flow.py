"""Config Flow and Options Flow for Homelab Proxmox & Docker Monitor."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any
from urllib.parse import urlparse

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import (
    HomelabMonitorApiClient,
    HomelabMonitorAuthError,
    HomelabMonitorConnectionError,
)
from .const import (
    CONF_API_KEY,
    CONF_ENABLE_ACTIONS,
    CONF_FIRE_ALERT_EVENTS,
    CONF_SCAN_INTERVAL,
    CONF_URL,
    CONF_VERIFY_SSL,
    DEFAULT_ENABLE_ACTIONS,
    DEFAULT_FIRE_ALERT_EVENTS,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_VERIFY_SSL,
    DOMAIN,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
)

_LOGGER = logging.getLogger(__name__)


def _normalize_url(raw_url: str) -> str | None:
    cleaned = raw_url.strip().rstrip("/")
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return None
    return cleaned


class HomelabMonitorConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle UI configuration and re-authentication for Homelab Monitor."""

    VERSION = 1

    def __init__(self) -> None:
        self._reauth_entry: ConfigEntry | None = None

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return HomelabMonitorOptionsFlow(config_entry)

    async def _async_validate_connection(
        self, url: str, api_key: str, verify_ssl: bool
    ) -> dict[str, Any]:
        session = async_get_clientsession(self.hass, verify_ssl=verify_ssl)
        client = HomelabMonitorApiClient(session=session, base_url=url, api_key=api_key)
        return await client.async_get_state()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}

        if user_input is not None:
            normalized_url = _normalize_url(str(user_input.get(CONF_URL, "")))
            api_key = str(user_input.get(CONF_API_KEY, "")).strip()
            verify_ssl = bool(user_input.get(CONF_VERIFY_SSL, DEFAULT_VERIFY_SSL))
            scan_interval = int(user_input.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL))

            if normalized_url is None:
                errors[CONF_URL] = "invalid_url"
            else:
                try:
                    state = await self._async_validate_connection(
                        normalized_url, api_key, verify_ssl
                    )
                except HomelabMonitorAuthError:
                    errors["base"] = "invalid_auth"
                except HomelabMonitorConnectionError:
                    errors["base"] = "cannot_connect"
                except Exception:  # noqa: BLE001
                    _LOGGER.exception("Unexpected error during Homelab Monitor config flow")
                    errors["base"] = "unknown"
                else:
                    unique_id = str(state.get("instance_id") or normalized_url)
                    await self.async_set_unique_id(unique_id)
                    self._abort_if_unique_id_configured()

                    title = str(
                        state.get("server_name")
                        or (state.get("host") or {}).get("hostname")
                        or normalized_url
                    )
                    return self.async_create_entry(
                        title=title,
                        data={
                            CONF_URL: normalized_url,
                            CONF_API_KEY: api_key,
                            CONF_VERIFY_SSL: verify_ssl,
                            CONF_SCAN_INTERVAL: scan_interval,
                            CONF_ENABLE_ACTIONS: DEFAULT_ENABLE_ACTIONS,
                            CONF_FIRE_ALERT_EVENTS: DEFAULT_FIRE_ALERT_EVENTS,
                        },
                    )

        defaults = user_input or {}
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_URL,
                    default=defaults.get(CONF_URL, "http://192.168.1.220:8080"),
                ): TextSelector(TextSelectorConfig(type=TextSelectorType.URL)),
                vol.Required(
                    CONF_API_KEY,
                    default=defaults.get(CONF_API_KEY, ""),
                ): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD)),
                vol.Optional(
                    CONF_VERIFY_SSL,
                    default=defaults.get(CONF_VERIFY_SSL, DEFAULT_VERIFY_SSL),
                ): BooleanSelector(),
                vol.Optional(
                    CONF_SCAN_INTERVAL,
                    default=defaults.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=MIN_SCAN_INTERVAL,
                        max=MAX_SCAN_INTERVAL,
                        step=1,
                        unit_of_measurement="s",
                        mode=NumberSelectorMode.BOX,
                    )
                ),
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        self._reauth_entry = self.hass.config_entries.async_get_entry(
            self.context["entry_id"]
        )
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        assert self._reauth_entry is not None

        if user_input is not None:
            new_key = str(user_input.get(CONF_API_KEY, "")).strip()
            url = str(self._reauth_entry.data[CONF_URL])
            verify_ssl = bool(
                self._reauth_entry.options.get(
                    CONF_VERIFY_SSL,
                    self._reauth_entry.data.get(CONF_VERIFY_SSL, DEFAULT_VERIFY_SSL),
                )
            )
            try:
                await self._async_validate_connection(url, new_key, verify_ssl)
            except HomelabMonitorAuthError:
                errors["base"] = "invalid_auth"
            except HomelabMonitorConnectionError:
                errors["base"] = "cannot_connect"
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Unexpected error during reauth")
                errors["base"] = "unknown"
            else:
                new_data = dict(self._reauth_entry.data)
                new_data[CONF_API_KEY] = new_key
                self.hass.config_entries.async_update_entry(
                    self._reauth_entry, data=new_data
                )
                await self.hass.config_entries.async_reload(self._reauth_entry.entry_id)
                return self.async_abort(reason="reauth_successful")

        schema = vol.Schema(
            {
                vol.Required(CONF_API_KEY): TextSelector(
                    TextSelectorConfig(type=TextSelectorType.PASSWORD)
                ),
            }
        )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=schema,
            errors=errors,
            description_placeholders={"url": self._reauth_entry.data[CONF_URL]},
        )


class HomelabMonitorOptionsFlow(OptionsFlow):
    """Allow changing polling interval, SSL verification, actions, and alert events from UI."""

    def __init__(self, config_entry: ConfigEntry) -> None:
        self._config_entry = config_entry

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(
                title="",
                data={
                    CONF_SCAN_INTERVAL: int(user_input[CONF_SCAN_INTERVAL]),
                    CONF_VERIFY_SSL: bool(user_input[CONF_VERIFY_SSL]),
                    CONF_ENABLE_ACTIONS: bool(user_input[CONF_ENABLE_ACTIONS]),
                    CONF_FIRE_ALERT_EVENTS: bool(user_input[CONF_FIRE_ALERT_EVENTS]),
                },
            )

        current_interval = int(
            self._config_entry.options.get(
                CONF_SCAN_INTERVAL,
                self._config_entry.data.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
            )
        )
        current_ssl = bool(
            self._config_entry.options.get(
                CONF_VERIFY_SSL,
                self._config_entry.data.get(CONF_VERIFY_SSL, DEFAULT_VERIFY_SSL),
            )
        )
        current_actions = bool(
            self._config_entry.options.get(
                CONF_ENABLE_ACTIONS,
                self._config_entry.data.get(CONF_ENABLE_ACTIONS, DEFAULT_ENABLE_ACTIONS),
            )
        )
        current_events = bool(
            self._config_entry.options.get(
                CONF_FIRE_ALERT_EVENTS,
                self._config_entry.data.get(
                    CONF_FIRE_ALERT_EVENTS, DEFAULT_FIRE_ALERT_EVENTS
                ),
            )
        )

        schema = vol.Schema(
            {
                vol.Required(
                    CONF_SCAN_INTERVAL,
                    default=current_interval,
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=MIN_SCAN_INTERVAL,
                        max=MAX_SCAN_INTERVAL,
                        step=1,
                        unit_of_measurement="s",
                        mode=NumberSelectorMode.BOX,
                    )
                ),
                vol.Required(CONF_VERIFY_SSL, default=current_ssl): BooleanSelector(),
                vol.Required(
                    CONF_ENABLE_ACTIONS, default=current_actions
                ): BooleanSelector(),
                vol.Required(
                    CONF_FIRE_ALERT_EVENTS, default=current_events
                ): BooleanSelector(),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
