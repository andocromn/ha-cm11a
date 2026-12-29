"""Keeps one CM11A connected and passes news between it and the entities."""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
import logging
import time
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.const import CONF_PORT
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryNotReady, HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_call_later, async_track_time_interval
from homeassistant.util import dt as dt_util
from homeassistant.util.hass_dict import HassKey
import serialx

from .const import (
    CONF_FADE_TIME,
    CONF_FADES_UP,
    CONF_HOUSE,
    CONF_RELEVEL,
    CONF_RESUMES,
    CONF_TWO_WAY,
    CONF_TYPE,
    CONF_UNIT,
    DEFAULT_FADE_TIME,
    DOMAIN,
    SUBENTRY_LIGHT,
    SUBENTRY_SWITCH,
)
from .x10.codes import Address, Function, Heard, HeardAddress, HeardFunction
from .x10.interface import BAUD_RATE, CM11A, CM11AError, Opener, Reader, Status, Writer
from .x10.modules import Controller, Kind, Module, Profile, Relevel, Tracker

_LOGGER = logging.getLogger(__name__)

type CM11AConfigEntry = ConfigEntry[Hub]

OPEN_TIMEOUT = 15
CHECK_INTERVAL = timedelta(minutes=5)
RECONNECT_DELAYS = (5, 10, 30, 60)
STATUS_REPLY_TIMEOUT = 6
STATUS_AFTER_REMOTE = 3
KEEP_STATES = 60
"""Seconds that what is known stays valid while the integration reloads."""

KEPT: HassKey[dict[str, tuple[float, Tracker]]] = HassKey(f"{DOMAIN}_kept")

CONNECTION_ERRORS = (OSError, TimeoutError, serialx.SerialException, CM11AError)


def serial_opener(port: str) -> Opener:
    """Make a function that opens a port with the CM11A's settings."""

    async def open_port() -> tuple[Reader, Writer]:
        async with asyncio.timeout(OPEN_TIMEOUT):
            return await serialx.open_serial_connection(port, baudrate=BAUD_RATE)

    return open_port


def subentry_address(subentry: ConfigSubentry) -> Address:
    """Get the X10 address a subentry is about."""
    return Address(subentry.data[CONF_HOUSE], int(subentry.data[CONF_UNIT]))


def subentry_profile(subentry: ConfigSubentry) -> Profile | None:
    """Get how a subentry's module behaves, if it is a module."""
    data = subentry.data
    two_way = data.get(CONF_TWO_WAY, False)
    if subentry.subentry_type == SUBENTRY_SWITCH:
        return Profile(Kind.APPLIANCE, two_way=two_way)
    if subentry.subentry_type != SUBENTRY_LIGHT:
        return None
    return Profile(
        Kind(data[CONF_TYPE]),
        resumes=data.get(CONF_RESUMES, False),
        fades_up=data.get(CONF_FADES_UP, False),
        fade_time=data.get(CONF_FADE_TIME, DEFAULT_FADE_TIME),
        relevel=Relevel(data.get(CONF_RELEVEL, Relevel.UNCERTAIN)),
        two_way=two_way,
    )


