"""The confidence map: for every station, how well can the twin actually see
its current state, and if we could add exactly one clip-on sensor, which
station would buy the most whole-line certainty.

This is deliberately a rule-based estimate, not a learned model. A real
virtual-sensor layer (twin/virtual_sensors.py, not yet built) would calibrate
per-station confidence from held-out prediction accuracy. This module exists
so the "we admit where we're blind" claim in the pitch is backed by a number
computed from the same config the simulator runs on, not a hardcoded slide
figure. Swapping in a learned confidence estimate later does not change the
shape of this module's output, only how build_confidence_map computes the
per-station score.

Confidence factors, all derived from sim/config.yaml:
- sensor tier (rich vs poor) is the dominant factor: a poor station only ever
  emits a coarse per-cycle checklist timestamp, never a cycle_start/cycle_stop
  pair, so the twin cannot separate "slow but healthy" from "starting to drift"
  there. See twin/flow.py's estimate_state for the mechanism this reflects.
- cycle-time variability (cv) above the line default: more inherent scatter
  makes any given observation window a noisier estimate of true state.
- a nonzero rework probability: a station that sometimes reprocesses a unit is
  harder to read from timestamps alone (a long cycle might be rework, not drift).
"""

from __future__ import annotations

from dataclasses import dataclass

from sim.topology import LineTopology

RICH_BASE = 0.93
POOR_BASE = 0.38
CV_PENALTY_SCALE = 1.2  # extra confidence lost per unit of cycle_time_cv above the line default
REWORK_PENALTY = 0.05
MIN_CONFIDENCE = 0.05
MAX_CONFIDENCE = 0.99


def _merged_station_cfg(config: dict, station_id: int) -> dict:
    defaults = config["stations"]["defaults"]
    overrides = config["stations"].get("overrides", {})
    return {**defaults, **overrides.get(str(station_id), {})}


@dataclass(frozen=True)
class StationConfidence:
    station_id: int
    phase: str
    station_type: str
    sensor_tier: str
    manual: bool
    confidence: float
    why: str


def _station_confidence(config: dict, topology: LineTopology, station_id: int) -> StationConfidence:
    station = topology.station(station_id)
    cfg = _merged_station_cfg(config, station_id)
    default_cv = config["stations"]["defaults"]["cycle_time_cv"]
    cv = cfg.get("cycle_time_cv", default_cv)
    rework_prob = cfg.get("rework_prob", 0.0)

    base = RICH_BASE if station.sensor_tier == "rich" else POOR_BASE
    variability_penalty = max(0.0, (cv - default_cv) * CV_PENALTY_SCALE)
    rework_penalty = REWORK_PENALTY if rework_prob > 0 else 0.0
    confidence = min(MAX_CONFIDENCE, max(MIN_CONFIDENCE, base - variability_penalty - rework_penalty))

    reasons = []
    reasons.append("continuous cycle timing" if station.sensor_tier == "rich" else "manual checklist only, no cycle-time detail")
    if variability_penalty > 0:
        reasons.append(f"cv {cv:.2f} above line default {default_cv:.2f}")
    if rework_penalty > 0:
        reasons.append(f"rework prob {rework_prob:.2f} confounds cycle-time reads")
    why = "; ".join(reasons)

    return StationConfidence(
        station_id=station_id,
        phase=station.phase,
        station_type=station.station_type,
        sensor_tier=station.sensor_tier,
        manual=station.manual,
        confidence=round(confidence, 4),
        why=why,
    )


def build_confidence_map(config: dict, topology: LineTopology) -> list[StationConfidence]:
    return [_station_confidence(config, topology, s.station_id) for s in topology.stations]


@dataclass(frozen=True)
class SensorRecommendation:
    station_id: int
    current_confidence: float
    projected_confidence: float
    current_whole_line_confidence: float
    projected_whole_line_confidence: float
    whole_line_gain: float


def recommend_next_sensor(config: dict, topology: LineTopology) -> SensorRecommendation | None:
    """Of the sensor-poor stations, which one, if upgraded to rich-tier sensing,
    raises whole-line average confidence the most. Computed by simulating each
    single upgrade and comparing the resulting line-wide mean, not asserted.

    Ties are common: this whole-line-mean metric treats every poor station's
    upgrade identically unless it carries its own extra penalty (e.g. rework).
    Ties are broken in favour of the tighter downstream buffer (less slack to
    absorb a surprise there), then lowest station_id, both meaningful and
    reproducible rather than an artifact of dict/list ordering."""
    stations = build_confidence_map(config, topology)
    poor = [s for s in stations if s.sensor_tier == "poor"]
    if not poor:
        return None

    current_mean = sum(s.confidence for s in stations) / len(stations)
    default_cv = config["stations"]["defaults"]["cycle_time_cv"]

    candidates = []
    for candidate in poor:
        cfg = _merged_station_cfg(config, candidate.station_id)
        cv = cfg.get("cycle_time_cv", default_cv)
        rework_prob = cfg.get("rework_prob", 0.0)
        variability_penalty = max(0.0, (cv - default_cv) * CV_PENALTY_SCALE)
        rework_penalty = REWORK_PENALTY if rework_prob > 0 else 0.0
        upgraded_confidence = min(MAX_CONFIDENCE, max(MIN_CONFIDENCE, RICH_BASE - variability_penalty - rework_penalty))

        projected_mean = (sum(s.confidence for s in stations) - candidate.confidence + upgraded_confidence) / len(stations)
        gain = projected_mean - current_mean
        buffer_capacity = topology.station(candidate.station_id).downstream_buffer_capacity

        candidates.append((gain, -buffer_capacity, -candidate.station_id, candidate, upgraded_confidence, projected_mean))

    gain, _, _, candidate, upgraded_confidence, projected_mean = max(candidates, key=lambda c: (c[0], c[1], c[2]))

    return SensorRecommendation(
        station_id=candidate.station_id,
        current_confidence=candidate.confidence,
        projected_confidence=round(upgraded_confidence, 4),
        current_whole_line_confidence=round(current_mean, 4),
        projected_whole_line_confidence=round(projected_mean, 4),
        whole_line_gain=round(gain, 4),
    )


if __name__ == "__main__":
    import argparse

    from sim.topology import load_config, load_topology

    parser = argparse.ArgumentParser(description="Print the confidence map and next-sensor recommendation.")
    parser.add_argument("--config", default="sim/config.yaml")
    args = parser.parse_args()

    cfg = load_config(args.config)
    topo = load_topology(cfg)

    for sc in build_confidence_map(cfg, topo):
        print(f"S{sc.station_id:2d} [{sc.phase:14s}] {sc.station_type:14s} conf={sc.confidence:.2f}  {sc.why}")

    rec = recommend_next_sensor(cfg, topo)
    if rec:
        print(
            f"\nrecommended next sensor: station {rec.station_id} "
            f"({rec.current_confidence:.2f} -> {rec.projected_confidence:.2f} local), "
            f"whole-line confidence {rec.current_whole_line_confidence:.2f} -> "
            f"{rec.projected_whole_line_confidence:.2f} (+{rec.whole_line_gain:.2f})"
        )
