"""A simulated CM11A, the wiring it is plugged into, and X10 modules on it.

Behaves as the CM11A protocol document and Heyu's notes on X10 modules describe.
Where a real CM11A turns out to differ, correct it here first.
"""

from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass, field

from custom_components.cm11a.x10.codes import (
    CODE_TO_HOUSE,
    CODE_TO_UNIT,
    EXTENDED_PRESET,
    HOUSE_TO_CODE,
    MAX_STEPS,
    UNIT_TO_CODE,
    Address,
    Function,
)

FRAME = 0.42
"""Seconds one address or function takes on 60 Hz wiring."""
DIM_STEP = 0.19
EXTENDED = 1.1


@dataclass
class SimModule:
    """The real state of a module, which nothing else can see."""

    address: Address
    kind: str = "relative"  # relative, exact, appliance
    fade_time: float = 0.0  # 0 jumps to full
    resumes: bool = False
    ignores_dim_when_off: bool = False
    two_way: bool = False
    level: float = 0.0
    last: float = 1.0
    selected: bool = False
    commands: list[str] = field(default_factory=list)
    _fade_from: float | None = None

    def now(self) -> float:
        return asyncio.get_running_loop().time()

    @property
    def current(self) -> float:
        """The level right now, partway through a fade or not."""
        if self._fade_from is not None:
            self.level = min(1.0, (self.now() - self._fade_from) / self.fade_time)
            if self.level >= 1.0:
                self._fade_from = None
        return self.level

    @property
    def on(self) -> bool:
        return self.current > 0 or self._fade_from is not None

    def _off(self) -> None:
        if self.current > 0:
            self.last = self.current
        self._fade_from = None
        self.level = 0.0

    def _on(self) -> None:
        if self.on:
            return
        if self.resumes:
            self.level = self.last
        elif self.fade_time and self.kind != "appliance":
            self._fade_from = self.now()
        else:
            self.level = 1.0

    def receive(self, function: Function, amount: float) -> None:
        self.commands.append(function.name)
        lamp = self.kind != "appliance"
        if function is Function.ON or (function is Function.ALL_LIGHTS_ON and lamp):
            self._on()
        elif function in (Function.OFF, Function.ALL_UNITS_OFF):
            self._off()
        elif function in (Function.DIM, Function.BRIGHT) and lamp:
            if not self.on:
                if self.ignores_dim_when_off:
                    return
                self.level = self.last if self.kind == "exact" else 1.0
            current = self.current
            self._fade_from = None
            if function is Function.DIM:
                self.level = max(1 / MAX_STEPS, current - amount)
            else:
                self.level = min(1.0, current + amount)

    def preset(self, level: int) -> None:
        if self.kind != "exact":
            return
        self.commands.append(f"PRESET {level}")
        if level == 0:
            self._off()
        else:
            self._fade_from = None
            self.level = level / 63


class Wiring:
    """Carries commands to every module, and to the CM11A."""

    def __init__(self) -> None:
        self.modules: dict[Address, SimModule] = {}
        self._after_function: dict[str, bool] = {}
        self.log: list[str] = []

    def add(self, address: str, **options) -> SimModule:
        parsed = Address.parse(address)
        module = SimModule(parsed, **options)
        self.modules[parsed] = module
        return module

    def select(self, address: Address) -> None:
        self.log.append(str(address))
        if self._after_function.get(address.house, True):
            for module in self.modules.values():
                if module.address.house == address.house:
                    module.selected = False
            self._after_function[address.house] = False
        if address in self.modules:
            self.modules[address].selected = True

    def function(self, house: str, function: Function, amount: float = 0.0) -> None:
        self.log.append(f"{house} {function.name}")
        self._after_function[house] = True
        house_wide = function in (
            Function.ALL_UNITS_OFF,
            Function.ALL_LIGHTS_ON,
            Function.ALL_LIGHTS_OFF,
        )
        for module in self.modules.values():
            if module.address.house == house and (house_wide or module.selected):
                module.receive(function, amount)

    def preset(self, address: Address, level: int) -> None:
        self.log.append(f"{address} PRESET {level}")
        self._after_function[address.house] = True
        if address in self.modules:
            self.modules[address].preset(level)


class SimWriter:
    """The PC's end of the cable, for sending."""

    def __init__(self, sim: SimCM11A) -> None:
        self._sim = sim

    def write(self, data: bytes) -> None:
        if self._sim.unplugged:
            raise OSError("unplugged")
        self._sim.written += data
        for byte in data:
            self._sim.inbox.put_nowait(byte)

    async def drain(self) -> None:
        return

    def close(self) -> None:
        self._sim.disconnect()


