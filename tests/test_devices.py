"""Lights, switches, sensors, remotes and buttons."""

import asyncio
from datetime import timedelta
from unittest.mock import patch

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import State
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, issue_registry as ir
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import (
    async_fire_time_changed,
    mock_restore_cache,
)

from custom_components.cm11a.x10.codes import Function
from custom_components.cm11a.x10.interface import Timing
from tests.conftest import EXACT, RELATIVE, device

LAMP = device("light", "Lamp", "A1", **EXACT)
OLD_LAMP = device("light", "Old lamp", "A2", **RELATIVE)
FAN = device("switch", "Fan", "A3", two_way=False)
ANSWERS = device("switch", "Heater", "A4", two_way=True)
MOTION = device("motion", "Hall", "A5", clear_after=60)
REMOTE = device("remote", "Keypad", "A6")


async def until(check, seconds=5):
    """Wait for the simulated CM11A and Home Assistant to catch up."""
    async with asyncio.timeout(seconds):
        while not check():  # noqa: ASYNC110
            await asyncio.sleep(0.01)


async def call(hass, domain, service, entity, **data):
    await hass.services.async_call(
        domain, service, {"entity_id": entity, **data}, blocking=True
    )


async def test_exact_light(hass, sim, setup):
    lamp = sim.wiring.add("A1", kind="exact")
    await setup(LAMP)
    await call(hass, "light", "turn_on", "light.lamp", brightness=102)
    assert sim.wiring.log == ["A1 PRESET 25"]
    assert lamp.current == pytest.approx(0.4, abs=0.01)
    state = hass.states.get("light.lamp")
    assert state.state == "on"
    assert state.attributes["brightness"] == 101
    assert state.attributes["brightness_certain"] is True
    assert state.attributes["assumed_state"] is True
    await call(hass, "light", "turn_off", "light.lamp")
    assert not lamp.on
    assert hass.states.get("light.lamp").state == "off"


async def test_relative_light_after_a_partly_missed_remote(hass, sim, setup):
    lamp = sim.wiring.add("A2")
    await setup(OLD_LAMP)
    await call(hass, "light", "turn_on", "light.old_lamp")
    await call(hass, "light", "turn_on", "light.old_lamp", brightness=255)
    assert hass.states.get("light.old_lamp").attributes["brightness_certain"] is True
    sim.press("A2", Function.DIM, 0.5, heard=0.1)
    await until(
        lambda: hass.states.get("light.old_lamp").attributes["brightness"] < 255
    )
    assert hass.states.get("light.old_lamp").attributes["brightness_certain"] is False
    await call(hass, "light", "turn_on", "light.old_lamp", brightness=128)
    assert lamp.current == pytest.approx(0.5, abs=0.05)
    assert hass.states.get("light.old_lamp").attributes["brightness_certain"] is True


async def test_slider_sends_only_what_matters(hass, sim, setup):
    lamp = sim.wiring.add("A1", kind="exact")
    await setup(LAMP)
    await asyncio.gather(
        *(
            call(hass, "light", "turn_on", "light.lamp", brightness=level)
            for level in range(50, 250, 10)
        )
    )
    assert lamp.current == pytest.approx(240 / 255, abs=0.01)
    assert sim.transmissions <= 2


async def test_switch_and_remote(hass, sim, setup):
    fan = sim.wiring.add("A3", kind="appliance")
    await setup(FAN)
    assert hass.states.get("switch.fan").state == "off"
    await call(hass, "switch", "turn_on", "switch.fan")
    assert fan.on
    sim.press("A3", Function.OFF)
    await until(lambda: hass.states.get("switch.fan").state == "off")


async def test_two_way_switch_corrects_a_wrong_guess(hass, sim, setup):
    sim.wiring.add("A4", kind="appliance", two_way=True, level=1.0)
    await setup(ANSWERS)
    # The CM11A's record says off. The module itself says on.
    await until(lambda: hass.states.get("switch.heater").state == "on")
    assert "A STATUS_REQUEST" in sim.wiring.log


