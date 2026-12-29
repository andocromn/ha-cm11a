"""Talks to a CM11A over a serial connection.

Written from the CM11A protocol document (http://www.heyu.org/docs/protocol.txt).
Nothing here writes the CM11A's stored timers and macros.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
import logging
from typing import Protocol

from .codes import (
    CODE_TO_HOUSE,
    EXTENDED_PRESET,
    HOUSE_TO_CODE,
    UNIT_TO_CODE,
    UNITS,
    Address,
    Function,
    Heard,
    HeardAddress,
    HeardFunction,
    address_frame,
    checksum,
    extended_frame,
    function_frame,
    parse_heard,
)

_LOGGER = logging.getLogger(__name__)

BAUD_RATE = 4800

POLL_HEARD = 0x5A
POLL_POWER_FAIL = 0xA5
MACRO_RAN = 0x5B
ANSWER_HEARD = 0xC3
SET_CLOCK = 0x9B
STATUS_REQUEST = 0x8B
CONFIRM = 0x00
READY = 0x55

_POLLS = (POLL_HEARD, POLL_POWER_FAIL)

STATUS_LENGTH = 14
MAX_UPLOAD = 9
SEND_ATTEMPTS = 5


class CM11AError(Exception):
    """The CM11A could not be reached or did not behave."""


class NotSentError(CM11AError):
    """A command was certainly not sent."""


class MaybeSentError(CM11AError):
    """A command may or may not have been sent."""


class Reader(Protocol):
    """The part of a stream reader used here."""

    async def read(self, n: int) -> bytes:
        """Read up to n bytes; empty means the connection closed."""


class Writer(Protocol):
    """The part of a stream writer used here."""

    def write(self, data: bytes) -> object:
        """Write bytes."""

    async def drain(self) -> None:
        """Wait until written."""

    def close(self) -> None:
        """Close the connection."""


type Opener = Callable[[], Awaitable[tuple[Reader, Writer]]]


@dataclass(frozen=True, slots=True)
class Timing:
    """How long to wait, in seconds."""

    checksum: float = 2.0
    ready: float = 5.0
    per_step: float = 0.3
    upload: float = 1.5
    crossed: float = 0.5
    clock: float = 1.5
    status: float = 2.0


@dataclass(frozen=True, slots=True)
class Status:
    """What the CM11A remembers about itself and one house code."""

    battery_minutes: int
    house: str
    firmware: int
    on: frozenset[int]
    dimmed: frozenset[int]

    @property
    def after_reset(self) -> bool:
        """Whether the CM11A lost power with no batteries, so remembers nothing."""
        return self.battery_minutes == 0xFFFF


def clock_frame(now: datetime, house: str) -> bytes:
    """Bytes that set the clock and the house code to watch.

    The last byte's low bits would clear the CM11A's record of module states,
    its battery timer or its timers. They stay 0.
    """
    second = min(now.second, 59)
    while True:
        day = now.timetuple().tm_yday - 1
        weekday = 0x40 >> (now.weekday() + 1) % 7
        frame = bytes(
            (
                SET_CLOCK,
                second,
                now.hour % 2 * 60 + now.minute,
                now.hour // 2,
                day & 0xFF,
                (day >> 8) << 7 | weekday,
                HOUSE_TO_CODE[house] << 4,
            )
        )
        # Avoid a checksum that looks like a request from the CM11A.
        if not {checksum(frame), checksum(frame[1:])} & {*_POLLS, READY}:
            return frame
        second = second + 1 if second < 59 else 0


def parse_status(data: bytes) -> Status | None:
    """Read a status reply, or None if it can't be one."""
    if (
        len(data) != STATUS_LENGTH
        or data[2] > 59
        or data[3] > 119
        or data[4] > 11
        or (data[6] & 0x7F).bit_count() > 1
    ):
        return None

    def units(low: int, high: int) -> frozenset[int]:
        bits = high << 8 | low
        return frozenset(unit for unit in UNITS if bits >> UNIT_TO_CODE[unit] & 1)

    return Status(
        battery_minutes=data[1] << 8 | data[0],
        house=CODE_TO_HOUSE[data[7] >> 4],
        firmware=data[7] & 0x0F,
        on=units(data[10], data[11]),
        dimmed=units(data[12], data[13]),
    )


