"""Things a person would otherwise have to check by eye."""

import json
from pathlib import Path
import re

from homeassistant.components.diagnostics import DOMAIN as DIAGNOSTICS  # noqa: F401

from custom_components.cm11a.diagnostics import async_get_config_entry_diagnostics
from tests.conftest import EXACT, PORT, device

ROOT = Path(__file__).parent.parent
FOLDER = ROOT / "custom_components" / "cm11a"


def test_never_writes_stored_timers_and_macros():
    """0xFB starts a write to the CM11A's memory. The code can't even name it."""
    for path in (FOLDER / "x10").glob("*.py"):
        assert not re.search(r"0xfb|\b251\b", path.read_text(), re.IGNORECASE), path


def test_the_protocol_part_does_not_need_home_assistant():
    for path in (FOLDER / "x10").glob("*.py"):
        assert not re.search(r"^\s*(from|import) homeassistant", path.read_text(), re.M)


def test_error_keys_have_text():
    text = json.loads((FOLDER / "translations" / "en.json").read_text())
    code = "\n".join(path.read_text() for path in FOLDER.glob("*.py"))
    used = set(re.findall(r'translation_key="(\w+)"', code))
    known = {*text["exceptions"], *text["issues"], *text["entity"]["event"]}
    used |= {"several_interfaces", "no_interface", "units_needed", "units_not_used"}
    assert used - {"remote"} <= known


async def test_diagnostics_leave_out_private_details(hass, sim, setup):
    entry = await setup(device("light", "Secret room", "A1", **EXACT))
    text = json.dumps(await async_get_config_entry_diagnostics(hass, entry))
    assert "Secret" not in text
    assert PORT not in text
    assert '"firmware": 8' in text
