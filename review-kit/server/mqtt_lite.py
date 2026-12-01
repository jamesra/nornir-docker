"""Publish one MQTT 3.1.1 message at QoS 0 with only the standard library (no broker session kept).

The review service sends one small event per answer, so connect, publish, disconnect is enough.
"""
from __future__ import annotations

import os
import socket
import struct


def _length(n: int) -> bytes:
    out = bytearray()
    while True:
        byte, n = n % 128, n // 128
        out.append(byte | (0x80 if n else 0))
        if not n:
            return bytes(out)


def _text(s: str) -> bytes:
    b = s.encode("utf-8")
    return struct.pack("!H", len(b)) + b


def publish(broker: str, topic: str, payload: bytes, timeout: float = 5.0) -> None:
    """Publish payload to topic on broker "host[:port]"; raise OSError on failure."""
    host, _, port = broker.partition(":")
    client_id = f"review-kit-{os.getpid()}"
    variable = _text("MQTT") + bytes([4, 0x02]) + struct.pack("!H", 30)  # level 4, clean session, keepalive 30 s
    body = variable + _text(client_id)
    with socket.create_connection((host, int(port or 1883)), timeout=timeout) as s:
        s.sendall(bytes([0x10]) + _length(len(body)) + body)
        ack = s.recv(4)
        if len(ack) < 4 or ack[0] != 0x20 or ack[3] != 0:
            raise OSError(f"MQTT connect refused ({ack!r})")
        msg = _text(topic) + payload
        s.sendall(bytes([0x30]) + _length(len(msg)) + msg)
        s.sendall(bytes([0xE0, 0]))
