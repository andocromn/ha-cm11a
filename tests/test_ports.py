"""The real serial library, connected to the simulated CM11A."""

import asyncio
import os
import tty

import pytest

from custom_components.cm11a.hub import serial_opener
from custom_components.cm11a.x10.codes import Function
from custom_components.cm11a.x10.interface import CM11A, probe
from tests.simulator import SimCM11A


async def serve(sim, reader, write):
    """Connect the simulated CM11A to a stream."""
    sim.reader = None
    sim._deliver = write
    running = asyncio.create_task(sim.run())
    try:
        while data := await reader(64):
            for byte in data:
                sim.inbox.put_nowait(byte)
    finally:
        running.cancel()


async def use(port, sim):
    assert await probe(serial_opener(port))
    await asyncio.sleep(0.05)
    cm11a = CM11A(serial_opener(port))
    await cm11a.open()
    try:
        async with cm11a.exclusive() as sender:
            await sender.function("A", Function.ON, (1,))
    finally:
        await cm11a.close()
    assert sim.wiring.log == ["A1", "A ON"]


@pytest.mark.parametrize("scheme", ["socket", "tcp"])
async def test_over_the_network(socket_enabled, scheme):
    sim = SimCM11A(speed=0)

    async def client(reader, writer):
        try:
            await serve(sim, reader.read, writer.write)
        finally:
            writer.close()

    server = await asyncio.start_server(client, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        await use(f"{scheme}://127.0.0.1:{port}", sim)
    finally:
        server.close()


async def test_a_local_port():
    """A pseudo-terminal, which behaves like a serial port."""
    sim = SimCM11A(speed=0)
    ours, theirs = os.openpty()
    tty.setraw(theirs)
    loop = asyncio.get_running_loop()
    received: asyncio.Queue[bytes] = asyncio.Queue()
    loop.add_reader(ours, lambda: received.put_nowait(os.read(ours, 64)))

    async def read(_n):
        return await received.get()

    serving = asyncio.create_task(serve(sim, read, lambda data: os.write(ours, data)))
    try:
        await use(os.ttyname(theirs), sim)
    finally:
        serving.cancel()
        await asyncio.gather(serving, return_exceptions=True)
        loop.remove_reader(ours)
        os.close(ours)
        os.close(theirs)
