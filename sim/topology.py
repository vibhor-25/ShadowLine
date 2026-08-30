"""Pure data model of a serial assembly line.

Assumption: the line is a single serial path with a finite buffer between each
pair of consecutive stations (no branching or merging routing graph). This is
enough to model bottleneck ripple (a drifted station starves/blocks its
neighbours) without needing a general routing DAG, and keeps the model
station-count agnostic. Mixed-model variants, if ever added, would be a
per-unit cycle-time multiplier applied on top of a station's distribution, not
a different route.

No simpy import here: twin/flow.py depends on this module (and engine.py) but
must never depend on sim/line.py, so the true drift schedule and failure rates
stay structurally invisible to the forecasting code.
"""

from __future__ import annotations

from dataclasses import dataclass

import yaml


@dataclass(frozen=True)
class StationSpec:
    station_id: int
    phase: str  # "body" | "paint" | "final_assembly"
    manual: bool
    sensor_tier: str  # "rich" | "poor"
    station_type: str  # "weld" | "fastening" | "paint_booth" | "vision" | "manual_assembly" | "generic"
    downstream_buffer_capacity: int


@dataclass(frozen=True)
class LineTopology:
    stations: list[StationSpec]  # ordered station_id 1..N
    takt_baseline_s: float

    @property
    def n_stations(self) -> int:
        return len(self.stations)

    def station(self, station_id: int) -> StationSpec:
        return self.stations[station_id - 1]


def _phase_for(station_id: int, phases: dict) -> str:
    for name, spec in phases.items():
        lo, hi = spec["range"]
        if lo <= station_id <= hi:
            return name
    raise ValueError(f"station {station_id} not covered by any phase range in config")


def load_config(config_path: str) -> dict:
    with open(config_path) as f:
        return yaml.safe_load(f)


def load_topology(config: dict) -> LineTopology:
    line_cfg = config["line"]
    n_stations = line_cfg["n_stations"]
    phases = line_cfg["phases"]

    buffers_cfg = config["buffers"]
    default_capacity = buffers_cfg["default_capacity"]
    boundary_capacity = buffers_cfg["phase_boundary_capacity"]

    defaults = config["stations"]["defaults"]
    overrides = config["stations"].get("overrides", {})
    sensor_poor_ids = set(config.get("sensor_poor_station_ids", []))

    stations = []
    for sid in range(1, n_stations + 1):
        phase = _phase_for(sid, phases)
        station_cfg = {**defaults, **overrides.get(str(sid), {})}

        # a phase boundary is the gap between the last station of one phase
        # and the first station of the next; that gap gets the larger
        # decoupling-bank capacity, keyed here by the downstream station.
        is_phase_boundary = False
        for name, spec in phases.items():
            lo, _hi = spec["range"]
            if sid == lo and sid != 1:
                is_phase_boundary = True

        capacity = boundary_capacity if is_phase_boundary else default_capacity

        stations.append(
            StationSpec(
                station_id=sid,
                phase=phase,
                manual=station_cfg.get("manual", False),
                sensor_tier="poor" if sid in sensor_poor_ids else "rich",
                station_type=station_cfg.get("station_type", "generic"),
                downstream_buffer_capacity=capacity,
            )
        )

    return LineTopology(stations=stations, takt_baseline_s=line_cfg["takt_baseline_s"])
