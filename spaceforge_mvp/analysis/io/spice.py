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

    def position(self, target, center, days):
        return (
            self.lib.spkpos(target, days * 86400.0, "J2000", "NONE", center)[0] * 1000
        )
