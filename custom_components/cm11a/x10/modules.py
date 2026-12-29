"""Keeps track of X10 modules, and works out how to set their level.

Most modules never report back, so this is a best guess built from the commands
sent and heard. `on_certain` and `level_certain` say how good the guess is.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from enum import StrEnum

from .codes import (
    EXTENDED_PRESET,
    HOUSE_WIDE,
    MAX_PRESET,
    MAX_STEPS,
    Address,
    Function,
    Heard,
    HeardAddress,
)
from .interface import Sender, Status

COMMAND_DELAY = 0.4
"""Seconds from sending a dim until a module acts on it."""


class Kind(StrEnum):
    """What a module understands."""

    EXACT = "exact"
    """A light that accepts "go to this level"."""
    RELATIVE = "relative"
    """A light that only accepts dimmer and brighter."""
    APPLIANCE = "appliance"
    """On and off only."""


class Relevel(StrEnum):
    """When to dim a relative light fully before setting a level."""

    UNCERTAIN = "uncertain"
    ALWAYS = "always"
    NEVER = "never"


@dataclass(frozen=True, slots=True)
class Profile:
    """How one module behaves."""

    kind: Kind
    resumes: bool = False
    """An exact light that returns to its last level when turned on."""
    fades_up: bool = False
    """A relative light that fades up slowly when turned on."""
    fade_time: float = 2.0
    """Seconds that fade takes from off to full."""
    relevel: Relevel = Relevel.UNCERTAIN
    two_way: bool = False
    """Answers a status request with on or off."""


@dataclass
class Module:
    """The best guess at one module's state. Levels run from 0 to 1."""

    address: Address
    profile: Profile
    on: bool | None = None
    level: float | None = None
    """The level while on, or the level it last had."""
    on_certain: bool = False
    level_certain: bool = False
    on_change: Callable[[], None] | None = field(default=None, repr=False)

    def doubt(self) -> None:
        """Trust nothing, such as after a command that may not have arrived."""
        self.on_certain = self.level_certain = False
        self.changed()

    def changed(self) -> None:
        """Tell whoever shows this module."""
        if self.on_change is not None:
            self.on_change()

    def restore(self, on: bool | None, level: float | None) -> None:
        """Start from a remembered state, which may be out of date."""
        self.on, self.level = on, level
        self.on_certain = self.level_certain = False

    def report(self, on: bool) -> None:
        """Take in an on or off that the module or the CM11A reported."""
        if self.on is not on:
            self.on = on
            self.level_certain = False
            if on and self.level is None:
                self.level = 1.0
        self.on_certain = True
        self.changed()

    def apply(
        self, function: Function, amount: float | None = None, heard: bool = False
    ) -> None:
        """Work out what a command did to this module."""
        dims = self.profile.kind is not Kind.APPLIANCE
        match function:
            case Function.ON:
                self._turned_on()
            case Function.OFF | Function.ALL_UNITS_OFF:
                self.on = False
                self.on_certain = True
            case Function.ALL_LIGHTS_ON if dims:
                self._turned_on()
            case Function.ALL_LIGHTS_OFF if dims:
                # Some modules ignore this one.
                self.on = False
                self.on_certain = False
            case Function.DIM | Function.BRIGHT if dims:
                self._moved(function is Function.BRIGHT, amount, heard)
            case _:
                return
        self.changed()

    def _turned_on(self) -> None:
        if self.profile.kind is Kind.APPLIANCE:
            pass
        elif self.on is False and self.on_certain:
            if self.profile.resumes:
                if self.level is None:
                    self.level, self.level_certain = 1.0, False
            else:
                self.level, self.level_certain = 1.0, True
        # It was, or may have been, on already. "On" can leave a dimmed light
        # as it is or take it to full.
        elif self.on is not True or self.level is None:
            self.level = 1.0
            self.level_certain = False
        elif not self.on_certain or self.level < 1.0:
            self.level_certain = False
        self.on = True
        self.on_certain = True

    def _moved(self, up: bool, amount: float | None, heard: bool) -> None:
        was_off = self.on is not True
        amount_known = amount is not None
        if amount is None:
            amount = 1 / MAX_STEPS
        start = 1.0 if was_off or self.level is None else self.level
        self.level = (
            min(1.0, start + amount) if up else max(1 / MAX_STEPS, start - amount)
        )
        if was_off:
            # Modules differ: full first, back to the last level, or no reaction.
            self.on_certain = self.level_certain = False
        elif heard or not amount_known:
            # Part of it may have been missed.
            self.level_certain = False
        elif amount >= 1.0 and self.on_certain:
            self.level_certain = True
        self.on = True

    def apply_preset(self, preset: int) -> None:
        """Take in a "go to this level" command."""
        if self.profile.kind is not Kind.EXACT:
            return
        self.on = preset > 0
        self.on_certain = True
        if self.on:
            self.level = min(preset, MAX_PRESET) / MAX_PRESET
            self.level_certain = True
        self.changed()


