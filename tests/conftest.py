"""Home Assistant with a simulated CM11A."""

from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.cm11a.const import DOMAIN
from tests.simulator import SimCM11A

PORT = "/dev/ttyMADEUP"


@pytest.fixture(autouse=True)
def _custom_integration(request):
    if "hass" in request.fixturenames:
        request.getfixturevalue("enable_custom_integrations")


@pytest.fixture
def sim():
    """A CM11A on instant wiring. Every port leads to it."""
    sim = SimCM11A(speed=0)
    with (
        patch("custom_components.cm11a.hub.serial_opener", lambda port: sim.open),
        patch(
            "custom_components.cm11a.config_flow.serial_opener", lambda port: sim.open
        ),
        patch("custom_components.cm11a.hub.RECONNECT_DELAYS", (0, 0, 0, 0.05)),
    ):
        yield sim
    sim.disconnect()
    assert sim.memory_writes == 0


def device(kind, title, address, **data):
    """Describe a configured X10 device."""
    house, unit = address[0], int(address[1:])
    prefix = "module" if kind in ("light", "switch") else kind
    return {
        "subentry_id": f"id_{title.lower().replace(' ', '_')}",
        "subentry_type": kind,
        "title": title,
        "unique_id": f"{prefix}_{address}",
        "data": {"house_code": house, "unit_code": unit, **data},
    }


EXACT = {"module_type": "exact", "resumes": False, "two_way": False}
RELATIVE = {
    "module_type": "relative",
    "fades_up": False,
    "fade_time": 2.0,
    "relevel": "uncertain",
    "two_way": False,
}


@pytest.fixture
def setup(hass, sim):
    """Set up the integration with some devices."""

    async def _setup(*devices, house="A"):
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="X10 CM11A",
            data={"port": PORT, "house_code": house},
            subentries_data=devices,
        )
        entry.add_to_hass(hass)
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        return entry

    return _setup
