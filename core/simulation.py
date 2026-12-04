"""Simulation framework: plugin interface + built-in models. Pure Python, deterministic (seeded), hard budgets.

Budgets: max steps, CPU seconds (2 s on render-free, 10 s on local-full) and at most 200 stored samples, so a model can't
exhaust the 512 MB / 0.1 CPU free tier. Every result lists assumptions and its validity range and is labelled a simulation:
it is never presented as reality. The same engine provides the digital twin used for mandatory dry-runs of device commands.
"""
from __future__ import annotations

import math
import random
import time
from dataclasses import dataclass, field
from typing import Any, Callable

MAX_SAMPLES = 200
G = 9.80665


@dataclass
class Param:
    default: float
    lo: float
    hi: float
    unit: str = ""


@dataclass
class SimModel:
    name: str
    description: str
    params: dict[str, Param]
    assumptions: list[str]
    validity: str
    run: Callable[[dict, random.Random, "Budget"], dict]


class BudgetExceeded(Exception):
    pass


class Budget:
    def __init__(self, max_steps: int, max_cpu_s: float) -> None:
        self.max_steps, self.max_cpu_s, self.steps = max_steps, max_cpu_s, 0
        self._t0 = time.process_time()

    def tick(self, n: int = 1) -> None:
        self.steps += n
        if self.steps > self.max_steps:
            raise BudgetExceeded(f"step budget of {self.max_steps} reached")
        if self.steps % 256 == 0 and time.process_time() - self._t0 > self.max_cpu_s:
            raise BudgetExceeded(f"CPU budget of {self.max_cpu_s:g}s reached")


def cpu_budget() -> float:
    from core.profile import is_local_full
    return 10.0 if is_local_full() else 2.0


def _sample(series: list, n: int = 8) -> list:
    if len(series) <= n:
        return series
    idx = [round(i * (len(series) - 1) / (n - 1)) for i in range(n)]
    return [series[i] for i in idx]


# ------------------------------------------------------------------ models
def _projectile(p, rng, b):
    v, ang, h, drag = p["speed"], math.radians(p["angle"]), p["height"], p["drag"]
    x, y, vx, vy, t, dt, pts, peak = 0.0, h, v * math.cos(ang), v * math.sin(ang), 0.0, 0.001, [], h
    while y >= 0:
        b.tick()
        sp = math.hypot(vx, vy)
        vx -= drag * sp * vx * dt
        vy -= (G + drag * sp * vy) * dt
        x, y, t = x + vx * dt, y + vy * dt, t + dt
        peak = max(peak, y)
        if b.steps % 50 == 0:
            pts.append((round(t, 2), round(x, 2), round(y, 2)))
    return {"range_m": round(x, 2), "flight_time_s": round(t, 2), "max_height_m": round(peak, 2), "samples(t,x,y)": _sample(pts)}


def _rc(p, rng, b):
    R, C, V = p["resistance_ohm"], p["capacitance_f"], p["voltage_v"]
    tau, dt, t, vc, pts = R * C, R * C / 1000, 0.0, 0.0, []
    while t < 5 * tau:
        b.tick()
        vc += (V - vc) / tau * dt
        t += dt
        if b.steps % 100 == 0:
            pts.append((round(t, 6), round(vc, 4)))
    return {"time_constant_s": tau, "v_at_1_tau": round(V * (1 - math.exp(-1)), 3), "v_final": round(vc, 3), "samples(t,vc)": _sample(pts)}


def _rl(p, rng, b):
    R, L, V = p["resistance_ohm"], p["inductance_h"], p["voltage_v"]
    tau, dt, t, i, pts = L / R, L / R / 1000, 0.0, 0.0, []
    while t < 5 * tau:
        b.tick()
        i += (V - R * i) / L * dt
        t += dt
        if b.steps % 100 == 0:
            pts.append((round(t, 6), round(i, 5)))
    return {"time_constant_s": tau, "i_final_a": round(i, 4), "i_steady_state_a": V / R, "samples(t,i)": _sample(pts)}


def _orbit(p, rng, b):
    GM, r0, e = 3.986004418e14, p["altitude_km"] * 1000 + 6.371e6, p["eccentricity_boost"]
    v0 = math.sqrt(GM / r0) * (1 + e)
    x, y, vx, vy = r0, 0.0, 0.0, v0
    period = 2 * math.pi * math.sqrt(r0 ** 3 / GM)
    dt, steps = period / 2000, int(p["orbits"] * 2000)
    e0 = 0.5 * v0 ** 2 - GM / r0
    ax, ay = -GM * x / r0 ** 3, 0.0
    pts = []
    for _ in range(steps):                                  # velocity Verlet
        b.tick()
        x, y = x + vx * dt + 0.5 * ax * dt * dt, y + vy * dt + 0.5 * ay * dt * dt
        r3 = math.hypot(x, y) ** 3
        nax, nay = -GM * x / r3, -GM * y / r3
        vx, vy = vx + 0.5 * (ax + nax) * dt, vy + 0.5 * (ay + nay) * dt
        ax, ay = nax, nay
        if b.steps % 100 == 0:
            pts.append((round(math.hypot(x, y) / 1000, 1),))
    e1 = 0.5 * (vx * vx + vy * vy) - GM / math.hypot(x, y)
    return {"circular_period_min": round(period / 60, 2), "energy_drift_relative": abs((e1 - e0) / e0), "radius_km_samples": _sample(pts)}


