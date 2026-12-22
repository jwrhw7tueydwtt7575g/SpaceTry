"""Unsegmented space packets. PUS-C header subset with project-private services."""

import binascii
import struct
from dataclasses import dataclass


@dataclass(frozen=True)
class Packet:
    command: bool
    apid: int
    sequence: int
    service: int
    subtype: int
    payload: bytes

    def encode(self):
        if (
            type(self.command) != bool
            or not isinstance(self.payload, bytes)
            or len(self.payload) > 1024
        ):
            raise ValueError("Packet type or size")
        for x, limit in [
            (self.apid, 2046),
            (self.sequence, 16383),
            (self.service, 255),
            (self.subtype, 255),
        ]:
            if type(x) != int or not 0 <= x <= limit:
                raise ValueError("Packet field overflow")
        extra = b"\0" * (2 if self.command else 4)
        body = bytes([0x20, self.service, self.subtype]) + extra + self.payload
        raw = (
            struct.pack(
                ">HHH",
                0x800 | self.command << 12 | self.apid,
                0xC000 | self.sequence,
                len(body) + 1,
            )
            + body
        )
        return raw + struct.pack(">H", binascii.crc_hqx(raw, 0xFFFF))


def decode(raw):
    if not isinstance(raw, bytes) or not 13 <= len(raw) <= 1039:
        raise ValueError("Bad packet length")
    first, count, size = struct.unpack(">HHH", raw[:6])
    command = bool(first & 0x1000)
    head = 11 if command else 13
    if (
        first & 0xE800 != 0x0800
        or count >> 14 != 3
        or size + 7 != len(raw)
        or len(raw) < head + 2
        or raw[6] != 0x20
        or any(raw[9:head])
    ):
        raise ValueError("Unsupported packet header")
    result = Packet(
        command, first & 0x7FF, count & 0x3FFF, raw[7], raw[8], raw[head:-2]
    )
    if result.encode() != raw:
        raise ValueError("Invalid packet or CRC")
    return result
