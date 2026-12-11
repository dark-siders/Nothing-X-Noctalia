"""nothing-x daemon: BlueZ monitor, RFCOMM link, JSON state and Unix RPC.

The daemon is intentionally dependency-free (Python standard library only).
It is started by the Noctalia service entry and can also be driven by hand:

    bin/nothingxd daemon --device-mac AA:BB:CC:DD:EE:FF
    bin/nothingxd status
    bin/nothingxd rpc '{"cmd":"set_anc","mode":"anc","level":"high"}'

State is written atomically to ``state.json``; clients may either read that
file (cheap, used by the bar widget) or use the RPC socket (authoritative,
used for actions and full snapshots).
"""

from __future__ import annotations

import fcntl
import json
import os
import signal
import socket
import socketserver
import struct
import subprocess
import sys
import threading
import time
import traceback
from typing import Any

from . import bluez, protocol
from .link import Link, LinkError

VERSION = "1.0.0"
STATE_VERSION = 1
POLL_DEFAULT = 30.0
POLL_MIN = 10.0
POLL_MAX = 3600.0
MONITOR_DEFAULT = 5.0
MONITOR_MIN = 2.0
MONITOR_MAX = 120.0
LOG_LIMIT = 1_000_000
FRAME_LOG_LIMIT = 96


def _default_state_dir() -> str:
    base = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return os.path.join(base, "nothing-x")


def _now() -> int:
    return int(time.time())


def default_state() -> dict[str, Any]:
    return {
        "version": STATE_VERSION,
        "daemon_version": VERSION,
        "daemon_pid": None,
        "connected": False,
        "audio_connected": False,
        "device": {"mac": "", "name": "", "alias": ""},
        "battery": {
            "left": {"level": None, "charging": False, "available": False, "stale": False},
            "right": {"level": None, "charging": False, "available": False, "stale": False},
            "case": {"level": None, "charging": False, "available": False, "stale": False},
        },
        "anc": {"mode": "off", "level": "high"},
        "eq": {"preset": None},
        "firmware": None,
        "link": {"channel": None, "open": False},
        "error": None,
        "error_detail": None,
        "event": {"kind": None, "seq": 0, "ts": None},
        "updated": None,
        "poll_interval": POLL_DEFAULT,
        "monitor_interval": MONITOR_DEFAULT,
        "auto_connect": False,
        "log_frames": True,
        "frames_rx": 0,
        "crc_dropped": 0,
    }