class Hub:
    """One CM11A and everything it controls."""

    def __init__(self, hass: HomeAssistant, entry: CM11AConfigEntry) -> None:
        """Prepare, without opening anything."""
        self.hass = hass
        self.entry = entry
        self.house: str = entry.data[CONF_HOUSE]
        self.available = False
        self.device_id = ""
        self.status: Status | None = None
        self.counts: Counter[str] = Counter()
        self._cm11a: CM11A | None = None
        self._stopping = False
        self._listeners: list[CALLBACK_TYPE] = []
        self._heard_listeners: list[
            Callable[[tuple[Address, ...], HeardFunction], None]
        ] = []
        self._requests: Counter[Address] = Counter()
        self._status_lock = asyncio.Lock()
        self._status_reply: tuple[Address, asyncio.Future[bool]] | None = None
        self._status_timers: dict[Address, CALLBACK_TYPE] = {}
        self.tracker = self._make_tracker()

    def _make_tracker(self) -> Tracker:
        """Follow the configured modules, keeping what a reload just knew."""
        kept_at, kept = self.hass.data.setdefault(KEPT, {}).pop(
            self.entry.entry_id, (0.0, Tracker())
        )
        tracker = kept if time.monotonic() - kept_at < KEEP_STATES else Tracker()
        old, tracker.modules = tracker.modules, {}
        for subentry in self.entry.subentries.values():
            if (profile := subentry_profile(subentry)) is None:
                continue
            address = subentry_address(subentry)
            module = old.get(address)
            if module is None or module.profile.kind is not profile.kind:
                module = Module(address, profile)
            module.profile = profile
            tracker.modules[address] = module
        return tracker

    # Connecting

    async def start(self) -> None:
        """Connect for the first time."""
        try:
            await self._connect()
        except CONNECTION_ERRORS as err:
            raise ConfigEntryNotReady(
                translation_domain=DOMAIN,
                translation_key="cannot_connect",
                translation_placeholders={"error": str(err) or type(err).__name__},
            ) from err
        self.entry.async_on_unload(
            async_track_time_interval(self.hass, self._check, CHECK_INTERVAL)
        )

    async def _connect(self) -> None:
        cm11a = CM11A(
            serial_opener(self.entry.data[CONF_PORT]),
            house=self.house,
            now=dt_util.now,
            on_heard=self._on_heard,
            on_macro=self._on_macro,
            on_power_cut=self._on_power_cut,
            on_closed=lambda: self._on_closed(cm11a),
        )
        await cm11a.open()
        try:
            self.status = await cm11a.read_status()
        except BaseException:
            await cm11a.close()
            raise
        self._cm11a = cm11a
        self._set_available(True)

    async def sync(self) -> None:
        """Catch up with what happened while nothing was listening."""
        if self._cm11a is None or self.status is None:
            return
        if self.status.house == self.house:
            self.tracker.record(self.status)
        else:
            # Its record is about another house code. Start one for ours.
            try:
                await self._cm11a.watch_house()
                self.status = await self._cm11a.read_status()
            except CM11AError as err:
                _LOGGER.debug("Could not change the watched house code: %s", err)
        for module in self.tracker.modules.values():
            if module.profile.two_way:
                self.entry.async_create_background_task(
                    self.hass, self.ask(module), f"{DOMAIN} status {module.address}"
                )

    async def stop(self) -> None:
        """Disconnect, and keep what is known in case this is a reload."""
        self._stopping = True
        for cancel in self._status_timers.values():
            cancel()
        self._status_timers.clear()
        if self._cm11a is not None:
            await self._cm11a.close()
            self._cm11a = None
        for module in self.tracker.modules.values():
            module.on_change = None
        self.hass.data[KEPT][self.entry.entry_id] = (time.monotonic(), self.tracker)

    async def _check(self, _now: datetime | None = None) -> None:
        """Make sure the CM11A still answers."""
        if (cm11a := self._cm11a) is None:
            return
        try:
            self.status = await cm11a.read_status()
        except CM11AError as err:
            _LOGGER.debug("The CM11A stopped answering: %s", err)
            self._on_closed(cm11a)
            await cm11a.close()

    @callback
    def _on_closed(self, cm11a: CM11A) -> None:
        """A connection was lost. Only the one in use matters."""
        if self._cm11a is not cm11a:
            return
        self._cm11a = None
        if self._stopping:
            return
        if self.available:
            _LOGGER.warning("Lost the connection to the CM11A")
        self._set_available(False)
        self.entry.async_create_background_task(
            self.hass, self._reconnect(), f"{DOMAIN} reconnect"
        )

    async def _reconnect(self) -> None:
        attempt = 0
        while not self._stopping:
            await asyncio.sleep(RECONNECT_DELAYS[min(attempt, 3)])
            attempt += 1
            try:
                await self._connect()
            except (*CONNECTION_ERRORS, HomeAssistantError) as err:
                _LOGGER.debug("Still no connection to the CM11A: %s", err)
                continue
            _LOGGER.warning("Connected to the CM11A again")
            self.counts["reconnects"] += 1
            self.tracker.doubt_all()
            await self.sync()
            return

    @callback
    def _set_available(self, available: bool) -> None:
        self.available = available
        for listener in list(self._listeners):
            listener()

    @callback
    def listen(self, listener: CALLBACK_TYPE) -> CALLBACK_TYPE:
        """Call this when the CM11A comes or goes."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    @callback
    def listen_heard(
        self, listener: Callable[[tuple[Address, ...], HeardFunction], None]
    ) -> CALLBACK_TYPE:
        """Call this for every command heard."""
        self._heard_listeners.append(listener)
        return lambda: self._heard_listeners.remove(listener)

    # Hearing

    @callback
    def _on_heard(self, heard: Heard) -> None:
        self.counts["heard"] += 1
        targets = self.tracker.heard(heard)
        if isinstance(heard, HeardAddress):
            return
        if heard.function in (Function.STATUS_ON, Function.STATUS_OFF):
            self._on_status(heard, targets)
            return
        for listener in list(self._heard_listeners):
            listener(targets, heard)
        for address in targets:
            module = self.tracker.modules.get(address)
            if module is not None and module.profile.two_way:
                self._ask_soon(module)

    @callback
    def _on_status(self, heard: HeardFunction, targets: tuple[Address, ...]) -> None:
        """A two-way module said whether it is on."""
        on = heard.function is Function.STATUS_ON
        if self._status_reply is not None:
            address, reply = self._status_reply
            if address.house == heard.house and not reply.done():
                reply.set_result(on)
                targets = (address,)
        if len(targets) != 1:
            return
        module = self.tracker.modules.get(targets[0])
        if module is not None and module.profile.two_way:
            module.report(on)

    @callback
    def _on_macro(self, location: int) -> None:
        """A timer or macro stored in the CM11A ran by itself."""
        self.counts["stored_macros"] += 1
        _LOGGER.warning("The CM11A ran a stored timer or macro (at %#05x)", location)
        # It may have switched anything.
        self.tracker.doubt_all()
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            f"stored_macro_{self.entry.entry_id}",
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="stored_macro",
        )

    @callback
    def _on_power_cut(self) -> None:
        self.counts["power_cuts"] += 1
        self.tracker.doubt_all()

    # Two-way modules

    @callback
    def _ask_soon(self, module: Module) -> None:
        """Ask once a remote has been quiet for a moment."""
        if (cancel := self._status_timers.pop(module.address, None)) is not None:
            cancel()

        async def ask(_now: datetime) -> None:
            self._status_timers.pop(module.address, None)
            await self.ask(module)

        self._status_timers[module.address] = async_call_later(
            self.hass, STATUS_AFTER_REMOTE, ask
        )

    async def ask(self, module: Module) -> bool | None:
        """Ask a two-way module whether it is on."""
        address = module.address
        async with self._status_lock:
            reply: asyncio.Future[bool] = self.hass.loop.create_future()
            self._status_reply = (address, reply)
            try:
                await self.command(
                    lambda controller: controller.send(
                        address.house, Function.STATUS_REQUEST, (address.unit,)
                    )
                )
                async with asyncio.timeout(STATUS_REPLY_TIMEOUT):
                    return await reply
            except HomeAssistantError, TimeoutError:
                self.counts["unanswered_status_requests"] += 1
                _LOGGER.debug("%s did not report its status", address)
                return None
            finally:
                self._status_reply = None

    # Sending

    async def command(self, action: Callable[[Controller], Awaitable[Any]]) -> None:
        """Run commands with the CM11A to themselves."""
        if (cm11a := self._cm11a) is None:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="not_connected"
            )
        try:
            async with cm11a.exclusive() as sender:
                await action(Controller(self.tracker, sender))
        except CM11AError as err:
            self.counts["failed_commands"] += 1
            self.entry.async_create_background_task(
                self.hass, self._check(), f"{DOMAIN} check"
            )
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="send_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        self.counts["commands"] += 1

    async def module_command(
        self, module: Module, action: Callable[[Controller], Awaitable[Any]]
    ) -> None:
        """Run commands for one module, unless a newer request replaces them.

        X10 is slow, so dragging a brightness slider asks faster than it can
        send. Only the last request matters.
        """
        self._requests[module.address] += 1
        request = self._requests[module.address]

        async def newest(controller: Controller) -> None:
            if self._requests[module.address] == request:
                await action(controller)

        await self.command(newest)

    @property
    def retries(self) -> int:
        """How often the current connection had to send something again."""
        return self._cm11a.retries if self._cm11a is not None else 0


if TYPE_CHECKING:
    # The serialx streams must fit what the protocol code expects.
    _opener: Opener = serial_opener("")
