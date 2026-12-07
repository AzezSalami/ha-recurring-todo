"""Recurring To-do: a to-do list with recurring tasks and actionable notifications."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType
from homeassistant.loader import async_get_integration

from . import websocket
from .const import DOMAIN
from .manager import RecurringTodoManager

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [Platform.TODO]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

PANEL_URL_PATH = "recurring-todo"
PANEL_COMPONENT = "recurring-todo-panel"
STATIC_URL = f"/{DOMAIN}_static"
FRONTEND_DIR = Path(__file__).parent / "frontend"

type RecurringTodoConfigEntry = ConfigEntry[RecurringTodoManager]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the WebSocket API used by the sidebar panel."""
    websocket.async_register(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: RecurringTodoConfigEntry) -> bool:
    """Set up a Recurring To-do list from a config entry."""
    manager = RecurringTodoManager(hass, entry)
    await manager.async_load()
    entry.runtime_data = manager

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    await manager.async_start()
    entry.async_on_unload(manager.async_stop)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    await _async_register_panel(hass)
    return True


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Settings changed: no reload needed, the list reads them live.

    Just tell the entity and any open Recurring To-do pages to refresh.
    """
    await entry.runtime_data.async_settings_changed()


async def async_unload_entry(hass: HomeAssistant, entry: RecurringTodoConfigEntry) -> bool:
    """Unload a config entry."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    others = [
        e
        for e in hass.config_entries.async_entries(DOMAIN)
        if e.entry_id != entry.entry_id and e.state is ConfigEntryState.LOADED
    ]
    if unloaded and not others:
        _async_remove_panel(hass)
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Delete stored data when the list is removed."""
    from homeassistant.helpers.storage import Store

    await Store(hass, 1, f"{DOMAIN}.{entry.entry_id}").async_remove()


async def _async_register_panel(hass: HomeAssistant) -> None:
    """Add the "Recurring To-do" sidebar panel (once, for all lists).

    Lists are set up in parallel at startup, so this runs under a lock: without it
    two lists could both see "no panel yet" and the second registration would fail.
    A problem with the panel never stops a list from loading.
    """
    if "frontend" not in hass.config.components or hass.http is None:
        return  # e.g. a minimal setup without the web UI
    data = hass.data.setdefault(DOMAIN, {})
    lock: asyncio.Lock = data.setdefault("panel_lock", asyncio.Lock())
    async with lock:
        if data.get("panel"):
            return
        try:
            await _async_add_panel(hass, data)
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Could not add the Recurring To-do sidebar page")


async def _async_add_panel(hass: HomeAssistant, data: dict) -> None:
    from homeassistant.components import frontend, panel_custom
    from homeassistant.components.http import StaticPathConfig

    if not data.get("static"):
        await hass.http.async_register_static_paths(
            [StaticPathConfig(STATIC_URL, str(FRONTEND_DIR), cache_headers=False)]
        )
        data["static"] = True

    # Left over from before a reload (e.g. our flag was lost): replace it.
    panels_key = getattr(frontend, "DATA_PANELS", "frontend_panels")
    if PANEL_URL_PATH in hass.data.get(panels_key, {}):
        frontend.async_remove_panel(hass, PANEL_URL_PATH)

    version = (await async_get_integration(hass, DOMAIN)).version
    await panel_custom.async_register_panel(
        hass,
        frontend_url_path=PANEL_URL_PATH,
        webcomponent_name=PANEL_COMPONENT,
        module_url=f"{STATIC_URL}/{PANEL_COMPONENT}.js?v={version}",
        sidebar_title="Recurring To-do",
        sidebar_icon="mdi:calendar-sync",
        require_admin=False,
    )
    data["panel"] = True


def _async_remove_panel(hass: HomeAssistant) -> None:
    data = hass.data.get(DOMAIN, {})
    if not data.get("panel"):
        return
    from homeassistant.components import frontend

    frontend.async_remove_panel(hass, PANEL_URL_PATH)
    data["panel"] = False
