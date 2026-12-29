"""Setting levels, and tracking them when remotes are used too."""

import asyncio
from contextlib import asynccontextmanager
import random

import pytest

from custom_components.cm11a.x10.codes import Address, Function
from custom_components.cm11a.x10.interface import CM11A, MaybeSentError
from custom_components.cm11a.x10.modules import (
    Controller,
    Kind,
    Module,
    Profile,
    Relevel,
    Tracker,
)
from tests.simulator import SimCM11A
from tests.virtual_time import run

STEP = 1 / 22
FADES = Profile(Kind.RELATIVE, fades_up=True, fade_time=4.0)
JUMPS = Profile(Kind.RELATIVE)
EXACT = Profile(Kind.EXACT)


class House:
    """A simulated house with one tracked light at A1."""

    def __init__(self, profile, **real):
        self.sim = SimCM11A()
        self.real = self.sim.wiring.add("A1", **real)
        self.tracker = Tracker()
        self.module = Module(Address("A", 1), profile)
        self.tracker.modules[self.module.address] = self.module
        self.module.on, self.module.on_certain = False, True

    @asynccontextmanager
    async def running(self):
        self.cm11a = CM11A(self.sim.open, on_heard=self.tracker.heard)
        await self.cm11a.open()
        yield self
        await self.cm11a.close()
        assert self.sim.memory_writes == 0

    async def do(self, action, *args):
        async with self.cm11a.exclusive() as sender:
            controller = Controller(self.tracker, sender)
            await getattr(controller, action)(self.module, *args)

    def agrees(self, within=STEP * 1.01):
        return (
            self.module.on == self.real.on
            and abs(self.module.level - self.real.current) <= within
        )


def light(kind):
    if kind == "fades":
        return House(FADES, fade_time=4.0)
    if kind == "jumps":
        return House(JUMPS)
    return House(EXACT, kind="exact")


KINDS = ["fades", "jumps", "exact"]


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("level", [0.05, 0.25, 0.4, 0.75, 0.95, 1.0])
def test_on_at_a_level(kind, level):
    async def go():
        async with light(kind).running() as house:
            await house.do("set_level", level)
            await asyncio.sleep(10)
            assert house.agrees()
            assert abs(house.real.current - level) <= STEP * 1.5

    run(go())


def test_fade_is_stopped_before_full():
    """The point of the fade option: no flash."""

    async def go():
        async with light("fades").running() as house:
            brightest = 0.0
            task = asyncio.create_task(house.do("set_level", 0.4))
            while not task.done():
                brightest = max(brightest, house.real.current)
                await asyncio.sleep(0.02)
            assert brightest < 0.55
            # The light is selected once: selecting it again would take too long.
            assert house.sim.wiring.log == ["A1", "A ON", "A DIM"]

    run(go())


@pytest.mark.parametrize("fade_time", [1.0, 2.0])
@pytest.mark.parametrize("level", [0.05, 0.2, 0.4])
def test_short_fades_overshoot_then_dim(fade_time, level):
    async def go():
        house = House(
            Profile(Kind.RELATIVE, fades_up=True, fade_time=fade_time),
            fade_time=fade_time,
        )
        async with house.running():
            await house.do("set_level", level)
            await asyncio.sleep(5)
            assert abs(house.real.current - level) <= STEP * 2

    run(go())


def test_remote_used_during_the_fade():
    async def go():
        async with light("fades").running() as house:
            other = house.sim.wiring.add("A2")
            task = asyncio.create_task(house.do("set_level", 0.8))
            await asyncio.sleep(1.5)
            house.sim.press("A2", Function.ON)
            await task
            assert other.current == 1.0
            assert house.real.current < 1.0
            assert house.sim.wiring.log[-2:] == ["A1", "A DIM"]

    run(go())


@pytest.mark.parametrize("kind", KINDS)
def test_partly_missed_remote_dims(kind):
    """A remote dims by six steps, the CM11A hears two. The next level is right."""

    async def go():
        async with light(kind).running() as house:
            await house.do("set_level", 1.0)
            await asyncio.sleep(5)
            house.sim.press("A1", Function.DIM, 6 * STEP, heard=2 * STEP)
            await asyncio.sleep(3)
            assert not house.agrees()
            assert not house.module.level_certain
            await house.do("set_level", 0.4)
            assert house.module.level_certain
            assert house.agrees()
            assert abs(house.real.current - 0.4) <= STEP * 1.5

    run(go())


@pytest.mark.parametrize(
    ("kind", "relevel", "right"),
    [
        ("exact", Relevel.UNCERTAIN, True),
        ("jumps", Relevel.ALWAYS, True),
        ("jumps", Relevel.UNCERTAIN, False),
    ],
)
def test_remote_dims_that_nothing_heard(kind, relevel, right):
    """Only exact levels, or always dimming fully first, cope with this."""

    async def go():
        house = light(kind)
        if kind == "jumps":
            house.module.profile = Profile(Kind.RELATIVE, relevel=relevel)
        async with house.running():
            await house.do("set_level", 1.0)
            house.sim.press("A1", Function.DIM, 6 * STEP, heard=False)
            await house.do("set_level", 0.4)
            assert (abs(house.real.current - 0.4) <= STEP * 1.5) is right

    run(go())