def _queue(p, rng, b):
    lam, mu, n = p["arrival_rate"], p["service_rate"], int(p["customers"])
    t_arr, free, waits = 0.0, 0.0, []
    for _ in range(n):
        b.tick()
        t_arr += rng.expovariate(lam)
        start = max(t_arr, free)
        waits.append(start - t_arr)
        free = start + rng.expovariate(mu)
    rho = lam / mu
    return {"utilisation_rho": round(rho, 3), "avg_wait_simulated": round(sum(waits) / n, 3),
            "avg_wait_theory_Wq": round(rho / (mu - lam), 3) if rho < 1 else "unbounded (rho >= 1)"}


def _mc_pi(p, rng, b):
    n, inside = int(p["samples"]), 0
    for _ in range(n):
        b.tick()
        x, y = rng.random(), rng.random()
        inside += x * x + y * y <= 1.0
    est = 4 * inside / n
    return {"pi_estimate": round(est, 5), "abs_error": round(abs(est - math.pi), 5), "expected_error_scale": round(1.64 / math.sqrt(n), 5)}


def _sir(p, rng, b):
    N, beta, gamma, days = p["population"], p["beta"], p["gamma"], int(p["days"])
    S, I, R, dt, pts, peak, peak_day = N - p["initial_infected"], p["initial_infected"], 0.0, 0.1, [], 0.0, 0.0
    for step in range(int(days / dt)):
        b.tick()
        new_inf, new_rec = beta * S * I / N * dt, gamma * I * dt
        S, I, R = S - new_inf, I + new_inf - new_rec, R + new_rec
        if I > peak:
            peak, peak_day = I, step * dt
        if step % 100 == 0:
            pts.append((round(step * dt), round(S), round(I), round(R)))
    return {"R0": round(beta / gamma, 2), "peak_infected": round(peak), "peak_day": round(peak_day, 1),
            "final_recovered": round(R), "total_conserved": round(S + I + R), "samples(day,S,I,R)": _sample(pts)}


def _grid_robot(p, rng, b):
    size, obstacles, pos, trail, collisions = int(p["size"]), {(2, 2), (3, 2), (1, 4)}, (0, 0), [(0, 0)], 0
    cmds = [c for c in str(p.get("commands", "RRDDRR")).upper() if c in "UDLR"][:200]
    d = {"U": (0, -1), "D": (0, 1), "L": (-1, 0), "R": (1, 0)}
    for c in cmds:
        b.tick()
        nx, ny = pos[0] + d[c][0], pos[1] + d[c][1]
        if not (0 <= nx < size and 0 <= ny < size) or (nx, ny) in obstacles:
            collisions += 1
            continue
        pos = (nx, ny)
        trail.append(pos)
    return {"final_position": pos, "moves_made": len(trail) - 1, "blocked_moves": collisions, "obstacles": sorted(obstacles), "grid": f"{size}x{size}"}


MODELS: dict[str, SimModel] = {m.name: m for m in (
    SimModel("projectile", "Projectile motion with optional quadratic drag",
             {"speed": Param(20, 0.1, 1000, "m/s"), "angle": Param(45, 0, 90, "deg"), "height": Param(0, 0, 10000, "m"), "drag": Param(0, 0, 0.1, "1/m")},
             ["Flat Earth, constant gravity 9.80665 m/s^2", "Point mass", "Quadratic drag coefficient per unit mass (0 = vacuum)"],
             "Short ranges (< ~10 km), speeds well below the speed of sound", _projectile),
    SimModel("rc_circuit", "RC charging curve", {"resistance_ohm": Param(1000, 0.001, 1e9, "ohm"), "capacitance_f": Param(1e-6, 1e-12, 10, "F"), "voltage_v": Param(5, 0, 1000, "V")},
             ["Ideal resistor and capacitor", "Step input from 0 V", "Capacitor starts empty"], "Low frequency, ideal components", _rc),
    SimModel("rl_circuit", "RL current rise", {"resistance_ohm": Param(10, 0.001, 1e9, "ohm"), "inductance_h": Param(0.01, 1e-9, 100, "H"), "voltage_v": Param(5, 0, 1000, "V")},
             ["Ideal inductor, no core saturation"], "Ideal components", _rl),
    SimModel("orbit", "Two-body circular/elliptical orbit around Earth", {"altitude_km": Param(400, 160, 40000, "km"), "orbits": Param(1, 0.1, 20, ""), "eccentricity_boost": Param(0, 0, 0.4, "")},
             ["Earth as a point mass, no atmosphere, no other bodies", "Velocity Verlet integration"], "Orbits above the atmosphere", _orbit),
    SimModel("queue", "M/M/1 queue (discrete-event)", {"arrival_rate": Param(0.8, 0.001, 1000, "per s"), "service_rate": Param(1.0, 0.001, 1000, "per s"), "customers": Param(5000, 10, 200000, "")},
             ["Poisson arrivals, exponential service, one server, FIFO"], "Stable only when arrival rate < service rate", _queue),
    SimModel("monte_carlo_pi", "Monte Carlo estimate of pi", {"samples": Param(20000, 100, 2_000_000, "")}, ["Uniform random points in the unit square"], "Error shrinks like 1/sqrt(n)", _mc_pi),
    SimModel("sir", "SIR epidemic compartment model", {"population": Param(1_000_000, 10, 1e10, ""), "beta": Param(0.4, 0.0, 5, "1/day"), "gamma": Param(0.1, 0.001, 5, "1/day"), "days": Param(160, 1, 1000, "days"), "initial_infected": Param(10, 1, 1e9, "")},
             ["Homogeneous mixing, no births/deaths, permanent immunity", "Euler integration (dt = 0.1 day)"], "A teaching model, NOT a forecast of any real outbreak", _sir),
    SimModel("grid_robot", "Robot on a small 2D grid", {"size": Param(6, 3, 30, "cells"), "commands": Param(0, 0, 0)},
             ["Discrete moves U/D/L/R, fixed obstacles at (2,2), (3,2), (1,4)", "Moves into walls/obstacles are blocked"], "Toy world for planning checks", _grid_robot),
)}


