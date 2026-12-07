"""Config and options flow for Recurring To-do."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_NAME
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import selector

from .const import (
    CONF_LATER_MINUTES,
    CONF_NOTIFY_SERVICES,
    DEFAULT_LABELS,
    DEFAULT_LATER_MINUTES,
    DOMAIN,
    MAX_LATER_MINUTES,
    MAX_LABEL_LENGTH,
)
from .manager import available_notify_services


def _notify_options(hass: HomeAssistant) -> list[str]:
    # Phones (mobile_app_*) first, they are the ones that support buttons.
    return available_notify_services(hass)


def _notify_selector(hass: HomeAssistant) -> selector.SelectSelector:
    return selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=_notify_options(hass),
            multiple=True,
            custom_value=True,
            mode=selector.SelectSelectorMode.DROPDOWN,
        )
    )


def _settings_schema(hass: HomeAssistant, defaults: dict[str, Any]) -> dict:
    """Devices and "Later" delay, asked when a list is created."""
    return {
        vol.Optional(
            CONF_NOTIFY_SERVICES, default=defaults.get(CONF_NOTIFY_SERVICES, [])
        ): _notify_selector(hass),
        vol.Optional(
            CONF_LATER_MINUTES,
            default=defaults.get(CONF_LATER_MINUTES, DEFAULT_LATER_MINUTES),
        ): selector.NumberSelector(
            selector.NumberSelectorConfig(
                min=1, max=MAX_LATER_MINUTES, step=1, unit_of_measurement="min",
                mode=selector.NumberSelectorMode.BOX,
            )
        ),
    }


def _clean_settings(user_input: dict[str, Any]) -> dict[str, Any]:
    """List settings as stored in the entry's options (also used by the page)."""
    settings = {
        CONF_NOTIFY_SERVICES: list(user_input.get(CONF_NOTIFY_SERVICES, [])),
        CONF_LATER_MINUTES: int(user_input.get(CONF_LATER_MINUTES, DEFAULT_LATER_MINUTES)),
    }
    for key, default in DEFAULT_LABELS.items():
        value = user_input.get(key)
        value = " ".join(str(value or "").split())[:MAX_LABEL_LENGTH]
        if value and value != default:
            settings[key] = value  # empty or unchanged = the default word
    return settings


class RecurringTodoConfigFlow(ConfigFlow, domain=DOMAIN):
    """Create a new recurring to-do list."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            name = user_input[CONF_NAME].strip()
            await self.async_set_unique_id(name.lower())
            self._abort_if_unique_id_configured()
            return self.async_create_entry(
                title=name, data={}, options=_clean_settings(user_input)
            )

        schema = vol.Schema(
            {vol.Required(CONF_NAME, default="Chores"): str, **_settings_schema(self.hass, {})}
        )
        return self.async_show_form(step_id="user", data_schema=schema)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return RecurringTodoOptionsFlow()


class RecurringTodoOptionsFlow(OptionsFlow):
    """Configure only points to the Recurring To-do page.

    Tasks and list settings (devices, "Later" delay, button words) are
    managed there.
    """

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return self.async_abort(reason="use_page")
