"""Offline tests for the Nothing X frame codec and parsers.

Run from the repository root:

    python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "bin"))

from nothingx import protocol as p  # noqa: E402


class CrcTests(unittest.TestCase):
    def test_crc16_arc_check_value(self) -> None:
        self.assertEqual(p.crc16_arc(b"123456789"), 0x4B37)

    def test_crc_empty(self) -> None:
        self.assertEqual(p.crc16_arc(b""), 0xFFFF)


class FrameTests(unittest.TestCase):
    def test_roundtrip(self) -> None:
        frame = p.build_frame(p.CMD_BATTERY_GET, b"", seq=7)
        self.assertEqual(frame[0], p.SOF)
        frames, rest = p.parse_frames(frame)
        self.assertEqual(rest, b"")
        self.assertEqual(len(frames), 1)
        parsed = frames[0]
        self.assertEqual(parsed.command, p.CMD_BATTERY_GET)
        self.assertEqual(parsed.command_byte, 0x07)
        self.assertEqual(parsed.direction, 0xC0)
        self.assertEqual(parsed.seq, 7)
        self.assertEqual(parsed.payload, b"")

    def test_anc_set_roundtrip(self) -> None:
        payload = p.build_anc_set("anc", "adaptive")
        self.assertEqual(payload, bytes([1, 4, 0]))
        frame = p.build_frame(p.CMD_ANC_SET, payload, seq=3)
        frames, _ = p.parse_frames(frame)
        self.assertEqual(frames[0].command, p.CMD_ANC_SET)
        self.assertEqual(frames[0].payload, payload)

    def test_bad_crc_is_dropped_and_next_frame_found(self) -> None:
        good = p.build_frame(p.CMD_BATTERY_GET, b"", seq=1)
        bad = bytearray(p.build_frame(p.CMD_ANC_GET, b"\x03", seq=2))
        bad[-1] ^= 0xFF
        frames, rest = p.parse_frames(bytes(bad) + good)
        self.assertEqual(rest, b"")
        self.assertEqual([f.command for f in frames], [p.CMD_BATTERY_GET])

    def test_garbage_before_sof(self) -> None:
        frame = p.build_frame(p.CMD_ANC_GET, b"\x03", seq=1)
        frames, rest = p.parse_frames(b"\x00\xff\x42garbage" + frame)
        self.assertEqual(rest, b"")
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0].command, p.CMD_ANC_GET)

    def test_incomplete_frame_is_kept(self) -> None:
        frame = p.build_frame(p.CMD_BATTERY_GET, b"", seq=1)
        frames, rest = p.parse_frames(frame[:-1])
        self.assertEqual(frames, [])
        self.assertEqual(rest, frame[:-1])

    def test_corrupt_length_resynchronises(self) -> None:
        corrupt = bytearray(p.build_frame(p.CMD_BATTERY_GET, b"", seq=1))
        corrupt[5:7] = (500).to_bytes(2, "little")  # length > MAX_PAYLOAD
        good = p.build_frame(p.CMD_ANC_GET, b"\x03", seq=2)
        frames, _ = p.parse_frames(bytes(corrupt) + good)
        self.assertEqual([f.command for f in frames], [p.CMD_ANC_GET])


class BatteryTests(unittest.TestCase):
    def test_left_right_case(self) -> None:
        payload = bytes([
            3,
            p.BATTERY_LEFT, 80,
            p.BATTERY_RIGHT, 0x80 | 75,
            p.BATTERY_CASE, 60,
        ])
        out = p.parse_battery(payload)
        self.assertEqual(out["left"], {"level": 80, "charging": False})
        self.assertEqual(out["right"], {"level": 75, "charging": True})
        self.assertEqual(out["case"], {"level": 60, "charging": False})

    def test_stereo_component_sets_both_sides(self) -> None:
        payload = bytes([1, p.BATTERY_STEREO, 55])
        out = p.parse_battery(payload)
        self.assertEqual(out["left"]["level"], 55)
        self.assertEqual(out["right"]["level"], 55)

    def test_invalid_level_is_ignored(self) -> None:
        self.assertEqual(p.parse_battery(bytes([1, p.BATTERY_LEFT, 0x7F])), {})

    def test_truncated_payload(self) -> None:
        self.assertEqual(p.parse_battery(bytes([3, p.BATTERY_LEFT])), {})
        self.assertEqual(p.parse_battery(b""), {})

    def test_minimum(self) -> None:
        self.assertEqual(p.battery_min({"left": 80, "right": 70, "case": 10}), 70)
        self.assertEqual(p.battery_min({"left": 80}), 80)
        self.assertIsNone(p.battery_min({}))


class AncTests(unittest.TestCase):
    def test_modes(self) -> None:
        self.assertEqual(p.parse_anc(bytes([1, 7, 0])), {"mode": "transparency"})
        self.assertEqual(p.parse_anc(bytes([1, 5, 0])), {"mode": "off"})
        self.assertEqual(p.parse_anc(bytes([1, 0, 0])), {"mode": "off"})
        self.assertEqual(p.parse_anc(bytes([1, 1, 0])), {"mode": "anc", "level": "high"})
        self.assertEqual(p.parse_anc(bytes([1, 4, 0])), {"mode": "anc", "level": "adaptive"})

    def test_level_triplet_does_not_change_mode(self) -> None:
        out = p.parse_anc(bytes([1, 1, 0, 2, 2, 0]))
        self.assertEqual(out, {"mode": "anc", "level": "mid"})

    def test_build(self) -> None:
        self.assertEqual(p.build_anc_set("off"), bytes([1, 5, 0]))
        self.assertEqual(p.build_anc_set("transparency"), bytes([1, 7, 0]))
        self.assertEqual(p.build_anc_set("anc", "low"), bytes([1, 3, 0]))
        with self.assertRaises(ValueError):
            p.build_anc_set("anc", "turbo")
        with self.assertRaises(ValueError):
            p.build_anc_set("nope")


class EqTests(unittest.TestCase):
    def test_all_presets_roundtrip(self) -> None:
        for name, index in p.EQ_PRESETS.items():
            payload = p.build_eq_set(name)
            self.assertEqual(payload, bytes([index, 0]))
            self.assertEqual(p.parse_eq(payload), name)

    def test_invalid(self) -> None:
        self.assertIsNone(p.parse_eq(b""))
        self.assertIsNone(p.parse_eq(bytes([99])))
        with self.assertRaises(ValueError):
            p.build_eq_set("metal")


if __name__ == "__main__":
    unittest.main()