async def test_two_way_switch_is_asked_after_a_remote(hass, sim, setup):
    heater = sim.wiring.add("A4", kind="appliance", two_way=True, level=1.0)
    entry = await setup(ANSWERS)
    await until(lambda: hass.states.get("switch.heater").state == "on")
    asked = sim.wiring.log.count("A STATUS_REQUEST")
    sim.press("A4", Function.ON)
    heater.level = 0.0  # someone pressed the switch on the module itself
    await until(lambda: entry.runtime_data._status_timers)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=5))
    await until(lambda: hass.states.get("switch.heater").state == "off")
    assert sim.wiring.log.count("A STATUS_REQUEST") == asked + 1


async def test_motion(hass, sim, setup):
    await setup(MOTION)
    assert hass.states.get("binary_sensor.hall").state == "unknown"
    sim.press("A5", Function.ON)
    await until(lambda: hass.states.get("binary_sensor.hall").state == "on")
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=61))
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.hall").state == "off"
    sim.press("A5", Function.ON)
    await until(lambda: hass.states.get("binary_sensor.hall").state == "on")
    sim.press("A5", Function.OFF)
    await until(lambda: hass.states.get("binary_sensor.hall").state == "off")


async def test_remote_button(hass, sim, setup):
    await setup(REMOTE)
    sim.press("A6", Function.DIM, 0.5)
    await until(lambda: hass.states.get("event.keypad").state != "unknown")
    state = hass.states.get("event.keypad")
    assert (state.attributes["event_type"], state.attributes["amount"]) == ("dim", 50)


async def test_house_wide_buttons(hass, sim, setup):
    sim.wiring.add("A1", kind="exact")
    sim.wiring.add("A3", kind="appliance")
    await setup(LAMP, FAN)
    await call(hass, "button", "press", "button.x10_cm11a_all_lights_on_a")
    assert hass.states.get("light.lamp").state == "on"
    assert hass.states.get("switch.fan").state != "on"
    sim.remote("A", Function.ALL_UNITS_OFF)
    await until(lambda: hass.states.get("light.lamp").state == "off")
    assert hass.states.get("switch.fan").state == "off"


@pytest.mark.parametrize(
    ("data", "log"),
    [
        ({"unit_codes": ["1", "2"], "command": "on"}, ["C1", "C2", "C ON"]),
        ({"unit_codes": 3, "command": "dim", "amount": 50}, ["C3", "C DIM"]),
        ({"unit_codes": 3, "command": "set_level", "amount": 100}, ["C3 PRESET 63"]),
        ({"command": "all_units_off"}, ["C ALL_UNITS_OFF"]),
    ],
)
async def test_send_command(hass, sim, setup, data, log):
    await setup()
    await hass.services.async_call(
        "cm11a", "send_command", {"house_code": "c", **data}, blocking=True
    )
    assert sim.wiring.log == log


@pytest.mark.parametrize(
    "data",
    [
        {"command": "on"},
        {"unit_codes": 1, "command": "all_units_off"},
        {"unit_codes": 1, "command": "dim"},
        {"unit_codes": 1, "command": "on", "config_entry_id": "another"},
    ],
)
async def test_send_command_refuses(hass, sim, setup, data):
    await setup()
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            "cm11a", "send_command", {"house_code": "A", **data}, blocking=True
        )
    assert sim.wiring.log == []


async def test_restart_restores_with_doubt(hass, sim, setup):
    mock_restore_cache(
        hass,
        [State("light.old_lamp", "on", {"brightness": 100}), State("switch.fan", "on")],
    )
    sim.on = {2}
    sim.dimmed = {2}
    await setup(OLD_LAMP, FAN)
    state = hass.states.get("light.old_lamp")
    assert (state.state, state.attributes["brightness"]) == ("on", 100)
    assert state.attributes["brightness_certain"] is False
    # The CM11A noticed this one being switched off in the meantime.
    assert hass.states.get("switch.fan").state == "off"


async def test_reload_keeps_what_is_known(hass, sim, setup):
    sim.wiring.add("A1", kind="exact")
    entry = await setup(LAMP)
    await call(hass, "light", "turn_on", "light.lamp", brightness=100)
    sim.on = {1}
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    state = hass.states.get("light.lamp")
    assert state.attributes["brightness"] == pytest.approx(100, abs=3)
    assert state.attributes["brightness_certain"] is True


