"""Lockstep attitude bench. No connection to hardware or remote hosts."""

import json
import math
import socket
import struct
import time
from pathlib import Path

import numpy as np

from ..attitude import derivative
from ..frames import unit
from ..gnc import control
from ..integrator import rk4
from .ccsds import Packet, decode

TC = struct.Struct(">4d")
TM = struct.Struct(">8dB")


def command(sequence, t, torque):
    return Packet(True, 42, sequence, 200, 1, TC.pack(t, *torque)).encode()


def telemetry(raw):
    p = decode(raw)
    if (p.command, p.apid, p.service, p.subtype, len(p.payload)) != (
        False,
        42,
        200,
        2,
        TM.size,
    ):
        raise ValueError("Expected attitude telemetry")
    return TM.unpack(p.payload)


def reference(seq, obs):
    _, torque = control(
        dict(star=np.array(obs[1:5]), imu=np.array(obs[5:8])),
        np.diag([20.0, 25.0, 30.0]),
    )
    return command(seq, obs[0], np.clip(torque, -1, 1))


class Bridge:
    def __init__(self, dt=0.1, timeout=0.5, clock=time.monotonic):
        if (
            type(dt) not in (float, int)
            or type(timeout) not in (float, int)
            or not 0.001 <= dt <= 1
            or not dt <= timeout <= 5
        ):
            raise ValueError("Bad clock settings")
        self.dt = dt
        self.timeout = timeout
        self.clock = clock
        self.x = np.array([1.0, 0, 0, 0, 0, 0, 0.02])
        self.t = 0.0
        self.seq = None
        self.count = 0
        self.last = None
        self.last_sim = None
        self.torque = np.zeros(3)
        self.inertia = np.diag([20.0, 25.0, 30.0])

    def step(self, raw=None, expired=False):
        now = self.clock()
        if raw is not None:
            p = decode(raw)
            if (p.command, p.apid, p.service, p.subtype, len(p.payload)) != (
                True,
                42,
                200,
                1,
                TC.size,
            ):
                raise ValueError("Expected torque command")
            stamp, *torque = TC.unpack(p.payload)
            if (
                not all(math.isfinite(x) and abs(x) <= 1 for x in torque)
                or not -1e-7 <= self.t - stamp <= self.timeout
            ):
                raise ValueError("Stale or invalid command")
            if self.seq is not None and not 0 < (p.sequence - self.seq) % 16384 < 8192:
                raise ValueError("Sequence replay")
            self.seq = p.sequence
            self.last = now
            self.last_sim = self.t
            self.torque = np.array(torque)
        safe = (
            expired
            or self.last is None
            or now - self.last >= self.timeout
            or self.t - self.last_sim >= self.timeout
        )
        if safe:
            self.torque[:] = 0

        def rhs(t, x):
            return np.concatenate(
                derivative(
                    x[:4], x[4:], np.zeros(3), self.inertia, self.torque, np.zeros(3)
                )
            )

        self.x = rk4(rhs, self.t, self.x, self.dt)
        self.x[:4] = unit(self.x[:4])
        self.t += self.dt
        reply = Packet(
            False, 42, self.count % 16384, 200, 2, TM.pack(self.t, *self.x, int(safe))
        ).encode()
        self.count += 1
        return reply


def serve(
    sock,
    steps,
    dt=0.1,
    timeout=0.5,
    realtime=False,
    record=None,
    clock=time.monotonic,
    sleep=time.sleep,
):
    if (
        sock.getsockname()[0] != "127.0.0.1"
        or type(steps) != int
        or not 1 <= steps <= 100000
    ):
        raise ValueError("Local, bounded bridge only")
    bridge = Bridge(dt, timeout, clock if realtime else lambda: 0.0)
    peer = None
    # Begin the scenario only once a controller has sent a packet.
    sock.settimeout(30.0)
    sock.recvfrom(1, socket.MSG_PEEK)
    deadline = clock()
    for _ in range(steps):
        sock.settimeout(dt if realtime else timeout)
        raw = None
        try:
            packet, addr = sock.recvfrom(1100)
            if peer and peer != addr:
                continue
            reply = bridge.step(packet)
            peer = addr
            raw = packet
        except socket.timeout:
            reply = bridge.step()
        except ValueError:
            continue
        if peer:
            sock.sendto(reply, peer)
        if record:
            record.write(
                json.dumps(dict(tc=raw.hex() if raw else None, tm=reply.hex())) + "\n"
            )
        if realtime:
            deadline += dt
            sleep(max(0.0, deadline - clock()))


def playback(path, dt=0.1, timeout=0.5):
    b = Bridge(dt, timeout, lambda: 0.0)
    if Path(path).stat().st_size > 32000000:
        raise ValueError("Recording too large")
    with open(path) as f:
        for i, line in enumerate(f):
            if len(line) > 1024 or i >= 100000:
                raise ValueError("Invalid record length")
            row = json.loads(line)
            if (
                not isinstance(row, dict)
                or set(row) != {"tc", "tm"}
                or not isinstance(row["tm"], str)
                or (row["tc"] is not None and not isinstance(row["tc"], str))
            ):
                raise ValueError("Invalid packet record")
            if (
                b.step(
                    bytes.fromhex(row["tc"]) if row["tc"] else None,
                    expired=bool(telemetry(bytes.fromhex(row["tm"]))[-1]),
                ).hex()
                != row["tm"]
            ):
                raise ValueError(f"Replay mismatch at {i}")
    return b.count
