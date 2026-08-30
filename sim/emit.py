"""The one place that decides what a sensor-poor station is allowed to reveal.

Splits a raw simulation run into:
- observed_events.csv / eol_results.csv: what the twin (or a real plant
  historian) is allowed to see.
- ground_truth_cycles.csv / ground_truth_events.csv: internal, eval-only,
  never passed to twin/flow.py.

The EOL pass/fail rule below is a deliberately simple, clearly-labelled
placeholder (base rate, bumped if a weld station drifted or any station
failed on that unit's build) so eol_results.csv has a plausible signal to
carry. It is not a defect-prediction model; a real per-unit risk score is
future work (twin/defect_model.py), out of scope for this phase, which is
about validating bottleneck forecasts, not defect forecasts.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from sim.line import RunOutput, drift_offset_s, run_line_from_path, station_true_params
from sim.topology import LineTopology, load_topology

EPISODE_EVENT_TYPES = {
    "starve_start",
    "starve_end",
    "block_start",
    "block_end",
    "stopped_start",
    "stopped_end",
}

CHECKLIST_ROUNDING_S = 60.0  # coarsen a poor station's timestamp so it cannot leak precise duration
BASE_EOL_FAIL_PROB = 0.02
DRIFTED_WELD_FAIL_BUMP = 0.15
FAILURE_EVENT_FAIL_BUMP = 0.05


def _signal_row(unit_id: int, station_id: int, cycle_seq: int, event_type: str, timestamp_s: float,
                 station_type: str | None, rng: np.random.Generator) -> dict:
    row = {
        "unit_id": unit_id,
        "station_id": station_id,
        "cycle_seq": cycle_seq,
        "event_type": event_type,
        "timestamp_s": timestamp_s,
        "torque_nm": np.nan,
        "weld_power_w": np.nan,
        "temp_c": np.nan,
    }
    # illustrative synthetic signal values, no physics model, recorded when a
    # rich station finishes a cycle (that's when a real sensor would log a reading).
    if event_type == "cycle_stop" and station_type is not None:
        if station_type == "weld":
            row["weld_power_w"] = float(rng.normal(88.0, 1.5))
        elif station_type == "fastening":
            row["torque_nm"] = float(rng.normal(45.0, 3.0))
        elif station_type == "paint_booth":
            row["temp_c"] = float(rng.normal(60.0, 2.0))
    return row


def events_to_frames(
    run_output: RunOutput, topology: LineTopology, config: dict
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Returns (observed_events, ground_truth_cycles, ground_truth_events, eol_results)."""
    events_df = pd.DataFrame(run_output.events)
    if events_df.empty:
        raise ValueError("no events recorded; check duration_s and spawn rate")

    # --- ground_truth_events.csv: episode-level starve/block/stopped transitions ---
    gt_events = events_df[events_df["type"].isin(EPISODE_EVENT_TYPES)].copy()
    gt_events = gt_events.rename(columns={"type": "event_type"})
    for col in ("station_id", "event_type", "timestamp_s", "duration_s"):
        if col not in gt_events.columns:
            gt_events[col] = np.nan
    ground_truth_events = (
        gt_events[["station_id", "event_type", "timestamp_s", "duration_s"]]
        .sort_values("timestamp_s")
        .reset_index(drop=True)
    )

    # --- pair cycle_start/cycle_stop (attempt distinguishes rework re-tries) ---
    key = ["station_id", "unit_id", "cycle_seq", "attempt"]
    starts = events_df[events_df["type"] == "cycle_start"][key + ["timestamp_s"]].rename(
        columns={"timestamp_s": "start_s"}
    )
    stops = events_df[events_df["type"] == "cycle_stop"][key + ["timestamp_s", "cycle_time_s"]].rename(
        columns={"timestamp_s": "stop_s"}
    )
    cycles = starts.merge(stops, on=key, how="inner")

    stopped_end = events_df[events_df["type"] == "stopped_end"][["station_id", "timestamp_s", "duration_s"]]

    station_type = {s.station_id: s.station_type for s in topology.stations}
    sensor_tier = {s.station_id: s.sensor_tier for s in topology.stations}
    params_cache = {s.station_id: station_true_params(config, s.station_id) for s in topology.stations}

    gt_rows = []
    for row in cycles.itertuples():
        params = params_cache[row.station_id]
        offset = drift_offset_s(params, row.start_s)
        window = stopped_end[
            (stopped_end["station_id"] == row.station_id)
            & (stopped_end["timestamp_s"] > row.start_s)
            & (stopped_end["timestamp_s"] <= row.stop_s)
        ]
        failure_occurred = len(window) > 0
        failure_downtime = float(window["duration_s"].sum()) if failure_occurred else 0.0
        base_mean = params["cycle_time_mean_s"]
        if offset > 0.01 * base_mean:
            cause = "drift"
        elif failure_occurred:
            cause = "equipment_stop"
        else:
            cause = None
        gt_rows.append(
            {
                "unit_id": row.unit_id,
                "station_id": row.station_id,
                "cycle_seq": row.cycle_seq,
                "station_type": station_type[row.station_id],
                "true_cycle_time_s": row.cycle_time_s,
                "true_drift_offset_s": offset,
                "true_failure_occurred": failure_occurred,
                "true_failure_downtime_s": failure_downtime,
                "true_defect_cause": cause,
            }
        )
    ground_truth_cycles = pd.DataFrame(gt_rows).sort_values(["unit_id", "station_id"]).reset_index(drop=True)

    # --- observed_events.csv: sensor-tier masking happens right here, nowhere else ---
    rng = np.random.default_rng((run_output.seed or 0) + 1)
    observed_rows = []
    for row in cycles.itertuples():
        stype = station_type[row.station_id]
        if sensor_tier[row.station_id] == "rich":
            observed_rows.append(_signal_row(row.unit_id, row.station_id, row.cycle_seq, "cycle_start", row.start_s, stype, rng))
            observed_rows.append(_signal_row(row.unit_id, row.station_id, row.cycle_seq, "cycle_stop", row.stop_s, stype, rng))
        else:
            coarse_ts = round(row.stop_s / CHECKLIST_ROUNDING_S) * CHECKLIST_ROUNDING_S
            observed_rows.append(_signal_row(row.unit_id, row.station_id, row.cycle_seq, "checklist", coarse_ts, None, rng))
    observed_events = pd.DataFrame(observed_rows).sort_values("timestamp_s").reset_index(drop=True)

    # --- eol_results.csv: only for units that actually reached the final station ---
    completed_unit_ids = set(cycles.loc[cycles["station_id"] == topology.n_stations, "unit_id"])
    eol_timestamp = cycles.groupby("unit_id")["stop_s"].max()

    eol_rows = []
    for unit_id, group in ground_truth_cycles.groupby("unit_id"):
        if unit_id not in completed_unit_ids:
            continue
        fail_prob = BASE_EOL_FAIL_PROB
        if ((group["true_defect_cause"] == "drift") & (group["station_type"] == "weld")).any():
            fail_prob += DRIFTED_WELD_FAIL_BUMP
        if group["true_failure_occurred"].any():
            fail_prob += FAILURE_EVENT_FAIL_BUMP
        pass_fail = "fail" if rng.random() < fail_prob else "pass"
        eol_rows.append({"unit_id": unit_id, "timestamp_s": float(eol_timestamp.loc[unit_id]), "pass_fail": pass_fail})
    eol_results = pd.DataFrame(eol_rows).sort_values("unit_id").reset_index(drop=True)

    return observed_events, ground_truth_cycles, ground_truth_events, eol_results


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the ShadowLine synthetic line and emit event CSVs.")
    parser.add_argument("--config", default="sim/config.yaml")
    parser.add_argument("--out", required=True)
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--hours", type=float, default=None)
    args = parser.parse_args()

    run_output, config = run_line_from_path(args.config, duration_hours=args.hours, seed=args.seed)
    topology = load_topology(config)
    observed_events, ground_truth_cycles, ground_truth_events, eol_results = events_to_frames(
        run_output, topology, config
    )

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    observed_events.to_csv(out_dir / "observed_events.csv", index=False)
    ground_truth_cycles.to_csv(out_dir / "ground_truth_cycles.csv", index=False)
    ground_truth_events.to_csv(out_dir / "ground_truth_events.csv", index=False)
    eol_results.to_csv(out_dir / "eol_results.csv", index=False)

    n_units = ground_truth_cycles["unit_id"].nunique()
    print(f"seed={run_output.seed} duration_s={run_output.duration_s:.0f} units_seen={n_units}")
    print(f"observed_events: {len(observed_events)} rows -> {out_dir / 'observed_events.csv'}")
    print(f"ground_truth_cycles: {len(ground_truth_cycles)} rows -> {out_dir / 'ground_truth_cycles.csv'}")
    print(f"ground_truth_events: {len(ground_truth_events)} rows -> {out_dir / 'ground_truth_events.csv'}")
    print(f"eol_results: {len(eol_results)} rows -> {out_dir / 'eol_results.csv'}")


if __name__ == "__main__":
    main()
