"""Example external feedback client for the default local bridge."""

import socket

from spaceforge_mvp.analysis.sil.bridge import command, reference, telemetry


def main():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.connect(("127.0.0.1", 18742))
        sock.settimeout(2.0)
        raw = command(0, 0.0, [0, 0, 0])
        for i in range(50):
            sock.send(raw)
            obs = telemetry(sock.recv(1100))
            print(f"{obs[0]:.2f} s  yaw rate {obs[7]:.6f} rad/s  safe {obs[8]}")
            raw = reference(i + 1, obs)


if __name__ == "__main__":
    main()
