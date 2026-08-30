"""The digital twin's forward-looking mechanism: estimate the line's current
state from observed events only, then Monte Carlo roll it forward to forecast
starve/block risk within a horizon.

This module imports only sim.topology and sim.engine, never sim.line: that is
the enforced firewall so the twin structurally cannot see the true drift
schedule, true failure rates, or any other ground truth. It only ever sees
what a real plant historian would expose (station-level cycle_start/
cycle_stop timestamps for well-instrumented stations, coarse checklist
timestamps for sensor-poor ones).

Key design decision: failures are not modelled as a separate stochastic
process inside the rollout. sim/engine.py already folds a failure's downtime
into the wall-clock cycle_time_s of whichever cycle it interrupted, so a
bootstrap of recently observed cycle durations already carries the combined
effect of ordinary variance and occasional failures. Re-modelling failures
separately on top of that would double-count them. (sim/line.py's own true
samplers still generate failures explicitly, since that's the ground-truth
generator; this is purely a twin-side simplification.)

Two more approximations, stated openly:
1. Mid-rollout restart: any station currently mid-cycle at T is treated as
   just starting a fresh cycle at the start of the rollout, rather than
   sampling from a residual/conditional distribution. Simpler, slightly biased.
2. Rollouts are treated as i.i.d. Monte Carlo draws, each with its own RNG
   stream (via numpy's SeedSequence.spawn), so they are not correlated
   through a shared global generator.

Rejected alternatives: closed-form queueing formulas (e.g. M/M/1-style)
require steady-state and independence assumptions that break under drift and
finite buffers; enumerating the full WIP state space across 40 stations is
combinatorially unnecessary for a hackathon prototype. Discrete-event Monte
Carlo reusing sim/engine.py is the simplest approach that stays mechanically
consistent with how the real line is simulated.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field

import numpy as np
import pandas as pd
import simpy

from sim.engine import SamplerSet, simulate
from sim.topology import LineTopology

MIN_SAMPLES = 5  # below this, an estimated cycle-time pool is too thin to trust; fall back instead
FALLBACK_CV = 0.15  # wider than a typical rich station's ~0.08, to reflect genuine epistemic uncertainty
DEFAULT_WINDOW_S = 1800.0  # look back 30 minutes of observed history when estimating current state
MIN_EPISODE_S = 120.0  # a starve/block episode must last at least this long to count as a forecastable
                        # disruption; a buffer that happens to be empty for a few seconds right now is
                        # not a useful "forecast" of anything, it is just the current instant re-stated


def _lognormal_params(mean: float, cv: float) -> tuple[float, float]:
    # duplicated from sim/line.py deliberately: this module must not import sim.line at all,
    # even for an innocuous math helper, to keep the ground-truth firewall unambiguous.
    sigma2 = math.log(1.0 + cv**2)
    sigma = math.sqrt(sigma2)
    mu = math.log(mean) - sigma2 / 2.0
    return mu, sigma


@dataclass
class ObservedState:
    t_s: float
    buffer_wip: dict[int, int]  # station_id i (1..n-1) -> units sitting in the buffer after station i
    station_busy_unit: dict[int, object]  # station_id -> unit_id currently in process, or None if idle/unknown
    estimated_cycle_samples: dict[int, np.ndarray] = field(repr=False)  # bootstrap pool per station


def estimate_state(events_df: pd.DataFrame, t_s: float, topology: LineTopology,
                    window_s: float = DEFAULT_WINDOW_S) -> ObservedState:
    """Builds a snapshot of what the twin can infer from observed_events rows
    with timestamp_s <= t_s. Never touches ground truth."""
    df = events_df[events_df["timestamp_s"] <= t_s]
    window_start = t_s - window_s

    estimated_cycle_samples: dict[int, np.ndarray] = {}
    for station in topology.stations:
        sid = station.station_id
        sdf = df[df["station_id"] == sid]

        if station.sensor_tier == "rich":
            starts = sorted(sdf.loc[sdf["event_type"] == "cycle_start", "timestamp_s"].tolist())
            stops = sorted(sdf.loc[sdf["event_type"] == "cycle_stop", "timestamp_s"].tolist())
            # station processes one unit at a time, so chronological pairing is exact even
            # across rework re-tries, with no need for a cycle_seq/attempt key.
            n_pairs = min(len(starts), len(stops))
            durations = [stops[i] - starts[i] for i in range(n_pairs) if starts[i] >= window_start]
            pool = np.array(durations, dtype=float)
        else:
            ts = sorted(sdf.loc[sdf["event_type"] == "checklist", "timestamp_s"].tolist())
            ts_in_window = [x for x in ts if x >= window_start]
            pool = np.diff(ts_in_window) if len(ts_in_window) >= 2 else np.array([], dtype=float)

        if len(pool) < MIN_SAMPLES:
            # cold start, or a chronically sparse sensor-poor station: this is the seam a future
            # virtual-sensor module would improve. For now, fall back to the line's baseline takt
            # with an inflated spread rather than pretending we have a real estimate.
            cv = FALLBACK_CV if station.sensor_tier == "rich" else FALLBACK_CV * 2
            mu, sigma = _lognormal_params(topology.takt_baseline_s, cv)
            fallback_rng = np.random.default_rng(sid)  # deterministic per station id, not Python's hash()
            pool = fallback_rng.lognormal(mu, sigma, size=200)

        estimated_cycle_samples[sid] = pool

    # buffer WIP and currently-busy unit, from each unit's single most recent observed event.
    # A poor station never emits cycle_start, so we can never observe it as "busy" - only ever
    # as "cleared" (checklist) - which is an honest blind spot, not an oversight: we cannot tell
    # whether a sensor-poor station currently has a unit in process or is sitting idle.
    buffer_wip: dict[int, int] = {i: 0 for i in range(1, topology.n_stations)}
    station_busy_unit: dict[int, object] = {s.station_id: None for s in topology.stations}

    if not df.empty:
        last_events = df.sort_values("timestamp_s").groupby("unit_id").tail(1)
        for row in last_events.itertuples():
            sid = row.station_id
            if row.event_type == "cycle_start":
                station_busy_unit[sid] = row.unit_id
            elif sid < topology.n_stations:  # cycle_stop or checklist: unit cleared this station
                buffer_wip[sid] += 1

    return ObservedState(
        t_s=t_s,
        buffer_wip=buffer_wip,
        station_busy_unit=station_busy_unit,
        estimated_cycle_samples=estimated_cycle_samples,
    )


@dataclass
class ForecastEvent:
    station_id: int
    event_type: str  # "starve" | "block"
    confidence: float  # fraction of rollouts in which this occurred within the horizon
    eta_minutes: float | None  # median time-to-first-occurrence among rollouts that hit it


def _initial_buffer_units(observed_state: ObservedState, topology: LineTopology) -> dict[int, int]:
    seed = dict(observed_state.buffer_wip)
    for sid, unit in observed_state.station_busy_unit.items():
        # a unit mid-cycle at station sid is folded into the buffer just before it, so the
        # rollout's fresh cycle-time draw for that station starts as if the unit just arrived
        # (this is the "mid-rollout restart" approximation stated in the module docstring).
        if unit is not None and sid > 1:
            seed[sid - 1] = seed.get(sid - 1, 0) + 1
    for sid in list(seed.keys()):
        cap = topology.station(sid).downstream_buffer_capacity
        seed[sid] = min(seed[sid], cap)
    return seed


def _build_rollout_samplers(observed_state: ObservedState, rng: np.random.Generator) -> dict[int, SamplerSet]:
    samplers = {}
    for sid, pool in observed_state.estimated_cycle_samples.items():
        def cycle_time(now_s: float, pool: np.ndarray = pool) -> float:
            return float(rng.choice(pool))

        samplers[sid] = SamplerSet(
            cycle_time=cycle_time,
            failure_interarrival=lambda: float("inf"),  # see module docstring: already folded into `pool`
            failure_duration=lambda: 0.0,
            rework_prob=0.0,
        )
    return samplers


def _run_one_rollout(
    topology: LineTopology,
    samplers: dict[int, SamplerSet],
    initial_buffer_units: dict[int, int],
    horizon_s: float,
    rng: np.random.Generator,
) -> dict[tuple[int, str], float]:
    env = simpy.Environment()
    open_start: dict[tuple[int, str], float] = {}
    first_occurrence: dict[tuple[int, str], float] = {}

    def hook(e: dict) -> None:
        etype = e["type"]
        if etype in ("starve_start", "block_start"):
            key = (e["station_id"], "starve" if etype == "starve_start" else "block")
            open_start[key] = e["timestamp_s"]
        elif etype in ("starve_end", "block_end"):
            key = (e["station_id"], "starve" if etype == "starve_end" else "block")
            start_t = open_start.pop(key, None)
            if start_t is not None and e["duration_s"] >= MIN_EPISODE_S and key not in first_occurrence:
                first_occurrence[key] = start_t

    simulate(
        env,
        topology,
        samplers,
        event_hook=hook,
        rng=rng,
        spawn_interval=lambda: topology.takt_baseline_s,
        initial_buffer_units=initial_buffer_units,
    )
    env.run(until=horizon_s)
    # an episode still open when the horizon cuts off (never got its matching _end event) is not
    # scored even if already past MIN_EPISODE_S; a stated approximation that can slightly undercount
    # risk right at the horizon boundary, not worth the extra bookkeeping for a hackathon prototype.
    return first_occurrence


def forecast(
    observed_state: ObservedState,
    topology: LineTopology,
    horizon_minutes: float,
    n_rollouts: int,
    seed: int | None = None,
) -> list[ForecastEvent]:
    horizon_s = horizon_minutes * 60.0
    initial_buffer_units = _initial_buffer_units(observed_state, topology)

    child_seeds = np.random.SeedSequence(seed).spawn(n_rollouts)
    hits: dict[tuple[int, str], list[float]] = defaultdict(list)
    for child_seed in child_seeds:
        rng = np.random.default_rng(child_seed)
        samplers = _build_rollout_samplers(observed_state, rng)
        for key, t in _run_one_rollout(topology, samplers, initial_buffer_units, horizon_s, rng).items():
            hits[key].append(t)

    results = []
    for station in topology.stations:
        for event_type in ("starve", "block"):
            times = hits.get((station.station_id, event_type), [])
            confidence = len(times) / n_rollouts
            eta_minutes = float(np.median(times)) / 60.0 if times else None
            results.append(
                ForecastEvent(
                    station_id=station.station_id,
                    event_type=event_type,
                    confidence=confidence,
                    eta_minutes=eta_minutes,
                )
            )
    return results


def forecast_from_events(
    events_df: pd.DataFrame,
    t_s: float,
    topology: LineTopology,
    horizon_minutes: float,
    n_rollouts: int,
    seed: int | None = None,
    window_s: float = DEFAULT_WINDOW_S,
) -> list[ForecastEvent]:
    observed_state = estimate_state(events_df, t_s, topology, window_s=window_s)
    return forecast(observed_state, topology, horizon_minutes, n_rollouts, seed=seed)
