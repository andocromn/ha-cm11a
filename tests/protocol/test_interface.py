"""Talking to a CM11A, including when it goes wrong."""

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timedelta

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
    function_frame,
)
from custom_components.cm11a.x10.interface import (
    CM11A,
    MaybeSentError,
    NotSentError,
    clock_frame,
    parse_status,
    probe,
)
from tests.simulator import SimCM11A
from tests.virtual_time import run


@asynccontextmanager
async def connected(sim, **options):
    cm11a = CM11A(sim.open, now=lambda: datetime(2026, 12, 28, 21, 5, 9), **options)
    await cm11a.open()
    try:
        yield cm11a
    finally:
        await cm11a.close()
        assert sim.memory_writes == 0


async def send(cm11a, house, function, units=(), steps=0):
    async with cm11a.exclusive() as sender:
        await sender.function(house, function, units, steps)


def test_send():
    async def go():
        sim = SimCM11A()
        module = sim.wiring.add("A1")
        async with connected(sim) as cm11a:
            await send(cm11a, "A", Function.ON, (1,))
            assert module.on
            assert sim.wiring.log == ["A1", "A ON"]
            assert cm11a.retries == 0

    run(go())


def test_every_command_including_misleading_checksums():
    """Some checksums equal 0x5A or 0xA5, the CM11A's own requests."""
    misleading = [
        (house, unit)
        for house in HOUSES
        for unit in UNITS
        if checksum(address_frame(Address(house, unit))) in (0x5A, 0xA5)
    ]
    assert misleading

    async def go():
        sim = SimCM11A()
        async with connected(sim) as cm11a:
            for house in HOUSES:
                for unit in UNITS:
                    await send(cm11a, house, Function.ON, (unit,))
                for steps in range(23):
                    await send(cm11a, house, Function.DIM, (), steps)
            assert sim.transmissions == 16 * (16 * 2 + 23)
            assert cm11a.retries == 0

    run(go())


def test_request_that_looks_like_the_checksum():
    """A real request, just when the checksum would be the same byte."""
    frames = [
        (house, function, steps)
        for house in HOUSES
        for function in (Function.DIM, Function.ON, Function.OFF)
        for steps in range(23)
        if checksum(function_frame(house, function, steps)) == 0x5A
    ]
    assert frames

    async def go():
        for house, function, steps in frames:
            sim = SimCM11A()
            heard = []
            async with connected(sim, on_heard=heard.append) as cm11a:
                sim.poll_before_checksum = 1
                await send(cm11a, house, function, (), steps)
                assert sim.wiring.log == ["P16", f"{house} {function.name}"]
                assert heard == [HeardAddress(Address("P", 16))]

    run(go())


def test_bad_checksum_is_sent_again():
    async def go():
        sim = SimCM11A()
        sim.corrupt_checksums = 2
        async with connected(sim) as cm11a:
            await send(cm11a, "A", Function.ON, (1,))
            assert sim.wiring.log == ["A1", "A ON"]
            assert cm11a.retries == 2

    run(go())


def test_gives_up_on_endless_bad_checksums():
    async def go():
        sim = SimCM11A()
        sim.corrupt_checksums = 100
        async with connected(sim) as cm11a:
            with pytest.raises(NotSentError):
                await send(cm11a, "A", Function.ON, (1,))
            assert sim.wiring.log == []

    run(go())


def test_no_confirmation_is_not_sent_again():
    """Repeating a dim that did arrive would dim twice."""

    async def go():
        sim = SimCM11A()
        sim.lose_ready = 1
        async with connected(sim) as cm11a:
            with pytest.raises(MaybeSentError):
                await send(cm11a, "A", Function.DIM, (), 3)
            assert sim.wiring.log == ["A DIM"]

    run(go())


def test_silent_cm11a():
    async def go():
        sim = SimCM11A()
        sim.silent = True
        async with connected(sim) as cm11a:
            with pytest.raises(NotSentError):
                await send(cm11a, "A", Function.ON)

    run(go())


def test_hearing():
    async def go():
        sim = SimCM11A()
        heard = []
        async with connected(sim, on_heard=heard.append):
            sim.press("C3", Function.ON)
            sim.press("C3", Function.DIM, 0.5)
            await asyncio.sleep(3)
        assert heard == [
            HeardAddress(Address("C", 3)),
            HeardFunction("C", Function.ON),
            HeardAddress(Address("C", 3)),
            HeardFunction("C", Function.DIM, amount=0.5),
        ]

    run(go())


def test_hearing_while_sending():
    async def go():
        sim = SimCM11A()
        heard = []
        async with connected(sim, on_heard=heard.append) as cm11a:
            sending = asyncio.create_task(send(cm11a, "A", Function.DIM, (1,), 22))
            await asyncio.sleep(2)
            sim.press("B5", Function.OFF)
            await sending
            await asyncio.sleep(2)
            assert len(heard) == 2
            assert sim.wiring.log == ["A1", "B5", "B OFF", "A DIM"] or (
                sim.wiring.log == ["A1", "A DIM", "B5", "B OFF"]
            )

    run(go())


