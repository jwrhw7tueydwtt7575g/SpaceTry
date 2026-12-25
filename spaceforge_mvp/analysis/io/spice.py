"""Trusted operator-supplied kernels only. CSPICE's kernel pool is process-global."""

from pathlib import Path
from threading import RLock

import numpy as np

LOCK = RLock()


class Spice:
    def __init__(self, *paths):
        import spiceypy

        self.lib = spiceypy
        self.paths = []
        self.loaded = []
        for p in paths:
            p = Path(p).resolve(strict=True)
            if not p.is_file() or p.suffix.lower() not in (
                ".bsp",
                ".tls",
                ".tpc",
                ".bpc",
                ".tf",
            ):
                raise ValueError("Expected local kernel")
            self.paths.append(str(p))

    def __enter__(self):
        LOCK.acquire()
        try:
            for path in self.paths:
                self.lib.furnsh(path)
                self.loaded.append(path)
            return self
        except Exception:
            self.__exit__()
            raise

    def __exit__(self, *args):
        try:
            while self.loaded:
                self.lib.unload(self.loaded.pop())
        finally:
            LOCK.release()

    def et(self, utc):
        return self.lib.str2et(utc)

    def transform(self, source, destination, et, state):
        return self.lib.sxform(source, destination, et) @ np.asarray(state)

    def position(self, target, center, days, aberration="NONE"):
        if aberration not in ("NONE", "LT", "LT+S"):
            raise ValueError("aberration must be 'NONE', 'LT' or 'LT+S'")
        return (
            self.lib.spkpos(target, days * 86400.0, "J2000", aberration, center)[0]
            * 1000
        )


def _batch_worker(channel, paths, epochs):
    try:
        with Spice(*paths) as provider:
            rows = []
            for epoch in epochs:
                days = provider.et(epoch[:-1]) / 86400
                rows.append(
                    (
                        epoch,
                        days,
                        {
                            target: provider.position(target, "earth", days).tolist()
                            for target in ("sun", "moon")
                        },
                    )
                )
            channel.send(rows)
    except Exception:
        channel.send(None)
    finally:
        channel.close()


def isolated_grid(kernel, leap_seconds, epochs):
    """Run one bounded operator-only grid in a fresh process with a private CSPICE pool."""
    import multiprocessing
    from ..frames import utc

    if not isinstance(epochs, (tuple, list)) or not 1 <= len(epochs) <= 512:
        raise ValueError("Expected 1 to 512 epochs")
    paths = []
    for name, suffix in ((kernel, ".bsp"), (leap_seconds, ".tls")):
        path = Path(name)
        if (
            path.suffix.lower() != suffix
            or not path.is_file()
            or any(p.is_symlink() for p in (path, *path.parents))
            or ".." in path.parts
        ):
            raise ValueError("Invalid operator kernel")
        paths.append(str(path.resolve()))
    for epoch in epochs:
        utc(epoch)
    ctx = multiprocessing.get_context("spawn")
    reader, writer = ctx.Pipe(duplex=False)
    process = ctx.Process(target=_batch_worker, args=(writer, paths, epochs))
    process.start()
    writer.close()
    try:
        if not reader.poll(45):
            raise TimeoutError("SPICE grid timed out")
        result = reader.recv()
        if result is None:
            raise ValueError("Check SPICE installation, kernels and epoch coverage")
        return result
    except EOFError:
        raise ValueError("SPICE worker exited before returning results") from None
    finally:
        reader.close()
        process.join(1)
        if process.is_alive():
            process.kill()
            process.join()
        process.close()
