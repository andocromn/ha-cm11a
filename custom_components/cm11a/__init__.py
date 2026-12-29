"""X10 through a CM11A computer interface."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers import (
    config_validation as cv,
    device_registry as dr,
    issue_registry as ir,
)
from homeassistant.helpers.typing import ConfigType

from .const import DOMAIN, PLATFORMS
from .hub import KEPT, CM11AConfigEntry, Hub
from .services import async_setup_services

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the actions."""
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: CM11AConfigEntry) -> bool:
    """Connect to a CM11A."""
    hub = Hub(hass, entry)
    await hub.start()
    entry.runtime_data = hub
    # The devices plugged into the wiring refer to this one, so it comes first.
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, entry.entry_id)},
        name=entry.title,
        manufacturer="X10",
        model="CM11A",
        sw_version=str(hub.status.firmware) if hub.status else None,
    )
    hub.device_id = device.id
    try:
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except BaseException:
        await hub.stop()
        raise
    # After the entities have restored their states, so that news wins.
    await hub.sync()
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def _async_reload(hass: HomeAssistant, entry: CM11AConfigEntry) -> None:
    """Devices were added, changed or removed."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: CM11AConfigEntry) -> bool:
    """Disconnect from a CM11A."""
    if unloaded := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        await entry.runtime_data.stop()
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: CM11AConfigEntry) -> None:
    """Forget a CM11A."""
    hass.data.get(KEPT, {}).pop(entry.entry_id, None)
    ir.async_delete_issue(hass, DOMAIN, f"stored_macro_{entry.entry_id}")
