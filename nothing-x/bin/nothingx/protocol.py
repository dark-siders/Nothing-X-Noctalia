"""Nothing X / CMF earbuds RFCOMM protocol (0x55 frames).

The earbuds expose a vendor RFCOMM service (SDP UUID
``aeac4a03-dff5-498f-843a-34487cf133eb``).  The channel is discovered over SDP
and falls back to the channels seen in the wild (16 and 15, plus 6 and 5 for
the CMF Buds 2 family); ``rfcomm_channel`` overrides the search when needed.

Frame layout (little-endian)::

    0x55 | ctrl u16 | command u16 | payload length u16 | seq u8 |
    payload | crc16-arc u16

``ctrl`` is ``0x0160`` for host frames (CRC present).  The command field packs
the 8-bit command and the 8-bit direction: ``cmd | direction << 8``.

This module deliberately has no third-party dependencies: it can be tested
offline and imported by the daemon without BlueZ installed.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import Iterable, Iterator

SOF = 0x55
CTRL_HOST_CRC = 0x0160
CTRL_CRC_BIT = 0x20

RFCOMM_CHANNELS = (16, 15)
NT_LINK_UUID = "aeac4a03-dff5-498f-843a-34487cf133eb"

# Direction bits used by the Nothing X app.
DIR_GET = 0xC0
DIR_SET = 0xF0
DIR_RESPONSE = 0x40
DIR_ACK = 0x70
DIR_NOTIFY = 0xE0

# Host commands, already packed with their direction.
CMD_PROTOCOL_GET = 0xC001
CMD_PROTOCOL_SET = 0xF001
CMD_DEVICE_INFO_GET = 0xC006
CMD_BATTERY_GET = 0xC007
CMD_ANC_GET = 0xC01E
CMD_ANC_SET = 0xF00F
CMD_EQ_GET = 0xC01F
CMD_LISTENING_GET = 0xC050
CMD_LISTENING_SET = 0xF01D
CMD_FIRMWARE_GET = 0xC042

# Notifications and responses.
NTFY_BATTERY = 0xE001
NTFY_STATUS = 0xE002
NTFY_ANC = 0xE003

# Noise control values.
ANC_OFF = 5
ANC_TRANSPARENCY = 7
ANC_LEVELS = {
    "high": 1,
    "mid": 2,
    "low": 3,
    "adaptive": 4,
}
ANC_LEVEL_NAMES = {value: name for name, value in ANC_LEVELS.items()}
ANC_MODES = {
    **ANC_LEVELS,
    "off": ANC_OFF,
    "transparency": ANC_TRANSPARENCY,
}
ANC_MODE_NAMES = {
    0: "off",
    ANC_OFF: "off",
    ANC_TRANSPARENCY: "transparency",
    **ANC_LEVEL_NAMES,
}

# Sound profiles reported by CMF Buds 2 (B179/B172 family).
EQ_PRESETS = {
    "balanced": 0,
    "rock": 1,
    "electronic": 2,
    "pop": 3,
    "vocal": 4,
    "classical": 5,
    "custom": 6,
}
EQ_PRESET_NAMES = {value: name for name, value in EQ_PRESETS.items()}

# Battery component ids.
BATTERY_STEREO = 0x06
BATTERY_LEFT = 0x02
BATTERY_RIGHT = 0x03
BATTERY_CASE = 0x04

MAX_BUFFER = 8192
MAX_PAYLOAD = 256


def crc16_arc(data: bytes) -> int:
    """CRC-16 with reflected polynomial 0xA001 and init 0xFFFF.

    This is what the Nothing X app and the earbuds use.  The same parameters
    are often published as "CRC-16/MODBUS" (check value 0x4B37 for
    ``b"123456789"``); upstream implementations label it CRC-16/ARC, and the
    wire format is what matters here.
    """
    crc = 0xFFFF
    for byte in data:
        crc ^= byte & 0xFF
        for _ in range(8):
            if crc & 1:
                crc = (crc >> 1) ^ 0xA001
            else:
                crc >>= 1
    return crc & 0xFFFF


def build_frame(command: int, payload: bytes = b"", seq: int = 1) -> bytes:
    """Build one host frame.

    ``command`` is the full 16-bit wire command (for example ``0xC007`` for a
    battery GET).
    """
    payload = bytes(payload)
    if len(payload) > MAX_PAYLOAD:
        raise ValueError(f"payload too large: {len(payload)} bytes")
    body = struct.pack("<BHHH", SOF, CTRL_HOST_CRC, command & 0xFFFF, len(payload))
    body += bytes([seq & 0xFF]) + payload
    return body + struct.pack("<H", crc16_arc(body))


@dataclass(frozen=True)
class Frame:
    command: int
    direction: int
    seq: int
    payload: bytes
    raw: bytes

    @property
    def command_byte(self) -> int:
        return self.command & 0xFF


def parse_frames(buffer: bytes, *, allow_payload_crc: bool = True) -> tuple[list[Frame], bytes]:
    """Parse every complete frame in ``buffer``.

    Returns ``(frames, rest)``.  Garbage before a valid 0x55 start is skipped,
    and a frame whose CRC does not match is dropped while the parser keeps
    looking for the next frame.
    """
    data = bytearray(buffer)
    frames: list[Frame] = []
    while True:
        try:
            start = data.index(SOF)
        except ValueError:
            data.clear()
            break
        if start:
            del data[:start]
        if len(data) < 8:
            break
        _sof, ctrl, command, length = struct.unpack_from("<BHHH", data)
        if length > MAX_PAYLOAD:
            # False start or a corrupt length: skip it and resynchronise.
            del data[0]
            continue
        crc_size = 2 if ctrl & CTRL_CRC_BIT else 0
        total = 8 + length + crc_size
        if len(data) < total:
            break
        raw = bytes(data[:total])
        del data[:total]
        payload = raw[8 : 8 + length]
        if crc_size:
            expected = struct.unpack_from("<H", raw, total - 2)[0]
            if crc16_arc(raw[:-2]) != expected:
                if not (
                    allow_payload_crc
                    and ((command >> 8) & 0xFF) in (DIR_RESPONSE, DIR_ACK, DIR_NOTIFY)
                    and crc16_arc(payload) == expected
                ):
                    continue
        frames.append(
            Frame(
                command=command,
                direction=(command >> 8) & 0xFF,
                seq=raw[7],
                payload=payload,
                raw=raw,
            )
        )
    return frames, bytes(data)


def iter_frames(chunks: Iterable[bytes], *, allow_payload_crc: bool = True) -> Iterator[Frame]:
    """Convenience iterator over a stream of chunks."""
    buffer = b""
    for chunk in chunks:
        frames, buffer = parse_frames(buffer + chunk, allow_payload_crc=allow_payload_crc)
        yield from frames


def parse_battery(payload: bytes) -> dict[str, dict[str, object]]:
    """Parse a battery response/notification.

    Layout: ``count u8`` followed by ``(component u8, value u8)`` pairs.  The
    high bit of ``value`` means "charging", the low seven bits are percent.
    """
    out: dict[str, dict[str, object]] = {}
    if not payload:
        return out
    count = payload[0]
    names = {
        BATTERY_LEFT: "left",
        BATTERY_RIGHT: "right",
        BATTERY_CASE: "case",
    }
    for index in range(count):
        offset = 1 + index * 2
        if offset + 1 >= len(payload):
            break
        component, raw = payload[offset], payload[offset + 1]
        level = raw & 0x7F
        charging = bool(raw & 0x80)
        if level > 100:
            continue
        if component in (BATTERY_STEREO, 0x01):
            out["left"] = {"level": level, "charging": charging}
            out["right"] = {"level": level, "charging": charging}
            continue
        name = names.get(component)
        if name is not None:
            out[name] = {"level": level, "charging": charging}
    return out


def parse_anc(payload: bytes) -> dict[str, str]:
    """Parse a noise-control response/notification.

    The firmware sends triplets ``(kind, value, pad)``; kind 1 selects the
    mode, kind 2 carries the ANC level.
    """
    result: dict[str, str] = {}
    for offset in range(0, max(0, len(payload) - 1), 3):
        kind, value = payload[offset], payload[offset + 1]
        if kind == 1:
            if value in ANC_LEVEL_NAMES:
                result["mode"] = "anc"
                result.setdefault("level", ANC_LEVEL_NAMES[value])
            elif value in (0, ANC_OFF):
                result["mode"] = "off"
            elif value == ANC_TRANSPARENCY:
                result["mode"] = "transparency"
        elif kind == 2 and value in ANC_LEVEL_NAMES:
            result["level"] = ANC_LEVEL_NAMES[value]
    if "mode" not in result and len(payload) >= 2:
        value = payload[1]
        if value in ANC_LEVEL_NAMES:
            result["mode"] = "anc"
            result.setdefault("level", ANC_LEVEL_NAMES[value])
        elif value in (0, ANC_OFF):
            result["mode"] = "off"
        elif value == ANC_TRANSPARENCY:
            result["mode"] = "transparency"
    return result


def build_anc_set(mode: str, level: str | None = None) -> bytes:
    """Build the payload for ``CMD_ANC_SET``."""
    mode = (mode or "").strip().lower()
    if mode == "off":
        value = ANC_OFF
    elif mode == "transparency":
        value = ANC_TRANSPARENCY
    elif mode == "anc":
        chosen = (level or "high").strip().lower()
        if chosen not in ANC_LEVELS:
            raise ValueError(f"invalid ANC level: {level!r}")
        value = ANC_LEVELS[chosen]
    else:
        raise ValueError(f"invalid ANC mode: {mode!r}")
    return bytes([0x01, value, 0x00])


def parse_eq(payload: bytes) -> str | None:
    if not payload:
        return None
    return EQ_PRESET_NAMES.get(payload[0])


def build_eq_set(preset: str) -> bytes:
    preset = (preset or "").strip().lower()
    if preset not in EQ_PRESETS:
        raise ValueError(f"invalid EQ preset: {preset!r}")
    return bytes([EQ_PRESETS[preset], 0x00])


def parse_firmware(payload: bytes) -> str:
    return payload.decode("utf-8", "replace").strip("\x00 \r\n")


def battery_min(values: dict[str, object]) -> int | None:
    """Smallest available level among left/right (case is optional)."""
    levels = [
        int(values[key])  # type: ignore[arg-type]
        for key in ("left", "right")
        if isinstance(values.get(key), (int, float))
    ]
    return min(levels) if levels else None
