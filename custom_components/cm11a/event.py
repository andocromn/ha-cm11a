"""Buttons on X10 remotes and keypads."""

from __future__ import annotations

from typing import override

from homeassistant.components.event import EventDeviceClass, EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import SUBENTRY_REMOTE
from .entity import DeviceEntity, subentries
from .hub import CM11AConfigEntry
from .x10.codes import Address, Function, HeardFunction

PARALLEL_UPDATES = 0

EVENTS = {
    Function.ON: "on",
    Function.OFF: "off",
    Function.DIM: "dim",
    Function.BRIGHT: "bright",
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CM11AConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the configured remote buttons."""
    for subentry in subentries(entry, SUBENTRY_REMOTE):
        async_add_entities(
            [X10RemoteButton(entry.runtime_data, subentry)],
            config_subentry_id=subentry.subentry_id,
        )


class X10RemoteButton(DeviceEntity, EventEntity):
    """One address on a remote."""

    _attr_device_class = EventDeviceClass.BUTTON
    _attr_translation_key = "remote"
    _attr_event_types = list(EVENTS.values())  # noqa: RUF012

    @override
    async def async_added_to_hass(self) -> None:
        """Listen for the remote."""
        await super().async_added_to_hass()
        self.async_on_remove(self.hub.listen_heard(self._on_heard))

    @callback
    def _on_heard(self, targets: tuple[Address, ...], heard: HeardFunction) -> None:
        if self.address not in targets or heard.function not in EVENTS:
            return
        attributes = (
            {"amount": round(heard.amount * 100)} if heard.amount is not None else None
        )
        self._trigger_event(EVENTS[heard.function], attributes)
        self.async_write_ha_state()
