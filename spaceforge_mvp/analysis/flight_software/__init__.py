"""Attitude dry-run adapter. Seconds, N m, scalar-first quaternions and rad/s."""

import random, socket, struct, time
from typing import Literal
from pydantic import Field, model_validator
from ...product.routes import Data
from ..missions import Cancelled
from ..sil.bridge import Bridge, TC, command, telemetry, reference, serve as serve_udp
from ..sil.ccsds import decode

__all__ = [
    "Channel",
    "Hardware",
    "Scheduler",
    "exercise",
    "serve_tcp",
    "serve_udp",
    "exchange",
    "reference",
    "command",
    "telemetry",
]


class Channel(Data):
    name: str = Field(pattern="^[a-zA-Z0-9_-]{1,32}$")
    source: Literal["wheel", "thruster", "gyro", "star"]
    axis: Literal[0, 1, 2]
    limit: float = Field(gt=0, le=1)


class Hardware(Data):
    clock: Literal["fixed", "realtime"] = "fixed"
    cycles: int = Field(40, ge=1, le=500)
    dt: float = Field(0.1, ge=0.001, le=1)
    timeout: float = Field(0.5, ge=0.001, le=5)
    seed: int = Field(1, ge=0, le=2**32 - 1)
    loss: float = Field(0, ge=0, le=1)
    duplicate: float = Field(0, ge=0, le=1)
    channels: list[Channel] = Field(
        default_factory=lambda: [
            Channel(name=k + str(i), source=k, axis=i, limit=1)
            for k in ("wheel", "gyro", "star")
            for i in range(3)
        ],
        min_length=1,
        max_length=32,
    )

    @model_validator(mode="after")
    def mapping(self):
        keys = [
            ("act" if ch.source in ("wheel", "thruster") else ch.source, ch.axis)
            for ch in self.channels
        ]
        if (
            self.dt > self.timeout
            or len(set(x.name for x in self.channels)) != len(keys)
            or len(keys) != len(set(keys))
            or set(keys) != {(t, i) for t in ("act", "gyro", "star") for i in range(3)}
        ):
            raise ValueError(
                "Supply a unique sensor and actuator for each axis, with timeout >= dt"
            )
        return self


class Scheduler:
    def __init__(self, dt, now=time.monotonic, sleep=time.sleep):
        if type(dt) not in (int, float) or not 0.001 <= dt <= 1:
            raise ValueError("Invalid cycle duration")
        self.now = now
        self.sleep = sleep
        self.dt = dt
        self.start = self.last = now()
        self.cycles = []
        self.missed = 0

    def tick(self):
        deadline = self.start + (len(self.cycles) + 1) * self.dt
        work = self.now()
        self.missed += int(work > deadline)
        self.sleep(max(0, deadline - work))
        end = self.now()
        self.cycles.append(end - self.last)
        self.last = end

    def report(self):
        return dict(
            max_jitter_s=max(abs(x - self.dt) for x in self.cycles),
            mean_cycle_s=sum(self.cycles) / len(self.cycles),
            missed_deadlines=self.missed,
        )


