"""Names used throughout the integration."""

from homeassistant.const import Platform

DOMAIN = "cm11a"

CONF_HOUSE = "house_code"
CONF_UNIT = "unit_code"
CONF_TYPE = "module_type"
CONF_RESUMES = "resumes"
CONF_FADES_UP = "fades_up"
CONF_FADE_TIME = "fade_time"
CONF_RELEVEL = "relevel"
CONF_TWO_WAY = "two_way"
CONF_CLEAR_AFTER = "clear_after"

SUBENTRY_LIGHT = "light"
SUBENTRY_SWITCH = "switch"
SUBENTRY_MOTION = "motion"
SUBENTRY_REMOTE = "remote"

DEFAULT_FADE_TIME = 2.0
DEFAULT_CLEAR_AFTER = 60

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.EVENT,
    Platform.LIGHT,
    Platform.SWITCH,
]
