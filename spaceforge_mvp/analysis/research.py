"""Fixed-size, stateless screening tools. No file paths or executable expressions."""

import json
import math
from importlib.util import find_spec

import numpy as np

from .aerodynamics import sentman_flat_plate
from .conjunction import conjunction_risk
from .constants import BODIES_3D
from .earth_orientation import EopTable, EopRecord, mjd_utc, icrf_to_itrs_matrix
from .filter_consistency import evaluate_consistency
from .geomagnetic import igrf14, magnetic_potential_and_field_ecef
from .gravity_field import SphericalHarmonicField, pines_gravity
from .uq import sample_correlated_normal

NOTICE = "Decision support only. Not flight certification."
TOOLS = {
    "conjunction": (
        "Encounter probability",
        "Linear relative motion at closest approach. Supply combined position covariance in m². No orbit uncertainty propagation.",
        dict(
            r_rel_m=[100, 0, 0],
            v_rel_mps=[0, 14000, 0],
            cov_combined_m2=[[400, 0, 0], [0, 900, 0], [0, 0, 1600]],
            hbr_m=10.0,
        ),
    ),
    "geomagnetic": (
        "IGRF-14 field",
        "Geocentric Earth-fixed vector. Main field only, no external currents or sensor bias.",
        dict(r_ecef_m=[6771200, 0, 0], decimal_year=2025.0),
    ),
    "gravity_field": (
        "Earth gravity",
        "Pines evaluation of built-in zonals through degree 6. No tesserals, tides or centrifugal terms.",
        dict(r_ecef_m=[6771200, 0, 0], degree=2),
    ),
    "earth_orientation": (
        "Earth orientation",
        "GCRS to ITRS. Replace example EOP with observations for the supplied UTC epoch. No pole offsets dX or dY.",
        dict(
            epoch="2025-01-01T00:00:00Z",
            xp_arcsec=0.144063,
            yp_arcsec=0.305108,
            dut1_s=0.0462673,
            model="legacy",
        ),
    ),
    "aerodynamics": (
        "Free molecular plate",
        "Sentman model, two-sided plate. Angle in radians from edge-on to normal incidence.",
        dict(
            angle_of_attack_rad=0.5,
            speed_ratio=7.0,
            wall_temp_k=300.0,
            ambient_temp_k=900.0,
            accommodation=1.0,
        ),
    ),
    "filter_consistency": (
        "Filter consistency",
        "Independent NEES or NIS values, common degrees of freedom. A consistency check cannot establish estimator accuracy.",
        dict(values=[2.5, 3.0, 3.5, 2.9], dof_per_sample=3, alpha=0.05),
    ),
    "uq": (
        "Correlated sampling",
        "Two Gaussian variables. Supply a positive definite 2×2 covariance. Up to 128 draws.",
        dict(mean=[0, 0], cov=[[1, 0.6], [0.6, 1]], n=8, seed=1),
    ),
}


def catalog():
    return {
        name: dict(title=title, boundary=note, example=example, notice=NOTICE)
        for name, (title, note, example) in TOOLS.items()
    }


def _validate(x, sample):
    if isinstance(sample, list):
        if type(x) is not list or len(x) != len(sample):
            raise ValueError("Check vector or matrix dimensions")
        for value, expected in zip(x, sample):
            _validate(value, expected)
    elif isinstance(sample, str):
        if type(x) is not str or len(x) > 40:
            raise ValueError("Expected short text")
    elif type(x) not in (int, float) or not math.isfinite(x) or abs(x) > 1e12:
        raise ValueError("Expected bounded finite numbers")


def _json(x):
    if isinstance(x, (np.ndarray, np.generic)):
        return x.tolist()
    raise ValueError("Unexpected result type")


def calculate(tool, data):
    if (
        tool not in TOOLS
        or type(data) is not dict
        or data.keys() != TOOLS[tool][2].keys()
    ):
        raise ValueError("Check tool and input fields")
    for key, example in TOOLS[tool][2].items():
        if key == "values":
            if not isinstance(data[key], list) or not 1 <= len(data[key]) <= 128:
                raise ValueError("Supply 1 to 128 values")
            example = [0.0] * len(data[key])
        _validate(data[key], example)
    if "r_ecef_m" in data and not 6.35e6 <= np.linalg.norm(data["r_ecef_m"]) <= 1e8:
        raise ValueError("Check ECEF radius")
    if tool == "conjunction":
        result = conjunction_risk(**data)
    elif tool == "geomagnetic":
        potential, field = magnetic_potential_and_field_ecef(model=igrf14(), **data)
        result = dict(potential_t_m=potential, field_nt=field * 1e9)
    elif tool == "gravity_field":
        body = BODIES_3D["earth"]
        if type(data["degree"]) is not int or not 2 <= data["degree"] <= 6:
            raise ValueError("Degree must be 2 to 6")
        gravity = SphericalHarmonicField.from_zonals(
            body.mu, body.reference_radius, body.zonals
        )
        potential, acc = pines_gravity(data["r_ecef_m"], gravity, data["degree"])
        result = dict(potential_m2_s2=potential, acceleration_m_s2=acc)
    elif tool == "earth_orientation":
        epoch = data["epoch"]
        row = EopRecord(
            mjd_utc(epoch), data["xp_arcsec"], data["yp_arcsec"], data["dut1_s"]
        )
        if data["model"] == "iau2006" and find_spec("erfa") is None:
            raise ValueError("Install pyerfa for IAU 2006")
        result = dict(
            model=data["model"],
            rotation=icrf_to_itrs_matrix(epoch, EopTable([row]), model=data["model"]),
        )
    elif tool == "aerodynamics":
        result = sentman_flat_plate(**data)
    elif tool == "filter_consistency":
        if (
            type(data["dof_per_sample"]) is not int
            or not 1 <= data["dof_per_sample"] <= 18
            or not 0.001 <= data["alpha"] <= 0.25
        ):
            raise ValueError("Check degrees of freedom and significance")
        result = evaluate_consistency(**data)
    else:
        if type(data["n"]) is not int or not 1 <= data["n"] <= 128:
            raise ValueError("Check sample count")
        result = dict(samples=sample_correlated_normal(**data))
    return dict(
        result=json.loads(json.dumps(result, default=_json, allow_nan=False)),
        boundary=TOOLS[tool][1],
        notice=NOTICE,
    )