def simulate(name: str, overrides: dict | None = None, seed: int = 0, max_steps: int = 300_000) -> dict:
    m = MODELS.get(name)
    if m is None:
        return {"ok": False, "error": f"unknown model {name!r}", "models": sorted(MODELS)}
    params, warnings = {}, []
    for k, spec in m.params.items():
        v = (overrides or {}).get(k, spec.default)
        if k == "commands":
            params[k] = v
            continue
        try:
            v = float(v)
        except (TypeError, ValueError):
            return {"ok": False, "error": f"{k} must be a number"}
        if not spec.lo <= v <= spec.hi:
            return {"ok": False, "error": f"{k}={v:g} is outside the valid range {spec.lo:g}..{spec.hi:g} {spec.unit}"}
        params[k] = v
    for k in (overrides or {}):
        if k not in m.params:
            warnings.append(f"ignored unknown parameter {k!r}")
    rng, budget = random.Random(seed), Budget(max_steps, cpu_budget())
    try:
        out = m.run(params, rng, budget)
        stopped = ""
    except BudgetExceeded as exc:
        out, stopped = {}, str(exc)
    return {"ok": not stopped, "model": name, "params": params, "seed": seed, "steps": budget.steps, "results": out,
            "stopped": stopped, "warnings": warnings, "assumptions": m.assumptions, "validity": m.validity,
            "disclaimer": "This is a simulation under the assumptions above, not a measurement or a prediction of reality."}


def render(r: dict) -> str:
    if not r.get("model"):
        return f"Simulation problem: {r.get('error')}" + (f". Models: {', '.join(r['models'])}" if r.get("models") else "")
    if r["stopped"]:
        return f"Stopped: {r['stopped']} (after {r['steps']} steps). Try fewer steps/samples. No result is reported for an incomplete run."
    lines = [f"Simulation: {r['model']} (seed {r['seed']}, {r['steps']} steps)"]
    lines += [f"{k}: {v}" for k, v in r["results"].items()]
    lines += ["Assumptions: " + "; ".join(r["assumptions"]), "Valid for: " + r["validity"]] + [f"Warning: {w}" for w in r["warnings"]]
    lines.append(r["disclaimer"])
    return "\n".join(lines)


# ------------------------------------------------------------------ digital twin (used by the device hub for dry-runs)
def twin_predict(manifest: dict, state: dict, command: dict) -> dict:
    """Predict the state after a device command from its manifest limits. Pure function; touches no real device."""
    cap = manifest.get("commands", {}).get(command.get("name", ""))
    if cap is None:
        return {"ok": False, "violations": [f"unknown command {command.get('name')!r}"], "state": state}
    new, violations = dict(state), []
    for k, spec in cap.get("params", {}).items():
        v = command.get("args", {}).get(k)
        if v is None:
            violations.append(f"missing {k}")
            continue
        if "min" in spec and v < spec["min"] or "max" in spec and v > spec["max"]:
            violations.append(f"{k}={v} outside {spec.get('min')}..{spec.get('max')}")
        elif cap.get("sets") == k:
            new[k] = v
    if "sets_state" in cap:
        new.update(cap["sets_state"])
    for k, lim in manifest.get("limits", {}).items():
        if k in new and isinstance(new[k], (int, float)) and "max" in lim and new[k] > lim["max"]:
            violations.append(f"{k} would exceed hard limit {lim['max']}")
    return {"ok": not violations, "violations": violations, "state": new}