def _clamp(value: Any, low: float, high: float, fallback: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return fallback
    return max(low, min(high, number))


def _parse_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


class Paths:
    def __init__(self, state_dir: str = "", state: str = "", socket_path: str = "", log: str = "") -> None:
        self.dir = state_dir or _default_state_dir()
        self.state = state or os.path.join(self.dir, "state.json")
        self.socket = socket_path or os.path.join(self.dir, "daemon.sock")
        self.log = log or os.path.join(self.dir, "daemon.log")
        self.lock = os.path.join(self.dir, "daemon.lock")
        self.pid = os.path.join(self.dir, "daemon.pid")
        os.makedirs(self.dir, exist_ok=True)

    def redirect_path(self) -> str:
        return self.socket + ".redirect"

    def resolve_socket(self) -> str:
        """Unix socket paths are limited to 108 bytes; long ones get a redirect.

        Noctalia's plugin data dir is usually short enough, but the daemon must
        not fail on a deep ``XDG_STATE_HOME``: when the requested path is too
        long, a hashed socket is created in the runtime directory and its real
        path is written next to the requested one.  CLI clients resolve it.
        """
        try:
            if len(os.fsencode(self.socket)) < 100:
                return self.socket
        except OSError:
            return self.socket
        import hashlib

        digest = hashlib.sha1(self.socket.encode("utf-8")).hexdigest()[:16]
        runtime = os.environ.get("XDG_RUNTIME_DIR") or "/tmp"
        actual = os.path.join(runtime, f"nothing-x-{digest}.sock")
        try:
            with open(self.redirect_path(), "w", encoding="utf-8") as handle:
                handle.write(actual)
        except OSError:
            pass
        return actual


class Daemon:
    def __init__(
        self,
        paths: Paths,
        device_mac: str = "",
        device_name: str = "",
        poll: float = POLL_DEFAULT,
        monitor: float = MONITOR_DEFAULT,
        auto_connect: bool = False,
        log_frames: bool = True,
        channel: int = 0,
    ) -> None:
        self.paths = paths
        self.lock = threading.RLock()
        self._save_lock = threading.Lock()
        self.op_lock = threading.Lock()
        self.connect_lock = threading.Lock()
        self.stop_event = threading.Event()
        self.state = default_state()
        self.state["poll_interval"] = _clamp(poll, POLL_MIN, POLL_MAX, POLL_DEFAULT)
        self.state["monitor_interval"] = _clamp(monitor, MONITOR_MIN, MONITOR_MAX, MONITOR_DEFAULT)
        self.state["auto_connect"] = bool(auto_connect)
        self.state["log_frames"] = bool(log_frames)
        self.state["daemon_pid"] = os.getpid()
        self.preferred_mac = (device_mac or "").upper()
        self.preferred_name = device_name or ""
        self.channel = int(_clamp(channel, 0, 30, 0))
        self.mac = ""
        self.link: Link | None = None
        self.next_connect_at = 0.0
        self.connect_backoff = 5.0
        self.last_refresh = 0.0
        self._log_handle = None
        self._rpc: ThreadingUnixServer | None = None
        self._rpc_thread: threading.Thread | None = None
        self._monitor_thread: threading.Thread | None = None
        self._open_log()

    # -- logging -----------------------------------------------------------
    def _open_log(self) -> None:
        try:
            if os.path.exists(self.paths.log) and os.path.getsize(self.paths.log) > LOG_LIMIT:
                with open(self.paths.log, "rb") as handle:
                    handle.seek(-LOG_LIMIT // 2, os.SEEK_END)
                    tail = handle.read()
                with open(self.paths.log, "wb") as handle:
                    handle.write(b"[log truncated]\n" + tail)
            self._log_handle = open(self.paths.log, "a", encoding="utf-8", buffering=1)
        except OSError:
            self._log_handle = None

    def log(self, message: str) -> None:
        line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {message}"
        if self._log_handle is not None:
            try:
                self._log_handle.write(line + "\n")
            except OSError:
                pass
        if sys.stderr.isatty():
            print(line, file=sys.stderr)

    # -- state -------------------------------------------------------------
    def save(self) -> None:
        with self.lock:
            self.state["updated"] = _now()
            payload = json.dumps(self.state, ensure_ascii=False, indent=2)
        tmp = self.paths.state + ".tmp"
        with self._save_lock:
            try:
                with open(tmp, "w", encoding="utf-8") as handle:
                    handle.write(payload + "\n")
                os.replace(tmp, self.paths.state)
            except OSError as exc:
                self.log(f"could not write state: {exc}")

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            return json.loads(json.dumps(self.state))

    def _emit_event(self, kind: str) -> None:
        with self.lock:
            self.state["event"] = {
                "kind": kind,
                "seq": int(self.state["event"].get("seq", 0)) + 1,
                "ts": _now(),
            }
        self.log(f"event: {kind}")

    def _set_error(self, code: str | None, detail: str | None = None) -> None:
        with self.lock:
            self.state["error"] = code
            self.state["error_detail"] = detail

    # -- link callbacks ----------------------------------------------------
    def _on_frame(self, frame: protocol.Frame) -> None:
        # Firmwares disagree on the direction bits of responses: normalize the
        # way the Nothing X app does before matching commands.
        command = frame.command | 0x8000
        payload = frame.payload
        with self.lock:
            self.state["frames_rx"] = int(self.state["frames_rx"]) + 1
            log_frames = bool(self.state["log_frames"])
        if log_frames:
            preview = payload[:FRAME_LOG_LIMIT].hex(" ")
            self.log(f"rx 0x{command:04X} seq={frame.seq} len={len(payload)} {preview}")
        if command in (protocol.CMD_BATTERY_GET, protocol.NTFY_BATTERY):
            self._apply_battery(protocol.parse_battery(payload))
        elif command in (protocol.CMD_ANC_GET, protocol.NTFY_ANC):
            self._apply_anc(protocol.parse_anc(payload))
        elif command in (protocol.CMD_LISTENING_GET, protocol.CMD_EQ_GET):
            preset = protocol.parse_eq(payload)
            if preset is not None:
                self._apply_eq(preset)
        elif command == protocol.CMD_FIRMWARE_GET:
            firmware = protocol.parse_firmware(payload)
            with self.lock:
                self.state["firmware"] = firmware or None

    def _apply_battery(self, parsed: dict[str, dict[str, object]]) -> None:
        if not parsed:
            return
        case_opened = False
        with self.lock:
            battery = self.state["battery"]
            for name in ("left", "right", "case"):
                entry = battery[name]
                if name in parsed:
                    was_available = bool(entry.get("available"))
                    entry["level"] = parsed[name]["level"]
                    entry["charging"] = bool(parsed[name]["charging"])
                    entry["available"] = True
                    entry["stale"] = False
                    if name == "case" and not was_available:
                        case_opened = True
                else:
                    if entry.get("available"):
                        entry["available"] = False
                        entry["stale"] = True
        if case_opened:
            self._emit_event("case_open")
        self.save()

    def _apply_anc(self, parsed: dict[str, str]) -> None:
        if not parsed:
            return
        changed = False
        with self.lock:
            anc = self.state["anc"]
            mode = parsed.get("mode")
            level = parsed.get("level")
            if mode is not None and mode != anc.get("mode"):
                anc["mode"] = mode
                changed = True
            if level is not None and level != anc.get("level"):
                anc["level"] = level
                changed = True
        if changed:
            self._emit_event("anc_changed")
            self.save()

    def _apply_eq(self, preset: str) -> None:
        with self.lock:
            if self.state["eq"].get("preset") == preset:
                return
            self.state["eq"]["preset"] = preset
        self.save()

    def _on_link_closed(self, reason: str) -> None:
        self.log(f"link closed: {reason}")
        with self.lock:
            self.state["connected"] = False
            self.state["link"] = {"channel": None, "open": False}
            for entry in self.state["battery"].values():
                entry["stale"] = True
        self._emit_event("disconnected")
        self.save()
        self.next_connect_at = time.monotonic() + 3.0

    # -- connection --------------------------------------------------------
    def _remember_device(self, info: dict[str, Any]) -> None:
        self.mac = str(info.get("mac") or self.mac).upper()
        with self.lock:
            self.state["device"]["mac"] = self.mac
            name = str(info.get("alias") or info.get("name") or "")
            if name:
                self.state["device"]["name"] = name
                self.state["device"]["alias"] = str(info.get("alias") or name)
            bluez_battery = info.get("battery")
            if bluez_battery is not None:
                left = self.state["battery"]["left"]
                if left.get("level") is None:
                    left["level"] = int(bluez_battery)
                    left["available"] = True
            self.state["audio_connected"] = bool(info.get("connected"))

    def _open_link(self) -> bool:
        if not self.mac:
            return False
        with self.connect_lock:
            if self.link is not None and self.link.connected:
                return True
            if self.link is not None:
                self.link.close("stale link")
                self.link = None
            channels = bluez.channel_candidates(self.mac, self.channel)
            self.log(
                f"opening RFCOMM to {self.mac} (channels {', '.join(map(str, channels))})"
            )
            link = Link(
                self.mac,
                self._on_frame,
                self._on_link_closed,
                log=self.log,
                channels=channels,
            )
            try:
                link.open()
            except LinkError as exc:
                self.log(f"connect failed: {exc}")
                self.next_connect_at = time.monotonic() + self.connect_backoff
                self.connect_backoff = min(60.0, self.connect_backoff + 5.0)
                with self.lock:
                    self.state["connected"] = False
                    self.state["link"] = {"channel": None, "open": False}
                self._set_error("link_failed", str(exc))
                self.save()
                return False
            self.link = link
            self.connect_backoff = 5.0
            with self.lock:
                self.state["connected"] = True
                self.state["link"] = {"channel": link.channel, "open": True}
            self._set_error(None)
            self.save()
            self._emit_event("connected")
            self.refresh(deep=True)
            return True

    def disconnect(self) -> bool:
        link = self.link
        self.link = None
        if link is not None:
            link.close("requested")
        with self.lock:
            self.state["connected"] = False
            self.state["link"] = {"channel": None, "open": False}
        self.save()
        return True

    # -- commands ----------------------------------------------------------
    def _require_link(self) -> Link:
        link = self.link
        if link is None or not link.connected:
            raise RuntimeError("disconnected")
        return link

    def refresh(self, deep: bool = False) -> dict[str, Any]:
        with self.op_lock:
            link = self._require_link()
            queries: list[tuple[int, bytes, float]] = [
                (protocol.CMD_BATTERY_GET, b"", 1.5),
                (protocol.CMD_ANC_GET, b"\x03", 1.5),
            ]
            if deep:
                queries += [
                    (protocol.CMD_LISTENING_GET, b"", 1.2),
                    (protocol.CMD_FIRMWARE_GET, b"", 1.2),
                ]
            timed_out = 0
            for command, payload, timeout in queries:
                try:
                    answer = link.request(command, payload, timeout)
                    if answer is None:
                        timed_out += 1
                        self.log(f"timeout 0x{command:04X}")
                except LinkError as exc:
                    self.log(f"query 0x{command:04X}: {exc}")
                    break
                time.sleep(0.04)
            self.last_refresh = time.monotonic()
            with self.lock:
                self.state["connected"] = bool(link.connected)
            if timed_out and link.connected:
                self._set_error("partial", f"{timed_out} queries timed out")
            elif link.connected:
                self._set_error(None)
            self.save()
        return self.snapshot()

    def _confirm_later(self, delay: float = 0.7) -> None:
        def worker() -> None:
            time.sleep(delay)
            link = self.link
            if link is None or not link.connected:
                return
            try:
                self.refresh()
            except Exception as exc:
                self.log(f"confirmation refresh failed: {exc}")

        threading.Thread(target=worker, name="nothingx-confirm", daemon=True).start()

    def set_anc(self, mode: str, level: str | None = None) -> dict[str, Any]:
        payload = protocol.build_anc_set(mode, level)
        with self.op_lock:
            link = self._require_link()
            link.send(protocol.CMD_ANC_SET, payload)
            with self.lock:
                self.state["anc"]["mode"] = mode.strip().lower()
                if mode.strip().lower() == "anc" and level:
                    self.state["anc"]["level"] = level.strip().lower()
            self.save()
            self.last_refresh = time.monotonic()
        self.log(f"set anc mode={mode} level={level}")
        # The firmware answers a fresh GET with the previous mode for a moment;
        # confirm shortly after so the state is real and not just optimistic.
        self._confirm_later()
        return self.snapshot()

    def set_eq(self, preset: str) -> dict[str, Any]:
        payload = protocol.build_eq_set(preset)
        with self.op_lock:
            link = self._require_link()
            link.send(protocol.CMD_LISTENING_SET, payload)
            with self.lock:
                self.state["eq"]["preset"] = preset.strip().lower()
            self.save()
            self.last_refresh = time.monotonic()
        self.log(f"set eq preset={preset}")
        self._confirm_later()
        return self.snapshot()

    def connect(self, force: bool = False) -> dict[str, Any]:
        if not self.mac:
            info = bluez.find_nothing(
                preferred_mac=self.preferred_mac, preferred_name=self.preferred_name
            )
            if info is None:
                self._set_error("not_paired")
                self.save()
                return self.snapshot()
            self._remember_device(info)
        info = bluez.device_info(self.mac)
        self._remember_device(info)
        if not info.get("connected"):
            if not force:
                self._set_error("audio_disconnected")
                self.save()
                return self.snapshot()
            self.log(f"connecting Bluetooth to {self.mac}")
            ok, detail = bluez.connect_device(self.mac)
            if not ok:
                self._set_error("connect_failed", detail)
                self.save()
                return self.snapshot()
            self._remember_device(bluez.device_info(self.mac))
            time.sleep(0.6)
        self._open_link()
        return self.snapshot()

    def configure(self, params: dict[str, Any]) -> dict[str, Any]:
        rediscover = False
        with self.lock:
            if "poll" in params:
                self.state["poll_interval"] = _clamp(
                    params.get("poll"), POLL_MIN, POLL_MAX, POLL_DEFAULT
                )
            if "monitor" in params:
                self.state["monitor_interval"] = _clamp(
                    params.get("monitor"), MONITOR_MIN, MONITOR_MAX, MONITOR_DEFAULT
                )
            if "device_mac" in params:
                wanted = str(params.get("device_mac") or "").upper()
                self.preferred_mac = wanted
                if wanted and self.mac and wanted != self.mac.upper():
                    rediscover = True
            if "device_name" in params:
                self.preferred_name = str(params.get("device_name") or "")
            if "auto_connect" in params:
                self.state["auto_connect"] = _parse_bool(params.get("auto_connect"))
            if "log_frames" in params:
                self.state["log_frames"] = _parse_bool(params.get("log_frames"))
            if "channel" in params:
                channel = int(_clamp(params.get("channel"), 0, 30, 0))
                if channel != self.channel:
                    self.channel = channel
                    if self.link is not None or self.mac:
                        rediscover = True
        self.save()
        if rediscover:
            # The preferred MAC changed in the settings: drop the current link
            # so the monitor re-discovers the requested device.
            self.log(f"preferred device changed to {self.preferred_mac}; reconnecting")
            self.disconnect()
            self.mac = ""
        return self.snapshot()

    def devices(self) -> list[dict[str, str]]:
        found = []
        for entry in bluez.list_devices():
            info = bluez.device_info(entry["mac"])
            found.append(
                {
                    "mac": info["mac"],
                    "name": str(info.get("alias") or info.get("name") or entry["name"]),
                    "connected": "yes" if info.get("connected") else "no",
                    "paired": "yes" if info.get("paired") else "no",
                    "nothing": "yes" if bluez.looks_like_nothing(entry["name"]) else "no",
                }
            )
        found.sort(key=lambda item: (item["nothing"] != "yes", item["connected"] != "yes"))
        return found

    # -- monitor -----------------------------------------------------------
    def _monitor_tick(self) -> None:
        if self.stop_event.is_set():
            return
        if not self.mac:
            info = bluez.find_nothing(
                preferred_mac=self.preferred_mac, preferred_name=self.preferred_name
            )
            if info is None:
                with self.lock:
                    self.state["audio_connected"] = False
                    self.state["connected"] = False
                return
            self._remember_device(info)
        info = bluez.device_info(self.mac)
        if not info.get("name") and not info.get("paired") and not info.get("connected"):
            # The earbuds were removed from BlueZ: look for a replacement.
            self.mac = ""
            with self.lock:
                self.state["audio_connected"] = False
                self.state["connected"] = False
                self.state["device"]["mac"] = ""
            if self.link is not None:
                self.disconnect()
            return
        self._remember_device(info)
        if not info.get("connected"):
            if self.link is not None:
                self.disconnect()
            self.next_connect_at = 0.0
            if (
                info.get("paired")
                and bool(self.state.get("auto_connect"))
                and time.monotonic() >= self.next_connect_at
            ):
                ok, detail = bluez.connect_device(self.mac)
                if ok:
                    self._remember_device(bluez.device_info(self.mac))
                else:
                    self.log(f"auto-connect failed: {detail}")
                    self.next_connect_at = time.monotonic() + max(
                        self.connect_backoff, 15.0
                    )
            self.save()
            return
        link = self.link
        if (link is None or not link.connected) and time.monotonic() >= self.next_connect_at:
            self._open_link()
            return
        if (
            self.link is not None
            and self.link.connected
            and time.monotonic() - self.last_refresh >= float(self.state["poll_interval"])
        ):
            try:
                self.refresh()
            except RuntimeError:
                pass
            except Exception as exc:
                self.log(f"refresh: {exc}")

    def _monitor_loop(self) -> None:
        while not self.stop_event.is_set():
            try:
                self._monitor_tick()
            except Exception:
                self.log("monitor error: " + traceback.format_exc())
            interval = float(self.snapshot().get("monitor_interval") or MONITOR_DEFAULT)
            self.stop_event.wait(max(MONITOR_MIN, interval))

    # -- rpc ---------------------------------------------------------------
    def handle_rpc(self, request: dict[str, Any]) -> dict[str, Any]:
        method = str(request.get("cmd") or request.get("method") or "").strip()
        params = request.get("params")
        if not isinstance(params, dict):
            params = {key: value for key, value in request.items() if key not in ("cmd", "method")}
        try:
            if method in ("ping", "status"):
                return {"ok": True, "state": self.snapshot()}
            if method == "refresh":
                return {"ok": True, "state": self.refresh(deep=bool(params.get("deep")))}
            if method == "set_anc":
                return {
                    "ok": True,
                    "state": self.set_anc(
                        str(params.get("mode") or ""), params.get("level")
                    ),
                }
            if method == "set_eq":
                return {"ok": True, "state": self.set_eq(str(params.get("preset") or ""))}
            if method == "connect":
                return {
                    "ok": True,
                    "state": self.connect(force=bool(params.get("force"))),
                }
            if method == "disconnect":
                self.disconnect()
                return {"ok": True, "state": self.snapshot()}
            if method == "configure":
                return {"ok": True, "state": self.configure(params)}
            if method == "devices":
                return {"ok": True, "devices": self.devices(), "state": self.snapshot()}
            if method == "log_tail":
                return {"ok": True, "log": self.log_tail(int(params.get("lines") or 80))}
            if method == "stop":
                self.request_stop()
                return {"ok": True, "state": self.snapshot()}
            return {"ok": False, "error": "unknown_method", "detail": method}
        except ValueError as exc:
            return {"ok": False, "error": "invalid_argument", "detail": str(exc)}
        except RuntimeError as exc:
            code = str(exc) or "disconnected"
            return {"ok": False, "error": code, "detail": code}
        except Exception as exc:
            self.log("rpc error: " + traceback.format_exc())
            return {"ok": False, "error": "internal", "detail": str(exc)}

    def log_tail(self, lines: int) -> str:
        lines = max(1, min(500, lines))
        try:
            with open(self.paths.log, "r", encoding="utf-8", errors="replace") as handle:
                return "".join(handle.readlines()[-lines:])
        except OSError:
            return ""

    def request_stop(self) -> None:
        self.stop_event.set()

    # -- lifecycle ---------------------------------------------------------
    def run(self) -> int:
        for signum in (signal.SIGTERM, signal.SIGINT):
            try:
                signal.signal(signum, lambda *_: self.request_stop())
            except (OSError, ValueError):
                pass
        self.log(f"nothing-x daemon {VERSION} starting (pid {os.getpid()})")
        with open(self.paths.pid, "w", encoding="utf-8") as handle:
            handle.write(str(os.getpid()))
        self._write_socket_redirect()
        socket_path = self.paths.resolve_socket()
        try:
            if os.path.exists(socket_path):
                os.unlink(socket_path)
        except OSError:
            pass
        try:
            self._rpc = ThreadingUnixServer(socket_path, self)
            os.chmod(socket_path, 0o600)
        except OSError as exc:
            self.log(f"cannot bind RPC socket {socket_path}: {exc}")
            return 1
        self._rpc_thread = threading.Thread(
            target=self._rpc.serve_forever, name="nothingx-rpc", daemon=True
        )
        self._rpc_thread.start()
        self._monitor_thread = threading.Thread(
            target=self._monitor_loop, name="nothingx-monitor", daemon=True
        )
        self._monitor_thread.start()
        self.save()
        while not self.stop_event.is_set():
            self.stop_event.wait(0.5)
        self.log("shutting down")
        self.disconnect()
        if self._rpc is not None:
            self._rpc.shutdown()
            self._rpc.server_close()
        try:
            os.unlink(socket_path)
        except OSError:
            pass
        for path in (self.paths.pid, self.paths.redirect_path()):
            try:
                os.unlink(path)
            except OSError:
                pass
        self.save()
        return 0

    def _write_socket_redirect(self) -> None:
        requested = self.paths.socket
        actual = self.paths.resolve_socket()
        try:
            if actual != requested:
                with open(self.paths.redirect_path(), "w", encoding="utf-8") as handle:
                    handle.write(actual)
            elif os.path.exists(self.paths.redirect_path()):
                os.unlink(self.paths.redirect_path())
        except OSError:
            pass


class _RpcHandler(socketserver.StreamRequestHandler):
    daemon: Daemon

    def handle(self) -> None:
        self.request.settimeout(65.0)
        try:
            line = self.rfile.readline(1_048_576)
        except OSError:
            return
        if not line:
            return
        try:
            request = json.loads(line.decode("utf-8", "replace"))
            if not isinstance(request, dict):
                raise ValueError("request must be an object")
        except (ValueError, UnicodeDecodeError) as exc:
            response = {"ok": False, "error": "bad_request", "detail": str(exc)}
        else:
            response = self.daemon.handle_rpc(request)
        try:
            self.wfile.write((json.dumps(response, ensure_ascii=False) + "\n").encode("utf-8"))
            self.wfile.flush()
        except OSError:
            pass


class ThreadingUnixServer(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, path: str, daemon: Daemon) -> None:
        self.daemon_ref = daemon
        handler = type("Handler", (_RpcHandler,), {"daemon": daemon})
        super().__init__(path, handler)


# -- client helpers --------------------------------------------------------
def resolve_socket(paths: Paths) -> str:
    try:
        with open(paths.redirect_path(), "r", encoding="utf-8") as handle:
            actual = handle.read().strip()
            if actual:
                return actual
    except OSError:
        pass
    return paths.socket


def rpc_call(paths: Paths, request: dict[str, Any], timeout: float = 65.0) -> dict[str, Any] | None:
    target = resolve_socket(paths)
    if not os.path.exists(target):
        return None
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(timeout)
            client.connect(target)
            client.sendall((json.dumps(request, ensure_ascii=False) + "\n").encode("utf-8"))
            buffer = b""
            while b"\n" not in buffer:
                chunk = client.recv(65536)
                if not chunk:
                    break
                buffer += chunk
    except OSError:
        return None
    if not buffer:
        return None
    try:
        return json.loads(buffer.split(b"\n", 1)[0].decode("utf-8", "replace"))
    except ValueError:
        return None


def daemon_running(paths: Paths) -> int | None:
    response = rpc_call(paths, {"cmd": "ping"}, timeout=3.0)
    if response and response.get("ok"):
        return int(response.get("state", {}).get("daemon_pid") or 0)
    return None


def start_daemon(
    paths: Paths,
    device_mac: str = "",
    device_name: str = "",
    poll: float = POLL_DEFAULT,
    monitor: float = MONITOR_DEFAULT,
    auto_connect: bool = False,
    log_frames: bool = True,
    channel: int = 0,
) -> bool:
    """Start a detached daemon; harmless when one already holds the lock."""
    if daemon_running(paths) is not None:
        return True
    argv = [
        sys.executable,
        os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "nothingxd"),
        "daemon",
        "--state-dir",
        paths.dir,
        "--state",
        paths.state,
        "--socket",
        paths.socket,
        "--log",
        paths.log,
        "--poll",
        str(poll),
        "--monitor",
        str(monitor),
        "--device-mac",
        device_mac or "",
        "--device-name",
        device_name or "",
        "--channel",
        str(int(channel or 0)),
    ]
    if auto_connect:
        argv.append("--auto-connect")
    if log_frames:
        argv.append("--log-frames")
    try:
        subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
        )
    except OSError:
        return False
    deadline = time.monotonic() + 6.0
    while time.monotonic() < deadline:
        if daemon_running(paths) is not None:
            return True
        time.sleep(0.15)
    return False


