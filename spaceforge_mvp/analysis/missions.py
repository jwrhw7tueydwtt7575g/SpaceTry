"""Six-degree-of-freedom propagation with synchronized event and resource histories."""

import math
from datetime import timedelta
from .forces import illumination, solar_discs
from dataclasses import replace

import numpy as np

from .actuators import engine, jet, magnetic_torque, wheel_rate
from .attitude import derivative, gravity_gradient
from .constants import BODIES_3D, G0
from .forces import Analytic, air, density, gfc, magnetic, perturbations, shadow, total
from .frames import J2000, cartesian, gmst, matrix, rz, unit, utc
from .gnc import control, guidance
from .integrator import configured_solver
from .power_thermal import budget
from .sensors import measure
from .state import STATE_ATOL, State


class Cancelled(Exception):
    pass


def launch_state(c, b, craft, offset):
    alt = {"leo": 400, "meo": 20200, "geo": 35786.0}.get(
        c.mission, c.altitude_km
    ) * 1000
    inc = math.radians(c.inclination) if c.mission != "geo" else 0.0
    p = b.radius + alt
    if c.mission == "geo":
        p = (b.mu / b.spin**2) ** (1 / 3)
    e = c.eccentricity if c.mission in ("orbit", "leo", "meo") else 0.0
    r, v = cartesian(b.mu, p / (1 - e), e, inc, 0, 0, 0)
    n = math.sqrt(b.mu / p**3)

    def target(t):
        u = n * t
        return r * math.cos(u) + v * math.sin(u) / n, v * math.cos(
            u
        ) - r * n * math.sin(u)

    if c.mission in ("dock", "stationkeeping"):
        x = r - 20 * unit(v)
        speed = v.copy()
    elif c.mission in ("launch", "descent"):
        x = np.array([b.radius + (0.001 if c.mission == "launch" else alt), 0.0, 0.0])
        speed = (
            np.array([0.0, b.spin * b.radius, 0.0])
            if c.mission == "launch"
            else np.array([-30.0, 0.0, 0.0])
        )
    else:
        x = r.copy()
        speed = v.copy()
        if c.mission == "insertion":
            speed += unit(v) * abs(c.delta_v)
    x += unit(x) * offset.get("position_m", 0.0)
    speed += unit(speed) * offset.get("speed_mps", 0.0)
    return State(
        x,
        speed,
        craft.dry,
        craft.fuel,
        rate=(0.0, 0.0, c.initial_rate),
        battery_wh=craft.battery_wh * 0.8,
    ).vector(), target