class Tracker:
    """Follows every command on the wiring and applies it to the known modules."""

    def __init__(self) -> None:
        """Start knowing nothing."""
        self.modules: dict[Address, Module] = {}
        self._selected: dict[str, set[int]] = {}
        self._selecting: dict[str, bool] = {}

    def select(self, address: Address) -> None:
        """A unit was selected. The first one after a function starts afresh."""
        if not self._selecting.get(address.house):
            self._selected[address.house] = set()
            self._selecting[address.house] = True
        self._selected[address.house].add(address.unit)

    def selected(self, house: str) -> tuple[Address, ...]:
        """The units that listen to the next command."""
        return tuple(
            Address(house, unit) for unit in sorted(self._selected.get(house, ()))
        )

    def function(
        self,
        house: str,
        function: Function,
        amount: float | None = None,
        *,
        heard: bool = False,
    ) -> tuple[Address, ...]:
        """A function was sent or heard. Returns the units it was for."""
        self._selecting[house] = False
        if function in HOUSE_WIDE:
            for address, module in self.modules.items():
                if address.house == house:
                    module.apply(function, amount, heard)
            return ()
        targets = self.selected(house)
        for address in targets:
            if (target := self.modules.get(address)) is not None:
                target.apply(function, amount, heard)
        return targets

    def preset(self, address: Address, level: int) -> None:
        """A "go to this level" command was sent or heard."""
        self._selecting[address.house] = False
        if (module := self.modules.get(address)) is not None:
            module.apply_preset(level)

    def heard(self, heard: Heard) -> tuple[Address, ...]:
        """Take in something the CM11A heard. Returns the units it was for."""
        if isinstance(heard, HeardAddress):
            self.select(heard.address)
            return ()
        if heard.function is Function.EXTENDED_CODE:
            self._selecting[heard.house] = False
            targets = (
                (Address(heard.house, heard.unit),)
                if heard.unit is not None
                else self.selected(heard.house)
            )
            if heard.command == EXTENDED_PRESET and heard.data is not None:
                for address in targets:
                    # The top two bits are a fade rate.
                    self.preset(address, heard.data & MAX_PRESET)
            return targets
        return self.function(heard.house, heard.function, heard.amount, heard=True)

    def doubt_all(self) -> None:
        """Commands may have been missed, or modules may have lost power."""
        for module in self.modules.values():
            module.doubt()

    def record(self, status: Status) -> None:
        """Take in the CM11A's own record of one house code."""
        if status.after_reset:
            return
        for address, module in self.modules.items():
            if address.house != status.house:
                continue
            on = address.unit in status.on
            if not on and module.on and module.profile.kind is Kind.EXACT:
                # The record may leave out "go to this level" commands, so it
                # can't be trusted to know that this light is on.
                continue
            # "Off" can also mean that it never heard anything about the unit.
            news = on or module.on is not None
            module.report(on)
            module.on_certain = news
            if (
                on
                and not module.level_certain
                and address.unit not in status.dimmed
                and module.profile.kind is Kind.RELATIVE
            ):
                module.level = 1.0
                module.changed()


