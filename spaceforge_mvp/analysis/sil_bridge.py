"""Local UDP test instrument."""

import argparse
import json
import socket
from contextlib import nullcontext
from pathlib import Path

from .sil.bridge import playback, serve


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--config", required=True, type=Path)
    p.add_argument("--record", type=Path)
    p.add_argument("--playback", type=Path)
    args = p.parse_args()
    if args.config.stat().st_size > 4096:
        p.error("Config too large")
    c = json.loads(args.config.read_text())
    if (
        not isinstance(c, dict)
        or set(c) - {"port", "dt", "timeout", "realtime", "steps"}
        or type(c.get("realtime", False)) != bool
    ):
        p.error("Invalid configuration")
    if args.playback:
        print(
            playback(args.playback, c.get("dt", 0.1), c.get("timeout", 0.5)),
            "packets verified",
        )
        return
    port = c.pop("port", 18742)
    if type(port) != int or not 1024 <= port <= 65535:
        p.error("Invalid port")
    with (
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock,
        args.record.open("x") if args.record else nullcontext() as out,
    ):
        sock.bind(("127.0.0.1", port))
        print("Listening on loopback", port, flush=True)
        serve(sock, record=out, **c)


if __name__ == "__main__":
    main()
