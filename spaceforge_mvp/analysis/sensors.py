import numpy as np

from .frames import matrix, unit


def measure(x, sun, field, rng, craft, fault=None, resolution=1e-7):
    """Body vectors, gyro in rad/s and a noisy Cartesian navigation fix."""
    if resolution <= 0 or fault not in (None, "imu", "star", "sun", "gnss", "mag"):
        raise ValueError("Invalid sensor setup")
    rot = matrix(x[6:10]).T

    def read(v, sigma):
        return np.round((v + rng.normal(0, sigma, len(v))) / resolution) * resolution

    obs = dict(
        imu=read(x[10:13] + craft.gyro_bias, craft.gyro_sigma),
        star=unit(read(x[6:10], 1e-5)),
        sun=unit(read(rot @ unit(sun - x[:3]), 0.001)),
        gnss=read(x[:6], 0.1),
        mag=read(rot @ field, 1e-8),
    )
    if fault:
        obs[fault] = None
    return obs
