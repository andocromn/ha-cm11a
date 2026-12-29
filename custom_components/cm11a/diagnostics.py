"""What to attach to a bug report. Leaves out names and the port."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant

from .hub import CM11AConfigEntry, subentry_address


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: CM11AConfigEntry
) -> dict[str, Any]:
    """Collect the settings and the current guess of every module."""
    hub = entry.runtime_data
    port = str(entry.data["port"])
    status = hub.status
    return {
        "connection": port.split("://", maxsplit=1)[0]
        if "://" in port
        else "local port",
        "connected": hub.available,
        "watched_house_code": hub.house,
        "cm11a": {
            "firmware": status.firmware,
            "battery_minutes": status.battery_minutes,
            "house_code": status.house,
            "on": sorted(status.on),
            "dimmed": sorted(status.dimmed),
        }
        if status
        else None,
        "counts": {**hub.counts, "retries": hub.retries},
        "devices": [
            {
                "type": subentry.subentry_type,
                "address": str(subentry_address(subentry)),
                "settings": dict(subentry.data),
            }
            for subentry in entry.subentries.values()
        ],
        "modules": [
            {
                "address": str(module.address),
                "on": module.on,
                "level": module.level,
                "on_certain": module.on_certain,
                "level_certain": module.level_certain,
            }
            for module in hub.tracker.modules.values()
        ],
    }
