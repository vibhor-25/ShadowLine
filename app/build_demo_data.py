"""Assembles app/demo_data.json: everything the three persona dashboards need,
computed from the real sim/twin/eval pipeline in data/run_001 rather than
hand-typed placeholder numbers. Re-run this after any change to sim/config.yaml
or a fresh eval run to refresh the dashboard.

Three sections, matching the three personas in PROJECT_CONTEXT.md section 8:
- supervisor: a live forecast timeline around the scripted S24 drift, the
  confidence map, and one containment (genealogy) example.
- manager: aggregate alert recurrence by station and by phase, over the whole run.
- leadership: the eval/report.py validation numbers, and an illustrative,
  clearly-labelled ROI back-of-envelope (see the "assumptions" field on that
  section - these are stated inputs, not measurements).
"""

from __future__ import annotations

import json

import pandas as pd

from sim.topology import LineTopology, load_config, load_topology
from twin.confidence import build_confidence_map, recommend_next_sensor
from twin.flow import forecast_from_events
from twin.genealogy import containment_report

RUN_DIR = "data/run_001"
CONFIG_PATH = "sim/config.yaml"
OUT_PATH = "app/demo_data.json"

DRIFT_STATION = 24
DRIFT_WINDOW = (7200.0, 9000.0)
SUPERVISOR_TIMES_S = [3600, 5400, 6300, 7200, 7500, 7800, 8100, 8400, 8700, 9000, 9900, 10800]
SUPERVISOR_STATIONS = [17, 24, 25]  # paint booth, the drift station itself, its immediate neighbour
GENEALOGY_NOW_S = 9600.0


def build_supervisor(events_df: pd.DataFrame, config: dict, topology: LineTopology) -> dict:
    timeline = []
    for t_s in SUPERVISOR_TIMES_S:
        forecasts = forecast_from_events(events_df, float(t_s), topology, horizon_minutes=60.0, n_rollouts=300, seed=7)
        by_key = {(f.station_id, f.event_type): f for f in forecasts}
        point = {"t_s": t_s, "t_minutes": round(t_s / 60.0, 1)}
        for sid in SUPERVISOR_STATIONS:
            f = by_key.get((sid, "starve"))
            point[f"s{sid}_starve_confidence"] = round(f.confidence, 3) if f else None
            point[f"s{sid}_starve_eta_minutes"] = round(f.eta_minutes, 1) if f and f.eta_minutes else None
        timeline.append(point)

    confidence_map = [
        {
            "station_id": c.station_id,
            "phase": c.phase,
            "station_type": c.station_type,
            "sensor_tier": c.sensor_tier,
            "confidence": c.confidence,
            "why": c.why,
        }
        for c in build_confidence_map(config, topology)
    ]
    rec = recommend_next_sensor(config, topology)
    recommendation = {
        "station_id": rec.station_id,
        "current_confidence": rec.current_confidence,
        "projected_confidence": rec.projected_confidence,
        "current_whole_line_confidence": rec.current_whole_line_confidence,
        "projected_whole_line_confidence": rec.projected_whole_line_confidence,
        "whole_line_gain": rec.whole_line_gain,
    } if rec else None

    report = containment_report(events_df, topology, DRIFT_STATION, DRIFT_WINDOW[0], DRIFT_WINDOW[1], GENEALOGY_NOW_S)
    containment = {
        "station_id": report.station_id,
        "window_start_s": report.window_start_s,
        "window_end_s": report.window_end_s,
        "now_s": report.now_s,
        "affected_count": len(report.affected_unit_ids),
        "shipped_count": len(report.units_shipped),
        "in_plant": report.units_in_plant,
    }

    return {
        "drift_station": DRIFT_STATION,
        "drift_window_s": DRIFT_WINDOW,
        "timeline": timeline,
        "confidence_map": confidence_map,
        "sensor_recommendation": recommendation,
        "containment_example": containment,
    }


def build_manager(backtest_df: pd.DataFrame, topology: LineTopology, alert_threshold: float) -> dict:
    alerts = backtest_df[backtest_df["predicted_confidence"] >= alert_threshold]
    by_station = alerts.groupby("station_id").size().reindex(range(1, topology.n_stations + 1), fill_value=0)
    phase_of = {s.station_id: s.phase for s in topology.stations}
    by_phase = alerts.groupby(alerts["station_id"].map(phase_of)).size()

    return {
        "alert_threshold": alert_threshold,
        "alerts_by_station": [{"station_id": int(sid), "alert_count": int(n)} for sid, n in by_station.items()],
        "alerts_by_phase": [{"phase": phase, "alert_count": int(n)} for phase, n in by_phase.items()],
        "total_timepoints_backtested": int(backtest_df["t_s"].nunique()),
        "run_duration_hours": round(float(backtest_df["t_s"].max()) / 3600.0, 1),
    }


def build_leadership(metrics: dict) -> dict:
    # Illustrative ROI inputs, stated explicitly rather than computed from the sim (the sim has no
    # currency model). Figures sourced in PROJECT_CONTEXT.md section 4; kept here as named
    # assumptions so the business proposal and this dashboard cite the same numbers.
    assumptions = {
        "downtime_cost_inr_per_minute": 2100000,
        "downtime_cost_source": "ATS/Nielsen survey of 101 manufacturing execs, industry-wide average (see docs, caveats stated)",
        "median_lead_time_minutes": round(metrics["median_lead_time_minutes_true_positives"], 1),
        "assumed_minutes_of_downtime_avoided_per_caught_event": 10,
        "true_positives_in_backtest": metrics["true_positives"],
    }
    illustrative_value_inr = (
        assumptions["assumed_minutes_of_downtime_avoided_per_caught_event"]
        * assumptions["downtime_cost_inr_per_minute"]
        * assumptions["true_positives_in_backtest"]
    )
    return {
        "validation_metrics": metrics,
        "roi_assumptions": assumptions,
        "illustrative_avoided_downtime_value_inr": illustrative_value_inr,
        "illustrative_avoided_downtime_value_note": (
            "Backtest true positives x assumed minutes of downtime pre-empted per caught event x "
            "industry-surveyed downtime cost. An illustrative order-of-magnitude figure from one "
            "8-hour synthetic run, not a validated savings claim."
        ),
    }


def main() -> None:
    config = load_config(CONFIG_PATH)
    topology = load_topology(config)
    events_df = pd.read_csv(f"{RUN_DIR}/observed_events.csv")
    backtest_df = pd.read_csv(f"{RUN_DIR}/backtest_results.csv")
    with open(f"{RUN_DIR}/metrics_summary.json") as f:
        metrics = json.load(f)

    demo = {
        "meta": {
            "run_dir": RUN_DIR,
            "n_stations": topology.n_stations,
            "takt_baseline_s": topology.takt_baseline_s,
            "drift_station": DRIFT_STATION,
            "drift_description": "S24 tool wear: cycle time 60.0s -> 62.5s (+4.1%), ramping over 30 min starting at t=2h",
        },
        "supervisor": build_supervisor(events_df, config, topology),
        "manager": build_manager(backtest_df, topology, alert_threshold=metrics["alert_threshold"]),
        "leadership": build_leadership(metrics),
    }

    with open(OUT_PATH, "w") as f:
        json.dump(demo, f, indent=2)
    print(f"wrote {OUT_PATH}")


if __name__ == "__main__":
    main()