class CM11A:
    """One CM11A, from opening its port until it closes."""

    def __init__(
        self,
        opener: Opener,
        *,
        house: str = "A",
        now: Callable[[], datetime] = datetime.now,
        timing: Timing | None = None,
        on_heard: Callable[[Heard], None] | None = None,
        on_macro: Callable[[int], None] | None = None,
        on_power_cut: Callable[[], None] | None = None,
        on_closed: Callable[[], None] | None = None,
    ) -> None:
        """Prepare a connection. Nothing is opened yet."""
        self._opener = opener
        self._house = house
        self._now = now
        self._timing = timing or Timing()
        self._on_heard = on_heard
        self._on_macro = on_macro
        self._on_power_cut = on_power_cut
        self._on_closed = on_closed
        self._writer: Writer | None = None
        self._received = bytearray()
        self._arrived = asyncio.Event()
        self._lock = asyncio.Lock()
        self._tasks: list[asyncio.Task[None]] = []
        self._closed = True
        self._house_activity: dict[str, int] = {}
        self.power_failures = 0
        self.retries = 0

    @property
    def connected(self) -> bool:
        """Whether the port is open."""
        return not self._closed

    async def open(self) -> None:
        """Open the port and start listening."""
        reader, self._writer = await self._opener()
        self._closed = False
        self._received.clear()
        self._tasks = [
            asyncio.create_task(self._pump(reader)),
            asyncio.create_task(self._listen()),
        ]

    async def close(self) -> None:
        """Close the port."""
        tasks, self._tasks = self._tasks, []
        self._shut()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def _shut(self) -> None:
        self._closed = True
        self._arrived.set()
        if self._writer is not None:
            self._writer.close()
            self._writer = None

    async def _pump(self, reader: Reader) -> None:
        """Move bytes from the port to the buffer."""
        try:
            while data := await reader.read(64):
                self._received += data
                self._arrived.set()
        except Exception as err:
            _LOGGER.debug("The port failed: %s", err)
        if not self._closed:
            self._shut()
            if self._on_closed is not None:
                self._on_closed()

    async def _listen(self) -> None:
        """Answer the CM11A when nothing is being sent."""
        while not self._closed:
            await self._arrived.wait()
            async with self._lock:
                try:
                    await self._answer_pending()
                except NotSentError:
                    return

    def _check_open(self) -> None:
        if self._closed:
            raise NotSentError("The CM11A is not connected")

    async def _write(self, data: bytes) -> None:
        self._check_open()
        assert self._writer is not None
        try:
            self._writer.write(data)
            await self._writer.drain()
        except Exception as err:
            raise NotSentError(f"Writing to the CM11A failed: {err}") from err

    async def _read(self, timeout: float) -> int | None:
        """Take one byte, or None if none came in time."""
        if not self._received:
            self._arrived.clear()
            if self._closed:
                self._arrived.set()
                return None
            try:
                async with asyncio.timeout(timeout):
                    await self._arrived.wait()
            except TimeoutError:
                return None
            if not self._received:
                return None
        byte = self._received.pop(0)
        if not self._received and not self._closed:
            self._arrived.clear()
        return byte

    async def _answer_pending(self) -> None:
        """Deal with everything the CM11A has said so far."""
        while self._received:
            byte = await self._read(0)
            if byte is not None:
                await self._answer(byte)
        if not self._closed:
            self._arrived.clear()
        self._check_open()

    async def _answer(self, byte: int) -> None:
        """Deal with a byte that isn't a reply to anything sent."""
        if byte == POLL_HEARD:
            await self._take_heard()
        elif byte == POLL_POWER_FAIL:
            self.power_failures += 1
            _LOGGER.info("The CM11A lost power and asked for the time")
            await self._set_clock()
            if self._on_power_cut is not None:
                self._on_power_cut()
        elif byte == MACRO_RAN:
            high = await self._read(self._timing.upload)
            low = await self._read(self._timing.upload)
            if high is not None and low is not None and self._on_macro is not None:
                self._on_macro((high & 0x03) << 8 | low)
        else:
            _LOGGER.debug("Ignored an unexpected byte: %#04x", byte)

    async def _take_heard(self) -> None:
        """Collect what the CM11A heard on the wiring."""
        for _ in range(SEND_ATTEMPTS):
            await self._write(bytes((ANSWER_HEARD,)))
            size = await self._read(self._timing.upload)
            if size == POLL_HEARD:
                # It asked again. Either that crossed with the answer, and the
                # upload follows at once, or the answer was lost.
                size = await self._read(self._timing.crossed)
            if size not in (None, POLL_HEARD):
                break
        if size is None or size == POLL_HEARD:
            return
        if not 1 <= size <= MAX_UPLOAD:
            _LOGGER.debug("Ignored an upload with an impossible size: %d", size)
            return
        data = bytearray()
        while len(data) < size:
            byte = await self._read(self._timing.upload)
            if byte is None:
                _LOGGER.debug("An upload was cut short")
                break
            data.append(byte)
        if len(data) < 2:
            return
        for heard in parse_heard(data[0], bytes(data[1:])):
            house = (
                heard.address.house if isinstance(heard, HeardAddress) else heard.house
            )
            self._house_activity[house] = self._house_activity.get(house, 0) + 1
            if self._on_heard is not None:
                self._on_heard(heard)

    async def _set_clock(self) -> None:
        """Set the clock, which the CM11A insists on after a power cut."""
        frame = clock_frame(self._now(), self._house)
        await self._write(frame)
        # The document doesn't show a reply. Confirm a checksum if one comes.
        reply = await self._read(self._timing.clock)
        while reply == POLL_POWER_FAIL:
            reply = await self._read(self._timing.clock)
        if reply is None:
            return
        if reply in (checksum(frame), checksum(frame[1:])):
            await self._write(bytes((CONFIRM,)))
            reply = await self._read(self._timing.clock)
            if reply is None or reply == READY:
                return
        await self._answer(reply)

    async def _send_frame(self, frame: bytes) -> None:
        """Send one frame and wait until it is on the wiring."""
        expected = checksum(frame)
        steps = frame[0] >> 3
        for attempt in range(SEND_ATTEMPTS):
            if attempt:
                self.retries += 1
            await self._answer_pending()
            await self._write(frame)
            reply = await self._read(self._timing.checksum)
            if reply is None:
                self._check_open()
                continue
            if reply != expected:
                # A request from the CM11A crossed with the frame, or the frame
                # was garbled. Either way nothing was sent.
                if reply in (*_POLLS, MACRO_RAN):
                    await self._answer(reply)
                continue
            try:
                await self._write(bytes((CONFIRM,)))
            except NotSentError as err:
                raise MaybeSentError(str(err)) from err
            reply = await self._read(self._timing.ready + steps * self._timing.per_step)
            if reply == READY:
                return
            if reply is not None and reply == expected and expected in _POLLS:
                # The "checksum" was really a request, and here it is again.
                await self._answer(reply)
                continue
            if reply is not None:
                self._received.insert(0, reply)
                self._arrived.set()
            raise MaybeSentError("The CM11A did not confirm that it sent a command")
        raise NotSentError("The CM11A did not accept a command")

    @asynccontextmanager
    async def exclusive(self) -> AsyncIterator[Sender]:
        """Keep other commands out until a series of commands is done."""
        async with self._lock:
            self._check_open()
            yield Sender(self)

    async def read_status(self) -> Status:
        """Read what the CM11A remembers."""
        async with self._lock:
            for _ in range(SEND_ATTEMPTS):
                await self._answer_pending()
                await self._write(bytes((STATUS_REQUEST,)))
                data = bytearray()
                # A request may arrive just before the reply, making it longer.
                while len(data) <= STATUS_LENGTH:
                    byte = await self._read(self._timing.status)
                    if byte is None:
                        break
                    data.append(byte)
                    for reply in (data, data[1:] if data[0] in _POLLS else b""):
                        if (status := parse_status(bytes(reply))) is not None:
                            return status
                    if len(data) == 2 and data[0] == data[1] and data[0] in _POLLS:
                        break  # it is asking for something instead of replying
                self._check_open()
                if data and data[0] in _POLLS and len(set(data)) == 1:
                    await self._answer(data[0])
            raise CM11AError("The CM11A did not report its status")

    async def watch_house(self) -> None:
        """Make the CM11A keep its record for this house code. Sets its clock."""
        async with self._lock:
            await self._answer_pending()
            await self._set_clock()