def simulate(
    c,
    offset=None,
    cancel=lambda: False,
    progress=lambda fraction: None,
    provider=None,
    atmosphere=None,
    history_samples=360,
    dynamic_atmosphere=None,
    weather_at=None,
):
    offset = offset or {}
    if type(history_samples) is not int or not 2 <= history_samples <= 20000:
        raise ValueError("history_samples must be an integer in [2, 20000]")
    b = BODIES_3D[c.body]
    craft = c.craft()
    craft = replace(
        craft,
        **{
            k: getattr(craft, k) * (1 + offset[k])
            for k in ("dry", "fuel", "thrust", "isp", "cd", "cr")
            if k in offset
        },
        gyro_bias=craft.gyro_bias + offset.get("gyro_bias", 0),
    )
    if craft.dry <= c.drop_kg:
        raise ValueError("Dispersed mass below separation mass")
    ep = provider or Analytic()
    utc_days = (utc(c.epoch) - J2000).total_seconds() / 86400
    days = utc_days
    scale = 1 + offset.get("density", 0.0)
    if hasattr(ep, "et"):
        days = ep.et(c.epoch.removesuffix("Z")) / 86400
    start = utc(c.epoch)
    if dynamic_atmosphere is not None and (atmosphere is not None or c.body != "earth" or not c.drag):
        raise ValueError("Select Earth drag and one atmosphere provider")
    if weather_at is not None and dynamic_atmosphere is None:
        raise ValueError("Weather requires a dynamic atmosphere")

    def density_fn(t, r):
        if dynamic_atmosphere is None:
            return density(c.body, np.linalg.norm(r)-b.radius, atmosphere)
        epoch = (start+timedelta(seconds=t)).isoformat().replace("+00:00","Z")
        weather = weather_at(epoch) if weather_at else None
        rho = dynamic_atmosphere.density_at(c.body, rz(-angle(t)) @ r, epoch, weather)
        if isinstance(rho,bool) or not isinstance(rho,(int,float)) or not math.isfinite(rho) or rho < 0:
            raise ValueError("Invalid dynamic density")
        return rho

    def field_at(t, r):
        if c.version == 1:
            return magnetic(r, b, c.equator_t)
        from .geomagnetic import igrf14, magnetic_potential_and_field_ecef
        dt = start+timedelta(seconds=t)
        jan = dt.replace(month=1,day=1,hour=0,minute=0,second=0,microsecond=0)
        year = dt.year + (dt-jan)/(jan.replace(year=dt.year+1)-jan)
        rot = rz(angle(t))
        return rot @ magnetic_potential_and_field_ecef(rot.T @ r, igrf14(), year)[1]

    models = perturbations(
        c.body,
        c.degree,
        craft.cd * craft.drag_area if c.drag else 0,
        craft.cr * craft.srp_area if c.srp else 0,
        c.third_body,
        days,
        scale,
        ep,
        gfc(c.gravity_file) if c.gravity_file else None,
        atmosphere,
        conical=c.version == 2, density_fn=density_fn,
    )
    solver = configured_solver(c, STATE_ATOL)
    inertia = np.array(craft.inertia)
    rng = np.random.default_rng(c.seed)
    x, target = launch_state(c, b, craft, offset)
    dry = craft.dry
    t = 0.0
    events = []
    history = []
    violations = set()
    hdot = np.zeros(3)
    mode = "coast"
    maxq = (0.0, 0.0)
    closest = math.inf
    sample = c.duration / history_samples
    next_sample = sample
    min_bat = x[17]
    low = high = x[18]

    def sun(t):
        return ep.position("sun", c.body, days + t / 86400)

    def angle(t):
        return (gmst(utc_days) if c.body == "earth" else 0) + b.spin * t

    def altitude(t, y):
        return np.linalg.norm(y[:3]) - b.radius

    def eclipse(t, y):
        if c.version == 2:
            a,beta,d = solar_discs(y[:3], sun(t), b.radius)
            return d-beta-a
        return shadow(y[:3], sun(t), b.radius)

    lat, lon = np.radians([c.station_lat, c.station_lon])
    site = b.radius * np.array(
        [math.cos(lat) * math.cos(lon), math.cos(lat) * math.sin(lon), math.sin(lat)]
    )

    def horizon(t, y):
        p = rz(angle(t)) @ site
        return p @ (y[:3] - p) / b.radius

    def dynamic(t, y):
        rel = air(y[:3], y[3:6], b)
        return 0.5 * density_fn(t, y[:3]) * scale * (rel @ rel)

    def separation(t, y):
        p, _ = target(t)
        if c.mission == "conjunction":
            p = (
                p
                + unit(p) * c.miss_m
                + np.array([0.0, 0.0, (t - c.duration / 2) * 100.0])
            )
        return np.linalg.norm(y[:3] - p)

    def event(name, at, **data):
        if len(events) < 512:
            events.append(dict(name=name, t=float(at), **data))
        else:
            violations.add("event log truncated")

    def record(t, y):
        fixed = rz(-angle(t)) @ y[:3]
        history.append(
            dict(
                t=float(t),
                r=y[:3].tolist(),
                v=y[3:6].tolist(),
                q=unit(y[6:10]).tolist(),
                omega=y[10:13].tolist(),
                wheel_rad_s=(y[13:16] / craft.wheel_inertia).tolist(),
                fuel_kg=float(max(y[16], 0)),
                mass_kg=float(dry + max(y[16], 0)),
                battery_wh=float(np.clip(y[17], 0, craft.battery_wh)),
                temperature_k=float(y[18]),
                altitude_m=float(altitude(t, y)),
                longitude=float(np.degrees(np.arctan2(fixed[1], fixed[0]))),
                latitude=float(np.degrees(np.arcsin(np.clip(unit(fixed)[2], -1, 1)))),
                eclipse=bool(eclipse(t, y) < 0),
                pressure_pa=float(dynamic(t, y)),
                mode=mode,
            )
        )

    if c.mission == "impulse":
        cost = (dry + x[16]) * (-math.expm1(-abs(c.delta_v) / (craft.isp * G0)))
        if cost > x[16]:
            violations.add("insufficient impulse propellant")
        else:
            x[16] -= cost
            x[3:6] += unit(x[3:6]) * c.delta_v
            event("impulse", 0, delta_v=c.delta_v, propellant_kg=cost)
    stage = False
    terminal = None
    burn = False
    active = False
    control_time = 0.0
    jet_force, jet_torque, jet_flow = jet(craft, c.rcs_duty, 1.0)

    def rhs(at, y):
        r = y[:3]
        v = y[3:6]
        mass = dry + max(0, y[16])
        acc, _ = total(models, at, r, v, mass)
        force = (
            guidance(c.mission, at, y, b, replace_dry, target, burn)
            if active
            else np.zeros(3)
        )
        torque = np.zeros(3)
        if c.gravity_gradient:
            torque += gravity_gradient(r, y[6:10], inertia, b.mu)
        if c.body_engine and active:
            body_force, engine_torque, _ = engine(craft, c.gimbal_rad, 1.0)
            force = matrix(y[6:10]) @ body_force
            torque += engine_torque
        flow = np.linalg.norm(force) / (craft.isp * G0)
        if c.rcs_duty and pulse:
            force += matrix(y[6:10]) @ jet_force
            torque += jet_torque
            flow += jet_flow
        if c.dipole_am2 and not offset.get("actuator_fault"):
            torque += magnetic_torque(
                [c.dipole_am2, 0, 0], matrix(y[6:10]).T @ field_at(at,r)
            )
        delta = sun(at)
        power, thermal = budget(
            craft,
            y[18],
            illumination(r,delta,b.radius) if c.version == 2 else shadow(r, delta, b.radius) >= 0,
            np.linalg.norm(delta - r),
            (b.radius / np.linalg.norm(r)) ** 2,
            albedo=c.albedo,
            ir=c.ir_w_m2 if c.body == "earth" else 0.0,
        )
        rate = np.empty_like(y)
        rate[:3] = v
        rate[3:6] = acc + force / mass
        rate[6:10], rate[10:13] = derivative(
            y[6:10], y[10:13], y[13:16], inertia, torque, hdot
        )
        rate[13:16] = hdot
        rate[16] = -flow
        rate[17:] = power, thermal
        return rate

    record(t, x)
    if c.mission in ("dock", "stationkeeping", "conjunction"):
        closest = separation(0, x)
    if altitude(0, x) < 0:
        violations.add("initial state underground")
    if offset.get("hazard"):
        violations.add("sampled hazard loss")
    if offset.get("sensor_fault"):
        violations.add("IMU unavailable")
    if offset.get("actuator_fault"):
        violations.add("actuator unavailable")
    maxq = (dynamic(0, x), 0)
    replace_dry = craft
    while t < c.duration and "initial state underground" not in violations:
        if cancel():
            raise Cancelled
        if solver.stats["accepted"] >= 50000:
            raise ValueError("Integration budget exceeded")
        if solver.stats["accepted"] % 20 == 0:
            progress(t / c.duration)
        stop = c.duration
        if c.stage_s and not stage:
            stop = min(stop, c.stage_s)
        burn = c.mission in ("finite", "insertion") and t < c.burn_s
        if burn:
            stop = min(stop, c.burn_s)
        if c.mission == "conjunction" and t < c.duration / 2:
            stop = min(stop, c.duration / 2)
        pulse = x[16] > 0 and not offset.get("actuator_fault")
        active = (
            (burn or c.mission in ("launch", "descent", "stationkeeping", "dock"))
            and x[16] > 0
            and not offset.get("actuator_fault")
        )
        if c.adcs or c.mission == "sil":
            if t >= control_time:
                control_time = min(t + 1.0, c.duration)
                obs = measure(
                    x,
                    sun(t),
                    field_at(t,x[:3])
                    if c.body == "earth"
                    else np.zeros(3),
                    rng,
                    craft,
                    "imu" if offset.get("sensor_fault") else None,
                )
                mode, torque = control(obs, inertia)
                hdot = (
                    wheel_rate(craft, x[13:16], torque, control_time - t)
                    if not offset.get("actuator_fault")
                    else np.zeros(3)
                )
            stop = min(stop, control_time)
        seg = solver.advance(rhs, t, x, stop)
        end = seg.end
        terminal = None
        for label, fn in [
            ("impact", altitude),
            ("depletion", lambda t, y: y[16]),
            ("capture", lambda t, y: separation(t, y) - 0.5),
        ]:
            if label == "capture" and c.mission != "dock":
                continue
            if fn(t, x) > 0 and fn(end, seg.at(end)) <= 0:
                end = seg.root(fn)
                terminal = label
        y = seg.at(end)
        crossings = [
            (eclipse, "eclipse entry", "eclipse exit"),
            (horizon, "LOS", "AOS"),
            (lambda t, y: y[:3] @ y[3:6], "apoapsis", "periapsis"),
        ]
        if c.altitude_event_km:
            crossings.append(
                (
                    lambda t, y: altitude(t, y) - 1000 * c.altitude_event_km,
                    "altitude descending",
                    "altitude ascending",
                )
            )
        for fn, down, up in crossings:
            left = fn(t, x)
            right = fn(end, y)
            if down == "apoapsis" and max(abs(left), abs(right)) < 10:
                continue
            if left < 0 <= right or left > 0 >= right:
                event(down if left > 0 else up, seg.root(fn))
        # Search a bracketed interior pressure maximum on the dense polynomial.
        mid = (t + end) / 2
        qmid = dynamic(mid, seg.at(mid))
        if (
            qmid > 0
            and qmid > min(dynamic(t, x), dynamic(end, y))
            and max(dynamic(t, x), qmid, dynamic(end, y)) >= maxq[0]
        ):
            lo, hi = t, end
            for _ in range(24):
                left = (2 * lo + hi) / 3
                right = (lo + 2 * hi) / 3
                if dynamic(left, seg.at(left)) < dynamic(right, seg.at(right)):
                    lo = left
                else:
                    hi = right
            peak = (lo + hi) / 2
            maxq = max(maxq, (dynamic(peak, seg.at(peak)), peak))
        while next_sample < end - 1e-8:
            record(next_sample, seg.at(next_sample))
            next_sample += sample
        t = end
        x = y
        x[6:10] = unit(x[6:10])
        x[17] = min(craft.battery_wh, max(0.0, x[17]))
        min_bat = min(min_bat, x[17])
        low = min(low, x[18])
        high = max(high, x[18])
        if x[17] <= 0:
            violations.add("battery depleted")
        if not 250 <= x[18] <= 340:
            violations.add("thermal envelope")
        if dynamic(t, x) > maxq[0]:
            maxq = dynamic(t, x), t
        if c.mission in ("dock", "stationkeeping", "conjunction"):
            closest = min(closest, separation(t, x))
        if terminal == "depletion":
            x[16] = 0.0
            event("depletion", t)
            if burn and t < c.burn_s - 1e-6:
                violations.add("burn incomplete")
        if stage is False and c.stage_s and t >= c.stage_s:
            dry -= c.drop_kg
            replace_dry = replace(craft, dry=dry)
            stage = True
            event("separation", t, drop_kg=c.drop_kg)
        if burn and t >= c.burn_s:
            event("burn end", t)
        if terminal in ("impact", "capture"):
            speed = np.linalg.norm(
                x[3:6] - (target(t)[1] if terminal == "capture" else np.zeros(3))
            )
            ok = speed <= (0.1 if terminal == "capture" else 2.0) and c.mission in (
                "dock",
                "descent",
            )
            event(
                "touchdown" if terminal == "impact" and ok else terminal,
                t,
                speed_mps=float(speed),
            )
            if not ok:
                violations.add("unsafe contact")
            break
    if c.mission == "dock" and terminal != "capture":
        violations.add("capture not reached")
    if c.mission == "descent" and terminal != "impact":
        violations.add("surface not reached")
    if c.mission == "stationkeeping" and separation(t, x) > 5:
        violations.add("outside station box")
    if c.mission == "conjunction" and closest < c.min_separation:
        violations.add("close approach")
    if c.mission in ("launch", "insertion"):
        radius = np.linalg.norm(x[:3])
        speed = np.linalg.norm(x[3:6])
        if (
            abs(radius - b.radius - c.altitude_km * 1000) > 20000
            or abs(speed - math.sqrt(b.mu / radius)) > 100
            or abs(unit(x[:3]) @ x[3:6]) > 50
        ):
            violations.add("orbit target missed")
    if (
        c.mission in ("finite", "insertion")
        and not craft.thrust * craft.fuel
        and c.burn_s
    ):
        violations.add("no propulsion")
    if c.mission in ("finite", "insertion") and t < c.burn_s:
        violations.add("burn truncated")
    if maxq[0] > 0:
        event("max-q (dense estimate)", maxq[1], pressure_pa=float(maxq[0]))
    record(t, x)
    return dict(
        history=history,
        events=sorted(events, key=lambda e: e["t"]),
        stats=solver.stats,
        summary=dict(
            success=not violations,
            violations=sorted(violations),
            fuel_used_kg=float(craft.fuel - x[16]),
            min_battery_wh=float(min_bat),
            temperature_k=[float(low), float(high)],
            closest_m=float(closest) if math.isfinite(closest) else None,
            final_altitude_m=float(altitude(t, x)),
            elapsed_s=t,
        ),
    )
