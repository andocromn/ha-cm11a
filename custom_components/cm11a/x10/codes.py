"""X10 addresses and commands, and the bytes the CM11A uses for them."""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum
import re
from typing import Self

# House codes A to P and units 1 to 16 share one table: the position is the
# house or unit, the value is its code on the wire.
_CODES = (6, 14, 2, 10, 1, 9, 5, 13, 7, 15, 3, 11, 0, 8, 4, 12)

HOUSES = "ABCDEFGHIJKLMNOP"
UNITS = range(1, 17)

HOUSE_TO_CODE = dict(zip(HOUSES, _CODES, strict=True))
CODE_TO_HOUSE = {code: house for house, code in HOUSE_TO_CODE.items()}
UNIT_TO_CODE = dict(zip(UNITS, _CODES, strict=True))
CODE_TO_UNIT = {code: unit for unit, code in UNIT_TO_CODE.items()}

MAX_STEPS = 22
"""Dim steps the CM11A sends for a module's whole range."""

HEARD_FULL_RANGE = 210
"""What the CM11A reports for a heard dim that covers the whole range."""

MAX_PRESET = 63
"""Highest level of the extended "go to this level" command."""

EXTENDED_PRESET = 0x31
"""Extended command: go to a level."""

HEADER_ADDRESS = 0x04
HEADER_FUNCTION = 0x06
HEADER_EXTENDED = 0x07


class Function(IntEnum):
    """X10 functions."""

    ALL_UNITS_OFF = 0x0
    ALL_LIGHTS_ON = 0x1
    ON = 0x2
    OFF = 0x3
    DIM = 0x4
    BRIGHT = 0x5
    ALL_LIGHTS_OFF = 0x6
    EXTENDED_CODE = 0x7
    HAIL_REQUEST = 0x8
    HAIL_ACKNOWLEDGE = 0x9
    PRESET_DIM_1 = 0xA
    PRESET_DIM_2 = 0xB
    EXTENDED_DATA = 0xC
    STATUS_ON = 0xD
    STATUS_OFF = 0xE
    STATUS_REQUEST = 0xF


HOUSE_WIDE = frozenset(
    {
        Function.ALL_UNITS_OFF,
        Function.ALL_LIGHTS_ON,
        Function.ALL_LIGHTS_OFF,
        Function.HAIL_REQUEST,
        Function.HAIL_ACKNOWLEDGE,
    }
)
"""Functions that act on a whole house code, not on the selected units."""


@dataclass(frozen=True, slots=True, order=True)
class Address:
    """One X10 address, such as A1."""

    house: str
    unit: int

    def __post_init__(self) -> None:
        """Reject addresses that don't exist."""
        if self.house not in HOUSE_TO_CODE or self.unit not in UNIT_TO_CODE:
            raise ValueError(f"Not an X10 address: {self.house}{self.unit}")

    @classmethod
    def parse(cls, text: str) -> Self:
        """Read an address written like "A1"."""
        match = re.fullmatch(r"([A-Pa-p])(\d{1,2})", text.strip())
        if match is None:
            raise ValueError(f"Not an X10 address: {text}")
        return cls(match[1].upper(), int(match[2]))

    @property
    def code(self) -> int:
        """The address byte."""
        return HOUSE_TO_CODE[self.house] << 4 | UNIT_TO_CODE[self.unit]

    def __str__(self) -> str:
        """Write the address like "A1"."""
        return f"{self.house}{self.unit}"


def address_frame(address: Address) -> bytes:
    """Bytes that select a unit."""
    return bytes((HEADER_ADDRESS, address.code))


def function_frame(house: str, function: Function, steps: int = 0) -> bytes:
    """Bytes that send a function to the selected units of a house code."""
    if not 0 <= steps <= MAX_STEPS:
        raise ValueError(f"Dim steps must be 0 to {MAX_STEPS}, not {steps}")
    return bytes((steps << 3 | HEADER_FUNCTION, HOUSE_TO_CODE[house] << 4 | function))


def extended_frame(address: Address, data: int, command: int) -> bytes:
    """Bytes that send an extended command to one unit."""
    if not 0 <= data <= 0xFF or not 0 <= command <= 0xFF:
        raise ValueError("Extended data and command must each fit in a byte")
    return bytes(
        (
            HEADER_EXTENDED,
            HOUSE_TO_CODE[address.house] << 4 | Function.EXTENDED_CODE,
            UNIT_TO_CODE[address.unit],
            data,
            command,
        )
    )


def checksum(frame: bytes) -> int:
    """The checksum the CM11A answers a frame with."""
    return sum(frame) & 0xFF


@dataclass(frozen=True, slots=True)
class HeardAddress:
    """The CM11A heard a unit being selected."""

    address: Address


@dataclass(frozen=True, slots=True)
class HeardFunction:
    """The CM11A heard a function."""

    house: str
    function: Function
    amount: float | None = None
    """For dim and bright: share of the full range, 0 to 1."""
    unit: int | None = None
    """For extended commands: the unit it was sent to, when reported."""
    data: int | None = None
    command: int | None = None


type Heard = HeardAddress | HeardFunction


def parse_heard(mask: int, data: bytes) -> list[Heard]:
    """Read what the CM11A heard from its upload buffer.

    Bit n of the mask says whether data byte n is a function. Bytes that carry
    an amount or extended data belong to the function before them, whatever
    their mask bit says. A command cut short by the buffer's end is still
    reported, without the missing part.
    """
    heard: list[Heard] = []
    index = 0
    while index < len(data):
        byte = data[index]
        house = CODE_TO_HOUSE[byte >> 4]
        if not mask >> index & 1:
            heard.append(HeardAddress(Address(house, CODE_TO_UNIT[byte & 0x0F])))
            index += 1
            continue
        function = Function(byte & 0x0F)
        index += 1
        if function in (Function.DIM, Function.BRIGHT):
            amount = None
            if index < len(data):
                amount = min(data[index] / HEARD_FULL_RANGE, 1.0)
                index += 1
            heard.append(HeardFunction(house, function, amount=amount))
        elif function is Function.EXTENDED_CODE:
            # The protocol document says two bytes follow, data and command.
            # Sending uses three, with the unit first. Accept both.
            rest = data[index : index + 3]
            unit = None
            if len(rest) == 3 and rest[0] < 0x10:
                unit, rest = CODE_TO_UNIT[rest[0]], rest[1:]
                index += 1
            rest = rest[:2]
            index += len(rest)
            if len(rest) == 2:
                heard.append(
                    HeardFunction(
                        house, function, unit=unit, data=rest[0], command=rest[1]
                    )
                )
            else:
                heard.append(HeardFunction(house, function, unit=unit))
        else:
            heard.append(HeardFunction(house, function))
    return heard
