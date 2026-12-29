"""What all entities here share."""

from __future__ import annotations

from collections.abc import Iterator
from typing import override

from homeassistant.config_entries import ConfigSubentry
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import DOMAIN
from .hub import CM11AConfigEntry, Hub, subentry_address


def subentries(entry: CM11AConfigEntry, kind: str) -> Iterator[ConfigSubentry]:
    """Get the configured devices of one kind."""
    for subentry in entry.subentries.values():
        if subentry.subentry_type == kind:
            yield subentry


class CM11AEntity(Entity):
    """An entity that needs the CM11A."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, hub: Hub) -> None:
        """Remember the CM11A."""
        self.hub = hub

    @property
    @override
    def available(self) -> bool:
        """Whether the CM11A is connected."""
        return self.hub.available

    @override
    async def async_added_to_hass(self) -> None:
        """Follow the connection."""
        await super().async_added_to_hass()
        self.async_on_remove(self.hub.listen(self.async_write_ha_state))


class DeviceEntity(CM11AEntity):
    """The main entity of one X10 device."""

    _attr_name = None

    def __init__(self, hub: Hub, subentry: ConfigSubentry) -> None:
        """Describe the device."""
        super().__init__(hub)
        self.address = subentry_address(subentry)
        self._attr_unique_id = subentry.subentry_id
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, subentry.subentry_id)},
            name=subentry.title,
            manufacturer="X10",
            model=str(self.address),
            via_device_id=hub.device_id,
        )
