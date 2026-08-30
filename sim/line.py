"""True-parameter wiring for the synthetic line: the only place the ground
truth (including the injected drift schedule) is allowed to live.

Distribution choices, stated explicitly:
- Cycle times and failure-repair durations are lognormal, parametrized by
  method-of-moments from an intuitive (mean, coefficient of variation) pair,
  since duration data is positive and typically right-skewed (most cycles
  close to nominal, occasional slow ones), and this needs no closed-form ODE
  or root-finding (RK4/Newton-Raphson were considered and rejected earlier
  for this project: cycle-time variability is not governed by a differential
  equation, it is sampled).
- Failure interarrival times are exponential, the standard assumption for
  randomly-occurring unplanned stops at a constant underlying rate.
- A station's cycle-time coefficient of variation is assumed constant while
  its mean drifts (tool wear shifts the center, not the spread).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Callable

import numpy as np
import simpy

from sim.engine import SamplerSet, simulate
from sim.topology import LineTopology, load_config, load_topology


def _lognormal_params(mean: float, cv: float) -> tuple[float, float]:
    sigma2 = math.log(1.0 + cv**2)
    sigma = math.sqrt(sigma2)
    mu = math.log(mean) - sigma2 / 2.0
    return mu, sigma


def station_true_params(config: dict, station_id: int) -> dict:
    """Merged (defaults + override) raw config for one station. Only sim/line.py
    and sim/emit.py should call this: it exposes true parameters (including the
    drift schedule) that twin/flow.py must never see."""
    defaults = config["stations"]["defaults"]
    overrides = config["stations"].get("overrides", {})
    return {**defaults, **overrides.get(str(station_id), {})}


def drift_offset_s(params: dict, t_s: float) -> float:
    """True mean cycle-time offset from baseline at time t_s, 0 if no drift configured."""
    drift = params.get("drift")
    if not drift or not drift.get("enabled"):
        return 0.0
    start = drift["start_time_s"]
    if t_s < start:
        return 0.0
    ramp = drift["ramp_duration_s"]
    base = params["cycle_time_mean_s"]
    target = drift["target_cycle_time_s"]
    frac = 1.0 if ramp <= 0 else min(1.0, (t_s - start) / ramp)
    return frac * (target - base)


def make_cycle_time_sampler(rng: np.random.Generator, params: dict) -> Callable[[float], float]:
    base_mean = params["cycle_time_mean_s"]
    cv = params["cycle_time_cv"]

    def sampler(now_s: float) -> float:
        mean_s = base_mean + drift_offset_s(params, now_s)
        mu, sigma = _lognormal_params(mean_s, cv)
        return float(rng.lognormal(mu, sigma))

    return sampler


def make_failure_interarrival_sampler(rng: np.random.Generator, params: dict) -> Callable[[], float]:
    rate_per_hour = params["failure_rate_per_hour"]
    if rate_per_hour <= 0:
        return lambda: float("inf")
    mean_interarrival_s = 3600.0 / rate_per_hour
    return lambda: float(rng.exponential(mean_interarrival_s))


def make_failure_duration_sampler(rng: np.random.Generator, params: dict) -> Callable[[], float]:
    mu, sigma = _lognormal_params(params["failure_duration_mean_s"], params["failure_duration_cv"])
    return lambda: float(rng.lognormal(mu, sigma))


def build_true_samplers(config: dict, topology: LineTopology, rng: np.random.Generator) -> dict[int, SamplerSet]:
    samplers = {}
    for station in topology.stations:
        params = station_true_params(config, station.station_id)
        samplers[station.station_id] = SamplerSet(
            cycle_time=make_cycle_time_sampler(rng, params),
            failure_interarrival=make_failure_interarrival_sampler(rng, params),
            failure_duration=make_failure_duration_sampler(rng, params),
            rework_prob=params.get("rework_prob", 0.0),
        )
    return samplers


@dataclass
class RunOutput:
    events: list[dict] = field(default_factory=list)
    duration_s: float = 0.0
    seed: int = 0


def run_line(config: dict, duration_s: float, seed: int) -> RunOutput:
    rng = np.random.default_rng(seed)
    topology = load_topology(config)
    samplers = build_true_samplers(config, topology, rng)

    env = simpy.Environment()
    events: list[dict] = []
    simulate(env, topology, samplers, event_hook=events.append, rng=rng)
    env.run(until=duration_s)

    return RunOutput(events=events, duration_s=duration_s, seed=seed)


def run_line_from_path(config_path: str, duration_hours: float | None = None, seed: int | None = None) -> tuple[RunOutput, dict]:
    config = load_config(config_path)
    scenario = config.get("scenario", {})
    duration_s = (duration_hours if duration_hours is not None else scenario.get("duration_hours", 8)) * 3600.0
    seed = seed if seed is not None else scenario.get("seed", 42)
    return run_line(config, duration_s, seed), config
