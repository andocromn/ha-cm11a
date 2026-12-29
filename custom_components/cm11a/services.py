"""The action that sends any X10 command."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
import probatio

from .const import CONF_HOUSE, DOMAIN
from .hub import CM11AConfigEntry, Hub
from .x10.codes import HOUSE_WIDE, HOUSES, MAX_PRESET, MAX_STEPS, Address, Function
from .x10.modules import Controller

SERVICE_SEND_COMMAND = "send_command"

ATTR_CONFIG_ENTRY = "config_entry_id"
ATTR_UNITS = "unit_codes"
ATTR_COMMAND = "command"
ATTR_AMOUNT = "amount"

SET_LEVEL = "set_level"
COMMANDS = {
    function.name.lower(): function
    for function in (
        Function.ON,
        Function.OFF,
        Function.DIM,
        Function.BRIGHT,
        Function.ALL_UNITS_OFF,
        Function.ALL_LIGHTS_ON,
        Function.ALL_LIGHTS_OFF,
        Function.STATUS_REQUEST,
        Function.HAIL_REQUEST,
    )
}
NEEDS_AMOUNT = (SET_LEVEL, "dim", "bright")

SCHEMA = probatio.Schema(
    {
        probatio.Optional(ATTR_CONFIG_ENTRY): cv.string,
        probatio.Required(CONF_HOUSE): probatio.All(
            cv.string, probatio.Upper, probatio.In(list(HOUSES))
        ),
        probatio.Optional(ATTR_UNITS, default=[]): probatio.All(
            cv.ensure_list,
            [probatio.All(probatio.Coerce(int), probatio.Range(min=1, max=16))],
        ),
        probatio.Required(ATTR_COMMAND): probatio.In([*COMMANDS, SET_LEVEL]),
        probatio.Optional(ATTR_AMOUNT): probatio.All(
            probatio.Coerce(float), probatio.Range(min=0, max=100)
        ),
    }
)


def _find_hub(hass: HomeAssistant, entry_id: str | None) -> Hub:
    """Pick the CM11A to use. It only has to be named when there are several."""
    entries: list[CM11AConfigEntry] = [
        entry
        for entry in hass.config_entries.async_entries(DOMAIN)
        if entry.state is ConfigEntryState.LOADED and entry_id in (None, entry.entry_id)
    ]
    if len(entries) != 1:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="several_interfaces" if entries else "no_interface",
        )
    return entries[0].runtime_data


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the action."""

    async def send_command(call: ServiceCall) -> None:
        hub = _find_hub(hass, call.data.get(ATTR_CONFIG_ENTRY))
        house: str = call.data[CONF_HOUSE]
        units: tuple[int, ...] = tuple(dict.fromkeys(call.data[ATTR_UNITS]))
        name: str = call.data[ATTR_COMMAND]
        amount: float | None = call.data.get(ATTR_AMOUNT)
        function = COMMANDS.get(name)
        if bool(units) is (function in HOUSE_WIDE):
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="units_not_used" if units else "units_needed",
            )
        if name in NEEDS_AMOUNT and amount is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="amount_needed"
            )
        share = (amount or 0) / 100

        async def send(control: Controller) -> None:
            if function is None:
                for unit in units:
                    await control.preset(
                        Address(house, unit), round(share * MAX_PRESET)
                    )
                return
            steps = max(1, round(share * MAX_STEPS)) if name in NEEDS_AMOUNT else 0
            await control.send(house, function, units, steps)

        await hub.command(send)

    hass.services.async_register(DOMAIN, SERVICE_SEND_COMMAND, send_command, SCHEMA)
