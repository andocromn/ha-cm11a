"""The setup screens."""

from unittest.mock import patch

from homeassistant.config_entries import SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType
import pytest

from tests.conftest import EXACT, PORT, device

HUB = {"port": PORT, "house_code": "A"}
ADDRESS = {"name": "Lamp", "house_code": "A", "unit_code": 1}


async def start(hass):
    return await hass.config_entries.flow.async_init(
        "cm11a", context={"source": SOURCE_USER}
    )


async def test_set_up(hass, sim):
    result = await start(hass)
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(result["flow_id"], HUB)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == HUB
    await hass.async_block_till_done()


@pytest.mark.parametrize(
    ("change", "error"),
    [("unplugged", "cannot_connect"), ("silent", "no_answer")],
)
async def test_errors_then_success(hass, sim, change, error):
    setattr(sim, change, True)
    result = await start(hass)
    with patch("custom_components.cm11a.x10.interface.probe.__defaults__", (0.05,)):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], HUB)
    assert result["errors"] == {"base": error}
    setattr(sim, change, False)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], HUB)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()


async def test_same_port_twice(hass, sim, setup):
    await setup()
    result = await start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], HUB)
    assert result["reason"] == "already_configured"


async def test_reconfigure(hass, sim, setup):
    entry = await setup()
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"port": PORT, "house_code": "C"}
    )
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert entry.runtime_data.house == "C"
    assert sim.house == "C"


async def add(hass, entry, kind, *answers):
    """Walk through the screens for a device."""
    flow = hass.config_entries.subentries
    result = await flow.async_init(
        (entry.entry_id, kind), context={"source": SOURCE_USER}
    )
    for answer in answers:
        result = await flow.async_configure(result["flow_id"], answer)
    await hass.async_block_till_done()
    return result


@pytest.mark.parametrize(
    ("answer", "settings", "saved"),
    [
        ("responded", {"resumes": True}, "exact"),
        ("no_response", {"fades_up": True, "fade_time": 3.5}, "relative"),
    ],
)
async def test_light_with_test(hass, sim, setup, answer, settings, saved):
    lamp = sim.wiring.add("A1", kind="exact")
    entry = await setup()
    with patch("custom_components.cm11a.config_flow.TEST_ON_TIME", 0):
        result = await add(
            hass,
            entry,
            "light",
            {**ADDRESS, "module_type": "test"},
            {},
            {"next_step_id": answer},
            settings,
        )
    assert lamp.commands == ["PRESET 63", "PRESET 0"]
    assert result["type"] is FlowResultType.CREATE_ENTRY
    [subentry] = entry.subentries.values()
    assert subentry.title == "Lamp"
    assert subentry.data["module_type"] == saved
    assert subentry.data.items() >= settings.items()
    assert hass.states.get("light.lamp") is not None


async def test_light_test_without_connection(hass, sim, setup):
    entry = await setup()
    await hass.config_entries.async_unload(entry.entry_id)
    result = await add(hass, entry, "light", {**ADDRESS, "module_type": "test"}, {})
    assert result["errors"] == {"base": "test_failed"}


@pytest.mark.parametrize(
    ("kind", "entity"),
    [
        ("switch", "switch.lamp"),
        ("motion", "binary_sensor.lamp"),
        ("remote", "event.lamp"),
    ],
)
async def test_other_devices(hass, sim, setup, kind, entity):
    entry = await setup()
    result = await add(hass, entry, kind, ADDRESS)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert hass.states.get(entity) is not None


async def test_address_already_used(hass, sim, setup):
    entry = await setup(device("light", "Lamp", "A1", **EXACT))
    result = await add(hass, entry, "switch", ADDRESS)
    assert result["errors"] == {"base": "address_taken"}
    # A remote may share an address with the module it controls.
    result = await add(hass, entry, "remote", ADDRESS)
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_change_a_light(hass, sim, setup):
    entry = await setup(device("light", "Lamp", "A1", **EXACT))
    [subentry_id] = entry.subentries
    flow = hass.config_entries.subentries
    result = await entry.start_subentry_reconfigure_flow(hass, subentry_id)
    for answer in (
        {
            "name": "Reading lamp",
            "house_code": "B",
            "unit_code": 2,
            "module_type": "relative",
        },
        {"fades_up": False, "relevel": "always"},
    ):
        result = await flow.async_configure(result["flow_id"], answer)
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    subentry = entry.subentries[subentry_id]
    assert (subentry.title, subentry.unique_id) == ("Reading lamp", "module_B2")
    assert "resumes" not in subentry.data
