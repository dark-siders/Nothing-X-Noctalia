"""BlueZ helpers for nothing-x.

The daemon deliberately avoids a hard dependency on ``python-dbus``: every
distribution ships ``bluetoothctl`` together with BlueZ, and the handful of
operations needed here (list devices, read properties, connect) are cheap
enough to run through it.  The daemon polls the *audio* connection state, not
the earbuds: no RFCOMM traffic is generated while nothing is connected.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import time

ADDRESS_RE = re.compile(r"^[0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5}$")
NT_LINK_UUID = "aeac4a03-dff5-498f-843a-34487cf133eb"

# Channels known to carry the vendor protocol on different models.  The real
# value is discovered over SDP; this list is only a fallback.
FALLBACK_CHANNELS = (16, 15, 6, 5)

_CHANNEL_CACHE: dict[str, int] = {}

# Names the Nothing X app is responsible for.  Matching is intentionally
# generous: users rename their earbuds, but the factory names all contain one
# of these fragments.
NAME_HINTS = (
    "nothing",
    "cmf buds",
    "cmf neck",
    "cmf watch",
    "ear (a)",
    "ear(a)",
    "ear (1)",
    "ear (2)",
    "ear (open)",
    "ear (stick)",
    "ear (3)",
)


def looks_like_nothing(name: str) -> bool:
    value = (name or "").lower()
    return any(hint in value for hint in NAME_HINTS)


def bluetoothctl_available() -> bool:
    return shutil.which("bluetoothctl") is not None


def _run(args: list[str], timeout: float = 8.0) -> str:
    if not bluetoothctl_available():
        return ""
    try:
        result = subprocess.run(
            ["bluetoothctl", *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return result.stdout or ""


def list_devices() -> list[dict[str, str]]:
    found: list[dict[str, str]] = []
    for line in _run(["devices"]).splitlines():
        parts = line.strip().split(" ", 2)
        if len(parts) == 3 and parts[0] == "Device" and ADDRESS_RE.match(parts[1]):
            found.append({"mac": parts[1].upper(), "name": parts[2].strip()})
    return found


def device_info(mac: str) -> dict[str, object]:
    """Read one device through ``bluetoothctl info``."""
    info: dict[str, object] = {
        "mac": mac.upper(),
        "name": "",
        "alias": "",
        "connected": False,
        "paired": False,
        "trusted": False,
        "battery": None,
        "rssi": None,
        "icon": "",
    }
    for raw in _run(["info", mac], timeout=4.0).splitlines():
        line = raw.strip()
        key, _, value = line.partition(":")
        key = key.strip()
        value = value.strip()
        if key == "Name":
            info["name"] = value
        elif key == "Alias":
            info["alias"] = value
        elif key == "Connected":
            info["connected"] = value.lower() == "yes"
        elif key == "Paired":
            info["paired"] = value.lower() == "yes"
        elif key == "Trusted":
            info["trusted"] = value.lower() == "yes"
        elif key == "Icon":
            info["icon"] = value
        elif key == "RSSI":
            try:
                info["rssi"] = int(value)
            except ValueError:
                pass
        elif key == "Battery Percentage":
            match = re.search(r"\((\d+)\)", value)
            if match:
                info["battery"] = int(match.group(1))
    return info


def _normalized_uuid(value: str) -> str:
    return re.sub(r"[^0-9a-f]", "", value.lower())


def discover_rfcomm_channel(mac: str, timeout: float = 10.0) -> int | None:
    """Find the RFCOMM channel of the Nothing link service over SDP.

    ``sdptool`` ships with BlueZ (also on NixOS); the XML mode is not used
    because the plain output is stable and easier to parse.  Results are
    cached per MAC for the lifetime of the process.
    """
    key = mac.upper()
    if key in _CHANNEL_CACHE:
        return _CHANNEL_CACHE[key]
    if not shutil.which("sdptool"):
        return None
    try:
        result = subprocess.run(
            ["sdptool", "browse", mac],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    target = _normalized_uuid(NT_LINK_UUID)
    for block in re.split(r"(?=Service RecHandle:)", result.stdout or ""):
        if target not in _normalized_uuid(block):
            continue
        match = re.search(r"Channel:\s*(\d+)", block)
        if not match:
            continue
        channel = int(match.group(1))
        if 1 <= channel <= 30:
            _CHANNEL_CACHE[key] = channel
            return channel
    return None


def channel_candidates(mac: str, preferred: int = 0) -> tuple[int, ...]:
    """Discovered channel first, then a manual override and model fallbacks."""
    channels: list[int] = []
    if 1 <= int(preferred or 0) <= 30:
        channels.append(int(preferred))
    found = discover_rfcomm_channel(mac)
    if found is not None and found not in channels:
        channels.append(found)
    for channel in FALLBACK_CHANNELS:
        if channel not in channels:
            channels.append(channel)
    return tuple(channels)


def find_nothing(*, preferred_mac: str = "", preferred_name: str = "") -> dict[str, object] | None:
    """Pick the earbuds to control.

    An explicit MAC wins (the user configured it).  Otherwise the first paired
    Nothing/CMF device is used, preferring one that is currently connected so
    two pairs of earbuds do not fight over the UI.
    """
    preferred_mac = (preferred_mac or "").upper()
    if preferred_mac and ADDRESS_RE.match(preferred_mac):
        info = device_info(preferred_mac)
        if info["connected"] or info["paired"]:
            return info
    candidates: list[dict[str, object]] = []
    wanted = (preferred_name or "").lower()
    for entry in list_devices():
        name = entry["name"]
        if not looks_like_nothing(name):
            continue
        info = device_info(entry["mac"])
        if not info["paired"] and not info["connected"]:
            continue
        score = 0
        if info["connected"]:
            score += 10
        if wanted and wanted in name.lower():
            score += 5
        candidates.append({**info, "score": score})
    if not candidates:
        return None
    candidates.sort(key=lambda item: int(item.get("score", 0)), reverse=True)
    return candidates[0]


def connect_device(mac: str, timeout: float = 20.0) -> tuple[bool, str]:
    """Ask BlueZ to connect the earbuds (the audio link, not RFCOMM)."""
    output = _run(["connect", mac], timeout=timeout)
    deadline = time.monotonic() + min(timeout, 12.0)
    while time.monotonic() < deadline:
        if device_info(mac)["connected"]:
            return True, ""
        time.sleep(0.5)
    detail = ""
    for line in reversed(output.splitlines()):
        line = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", line).strip()
        if line and "Attempting" not in line and "Waiting" not in line:
            detail = line
            break
    return False, detail or "timed out"


def disconnect_device(mac: str, timeout: float = 10.0) -> bool:
    _run(["disconnect", mac], timeout=timeout)
    return not bool(device_info(mac)["connected"])