def test_selects_again_after_a_remote_changed_the_selection():
    """A remote between the selection and the function must not redirect it."""

    async def go():
        sim = SimCM11A()
        lamp, other = sim.wiring.add("A1"), sim.wiring.add("A2")
        async with connected(sim) as cm11a:

            def interfere(frame):
                if sim.transmissions == 1:
                    sim.press("A2", Function.OFF)

            sim.on_transmit = interfere
            await send(cm11a, "A", Function.ON, (1,))
            assert lamp.on
            assert not other.on

    run(go())


@pytest.mark.parametrize("replies", [True, False])
def test_power_cut(replies):
    """It ignores everything until its clock is set."""

    async def go():
        sim = SimCM11A()
        sim.needs_clock = True
        sim.clock_replies = replies
        async with connected(sim, house="C") as cm11a:
            await asyncio.sleep(5)
            assert sim.clock == bytes((9, 65, 10, 361 & 0xFF, 0x80 | 0x20, 0x20))
            assert not sim.needs_clock
            assert cm11a.power_failures == 1
            await send(cm11a, "A", Function.ON, (1,))
            assert sim.wiring.log == ["A1", "A ON"]

    run(go())


def test_power_cut_in_the_middle_of_sending():
    async def go():
        sim = SimCM11A()
        async with connected(sim) as cm11a:
            sim.needs_clock = True
            await send(cm11a, "A", Function.ON, (1,))
            assert sim.wiring.log == ["A1", "A ON"]

    run(go())


def test_clock_never_clears_the_record():
    """And its checksum never looks like a request."""
    start = datetime(2028, 1, 1)
    for hour in range(0, 366 * 24, 5):
        now = start + timedelta(hours=hour, minutes=hour % 60, seconds=hour % 60)
        for house in "AFM":
            frame = clock_frame(now, house)
            assert frame[6] & 0x0F == 0
            assert (frame[5] & 0x7F).bit_count() == 1
            assert frame[4] | (frame[5] & 0x80) << 1 == now.timetuple().tm_yday - 1
            assert not {checksum(frame), checksum(frame[1:])} & {0x5A, 0xA5, 0x55}


def test_status():
    async def go():
        sim = SimCM11A()
        sim.house, sim.on, sim.dimmed = "C", {3, 12}, {12}
        async with connected(sim) as cm11a:
            status = await cm11a.read_status()
            assert (status.house, status.firmware) == ("C", 8)
            assert (status.on, status.dimmed) == ({3, 12}, {12})
            assert not status.after_reset

    run(go())


def test_status_when_a_request_arrives_first():
    async def go():
        sim = SimCM11A()
        heard = []
        async with connected(sim, on_heard=heard.append) as cm11a:
            sim.press("A1", Function.ON)
            assert (await cm11a.read_status()).house == "A"
            await asyncio.sleep(2)
            assert len(heard) == 2

    run(go())


def test_status_after_a_power_cut():
    async def go():
        sim = SimCM11A()
        sim.needs_clock = True
        async with connected(sim) as cm11a:
            assert (await cm11a.read_status()).house == "A"

    run(go())


def test_impossible_status():
    assert parse_status(b"\xff" * 14) is None
    assert parse_status(b"\x00" * 13) is None


def test_watch_house_keeps_the_record():
    async def go():
        sim = SimCM11A()
        sim.on = {1}
        async with connected(sim, house="A") as cm11a:
            await cm11a.watch_house()
            assert sim.on == {1}

    run(go())


def test_answer_to_a_request_is_lost():
    async def go():
        sim = SimCM11A()
        heard = []
        async with connected(sim, on_heard=heard.append) as cm11a:
            deliver = sim._handle

            async def deaf_once(byte):
                sim._handle = deliver

            sim._handle = deaf_once
            sim.press("A1", Function.ON)
            await asyncio.sleep(5)
            assert len(heard) == 2
            await send(cm11a, "A", Function.OFF)

    run(go())


def test_stored_macro():
    async def go():
        sim = SimCM11A()
        macros = []
        async with connected(sim, on_macro=macros.append):
            sim.run_macro(0x1FA)
            await asyncio.sleep(1)
        assert macros == [0x1FA]

    run(go())


def test_unplugged():
    async def go():
        sim = SimCM11A()
        closed = []
        async with connected(sim, on_closed=lambda: closed.append(True)) as cm11a:
            sim.unplug()
            await asyncio.sleep(1)
            assert closed == [True]
            assert not cm11a.connected
            with pytest.raises(NotSentError):
                await send(cm11a, "A", Function.ON)

    run(go())


def test_close_does_not_report_a_lost_port():
    async def go():
        closed = []
        async with connected(SimCM11A(), on_closed=lambda: closed.append(True)):
            pass
        assert closed == []

    run(go())


@pytest.mark.parametrize("state", ["fine", "power cut", "heard something"])
def test_probe_finds_a_cm11a_and_changes_nothing(state):
    async def go():
        sim = SimCM11A()
        sim.needs_clock = state == "power cut"
        if state == "heard something":
            sim.press("A1", Function.ON)
        assert await probe(sim.open)
        assert sim.written == b"\x8b"

    run(go())


def test_probe_finds_nothing():
    async def go():
        sim = SimCM11A()
        sim.silent = True
        assert not await probe(sim.open)

    run(go())
