"""Motion sensors heard on the wiring."""

from __future__ import annotations

from datetime import datetime
from typing import override

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.config_entries import ConfigSubentry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_call_later

from .const import CONF_CLEAR_AFTER, SUBENTRY_MOTION
from .entity import DeviceEntity, subentries
from .hub import CM11AConfigEntry, Hub
from .x10.codes import Address, Function, HeardFunction

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CM11AConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the configured motion sensors."""
    for subentry in subentries(entry, SUBENTRY_MOTION):
        async_add_entities(
            [X10Motion(entry.runtime_data, subentry)],
            config_subentry_id=subentry.subentry_id,
        )


class X10Motion(DeviceEntity, BinarySensorEntity):
    """A sensor that sends "on" for motion, and may send "off" later."""

    _attr_device_class = BinarySensorDeviceClass.MOTION

    def __init__(self, hub: Hub, subentry: ConfigSubentry) -> None:
        """Read how long motion lasts."""
        super().__init__(hub, subentry)
        self._clear_after = subentry.data[CONF_CLEAR_AFTER]
        self._cancel_clear: CALLBACK_TYPE | None = None

    @override
    async def async_added_to_hass(self) -> None:
        """Listen for the sensor."""
        await super().async_added_to_hass()
        self.async_on_remove(self.hub.listen_heard(self._on_heard))
        self.async_on_remove(self._stop_waiting)

    @callback
    def _stop_waiting(self) -> None:
        if self._cancel_clear is not None:
            self._cancel_clear()
            self._cancel_clear = None

    @callback
    def _on_heard(self, targets: tuple[Address, ...], heard: HeardFunction) -> None:
        if self.address not in targets:
            return
        if heard.function is Function.ON:
            self._stop_waiting()
            self._attr_is_on = True
            if self._clear_after:
                self._cancel_clear = async_call_later(
                    self.hass, self._clear_after, self._clear
                )
        elif heard.function is Function.OFF:
            self._stop_waiting()
            self._attr_is_on = False
        else:
            return
        self.async_write_ha_state()

    @callback
    def _clear(self, _now: datetime) -> None:
        self._cancel_clear = None
        self._attr_is_on = False
        self.async_write_ha_state()