@pytest.mark.parametrize("really_on", [True, False])
@pytest.mark.parametrize("kind", KINDS)
def test_level_when_even_on_or_off_is_unknown(kind, really_on):
    async def go():
        house = light(kind)
        house.real.level = 0.7 if really_on else 0.0
        house.module.restore(not really_on, 0.2)
        async with house.running():
            await house.do("set_level", 0.5)
            await asyncio.sleep(5)
            assert abs(house.real.current - 0.5) <= STEP * 1.5
            assert house.agrees()

    run(go())


@pytest.mark.parametrize("seed", range(40))
def test_random_use_ends_at_the_right_level(seed):
    """Anything a person and Home Assistant might do, then set a level."""

    async def go():
        rng = random.Random(seed)
        async with light(KINDS[seed % 3]).running() as house:
            for _ in range(15):
                match rng.randrange(5):
                    case 0:
                        await house.do("set_level", rng.uniform(0.05, 1))
                    case 1:
                        await house.do(rng.choice(["turn_on", "turn_off"]))
                    case 2:
                        house.sim.press("A1", rng.choice([Function.ON, Function.OFF]))
                    case 3:
                        amount = rng.uniform(0, 0.6)
                        house.sim.press(
                            "A1",
                            rng.choice([Function.DIM, Function.BRIGHT]),
                            amount,
                            heard=amount * rng.random(),
                        )
                    case 4:
                        house.sim.press("A2", Function.ON)
                await asyncio.sleep(rng.choice([2, 8]))
            level = rng.uniform(0.1, 1)
            await house.do("set_level", level)
            await asyncio.sleep(8)
            assert abs(house.real.current - level) <= STEP * 2, house.sim.wiring.log
            assert house.agrees(STEP * 2)

    run(go())


def test_command_that_may_not_have_arrived():
    async def go():
        async with light("jumps").running() as house:
            await house.do("turn_on")
            house.sim.lose_ready = 1
            with pytest.raises(MaybeSentError):
                await house.do("set_level", 0.5)
            assert not house.module.on_certain
            await asyncio.sleep(3)
            await house.do("set_level", 0.5)
            assert house.agrees()

    run(go())


def test_remote_dim_without_selecting_again():
    """Remotes send only "dim" while the button is held."""
    tracker = Tracker()
    lamp = Module(Address("C", 3), JUMPS, on=True, level=1.0)
    other = Module(Address("C", 4), JUMPS, on=True, level=1.0)
    tracker.modules = {lamp.address: lamp, other.address: other}
    tracker.select(lamp.address)
    tracker.function("C", Function.ON, heard=True)
    assert tracker.function("C", Function.DIM, 0.25, heard=True) == (lamp.address,)
    assert (lamp.level, other.level) == (0.75, 1.0)
    # A new selection after a function replaces the old one.
    tracker.select(other.address)
    assert tracker.function("C", Function.OFF) == (other.address,)


def test_house_wide_commands():
    tracker = Tracker()
    lamp = Module(Address("C", 3), JUMPS)
    fan = Module(Address("C", 4), Profile(Kind.APPLIANCE))
    elsewhere = Module(Address("D", 3), JUMPS)
    tracker.modules = {m.address: m for m in (lamp, fan, elsewhere)}
    tracker.function("C", Function.ALL_LIGHTS_ON)
    assert (lamp.on, fan.on, elsewhere.on) == (True, None, None)
    fan.apply(Function.ON)
    tracker.function("C", Function.ALL_LIGHTS_OFF)
    assert (lamp.on, lamp.on_certain, fan.on) == (False, False, True)
    tracker.function("C", Function.ALL_UNITS_OFF)
    assert (lamp.on, lamp.on_certain, fan.on) == (False, True, False)


def test_wall_switch_that_returns_to_its_last_level():
    async def go():
        house = House(
            Profile(Kind.EXACT, resumes=True),
            kind="exact",
            resumes=True,
            ignores_dim_when_off=True,
        )
        async with house.running():
            await house.do("set_level", 0.3)
            await house.do("turn_off")
            await house.do("turn_on")
            assert house.agrees()

    run(go())


def test_record_says_nothing_about_an_unheard_module():
    """The lamp is on, but the CM11A never heard of it."""

    async def go():
        house = light("jumps")
        house.real.level = 0.7
        house.module.on, house.module.on_certain = None, False
        async with house.running():
            house.tracker.record(await house.cm11a.read_status())
            assert not house.module.on_certain
            await house.do("set_level", 0.3)
            assert abs(house.real.current - 0.3) <= STEP * 1.5

    run(go())


def test_record_may_leave_out_exact_levels():
    async def go():
        async with light("exact").running() as house:
            await house.do("set_level", 0.4)
            house.module.restore(True, 0.4)  # as after a restart
            house.tracker.record(await house.cm11a.read_status())
            assert house.module.on is True
            assert not house.module.on_certain

    run(go())


def test_record_from_the_cm11a():
    async def go():
        house = light("jumps")
        house.sim.on, house.sim.dimmed = {1}, {1}
        house.module.restore(False, 0.6)
        async with house.running():
            house.tracker.record(await house.cm11a.read_status())
            assert (house.module.on, house.module.on_certain) == (True, True)
            assert not house.module.level_certain
            house.module.restore(True, 0.6)
            house.sim.battery = 0xFFFF
            house.sim.on = set()
            house.tracker.record(await house.cm11a.read_status())
            assert house.module.on is True  # a reset CM11A remembers nothing

    run(go())
