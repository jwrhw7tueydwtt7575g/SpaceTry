"""Fixed model profiles with narrow, reproducible workbench inputs."""

from pydantic import Field
from ..product.routes import Data
from ..analysis.config import Config

NOTICE = "Decision support only. Not flight certification."


class Ground(Data):
    latitude_deg: float = Field(0, ge=-90, le=90)
    longitude_deg: float = Field(0, ge=-180, le=180)
    mask_deg: float = Field(10, ge=0, le=80)


class Estimation(Data):
    seed: int = Field(7, ge=0, le=2147483647)
    sample_count: int = Field(60, ge=10, le=120)


class Thermal(Data):
    internal_w: float = Field(20, ge=0, le=500)
    max_k: float = Field(320, ge=250, le=400)


class Trajectory(Data):
    target_mps: float = Field(50, ge=1, le=50)


class Loopback(Data):
    seed: int = Field(1, ge=0, le=2147483647)
    cycles: int = Field(20, ge=2, le=60)
    loss: float = Field(0, ge=0, le=1)
    duplicate: float = Field(0, ge=0, le=1)
    corrupt: float = Field(0, ge=0, le=1)


class Apophis(Data):
    """Fixed JPL fixture with no user-supplied paths or overrides."""


PROFILES: dict[str, type[Data]] = dict(
    apophis=Apophis,
    ground=Ground,
    estimation=Estimation,
    thermal=Thermal,
    trajectory=Trajectory,
    hil=Loopback,
)
BOUNDARIES = dict(
    apophis="JPL solution 220, April 2029 geocentric TDB arc. Same-source consistency study only. No spacecraft collision probability.",
    ground="LEO 6000 s, 30 s samples. Geometric visibility only, no RF closure.",
    estimation="Synthetic GNSS, 600 s LEO. Positive semidefinite covariance does not establish accuracy.",
    thermal="Two lumped nodes starting at 290 K, 600 s constant illumination. No test correlation.",
    trajectory="Single finite burn, 80 s two-body model. No operational targeting.",
    hil="Local software bench only — no hardware or RTOS timing.",
    sil="Simulated channels only. No hardware timing assurance.",
    analysis="Numerical simulation with configured forces and vehicle only. No flight correlation.",
    validation="Regression fixtures only. Skipped checks provide no coverage.",
)


def boundary(case):
    return " ".join(
        filter(
            None,
            [
                BOUNDARIES[case["kind"]],
                case.get("assumptions"),
                case.get("limitations"),
            ],
        )
    )


def bench(kind, settings):
    opts = PROFILES[kind].model_validate(settings, strict=True).model_dump()
    if kind == "apophis":
        from ..mission.encounters import apophis

        p = apophis()
        m = dict(
            range_difference_m=p["range_difference_m"],
            time_difference_s=p["time_difference_s"],
            max_position_error_m=p["max_position_error_m"],
            closest_m=1000*p["range_km"],
            success=1,  # Computation completed. Acceptance limits belong to requirements.
        )
    elif kind == "ground":
        from ..analysis.ground import plan_passes

        p = plan_passes(
            Config(duration=6000),
            opts["latitude_deg"],
            opts["longitude_deg"],
            opts["mask_deg"],
            30,
        )
        m = dict(
            pass_count=p["pass_count"],
            access_duration_s=p["access_duration_s"],
            success=int(p["pass_count"] > 0),
        )
    elif kind == "estimation":
        from ..analysis.estimation import run_orbit_ekf

        p = run_orbit_ekf(Config(), **opts)
        m = dict(
            position_error_m=p["final_position_error_m"],
            covariance_psd=int(p["covariance_psd_all_steps"]),
        )
        m["success"] = int(
            m["covariance_psd"]
            and m["position_error_m"] < p["initial_position_error_m"]
        )
    elif kind == "thermal":
        from ..analysis.power_thermal import ThermalNetwork, ThermalNode, ThermalLink

        net = ThermalNetwork(
            [
                ThermalNode("bus", 5000, 1, 0.3, 0.8),
                ThermalNode(
                    "payload",
                    2000,
                    0.2,
                    0.3,
                    0.8,
                    internal_w=opts["internal_w"],
                    max_temp_k=opts["max_k"],
                ),
            ],
            [ThermalLink("bus", "payload", conductance_w_k=3)],
        )
        p = net.simulate([290.0, 290.0], duration_s=600, dt_s=10)
        m = dict(
            max_temperature_k=p["nodes"]["payload"]["max_k"],
            success=int(p["within_limits"]),
        )
    elif kind == "trajectory":
        from ..analysis.trajectory import optimize_finite_burn

        p = optimize_finite_burn(
            Config(
                mission="finite",
                duration=80,
                step=0.5,
                tolerance=1e-10,
                vehicle={"fuel": 25.0},
            ),
            target_delta_v_mps=opts["target_mps"],
            tolerance_mps=0.1,
            max_iterations=20,
        )
        m = dict(
            delta_v_error_mps=p["delta_v_error_mps"],
            fuel_used_kg=p["fuel_used_kg"],
            success=int(p["converged"] and not p["violations"]),
        )
    else:
        from ..analysis.hil import run_loopback

        p = run_loopback(opts)
        m = dict(
            watchdog_cycles=p["watchdog_cycles"],
            rejected_commands=p["rejected_commands"],
            success=int(p["verdict"] == "PASS"),
        )
    return p, m
