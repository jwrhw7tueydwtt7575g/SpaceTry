"""Sun-tracking array and one isothermal node. SI except stored electrical Wh."""

import numpy as np

from .constants import AU, FLUX


def budget(craft, temp, lit, distance, view, albedo=0.3, ir=237.0):
    flux = (AU / distance) ** 2
    solar = craft.solar_w * flux * lit
    heater = craft.heater_w if temp < 270 else 0.0
    load = craft.load_w + heater
    area = craft.radiator
    absorbed = area * (
        0.12 * FLUX * flux * lit * (1 + albedo * view) + craft.emissivity * ir * view
    )
    radiated = area * craft.emissivity * 5.670374419e-8 * np.clip(temp, 0, 2000) ** 4
    return (solar - load) / 3600, (absorbed + load - radiated) / craft.heat_capacity