async def test_other_house_code_is_watched(hass, sim, setup):
    sim.house = "C"
    sim.on = {1}
    entry = await setup(LAMP)
    assert sim.house == "A"
    assert entry.runtime_data.status.house == "A"
    # The old record was about C1, not A1.
    assert hass.states.get("light.lamp").state == "unknown"


async def test_unplugged_and_back(hass, sim, setup):
    sim.wiring.add("A1", kind="exact")
    await setup(LAMP, MOTION)
    await call(hass, "light", "turn_on", "light.lamp", brightness=200)
    sim.unplug()
    await until(lambda: hass.states.get("light.lamp").state == "unavailable")
    assert hass.states.get("binary_sensor.hall").state == "unavailable"
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            "cm11a",
            "send_command",
            {"house_code": "A", "unit_codes": 1, "command": "on"},
            blocking=True,
        )
    sim.unplugged = False
    await until(lambda: hass.states.get("light.lamp").state != "unavailable")
    assert hass.states.get("light.lamp").attributes["brightness_certain"] is False


async def test_drop_while_reconnecting(hass, sim, setup):
    """Only one reconnect loop runs, whatever happens during it."""
    entry = await setup(LAMP)
    hub = entry.runtime_data
    answer, failures = sim._handle, 0

    async def drop(byte):
        nonlocal failures
        failures += 1
        sim.disconnect()

    sim._handle = drop
    opened = sim.opens
    sim.disconnect()
    await until(lambda: failures >= 3)
    sim._handle = answer
    await until(lambda: hub.available)
    await asyncio.sleep(0.2)
    assert sim.opens == opened + failures + 1
    assert hub.counts["reconnects"] == 1


async def test_stops_answering(hass, sim, setup):
    """The port stays open but nothing comes back."""
    entry = await setup(LAMP)
    fast = "custom_components.cm11a.x10.interface.SEND_ATTEMPTS"
    cm11a = entry.runtime_data._cm11a
    cm11a._timing = Timing(checksum=0.02, status=0.02)
    sim.silent = True
    with patch(fast, 1), pytest.raises(HomeAssistantError):
        await call(hass, "light", "turn_on", "light.lamp")
    await until(lambda: hass.states.get("light.lamp").state == "unavailable")
    sim.silent = False
    await until(lambda: hass.states.get("light.lamp").state != "unavailable")


async def test_power_cut_brings_doubt(hass, sim, setup):
    sim.wiring.add("A1", kind="exact")
    entry = await setup(LAMP)
    await call(hass, "light", "turn_on", "light.lamp", brightness=200)
    sim.needs_clock = True
    sim.inbox.put_nowait(-1)
    await until(lambda: entry.runtime_data.counts["power_cuts"])
    assert hass.states.get("light.lamp").attributes["brightness_certain"] is False


async def test_not_there_at_startup(hass, sim, setup):
    sim.unplugged = True
    entry = await setup(LAMP)
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_stored_macro_raises_a_repair(hass, sim, setup):
    entry = await setup(LAMP)
    sim.run_macro(0x20)
    await until(lambda: entry.runtime_data.counts["stored_macros"])
    issues = ir.async_get(hass)
    assert issues.async_get_issue("cm11a", f"stored_macro_{entry.entry_id}")
    await hass.config_entries.async_remove(entry.entry_id)
    assert not issues.async_get_issue("cm11a", f"stored_macro_{entry.entry_id}")


async def test_devices_hang_off_the_cm11a(hass, sim, setup):
    entry = await setup(LAMP)
    registry = dr.async_get(hass)
    devices = dr.async_entries_for_config_entry(registry, entry.entry_id)
    by_model = {found.model: found for found in devices}
    assert by_model["CM11A"].sw_version == "8"
    assert by_model["A1"].via_device_id == by_model["CM11A"].id


async def test_unload(hass, sim, setup):
    entry = await setup(LAMP, OLD_LAMP, FAN, ANSWERS, MOTION, REMOTE)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED
