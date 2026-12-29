"""On-screen setup of a CM11A and the X10 devices it works with."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
import logging
from typing import Any, override

from homeassistant.config_entries import (
    SOURCE_RECONFIGURE,
    ConfigEntry,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryFlow,
    SubentryFlowResult,
)
from homeassistant.const import CONF_NAME, CONF_PORT
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    SerialPortSelector,
    TextSelector,
)
import probatio
import serialx

from .const import (
    CONF_CLEAR_AFTER,
    CONF_FADE_TIME,
    CONF_FADES_UP,
    CONF_HOUSE,
    CONF_RELEVEL,
    CONF_RESUMES,
    CONF_TWO_WAY,
    CONF_TYPE,
    CONF_UNIT,
    DEFAULT_CLEAR_AFTER,
    DEFAULT_FADE_TIME,
    DOMAIN,
    SUBENTRY_LIGHT,
    SUBENTRY_MOTION,
    SUBENTRY_REMOTE,
    SUBENTRY_SWITCH,
)
from .hub import serial_opener
from .x10.codes import HOUSES, MAX_PRESET, Address
from .x10.interface import probe
from .x10.modules import Controller, Kind, Relevel

_LOGGER = logging.getLogger(__name__)

TYPE_TEST = "test"
TEST_ON_TIME = 2

_HOUSE = SelectSelector(
    SelectSelectorConfig(options=list(HOUSES), mode=SelectSelectorMode.DROPDOWN)
)
_UNIT = probatio.All(
    NumberSelector(NumberSelectorConfig(min=1, max=16, mode=NumberSelectorMode.BOX)),
    probatio.Coerce(int),
)
_HUB_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_PORT): SerialPortSelector(),
        probatio.Required(CONF_HOUSE, default="A"): _HOUSE,
    }
)
_DEVICE_FIELDS: dict[probatio.Marker, Any] = {
    probatio.Required(CONF_NAME): TextSelector(),
    probatio.Required(CONF_HOUSE): _HOUSE,
    probatio.Required(CONF_UNIT, default=1): _UNIT,
}


def _seconds(largest: float, step: float) -> Any:
    return NumberSelector(
        NumberSelectorConfig(
            min=0,
            max=largest,
            step=step,
            unit_of_measurement="s",
            mode=NumberSelectorMode.BOX,
        )
    )


class CM11AConfigFlow(ConfigFlow, domain=DOMAIN):
    """Set up a CM11A."""

    VERSION = 1

    @classmethod
    @callback
    @override
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Get the kinds of device that can be added."""
        return {
            SUBENTRY_LIGHT: LightFlow,
            SUBENTRY_SWITCH: SwitchFlow,
            SUBENTRY_MOTION: MotionFlow,
            SUBENTRY_REMOTE: RemoteFlow,
        }

    async def _error(self, port: str) -> str | None:
        """Look for a CM11A on a port. Nothing on it is changed."""
        try:
            if await probe(serial_opener(port)):
                return None
        except OSError, TimeoutError, serialx.SerialException, HomeAssistantError:
            _LOGGER.debug("Could not open the port", exc_info=True)
            return "cannot_connect"
        except ValueError:
            return "bad_port"
        return "no_answer"

    @override
    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the port."""
        errors: dict[str, str] = {}
        if user_input is not None:
            self._async_abort_entries_match({CONF_PORT: user_input[CONF_PORT]})
            if (error := await self._error(user_input[CONF_PORT])) is None:
                return self.async_create_entry(title="X10 CM11A", data=user_input)
            errors["base"] = error
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(_HUB_SCHEMA, user_input),
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the port or the house code."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            error = None
            if user_input[CONF_PORT] != entry.data[CONF_PORT]:
                self._async_abort_entries_match({CONF_PORT: user_input[CONF_PORT]})
                error = await self._error(user_input[CONF_PORT])
            # An unchanged port is already in use here, so it can't be checked.
            if error is None:
                return self.async_update_and_abort(entry, data=user_input)
            errors["base"] = error
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                _HUB_SCHEMA, user_input or entry.data
            ),
            errors=errors,
        )


class DeviceFlow(ConfigSubentryFlow):
    """What adding any X10 device has in common."""

    kind: str
    modules = False
    """Whether these are modules, of which an address can have only one."""

    def __init__(self) -> None:
        """Start with nothing filled in."""
        self.values: dict[str, Any] = {}

    def fields(self) -> dict[probatio.Marker, Any]:
        """Get the first screen's fields."""
        return _DEVICE_FIELDS

    @property
    def _current(self) -> Mapping[str, Any]:
        """What was filled in before, if anything."""
        if self.values:
            return self.values
        if self.source == SOURCE_RECONFIGURE:
            subentry = self._get_reconfigure_subentry()
            return {CONF_NAME: subentry.title, **subentry.data}
        return {CONF_HOUSE: self._get_entry().data[CONF_HOUSE]}

    def _taken(self, unique_id: str) -> bool:
        own = (
            self._get_reconfigure_subentry().subentry_id
            if self.source == SOURCE_RECONFIGURE
            else None
        )
        return any(
            subentry.unique_id == unique_id and subentry.subentry_id != own
            for subentry in self._get_entry().subentries.values()
        )

    @property
    def _unique_id(self) -> str:
        address = Address(self.values[CONF_HOUSE], self.values[CONF_UNIT])
        return f"{'module' if self.modules else self.kind}_{address}"

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Name the device and give its address."""
        errors: dict[str, str] = {}
        if user_input is not None:
            self.values = {**self._current, **user_input}
            if not self._taken(self._unique_id):
                return await self.async_next()
            errors["base"] = "address_taken"
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                probatio.Schema(self.fields()), self._current
            ),
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Change the device, with the same screens."""
        return await self.async_step_user(user_input)

    async def async_next(self) -> SubentryFlowResult:
        """Continue after the first screen."""
        return self.finish()

    def finish(self) -> SubentryFlowResult:
        """Save the device."""
        data = dict(self.values)
        title = data.pop(CONF_NAME)
        if self.source == SOURCE_RECONFIGURE:
            return self.async_update_and_abort(
                self._get_entry(),
                self._get_reconfigure_subentry(),
                title=title,
                data=data,
                unique_id=self._unique_id,
            )
        return self.async_create_entry(
            title=title, data=data, unique_id=self._unique_id
        )


class LightFlow(DeviceFlow):
    """Add a lamp module or dimming wall switch."""

    kind = SUBENTRY_LIGHT
    modules = True

    @override
    def fields(self) -> dict[probatio.Marker, Any]:
        """Ask for the module type too."""
        return {
            **_DEVICE_FIELDS,
            probatio.Required(CONF_TYPE, default=TYPE_TEST): SelectSelector(
                SelectSelectorConfig(
                    options=[TYPE_TEST, Kind.EXACT, Kind.RELATIVE],
                    translation_key=CONF_TYPE,
                    mode=SelectSelectorMode.LIST,
                )
            ),
        }

    @override
    async def async_next(self) -> SubentryFlowResult:
        """Test the module if its type isn't known, then ask how it behaves."""
        if self.values[CONF_TYPE] == TYPE_TEST:
            return await self.async_step_test()
        return await self.async_step_settings()

    async def async_step_test(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Send commands that only some modules obey, once the user is watching."""
        errors: dict[str, str] = {}
        if user_input is not None:
            if await self._send_test():
                return await self.async_step_test_result()
            errors["base"] = "test_failed"
        return self.async_show_form(
            step_id="test",
            data_schema=probatio.Schema({}),
            errors=errors,
            description_placeholders=self._address_placeholder,
        )

    async def async_step_test_result(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Ask what the lamp did."""
        return self.async_show_menu(
            step_id="test_result", menu_options=["responded", "no_response", "test"]
        )

    @property
    def _address_placeholder(self) -> dict[str, str]:
        return {"address": f"{self.values[CONF_HOUSE]}{self.values[CONF_UNIT]}"}

    async def _send_test(self) -> bool:
        entry = self._get_entry()
        if entry.state is not ConfigEntryState.LOADED:
            return False
        address = Address(self.values[CONF_HOUSE], self.values[CONF_UNIT])

        async def on_then_off(control: Controller) -> None:
            await control.preset(address, MAX_PRESET)
            await asyncio.sleep(TEST_ON_TIME)
            await control.preset(address, 0)

        try:
            await entry.runtime_data.command(on_then_off)
        except HomeAssistantError:
            return False
        return True

    async def async_step_responded(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """The lamp obeyed, so it accepts exact levels."""
        self.values[CONF_TYPE] = Kind.EXACT.value
        return await self.async_step_settings()

    async def async_step_no_response(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """The lamp did nothing, so it only knows dimmer and brighter."""
        self.values[CONF_TYPE] = Kind.RELATIVE.value
        return await self.async_step_settings()

    async def async_step_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Ask how this type of module behaves."""
        if self.values[CONF_TYPE] == Kind.EXACT:
            return await self.async_step_exact()
        return await self.async_step_relative()

    def _settings_form(
        self, step_id: str, fields: dict[probatio.Marker, Any]
    ) -> SubentryFlowResult:
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(
                probatio.Schema(fields), self.values
            ),
        )

    def _finish_with(self, user_input: dict[str, Any]) -> SubentryFlowResult:
        """Save, leaving out settings that belong to the other type."""
        kept = (CONF_NAME, CONF_HOUSE, CONF_UNIT, CONF_TYPE)
        self.values = {key: self.values[key] for key in kept} | user_input
        return self.finish()

    async def async_step_exact(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Ask about a module that accepts exact levels."""
        if user_input is not None:
            return self._finish_with(user_input)
        return self._settings_form(
            "exact",
            {
                probatio.Required(CONF_RESUMES, default=False): BooleanSelector(),
                probatio.Required(CONF_TWO_WAY, default=False): BooleanSelector(),
            },
        )

    async def async_step_relative(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Ask about a module that only knows dimmer and brighter."""
        if user_input is not None:
            return self._finish_with(user_input)
        return self._settings_form(
            "relative",
            {
                probatio.Required(CONF_FADES_UP, default=True): BooleanSelector(),
                probatio.Required(CONF_FADE_TIME, default=DEFAULT_FADE_TIME): _seconds(
                    30, 0.1
                ),
                probatio.Required(
                    CONF_RELEVEL, default=Relevel.UNCERTAIN.value
                ): SelectSelector(
                    SelectSelectorConfig(
                        options=[option.value for option in Relevel],
                        translation_key=CONF_RELEVEL,
                        mode=SelectSelectorMode.LIST,
                    )
                ),
                probatio.Required(CONF_TWO_WAY, default=False): BooleanSelector(),
            },
        )


class SwitchFlow(DeviceFlow):
    """Add an appliance module."""

    kind = SUBENTRY_SWITCH
    modules = True

    @override
    def fields(self) -> dict[probatio.Marker, Any]:
        """Ask whether it reports back."""
        return {
            **_DEVICE_FIELDS,
            probatio.Required(CONF_TWO_WAY, default=False): BooleanSelector(),
        }


class MotionFlow(DeviceFlow):
    """Add a motion sensor."""

    kind = SUBENTRY_MOTION

    @override
    def fields(self) -> dict[probatio.Marker, Any]:
        """Ask how long motion lasts."""
        return {
            **_DEVICE_FIELDS,
            probatio.Required(CONF_CLEAR_AFTER, default=DEFAULT_CLEAR_AFTER): _seconds(
                86400, 1
            ),
        }


class RemoteFlow(DeviceFlow):
    """Add a button on a remote or keypad."""

    kind = SUBENTRY_REMOTE
