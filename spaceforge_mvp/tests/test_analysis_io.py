import socket
import threading
from datetime import timedelta

import numpy as np
import pytest
from fastapi.testclient import TestClient

from spaceforge_mvp.analysis.config import Config
from spaceforge_mvp.analysis.io import oem, omm, tle
from spaceforge_mvp.analysis.missions import simulate
from spaceforge_mvp.analysis.sil.bridge import (
    Bridge,
    command,
    playback,
    reference,
    serve,
    telemetry,
)
from spaceforge_mvp.analysis.sil.ccsds import Packet, decode


def test_oem():
    c = Config(duration=36)
    raw = oem.trajectory(c, simulate(c)["history"])
    segment = oem.parse(raw)[0]
    assert oem.parse(oem.dumps([segment]))[0] == segment
    a, x = segment.samples[0]
    b, y = segment.samples[1]
    assert np.allclose(segment.at(a + (b - a) / 2), np.mean([x, y], axis=0))
    with pytest.raises(ValueError):
        segment.at(a - timedelta(seconds=1))
    second = Config(epoch="2025-01-01T00:01:00Z", duration=60)
    two = oem.parse(oem.trajectory(second, simulate(second)["history"]))[0]
    assert len(oem.parse(oem.dumps([segment, two]))) == 2
    for bad in [
        raw + "junk",
        raw.replace("UTC", "TAI"),
        raw.replace("META_STOP", ""),
        raw.replace("START_TIME", "STOP_TIME"),
        raw.replace("EME2000", ""),
        raw + "x" * 1048577,
        raw.replace("6771.0084", "nan"),
        "",
        raw + "\0",
    ]:
        with pytest.raises(ValueError):
            oem.parse(bad)


def test_omm():
    data = dict(
        zip(
            omm.KEYS,
            "3.0 2025-01-01T12:00:00Z TEST TEST 2025-001A EARTH TEME UTC SGP4 2025-01-01T12:00:00Z 15 0.01 20 30 40 50 0 U 12345 1 1 0 0 0".split(),
        )
    )
    assert omm.parse(omm.dumps(data)) == data
    with pytest.raises(ValueError):
        omm.dumps(dict(data, ECCENTRICITY="nan"))
    pytest.importorskip("sgp4")
    assert omm.satellite(omm.dumps(data)).satnum == 12345


def test_tle():
    pytest.importorskip("sgp4")
    # Vallado verification case, distributed in sgp4 2.24 SGP4-VER.TLE
    raw = "1 00005U 58002B   00179.78495062  .00000023  00000-0  28098-4 0  4753\n2 00005  34.2682 348.7242 1859667 331.7664  19.3264 10.82419157413667"
    sat = tle.parse(raw)
    assert tle.parse(tle.dumps(sat)).satnum == 5
    with pytest.raises(ValueError):
        tle.parse(raw[:-1] + "0")


def test_spice():
    pytest.importorskip("spiceypy")
    from spaceforge_mvp.analysis.io.spice import Spice

    with Spice() as s:
        assert np.allclose(
            s.transform("J2000", "J2000", 0.0, np.arange(6)), np.arange(6)
        )


def test_packet():
    for cmd in (True, False):
        p = Packet(cmd, 2046, 16383, 200, 2, b"hello")
        raw = p.encode()
        assert decode(raw) == p
        for n in range(len(raw)):
            with pytest.raises(ValueError):
                decode(raw[:n])
            with pytest.raises(ValueError):
                decode(raw[:n] + bytes([raw[n] ^ 1]) + raw[n + 1 :])
    for apid, seq in [(2047, 1), (-1, 0), (1, 16384)]:
        with pytest.raises(ValueError):
            Packet(True, apid, seq, 1, 1, b"").encode()
    now = [0.0]
    b = Bridge(clock=lambda: now[0])
    raw = command(0, 0, [0.1, 0, 0])
    assert telemetry(b.step(raw))[-1] == 0
    with pytest.raises(ValueError):
        b.step(raw)
    with pytest.raises(ValueError):
        b.step(command(1, -10, [0, 0, 0]))
    now[0] = 1
    assert telemetry(b.step())[-1] == 1


def test_loopback(tmp_path):
    file = tmp_path / "packets.jsonl"
    with (
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as server,
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client,
        file.open("w") as stream,
    ):
        server.bind(("127.0.0.1", 0))
        client.settimeout(2)
        worker = threading.Thread(
            target=serve, args=(server, 5), kwargs={"record": stream}, daemon=True
        )
        worker.start()
        raw = command(0, 0, [0, 0, 0])
        for i in range(5):
            client.sendto(raw, server.getsockname())
            obs = telemetry(client.recv(1100))
            raw = reference(i + 1, obs)
        worker.join(1)
        assert not worker.is_alive()
    assert playback(file) == 5 and obs[7] < 0.02


def test_websocket():
    from spaceforge_mvp.web.server import app

    with TestClient(app).websocket_connect("/api/analysis/sil") as ws:
        ws.send_bytes(command(0, 0, [0, 0, 0]))
        assert telemetry(ws.receive_bytes())[0] == 0.1
        assert telemetry(ws.receive_bytes())[-1] == 1
