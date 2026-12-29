"""Lamp modules and dimming wall switches."""

from __future__ import annotations

from typing import Any, override

from homeassistant.components.light import ATTR_BRIGHTNESS, ColorMode, LightEntity
from homeassistant.config_entries import ConfigSubentry
from homeassistant.const import STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from .const import SUBENTRY_LIGHT
from .entity import DeviceEntity, subentries
from .hub import CM11AConfigEntry, Hub

PARALLEL_UPDATES = 0

ATTR_BRIGHTNESS_CERTAIN = "brightness_certain"
ATTR_LAST_BRIGHTNESS = "last_brightness"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CM11AConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the configured lights."""
    for subentry in subentries(entry, SUBENTRY_LIGHT):
        async_add_entities(
            [X10Light(entry.runtime_data, subentry)],
            config_subentry_id=subentry.subentry_id,
        )


class X10Light(DeviceEntity, LightEntity, RestoreEntity):
    """A light whose state is a best guess."""

    _attr_assumed_state = True
    _attr_color_mode = ColorMode.BRIGHTNESS
    _attr_supported_color_modes = {ColorMode.BRIGHTNESS}  # noqa: RUF012

    def __init__(self, hub: Hub, subentry: ConfigSubentry) -> None:
        """Find the module this light shows."""
        super().__init__(hub, subentry)
        self.module = hub.tracker.modules[self.address]

    @override
    async def async_added_to_hass(self) -> None:
        """Restore the last state, unless a reload kept it."""
        await super().async_added_to_hass()
        if self.module.on is None and (last := await self.async_get_last_state()):
            level = last.attributes.get(ATTR_BRIGHTNESS) or last.attributes.get(
                ATTR_LAST_BRIGHTNESS
            )
            if last.state in ("on", "off"):
                self.module.restore(
                    last.state == STATE_ON, level / 255 if level else None
                )
        self.module.on_change = self.async_write_ha_state

    @property
    @override
    def is_on(self) -> bool | None:
        """Whether the light is probably on."""
        return self.module.on

    @property
    @override
    def brightness(self) -> int | None:
        """The probable brightness."""
        if self.module.level is None:
            return None
        return max(1, round(self.module.level * 255))

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        """Say how good the guess is."""
        return {
            ATTR_BRIGHTNESS_CERTAIN: self.module.level_certain,
            ATTR_LAST_BRIGHTNESS: self.brightness,
        }

    @override
    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn on, at a brightness if one is given."""
        if ATTR_BRIGHTNESS in kwargs:
            level = kwargs[ATTR_BRIGHTNESS] / 255
            await self.hub.module_command(
                self.module, lambda control: control.set_level(self.module, level)
            )
        else:
            await self.hub.module_command(
                self.module, lambda control: control.turn_on(self.module)
            )

    @override
    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn off."""
        await self.hub.module_command(
            self.module, lambda control: control.turn_off(self.module)
        )