def acquire_lock(paths: Paths):
    """Exclusive lock so a second ``daemon`` invocation simply exits."""
    handle = open(paths.lock, "a+", encoding="utf-8")
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    return handle


def stop_daemon(paths: Paths, wait: float = 6.0) -> bool:
    response = rpc_call(paths, {"cmd": "stop"}, timeout=5.0)
    if response is not None:
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            if rpc_call(paths, {"cmd": "ping"}, timeout=0.5) is None:
                return True
            time.sleep(0.2)
    try:
        with open(paths.pid, "r", encoding="utf-8") as handle:
            pid = int(handle.read().strip())
    except (OSError, ValueError):
        return response is not None
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        return True
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except OSError:
            return True
        time.sleep(0.2)
    return False


# -- CLI -------------------------------------------------------------------
def build_parser():
    import argparse

    parser = argparse.ArgumentParser(
        prog="nothingxd",
        description="Control CMF / Nothing earbuds over the Nothing X RFCOMM protocol.",
    )
    parser.add_argument("--version", action="version", version=f"nothing-x {VERSION}")
    sub = parser.add_subparsers(dest="command")

    def common(target):
        target.add_argument("--state-dir", default="")
        target.add_argument("--state", default="")
        target.add_argument("--socket", default="")
        target.add_argument("--log", default="")

    daemon = sub.add_parser("daemon", help="run the persistent daemon")
    common(daemon)
    daemon.add_argument("--device-mac", default="")
    daemon.add_argument("--device-name", default="")
    daemon.add_argument("--poll", type=float, default=POLL_DEFAULT)
    daemon.add_argument("--monitor", type=float, default=MONITOR_DEFAULT)
    daemon.add_argument("--auto-connect", action="store_true")
    daemon.add_argument("--channel", type=int, default=0, help="RFCOMM channel (0 = auto)")
    daemon.add_argument("--log-frames", action="store_true", default=True)
    daemon.add_argument("--no-log-frames", dest="log_frames", action="store_false")

    for name in ("rpc",):
        target = sub.add_parser(name, help="send one JSON request to the daemon")
        common(target)
        target.add_argument("request")
        target.add_argument("--no-autostart", action="store_true")
        target.add_argument("--poll", type=float, default=POLL_DEFAULT)
        target.add_argument("--monitor", type=float, default=MONITOR_DEFAULT)
        target.add_argument("--device-mac", default="")
        target.add_argument("--device-name", default="")
        target.add_argument("--channel", type=int, default=0)

    for name in ("status", "stop", "devices", "log"):
        target = sub.add_parser(name)
        common(target)
        if name == "log":
            target.add_argument("--lines", type=int, default=60)

    return parser


