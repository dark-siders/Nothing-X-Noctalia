# Nothing X protocol

This document describes what `bin/nothingx` actually uses: frame format, commands, parsers, and channel discovery. Everything was verified on CMF Buds 2a; values may differ on other models of the family.

## Transport

The earbuds expose an RFCOMM vendor service with the SDP UUID:

```
aeac4a03-dff5-498f-843a-34487cf133eb
```

The channel is looked up with `sdptool browse <MAC>`. When SDP is unavailable or returns the wrong channel, the known values `16, 15, 6, 5` are probed. CMF Buds 2a answers on channel **6**. Manual override: the `rfcomm_channel` setting (or `--channel` on the daemon).

After connecting, the handshake is:

1. send `CMD_PROTOCOL_GET` (`0xC001`) with an empty payload;
2. wait for a response that starts with `0x55`;
3. send `CMD_PROTOCOL_SET` (`0xF001`) and wait for the ack;
4. the channel then runs request/response plus notifications.

While the earbuds are disconnected no RFCOMM socket is opened at all; the daemon only polls BlueZ.

## Frame

All integers are little-endian.

```
0x55 | ctrl u16 | command u16 | length u16 | seq u8 | payload[length] | crc16 u16
```

- `0x55` — SOF.
- `ctrl = 0x0160` on host frames; bit `0x20` means a CRC is present.
- `command` packs the 8-bit command and the 8-bit direction: `cmd | direction << 8`.
- `length` is the payload length, at most 256 bytes.
- `seq` is the host counter, incremented for every frame.
- `crc16` is CRC-16 with reflected polynomial `0xA001`, init `0xFFFF`, computed over every frame byte except the CRC itself (from `0x55` through the last payload byte). Check value for `b"123456789"` is `0x4B37` (the same parameters are published as CRC-16/MODBUS and CRC-16/ARC).

Directions:

| Bits | Meaning | Sender |
| --- | --- | --- |
| `0xC0` | GET | host |
| `0xF0` | SET | host |
| `0x40` | response | earbuds |
| `0x70` | ack | earbuds |
| `0xE0` | notify | earbuds |

The daemon normalizes a response command as `command | 0x8000`, because firmwares disagree on the direction bits in responses. After normalization a reply to `0xC007` is `0xC007 | 0x8000` and can be compared against the original command.

## Commands

| Command | Meaning | Payload | Reply |
| --- | --- | --- | --- |
| `0xC001` | protocol get | empty | `0x55…` frame |
| `0xF001` | protocol set | empty | ack |
| `0xC006` | device info | empty | info |
| `0xC007` | battery get | empty | battery |
| `0xC01E` | ANC get | `03` | ANC |
| `0xF00F` | ANC set | `01 <mode> 00` | ack |
| `0xC01F` | EQ get (some firmware) | empty | preset |
| `0xC050` | listening/EQ get | empty | preset |
| `0xF01D` | listening/EQ set | `<preset> 00` | ack |
| `0xC042` | firmware get | empty | version string |
| `0xE001` | battery notify | battery | — |
| `0xE003` | ANC notify | ANC | — |

### Battery

Payload: `count u8`, then `(component u8, value u8)` pairs.

- `0x01` / `0x06` — stereo, the same level for L and R;
- `0x02` — left;
- `0x03` — right;
- `0x04` — case.

In `value`, the high bit means charging and the low seven bits are percent. Levels above 100 are dropped as garbage. The case reports a component only while its lid is open; the daemon marks such readings `stale` and emits a `case_open` event when the case appears.

### Noise control

The response and notification are `(kind, value, pad)` triplets:

- `kind = 1` — mode: `1/2/3/4` = ANC High/Mid/Low/Adaptive, `5` = off, `7` = transparency;
- `kind = 2` — ANC level.

The `0xF00F` command takes `01 <mode> 00` with `<mode>` from the values above.

### Equalizer

CMF Buds 2 preset values:

| Preset | Value |
| --- | --- |
| balanced | 0 |
| rock | 1 |
| electronic | 2 |
| pop | 3 |
| vocal | 4 |
| classical | 5 |
| custom | 6 |

Read with `0xC050` or `0xC01F`, write with `0xF01D` and payload `<preset> 00`. Another model may expose a different list: edit `EQ_PRESETS` in `protocol.py`.

### Firmware

`0xC042` returns an ASCII string such as `1.0.1.60`.

## Parser

`parse_frames()` tolerates garbage:

- it finds the nearest `0x55` and drops everything before it;
- a length above 256 is treated as a false start, and the next `0x55` is searched;
- the CRC is verified; on mismatch the frame is dropped and parsing continues from the next byte;
- for responses/notifications it also accepts a CRC computed over the payload only (some firmware does this);
- it returns `(frames, rest)`, where `rest` is the incomplete tail for the next `recv()`.

## Offline verification

The protocol and parsers are covered by offline tests:

```bash
python3 -m unittest discover -s nothing-x/tests
```

They check CRC, frame building and parsing, resynchronization, the battery/ANC/EQ parsers, and the command builders.

## Adding a model

1. Capture frames: set `log_frames = true`, then `python3 -B nothing-x/bin/nothingxd log --state-dir <data-dir> --lines 200`.
2. Find the channel: `sdptool browse <MAC>`; set `rfcomm_channel` if needed.
3. Map commands and payloads using the tables above.
4. Add values to `protocol.py` (`ANC_MODES`, `EQ_PRESETS`, new commands and parsers as needed) and run the tests.