def exercise(
    cfg,
    cancel=lambda: False,
    progress=lambda x: None,
    controller=reference,
    now=time.monotonic,
    sleep=time.sleep,
    live=None,
):
    realtime = cfg.clock == "realtime"
    bridge = Bridge(cfg.dt, cfg.timeout, now if realtime else lambda: 0)
    rng = random.Random(cfg.seed)
    packets = []
    events = []
    dropped = dupes = watchdog = errors = 0
    obs = (0.0, *bridge.x, 0)
    latency = []
    cpu = time.thread_time()
    scheduler = Scheduler(cfg.dt, now, sleep)
    for i in range(cfg.cycles):
        if cancel():
            raise Cancelled
        mapped = list(obs)
        for ch in cfg.channels:
            if ch.source in ("gyro", "star"):
                j = (5 if ch.source == "gyro" else 2) + ch.axis
                mapped[j] = max(-ch.limit, min(ch.limit, mapped[j]))
        begin = now()
        raw = controller(i, tuple(mapped))
        elapsed = now() - begin
        if realtime:
            latency.append(elapsed)
        accepted = None
        if rng.random() < cfg.loss:
            dropped += 1
            events.append(dict(cycle=i, event="loss"))
            reply = bridge.step()
        else:
            try:
                p = decode(raw)
                if len(p.payload) != TC.size:
                    raise ValueError
                stamp, *torque = TC.unpack(p.payload)
                for ch in cfg.channels:
                    if (
                        ch.source in ("wheel", "thruster")
                        and abs(torque[ch.axis]) > ch.limit
                    ):
                        raise ValueError
                if realtime and elapsed >= cfg.timeout:
                    raise ValueError
                reply = bridge.step(raw)
                accepted = raw.hex()
                if rng.random() < cfg.duplicate:
                    try:
                        bridge.step(raw)
                    except ValueError:
                        dupes += 1
                        events.append(dict(cycle=i, event="duplicate rejected"))
                    else:
                        raise RuntimeError("Replay accepted")
            except ValueError:
                errors += 1
                events.append(dict(cycle=i, event="invalid or late command"))
                reply = bridge.step()
        obs = telemetry(reply)
        if obs[-1]:
            watchdog += 1
            events.append(dict(cycle=i, event="watchdog"))
        if realtime:
            scheduler.tick()
        packets.append(dict(tc=accepted, tm=reply.hex()))
        if (
            realtime
            and live
            and (i % max(1, round(0.5 / cfg.dt)) == 0 or i + 1 == cfg.cycles)
        ):
            live(
                dict(
                    cycles=i + 1,
                    loss=dropped,
                    duplicates_rejected=dupes,
                    errors=errors,
                    watchdog=watchdog,
                    timing=dict(scheduler.report(), max_command_latency_s=max(latency)),
                )
            )
        progress((i + 1) / cfg.cycles)
    timing = (
        scheduler.report()
        if realtime
        else dict(mean_cycle_s=cfg.dt, max_jitter_s=0.0, missed_deadlines=0)
    )
    if realtime:
        elapsed = now() - scheduler.start
        used = time.thread_time() - cpu
        timing.update(
            thread_cpu_s=used,
            max_command_latency_s=max(latency),
            elapsed_wall_s=elapsed,
            thread_cpu_fraction=used / elapsed if elapsed > 0 else None,
        )
    return dict(
        clock=cfg.clock,
        cycles=cfg.cycles,
        packets=packets,
        events=events,
        loss=dropped,
        duplicates_rejected=dupes,
        errors=errors,
        watchdog=watchdog,
        timing=timing,
        verdict="FAIL" if errors or watchdog or timing["missed_deadlines"] else "PASS",
    )


def exact(sock, n):
    data = bytearray()
    while len(data) < n:
        piece = sock.recv(n - len(data))
        if not piece:
            raise EOFError("Connection closed")
        data.extend(piece)
    return bytes(data)


def receive(sock):
    n = struct.unpack("!H", exact(sock, 2))[0]
    if not 13 <= n <= 1039:
        raise ValueError("Invalid TCP frame length")
    raw = exact(sock, n)
    decode(raw)
    return raw


def send(sock, raw):
    decode(raw)
    sock.sendall(struct.pack("!H", len(raw)) + raw)


def exchange(sock, raw):
    send(sock, raw)
    return telemetry(receive(sock))


def serve_tcp(listener, cycles, dt=0.1, timeout=0.5):
    if listener.getsockname()[0] != "127.0.0.1" or not 1 <= cycles <= 100000:
        raise ValueError("Loopback only")
    b = Bridge(dt, timeout)
    listener.settimeout(10)
    peer, _ = listener.accept()
    with peer:
        peer.settimeout(timeout)
        for _ in range(cycles):
            try:
                raw = receive(peer)
            except socket.timeout:
                send(peer, b.step(expired=True))
                return
            send(peer, b.step(raw))