class Controller:
    """Sends commands and keeps the tracker in step with them."""

    def __init__(
        self,
        tracker: Tracker,
        sender: Sender,
        sleep: Callable[[float], Awaitable[object]] = asyncio.sleep,
    ) -> None:
        """Use a sender that holds the CM11A exclusively."""
        self._tracker = tracker
        self._sender = sender
        self._sleep = sleep

    async def send(
        self,
        house: str,
        function: Function,
        units: Iterable[int] = (),
        steps: int = 0,
    ) -> None:
        """Send one command and note its effect."""
        units = tuple(units)
        try:
            await self._sender.function(house, function, units, steps)
        except Exception:
            self._doubt(house, units, function)
            raise
        for unit in units:
            self._tracker.select(Address(house, unit))
        # Dim and bright are sent as at least one step.
        amount = max(steps, 1) / MAX_STEPS
        self._tracker.function(house, function, amount)

    async def preset(self, address: Address, level: int) -> None:
        """Send "go to this level" and note its effect."""
        try:
            await self._sender.preset(address, level)
        except Exception:
            self._doubt(address.house, (address.unit,), Function.EXTENDED_CODE)
            raise
        self._tracker.preset(address, level)

    def _doubt(self, house: str, units: tuple[int, ...], function: Function) -> None:
        targets = {Address(house, unit) for unit in units}
        if not units:
            targets = set(self._tracker.selected(house))
        for address, module in self._tracker.modules.items():
            if address in targets or (
                function in HOUSE_WIDE and address.house == house
            ):
                module.doubt()

    async def turn_on(self, module: Module) -> None:
        """Turn a module on, without asking for a level."""
        await self.send(module.address.house, Function.ON, (module.address.unit,))

    async def turn_off(self, module: Module) -> None:
        """Turn a module off."""
        await self.send(module.address.house, Function.OFF, (module.address.unit,))

    async def set_level(self, module: Module, level: float) -> None:
        """Bring a light to a level, above 0 up to 1."""
        if module.profile.kind is Kind.EXACT:
            preset = min(MAX_PRESET, max(1, round(level * MAX_PRESET)))
            await self.preset(module.address, preset)
            return
        target = min(MAX_STEPS, max(1, round(level * MAX_STEPS)))
        # Something heard while waiting may change what is known. Take it in.
        await self._sender.settle()
        relevel = module.profile.relevel
        if not module.on_certain and relevel is not Relevel.NEVER:
            await self.turn_off(module)
        if module.on is not True:
            await self._on_at(module, target)
        elif relevel is Relevel.ALWAYS or (
            relevel is Relevel.UNCERTAIN and not module.level_certain
        ):
            await self._relevel(module, target)
        else:
            await self._move(module, target)

    async def _move(self, module: Module, target: int) -> None:
        """Dim or brighten from the tracked level."""
        house, unit = module.address.house, module.address.unit
        steps = target - round((module.level or 1.0) * MAX_STEPS)
        if target == MAX_STEPS:
            steps = MAX_STEPS
        elif target == 1:
            steps = -MAX_STEPS
        if steps > 0:
            await self.send(house, Function.BRIGHT, (unit,), steps)
        elif steps < 0:
            await self.send(house, Function.DIM, (unit,), -steps)

    async def _relevel(self, module: Module, target: int) -> None:
        """Go to an end of the range first, which is the same wherever it starts."""
        house, unit = module.address.house, module.address.unit
        if target == MAX_STEPS:
            await self.send(house, Function.BRIGHT, (unit,), MAX_STEPS)
            return
        await self.send(house, Function.DIM, (unit,), MAX_STEPS)
        if target > 1:
            await self.send(house, Function.BRIGHT, (unit,), target - 1)

    async def _on_at(self, module: Module, target: int) -> None:
        """Turn a light on and stop it at a level."""
        house, unit = module.address.house, module.address.unit
        await self.turn_on(module)
        if target == MAX_STEPS:
            return
        if not module.profile.fades_up or module.profile.fade_time <= 0:
            await self.send(house, Function.DIM, (unit,), MAX_STEPS - target)
            return
        # The first dim step stops the fade, and also dims by one step.
        rate = MAX_STEPS / module.profile.fade_time
        mark = self._sender.activity_mark(house)
        wait = max(0.0, (target + 1) / rate - COMMAND_DELAY)
        if wait:
            await self._sleep(wait)
        await self._sender.settle()
        reached = min(MAX_STEPS, round((wait + COMMAND_DELAY) * rate))
        steps = max(1, reached - target)
        # Selecting the light again would take time, so only do it if a remote
        # was used on this house code in the meantime.
        units = () if self._sender.activity_mark(house) == mark else (unit,)
        await self.send(house, Function.DIM, units, steps)
        module.on = module.on_certain = module.level_certain = True
        module.level = max(1, reached - steps) / MAX_STEPS
        module.changed()