class SimCM11A:
    """The CM11A itself."""

    def __init__(self, wiring: Wiring | None = None, *, speed: float = 1.0) -> None:
        """Speed 0 makes the wiring instant."""
        self.wiring = wiring or Wiring()
        self.speed = speed
        self.inbox: asyncio.Queue[int] = asyncio.Queue()
        self.reader: asyncio.StreamReader | None = None
        self.written = bytearray()
        self.buffer: deque[bytes] = deque()
        self.needs_clock = False
        self.unplugged = False
        self.silent = False
        self.corrupt_checksums = 0
        self.lose_ready = 0
        self.poll_before_checksum = 0
        self.clock: bytes | None = None
        self.clock_replies = True
        self.memory_writes = 0
        self.battery = 5
        self.house = "A"
        self.on: set[int] = set()
        self.dimmed: set[int] = set()
        self._record_selected: set[int] = set()
        self._record_after_function = True
        self.transmissions = 0
        self.on_transmit = None
        self._task: asyncio.Task | None = None
        self._deliver = lambda data: None
        self.opens = 0

    # The PC's side

    async def open(self):
        """Connect, like opening the port."""
        if self.unplugged:
            raise OSError("no such port")
        self.opens += 1
        self.inbox = asyncio.Queue()
        self.reader = asyncio.StreamReader()
        self._deliver = self.reader.feed_data
        self._task = asyncio.create_task(self.run())
        return self.reader, SimWriter(self)

    def disconnect(self) -> None:
        if self._task is not None:
            self._task.cancel()
            self._task = None
        if self.reader is not None and not self.reader.at_eof():
            self.reader.feed_eof()

    def unplug(self) -> None:
        self.unplugged = True
        self.disconnect()

    def say(self, *data: int) -> None:
        if not self.silent:
            self._deliver(bytes(data))

    # What happens on the wiring

    def remote_select(self, address: str, heard: bool = True) -> None:
        """Someone picks a unit on a remote."""
        parsed = Address.parse(address)
        self.wiring.select(parsed)
        if heard:
            self._hear(0, bytes((parsed.code,)))
            self._note_select(parsed)

    def remote(
        self,
        house: str,
        function: Function,
        amount: float = 0.0,
        heard: float | bool = True,
    ) -> None:
        """Someone presses a function on a remote.

        For a dim, `heard` can be the smaller amount that the CM11A noticed.
        """
        self.wiring.function(house, function, amount)
        if heard is False:
            return
        data = bytes((HOUSE_TO_CODE[house] << 4 | function,))
        if function in (Function.DIM, Function.BRIGHT):
            noticed = amount if heard is True else heard
            data += bytes((min(210, round(noticed * 210)),))
        self._hear(1, data)
        self._note_function(house, function)

    def press(self, address: str, function: Function, amount: float = 0.0, heard=True):
        """A whole press: the unit, then the function."""
        self.remote_select(address, heard is not False)
        self.remote(Address.parse(address).house, function, amount, heard)

    def run_macro(self, location: int) -> None:
        self.say(0x5B, 0x80 | location >> 8, location & 0xFF)

    def _hear(self, mask: int, data: bytes) -> None:
        """Add to the upload buffer, joining an upload that has room."""
        if self.buffer and len(self.buffer[-1]) - 1 + len(data) <= 8:
            last = self.buffer.pop()
            shift = len(last) - 1
            self.buffer.append(bytes((last[0] | mask << shift,)) + last[1:] + data)
        else:
            self.buffer.append(bytes((mask,)) + data)
        self.inbox.put_nowait(-1)

    # Its record of one house code

    def _note_select(self, address: Address) -> None:
        if address.house != self.house:
            return
        if self._record_after_function:
            self._record_selected = set()
            self._record_after_function = False
        self._record_selected.add(address.unit)

    def _note_function(self, house: str, function: Function) -> None:
        if house != self.house:
            return
        self._record_after_function = True
        if function is Function.ON:
            self.on |= self._record_selected
            self.dimmed -= self._record_selected
        elif function is Function.OFF:
            self.on -= self._record_selected
        elif function is Function.DIM:
            self.on |= self._record_selected
            self.dimmed |= self._record_selected
        elif function is Function.ALL_UNITS_OFF:
            self.on = set()

    def _status(self) -> bytes:
        def bits(units: set[int]) -> bytes:
            return sum(1 << UNIT_TO_CODE[unit] for unit in units).to_bytes(2, "little")

        return (
            self.battery.to_bytes(2, "little")
            + bytes((10, 20, 5, 100, 0x20, HOUSE_TO_CODE[self.house] << 4 | 8))
            + bits(self._record_selected)
            + bits(self.on)
            + bits(self.dimmed)
        )

    # Its side of the cable

    async def _byte(self, timeout: float | None = None) -> int | None:
        try:
            async with asyncio.timeout(timeout):
                while (byte := await self.inbox.get()) < 0:
                    pass
                return byte
        except TimeoutError:
            return None

    async def run(self) -> None:
        """Wait for bytes, asking for attention once a second when needed."""
        loop = asyncio.get_running_loop()
        next_ask = 0.0
        while True:
            waiting = self.needs_clock or bool(self.buffer)
            if waiting and loop.time() >= next_ask:
                self.say(0xA5 if self.needs_clock else 0x5A)
                next_ask = loop.time() + 1.0
            try:
                async with asyncio.timeout_at(next_ask if waiting else None):
                    byte = await self.inbox.get()
            except TimeoutError:
                continue
            if byte < 0:
                continue
            if self.needs_clock and byte != 0x9B:
                await self._ignore_rest()
                continue
            if self.buffer and byte != 0xC3:
                await self._ignore_rest()
                continue
            await self._handle(byte)

    async def _ignore_rest(self) -> None:
        """Drop the rest of whatever is being sent."""
        while not self.inbox.empty():
            self.inbox.get_nowait()
        await asyncio.sleep(0.05)

    async def _handle(self, byte: int) -> None:
        if byte == 0xC3:
            if self.buffer:
                data = self.buffer.popleft()
                self.say(len(data), *data)
        elif byte == 0x8B:
            self.say(*self._status())
        elif byte == 0x9B:
            rest = [await self._byte(1.0) for _ in range(6)]
            if None in rest:
                return
            self.clock = bytes(rest)
            self.needs_clock = False
            house = CODE_TO_HOUSE[rest[5] >> 4]
            if rest[5] & 1 or house != self.house:
                self.on, self.dimmed = set(), set()
            self.house = house
            if self.clock_replies:
                self.say(sum(rest) & 0xFF)
                if await self._byte(2.0) == 0:
                    self.say(0x55)
        elif byte in (0xFB, 0xEB, 0xDB):
            self.memory_writes += 1
        elif byte & 0x04:
            await self._transmit(byte)

    async def _transmit(self, header: int) -> None:
        length = 4 if header == 0x07 else 1
        rest = [await self._byte(1.0) for _ in range(length)]
        if None in rest:
            return
        frame = bytes((header, *rest))
        if self.poll_before_checksum:
            # It heard something just as the PC started sending.
            self.poll_before_checksum -= 1
            self.remote_select("P16")
            return
        total = sum(frame) & 0xFF
        if self.corrupt_checksums:
            self.corrupt_checksums -= 1
            total ^= 0x10
        self.say(total)
        reply = await self._byte(2.0)
        if reply != 0:
            if reply is not None:  # the PC is trying again
                await self._handle(reply)
            return
        self.transmissions += 1
        await self._on_wire(frame)
        if self.on_transmit is not None:
            self.on_transmit(frame)
        if self.lose_ready:
            self.lose_ready -= 1
            return
        self.say(0x55)

    async def _on_wire(self, frame: bytes) -> None:
        house = CODE_TO_HOUSE[frame[1] >> 4]
        code = frame[1] & 0x0F
        if frame[0] == 0x07:
            await asyncio.sleep(EXTENDED * self.speed)
            if frame[4] == EXTENDED_PRESET:
                self.wiring.preset(Address(house, CODE_TO_UNIT[frame[2]]), frame[3])
        elif not frame[0] & 0x02:
            await asyncio.sleep(FRAME * self.speed)
            address = Address(house, CODE_TO_UNIT[code])
            self.wiring.select(address)
            self._note_select(address)
        else:
            function = Function(code)
            steps = max(1, frame[0] >> 3)
            await asyncio.sleep(FRAME * self.speed)
            dims = function in (Function.DIM, Function.BRIGHT)
            self.wiring.function(house, function, steps / MAX_STEPS if dims else 0.0)
            self._note_function(house, function)
            if dims:
                await asyncio.sleep(DIM_STEP * (steps - 1) * self.speed)
            if function is Function.STATUS_REQUEST:
                self._reply_status(house)

    def _reply_status(self, house: str) -> None:
        for module in self.wiring.modules.values():
            if module.two_way and module.selected and module.address.house == house:
                reply = Function.STATUS_ON if module.on else Function.STATUS_OFF
                self._hear(1, bytes((HOUSE_TO_CODE[house] << 4 | reply,)))
