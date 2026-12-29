"""Bytes on the cable, checked against the examples in the protocol document."""

import pytest

from custom_components.cm11a.x10.codes import (
    HOUSES,
    UNITS,
    Address,
    Function,
    HeardAddress,
    HeardFunction,
    address_frame,
    checksum,
    extended_frame,
    function_frame,
    parse_heard,
)


def test_document_examples():
    """The document's section 3.1.4."""
    assert address_frame(Address("A", 1)) == b"\x04\x66"
    assert checksum(b"\x04\x66") == 0x6A
    assert address_frame(Address("A", 2)) == b"\x04\x6e"
    assert function_frame("A", Function.DIM, 16) == b"\x86\x64"
    assert checksum(b"\x86\x64") == 0xEA


def test_every_address_is_different():
    codes = {Address(house, unit).code for house in HOUSES for unit in UNITS}
    assert len(codes) == 256


def test_extended_frame():
    frame = extended_frame(Address("A", 1), 40, 0x31)
    assert frame == bytes((0x07, 0x67, 0x06, 40, 0x31))


@pytest.mark.parametrize("text", ["Q1", "A0", "A17", "", "1A", "A1 2"])
def test_bad_addresses(text):
    with pytest.raises(ValueError):
        Address.parse(text)


def test_parse_address():
    assert Address.parse("c12") == Address("C", 12)
    assert str(Address("C", 12)) == "C12"


def test_bad_steps():
    with pytest.raises(ValueError):
        function_frame("A", Function.DIM, 23)


def test_document_upload_example():
    """The document's section 4.6: B6, B7, then bright."""
    assert parse_heard(0x04, bytes((0xE9, 0xE5, 0xE5, 0x58))) == [
        HeardAddress(Address("B", 6)),
        HeardAddress(Address("B", 7)),
        HeardFunction("B", Function.BRIGHT, amount=0x58 / 210),
    ]


def test_dim_cut_off_at_the_end():
    assert parse_heard(0x01, bytes((0x64,))) == [HeardFunction("A", Function.DIM)]


@pytest.mark.parametrize(
    ("data", "unit"), [((0x67, 0x06, 40, 0x31), 1), ((0x67, 40, 0x31), None)]
)
def test_extended_with_and_without_unit(data, unit):
    assert parse_heard(0x01, bytes(data)) == [
        HeardFunction("A", Function.EXTENDED_CODE, unit=unit, data=40, command=0x31)
    ]


def test_every_upload_parses():
    """No mask and data can crash it."""
    for mask in range(256):
        for byte in range(256):
            parse_heard(mask, bytes((byte, 255 - byte, byte, 0x67)))