def _paths_from_args(args) -> Paths:
    return Paths(
        state_dir=getattr(args, "state_dir", ""),
        state=getattr(args, "state", ""),
        socket_path=getattr(args, "socket", ""),
        log=getattr(args, "log", ""),
    )


def _print_json(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 2
    paths = _paths_from_args(args)

    if args.command == "daemon":
        lock = acquire_lock(paths)
        if lock is None:
            print("another nothing-x daemon already holds the lock", file=sys.stderr)
            return 0
        daemon = Daemon(
            paths,
            device_mac=args.device_mac,
            device_name=args.device_name,
            poll=args.poll,
            monitor=args.monitor,
            auto_connect=args.auto_connect,
            log_frames=args.log_frames,
            channel=args.channel,
        )
        try:
            return daemon.run()
        finally:
            lock.close()

    if args.command == "rpc":
        try:
            request = json.loads(args.request)
        except ValueError as exc:
            print(f"invalid JSON: {exc}", file=sys.stderr)
            return 2
        if not isinstance(request, dict):
            print("the request must be a JSON object", file=sys.stderr)
            return 2
        response = rpc_call(paths, request)
        if response is None and not args.no_autostart:
            started = start_daemon(
                paths,
                device_mac=args.device_mac,
                device_name=args.device_name,
                poll=args.poll,
                monitor=args.monitor,
                channel=args.channel,
            )
            if started:
                response = rpc_call(paths, request)
        if response is None:
            _print_json({"ok": False, "error": "daemon_unreachable"})
            return 1
        _print_json(response)
        return 0

    if args.command == "status":
        response = rpc_call(paths, {"cmd": "status"})
        if response is None:
            response = {"ok": False, "error": "daemon_unreachable"}
        _print_json(response)
        return 0 if response.get("ok") else 1

    if args.command == "devices":
        response = rpc_call(paths, {"cmd": "devices"})
        if response is None:
            _print_json({"ok": False, "error": "daemon_unreachable"})
            return 1
        _print_json(response)
        return 0

    if args.command == "stop":
        print("stopped" if stop_daemon(paths) else "daemon did not stop", file=sys.stderr)
        return 0

    if args.command == "log":
        response = rpc_call(paths, {"cmd": "log_tail", "lines": args.lines})
        if response and response.get("ok"):
            print(response.get("log") or "")
            return 0
        try:
            with open(paths.log, "r", encoding="utf-8", errors="replace") as handle:
                print("".join(handle.readlines()[-args.lines :]))
            return 0
        except OSError:
            print("no log file", file=sys.stderr)
            return 1

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
