`--"""Generic discrete-event mechanics for a serial line with finite buffers.

This module knows nothing about "true" vs "estimated" parameters: it is
parametrized entirely by SamplerSet callables. sim/line.py calls it with
samplers built from the true (possibly drifting) config; twin/flow.py calls it
with samplers built from observed data during a Monte Carlo rollout. Sharing
this one engine is what keeps the twin's forward simulation mechanically
consistent with the real line, without duplicating the process logic.

Failures are modelled with the standard simpy "machine with breakdowns"
idiom: a sibling process periodically interrupts the station's cycle timeout.
A station is only interruptible while actively mid-cycle (the `busy` flag) -
not while starved waiting for input, blocked waiting for buffer space, or
already mid-repair. This is a stated simplification: a station cannot suffer
a second, independent failure while idle or already broken.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import numpy as np
import simpy

from sim.topology import LineTopology, StationSpec

RAW_MATERIAL_BUFFER_CAPACITY = 10_000  # effectively unconstrained: raw shell supply is not the bottleneck


@dataclass
class SamplerSet:
    cycle_time: Callable[[float], float]  # (now_s) -> sampled cycle time, drift lives inside this closure
    failure_interarrival: Callable[[], float]  # () -> seconds until next failure, given currently running
    failure_duration: Callable[[], float]  # () -> seconds of downtime for one failure
    rework_prob: float


def simulate(
    env: simpy.Environment,
    topology: LineTopology,
    samplers: dict[int, SamplerSet],
    event_hook: Callable[[dict], None],
    rng: np.random.Generator,
    spawn_interval: Callable[[], float] | None = None,
    initial_buffer_units: dict[int, int] | None = None,
) -> None:
    """initial_buffer_units, if given, preloads buffer i (the gap after station
    i, before station i+1) with the given count of placeholder units, for i in
    1..n-1. Used by twin/flow.py to start a Monte Carlo rollout from an
    observed WIP snapshot instead of an empty line; sim/line.py's real run
    always starts empty (initial_buffer_units=None)."""
    spawn_interval = spawn_interval or (lambda: topology.takt_baseline_s)

    # buffers[0] is the raw-material queue before station 1; buffers[i] for
    # i in 1..n-1 sits between station i and station i+1, sized per the
    # topology; buffers[n] is the finished-goods sink after the last station.
    buffers: list[simpy.Store] = [simpy.Store(env, capacity=RAW_MATERIAL_BUFFER_CAPACITY)]
    for station in topology.stations[:-1]:
        buffers.append(simpy.Store(env, capacity=station.downstream_buffer_capacity))
    buffers.append(simpy.Store(env, capacity=RAW_MATERIAL_BUFFER_CAPACITY))

    for gap_id, count in (initial_buffer_units or {}).items():
        capped = min(count, buffers[gap_id].capacity)
        buffers[gap_id].items.extend({"unit_id": f"seed_{gap_id}_{k}"} for k in range(capped))

    def spawner():
        unit_id = 0
        while True:
            yield env.timeout(spawn_interval())
            unit_id += 1
            yield buffers[0].put({"unit_id": unit_id})

    env.process(spawner())

    def station_process(station: StationSpec, in_buf: simpy.Store, out_buf: simpy.Store, state: dict):
        sampler = samplers[station.station_id]
        cycle_seq = 0
        while True:
            t0 = env.now
            unit = yield in_buf.get()
            if env.now > t0:
                event_hook({"type": "starve_start", "station_id": station.station_id, "timestamp_s": t0})
                event_hook(
                    {
                        "type": "starve_end",
                        "station_id": station.station_id,
                        "timestamp_s": env.now,
                        "duration_s": env.now - t0,
                    }
                )

            cycle_seq += 1
            state["busy"] = True
            attempt = 0  # increments on rework, so repeated cycle_start/cycle_stop pairs on the
                         # same (station, unit, cycle_seq) stay uniquely pairable downstream

            while True:  # rework loop: repeats the cycle on the same unit if reworked
                attempt += 1
                cycle_time = sampler.cycle_time(env.now)
                start_t = env.now
                event_hook(
                    {
                        "type": "cycle_start",
                        "station_id": station.station_id,
                        "unit_id": unit["unit_id"],
                        "cycle_seq": cycle_seq,
                        "attempt": attempt,
                        "timestamp_s": env.now,
                    }
                )

                remaining = cycle_time
                while remaining > 1e-9:
                    seg_start = env.now
                    try:
                        yield env.timeout(remaining)
                        remaining = 0.0
                    except simpy.Interrupt:
                        remaining -= env.now - seg_start
                        state["busy"] = False  # already down; don't chain a second interrupt onto the repair
                        down_start = env.now
                        repair_time = sampler.failure_duration()
                        event_hook({"type": "stopped_start", "station_id": station.station_id, "timestamp_s": env.now})
                        yield env.timeout(repair_time)
                        event_hook(
                            {
                                "type": "stopped_end",
                                "station_id": station.station_id,
                                "timestamp_s": env.now,
                                "duration_s": env.now - down_start,
                            }
                        )
                        state["busy"] = True

                event_hook(
                    {
                        "type": "cycle_stop",
                        "station_id": station.station_id,
                        "unit_id": unit["unit_id"],
                        "cycle_seq": cycle_seq,
                        "attempt": attempt,
                        "timestamp_s": env.now,
                        "cycle_time_s": env.now - start_t,
                    }
                )

                if rng.random() < sampler.rework_prob:
                    event_hook(
                        {
                            "type": "rework",
                            "station_id": station.station_id,
                            "unit_id": unit["unit_id"],
                            "cycle_seq": cycle_seq,
                            "attempt": attempt,
                            "timestamp_s": env.now,
                        }
                    )
                    continue
                break

            state["busy"] = False

            t0 = env.now
            yield out_buf.put(unit)
            if env.now > t0:
                event_hook({"type": "block_start", "station_id": station.station_id, "timestamp_s": t0})
                event_hook(
                    {
                        "type": "block_end",
                        "station_id": station.station_id,
                        "timestamp_s": env.now,
                        "duration_s": env.now - t0,
                    }
                )

    def failure_process(station: StationSpec, state: dict, proc_ref: dict):
        sampler = samplers[station.station_id]
        while True:
            yield env.timeout(sampler.failure_interarrival())
            proc = proc_ref.get("proc")
            if state["busy"] and proc is not None and proc.is_alive:
                proc.interrupt()

    for i, station in enumerate(topology.stations):
        in_buf = buffers[i]
        out_buf = buffers[i + 1]
        state = {"busy": False}
        proc_ref: dict = {}
        proc_ref["proc"] = env.process(station_process(station, in_buf, out_buf, state))
        env.process(failure_process(station, state, proc_ref))
