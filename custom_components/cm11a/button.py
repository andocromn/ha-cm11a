"""Commands to a whole house code."""

from __future__ import annotations

from typing import override

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOMAIN
from .entity import CM11AEntity
from .hub import CM11AConfigEntry, Hub
from .x10.codes import Function

PARALLEL_UPDATES = 0

COMMANDS = (Function.ALL_LIGHTS_ON, Function.ALL_LIGHTS_OFF, Function.ALL_UNITS_OFF)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CM11AConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add buttons for every house code with a module, and the watched one."""
    hub = entry.runtime_data
    houses = {address.house for address in hub.tracker.modules} | {hub.house}
    async_add_entities(
        X10Button(hub, house, function)
        for house in sorted(houses)
        for function in COMMANDS
    )


class X10Button(CM11AEntity, ButtonEntity):
    """Sends one command to a house code."""

    def __init__(self, hub: Hub, house: str, function: Function) -> None:
        """Describe the button and the CM11A it belongs to."""
        super().__init__(hub)
        self._house = house
        self._function = function
        name = function.name.lower()
        self._attr_translation_key = name
        self._attr_translation_placeholders = {"house": house}
        self._attr_unique_id = f"{hub.entry.entry_id}_{house}_{name}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, hub.entry.entry_id)})

    @override
    async def async_press(self) -> None:
        """Send the command."""
        await self.hub.command(
            lambda control: control.send(self._house, self._function)
        )