class Sender:
    """Sends commands while holding the CM11A exclusively."""

    def __init__(self, cm11a: CM11A) -> None:
        """Remember the CM11A."""
        self._cm11a = cm11a

    async def function(
        self,
        house: str,
        function: Function,
        units: tuple[int, ...] = (),
        steps: int = 0,
    ) -> None:
        """Select the units, if any, then send a function to them."""
        frame = function_frame(house, function, steps)
        for _ in range(SEND_ATTEMPTS):
            # Something else on this house code between the selection and the
            # function changes which units listen, so select again.
            before = self._activity(house)
            for unit in units:
                await self._cm11a._send_frame(address_frame(Address(house, unit)))
            await self._cm11a._answer_pending()
            if not units or self._activity(house) == before:
                break
        await self._cm11a._send_frame(frame)

    async def preset(self, address: Address, level: int) -> None:
        """Tell a module that accepts it to go to a level, 0 to 63."""
        await self._cm11a._send_frame(extended_frame(address, level, EXTENDED_PRESET))

    def _activity(self, house: str) -> int:
        return self._cm11a._house_activity.get(house, 0)

    def activity_mark(self, house: str) -> int:
        """A number that changes when something is heard on a house code."""
        return self._activity(house)

    async def settle(self) -> None:
        """Collect anything heard so far."""
        await self._cm11a._answer_pending()


async def probe(opener: Opener, timeout: float = 4.0) -> bool:
    """Check that a CM11A is on a port, without changing anything on it."""
    reader, writer = await opener()
    try:
        writer.write(bytes((STATUS_REQUEST,)))
        await writer.drain()
        data = bytearray()
        try:
            async with asyncio.timeout(timeout):
                while chunk := await reader.read(64):
                    data += chunk
                    if any(
                        parse_status(bytes(data[i : i + STATUS_LENGTH])) is not None
                        for i in range(len(data) - STATUS_LENGTH + 1)
                    ):
                        return True
        except TimeoutError:
            pass
        # A CM11A that lost power says only this until its clock is set.
        return bool(data) and set(data) <= set(_POLLS)
    finally:
        writer.close()


__all__ = [
    "BAUD_RATE",
    "CM11A",
    "CM11AError",
    "HeardFunction",
    "MaybeSentError",
    "NotSentError",
    "Opener",
    "Sender",
    "Status",
    "Timing",
    "probe",
]
