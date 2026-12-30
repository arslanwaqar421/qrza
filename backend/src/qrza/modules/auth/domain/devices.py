"""What a session's User-Agent says about the device, in fixed words.

The same rules as the admin web's list of signed-in devices
(``admin/src/lib/client/device-label.ts``), so a sign-in notice and the list call a
device the same thing. Nothing from the header itself is ever returned as a name.
"""

import re

_APP = "QRZA app"
# The mobile app: the default agents of its own HTTP stacks.
_APP_AGENTS = (
    (re.compile(r"(?!Mozilla/).*CFNetwork/.*Darwin/"), "iPhone or iPad"),
    (re.compile(r"okhttp/"), "Android"),
)
# Order matters: most browsers also claim to be Chrome or Safari, and iOS claims
# "Mac OS X".
_BROWSERS = (
    (re.compile(r"Edg(e|A|iOS)?/"), "Edge"),
    (re.compile(r"OPR/|OPiOS/"), "Opera"),
    (re.compile(r"SamsungBrowser/"), "Samsung Internet"),
    (re.compile(r"Firefox/|FxiOS/"), "Firefox"),
    (re.compile(r"Chrome/|CriOS/"), "Chrome"),
    (re.compile(r"Version/[\d.]+ .*Safari/"), "Safari"),
)
_SYSTEMS = (
    (re.compile(r"iPhone|iPad|iPod"), "iOS"),
    (re.compile(r"Android"), "Android"),
    (re.compile(r"Windows"), "Windows"),
    (re.compile(r"Mac OS X|Macintosh"), "macOS"),
    (re.compile(r"CrOS"), "ChromeOS"),
    (re.compile(r"Linux"), "Linux"),
)


def _names(agent: str) -> tuple[str | None, str | None]:
    """The browser (or app) and the system, each None when unrecognised."""
    for pattern, app_system in _APP_AGENTS:
        if pattern.match(agent):
            return _APP, app_system
    browser = next((name for pattern, name in _BROWSERS if pattern.search(agent)), None)
    system = next((name for pattern, name in _SYSTEMS if pattern.search(agent)), None)
    return browser, system


def device_label(agent: str | None) -> str:
    """Such as "Chrome on macOS" or "QRZA app on Android", else "Unknown device"."""
    browser, system = _names(agent or "")
    if browser and system:
        return f"{browser} on {system}"
    return browser or system or "Unknown device"


def same_device(agent: str | None, other: str | None) -> bool:
    """The same browser and system, whatever their versions; an agent that names
    neither only matches itself. A missing agent matches nothing."""
    if not agent or not other:
        return False
    names = _names(agent)
    if names != _names(other):
        return False
    return names != (None, None) or agent == other
