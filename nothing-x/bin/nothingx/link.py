"""RFCOMM link to the earbuds: connect, handshake, request/notify pump."""

from __future__ import annotations

import socket
import threading
import time
from typing import Callable

from . import protocol as p

CONNECT_TIMEOUT = 3.5
HANDSHAKE_TIMEOUT = 2.5


class LinkError(RuntimeError):
    pass


class Link:
    """One RFCOMM socket speaking the 0x55 protocol.

    The reader thread owns ``recv``; ``request`` only writes and waits for the
    answer to arrive through the reader, so a notification can never be
    mistaken for a response.  Frames are accepted when the sequence number
    matches a pending request or when they are notifications/responses the
    caller is interested in.
    """

    def __init__(
        self,
        mac: str,
        on_frame: Callable[[p.Frame], None],
        on_close: Callable[[str], None],
        log: Callable[[str], None] | None = None,
        channels: tuple[int, ...] = p.RFCOMM_CHANNELS,
    ) -> None:
        self.mac = mac
        self.on_frame = on_frame
        self.on_close = on_close
        self.log = log or (lambda _message: None)
        self.channels = channels
        self.sock: socket.socket | None = None
        self.channel: int | None = None
        self.connected = False
        self.running = False
        self._seq = 0
        self._reader: threading.Thread | None = None
        self._pending_lock = threading.Lock()
        self._pending: dict[int, dict[str, object]] = {}
        self._closed_reported = False

    # -- lifecycle ---------------------------------------------------------
    def open(self) -> bool:
        last_error: Exception | None = None
        for channel in self.channels:
            try:
                sock = self._probe(channel)
            except OSError as exc:
                last_error = exc
                continue
            self.sock = sock
            self.channel = channel
            self.connected = True
            self.running = True
            self._closed_reported = False
            self._reader = threading.Thread(
                target=self._read_loop, name="nothingx-reader", daemon=True
            )
            self._reader.start()
            self.log(f"RFCOMM connected on channel {channel}")
            return True
        self.connected = False
        raise LinkError(f"RFCOMM connection failed: {last_error}")

    def _probe(self, channel: int) -> socket.socket:
        sock = socket.socket(
            socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM
        )
        try:
            sock.settimeout(CONNECT_TIMEOUT)
            sock.connect((self.mac, channel))
            # Handshake: read the protocol answer, then activate the channel.
            sock.sendall(p.build_frame(p.CMD_PROTOCOL_GET, b"", self._next_seq()))
            buf = b""
            deadline = time.monotonic() + HANDSHAKE_TIMEOUT
            while time.monotonic() < deadline:
                chunk = sock.recv(512)
                if not chunk:
                    break
                buf += chunk
                if buf[:1] == b"\x55" and len(buf) >= 10:
                    break
            if not buf or buf[:1] != b"\x55":
                raise OSError("the earbuds did not answer the handshake")
            sock.sendall(p.build_frame(p.CMD_PROTOCOL_SET, b"", self._next_seq()))
            sock.settimeout(0.5)
            deadline = time.monotonic() + HANDSHAKE_TIMEOUT
            frames, rest = p.parse_frames(buf)
            activated = any(frame.command == p.CMD_PROTOCOL_SET for frame in frames)
            while not activated and time.monotonic() < deadline:
                try:
                    chunk = sock.recv(1024)
                except socket.timeout:
                    break
                if not chunk:
                    break
                frames, rest = p.parse_frames(rest + chunk)
                activated = any(frame.command == p.CMD_PROTOCOL_SET for frame in frames)
            sock.settimeout(None)
            sock.settimeout(1.0)
            return sock
        except BaseException:
            try:
                sock.close()
            except OSError:
                pass
            raise

    def close(self, reason: str = "") -> None:
        was_connected = self.connected
        self.connected = False
        self.running = False
        sock = self.sock
        self.sock = None
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass
        with self._pending_lock:
            for pending in self._pending.values():
                pending["error"] = reason or "link closed"
                pending["event"].set()
        if was_connected:
            self._notify_close(reason)

    def _notify_close(self, reason: str) -> None:
        if self._closed_reported:
            return
        self._closed_reported = True
        try:
            self.on_close(reason)
        except Exception:  # pragma: no cover - a callback must not kill the reader
            pass

    # -- io ----------------------------------------------------------------
    def _next_seq(self) -> int:
        self._seq = (self._seq + 1) & 0xFF
        return self._seq

    def send(self, command: int, payload: bytes = b"") -> None:
        sock = self.sock
        if sock is None or not self.connected:
            raise LinkError("link is not connected")
        frame = p.build_frame(command, payload, self._next_seq())
        try:
            sock.sendall(frame)
        except OSError as exc:
            self._abort(f"send failed: {exc}")
            raise LinkError(str(exc)) from exc

    def request(
        self, command: int, payload: bytes = b"", timeout: float = 1.5
    ) -> p.Frame | None:
        sock = self.sock
        if sock is None or not self.connected:
            raise LinkError("link is not connected")
        seq = self._next_seq()
        wait = {"event": threading.Event(), "frame": None, "error": None}
        with self._pending_lock:
            self._pending[seq] = wait
        try:
            sock.sendall(p.build_frame(command, payload, seq))
            if not wait["event"].wait(timeout):
                return None
            if wait["error"]:
                raise LinkError(str(wait["error"]))
            return wait["frame"]  # type: ignore[return-value]
        except OSError as exc:
            self._abort(f"request failed: {exc}")
            raise LinkError(str(exc)) from exc
        finally:
            with self._pending_lock:
                self._pending.pop(seq, None)

    def _read_loop(self) -> None:
        buffer = b""
        while self.running:
            sock = self.sock
            if sock is None:
                break
            try:
                chunk = sock.recv(1024)
            except socket.timeout:
                continue
            except OSError as exc:
                self._abort(f"read failed: {exc}")
                return
            if not chunk:
                self._abort("the earbuds closed the channel")
                return
            frames, buffer = p.parse_frames(buffer + chunk)
            for frame in frames:
                self._dispatch(frame)

    def _dispatch(self, frame: p.Frame) -> None:
        with self._pending_lock:
            wait = self._pending.get(frame.seq)
            if wait is not None and frame.direction in (p.DIR_RESPONSE, p.DIR_ACK):
                wait["frame"] = frame
                wait["event"].set()
        try:
            self.on_frame(frame)
        except Exception:  # pragma: no cover
            pass

    def _abort(self, reason: str) -> None:
        if not self.connected and not self.running:
            return
        self.log(reason)
        self.close(reason)
