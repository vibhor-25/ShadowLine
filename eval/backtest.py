"""Backtest: for many timepoints T within one full synthetic run, forecast
using only observed data with timestamp_s <= T, then check against ground
truth what actually happened in (T, T+horizon].

Because sim/emit.py already produced one full run, "no peeking forward" is
just a dataframe slice (observed_events filtered to timestamp_s <= T); there
is no need to re-fork the simpy simulation mid-run, which has no cheap
snapshot/restart mechanism.

Caveat, stated openly: all T's are drawn from a single run, so they are
correlated samples of one line trajectory, not independent trials. A cheap
follow-up for more statistical power would be concatenating backtests across
a few differently-seeded runs; not done here to keep this phase's runtime
reasonable for a hackathon prototype.

Ground truth is scored using the same MIN_EPISODE_S threshold the twin uses
to decide what counts as a forecastable disruption (twin.flow.MIN_EPISODE_S),
so both sides of the comparison agree on the definition of "event". Defect
prediction is out of scope here: it would need twin/defect_model.py, which is
future work. This phase validates bottleneck forecasts only.
"""

from __future__ import annotations

import argparse
import time
from pathlib import Path

import numpy as np
import pandas as pd

from sim.topology import load_config, load_topology
from twin.flow import MIN_EPISODE_S, forecast_from_events

EVENT_TYPES = ("starve", "block")


def pick_T_values(duration_s: float, horizon_s: float, warmup_s: float = 1800.0, step_s: float = 900.0) -> np.ndarray:
    return np.arange(warmup_s, duration_s - horizon_s, step_s)


def _episode_onsets(ground_truth_events: pd.DataFrame, event_type: str, min_duration_s: float) -> pd.DataFrame:
    """Onsets of ground-truth episodes lasting at least min_duration_s. Positional pairing of the
    i-th start with the i-th end is exact here: a station handles one unit at a time, so starts and
    ends of the same episode type strictly alternate in time."""
    starts = (
        ground_truth_events[ground_truth_events["event_type"] == f"{event_type}_start"][["station_id", "timestamp_s"]]
        .rename(columns={"timestamp_s": "start_s"})
    )
    ends = (
        ground_truth_events[ground_truth_events["event_type"] == f"{event_type}_end"][["station_id", "timestamp_s", "duration_s"]]
        .rename(columns={"timestamp_s": "end_s"})
    )
    rows = []
    for sid, s_group in starts.groupby("station_id"):
        e_group = ends[ends["station_id"] == sid].sort_values("end_s")
        s_sorted = s_group.sort_values("start_s")
        n = min(len(s_sorted), len(e_group))
        for i in range(n):
            if e_group["duration_s"].iloc[i] >= min_duration_s:
                rows.append({"station_id": sid, "onset_s": s_sorted["start_s"].iloc[i]})
    return pd.DataFrame(rows, columns=["station_id", "onset_s"])


def run_backtest(
    events_path: str,
    ground_truth_events_path: str,
    config_path: str,
    horizon_minutes: float,
    n_rollouts: int,
    step_minutes: float = 15.0,
    warmup_minutes: float = 30.0,
    seed: int | None = None,
) -> pd.DataFrame:
    config = load_config(config_path)
    topology = load_topology(config)
    events_df = pd.read_csv(events_path)
    ground_truth_events = pd.read_csv(ground_truth_events_path)

    duration_s = float(events_df["timestamp_s"].max())
    horizon_s = horizon_minutes * 60.0

    onsets = {etype: _episode_onsets(ground_truth_events, etype, MIN_EPISODE_S) for etype in EVENT_TYPES}
    T_values = pick_T_values(duration_s, horizon_s, warmup_s=warmup_minutes * 60.0, step_s=step_minutes * 60.0)

    rows = []
    run_start = time.time()
    for i, t_s in enumerate(T_values):
        t0 = time.time()
        forecasts = forecast_from_events(events_df, float(t_s), topology, horizon_minutes, n_rollouts, seed=seed)
        for f in forecasts:
            onset_df = onsets[f.event_type]
            matches = onset_df[
                (onset_df["station_id"] == f.station_id) & (onset_df["onset_s"] > t_s) & (onset_df["onset_s"] <= t_s + horizon_s)
            ]
            actual_occurred = len(matches) > 0
            actual_onset_time_s = float(matches["onset_s"].min()) if actual_occurred else None
            lead_time_minutes = (actual_onset_time_s - t_s) / 60.0 if actual_occurred else None
            rows.append(
                {
                    "t_s": float(t_s),
                    "station_id": f.station_id,
                    "event_type": f.event_type,
                    "predicted_confidence": f.confidence,
                    "predicted_eta_minutes": f.eta_minutes,
                    "actual_occurred": actual_occurred,
                    "actual_onset_time_s": actual_onset_time_s,
                    "lead_time_minutes": lead_time_minutes,
                }
            )
        print(f"[{i + 1}/{len(T_values)}] t_s={t_s:.0f} forecast took {time.time() - t0:.1f}s")

    total_elapsed = time.time() - run_start
    print(f"backtest done: {len(T_values)} timepoints, {total_elapsed:.1f}s total, "
          f"{total_elapsed / max(len(T_values), 1):.1f}s/timepoint, n_rollouts={n_rollouts}")
    return pd.DataFrame(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description="Backtest the twin's forecasts against known ground truth from one synthetic run.")
    parser.add_argument("--run-dir", default="data/run_001")
    parser.add_argument("--config", default="sim/config.yaml")
    parser.add_argument("--horizon-minutes", type=float, default=60.0)
    parser.add_argument("--n-rollouts", type=int, default=200)
    parser.add_argument("--step-minutes", type=float, default=15.0)
    parser.add_argument("--warmup-minutes", type=float, default=30.0)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--out", default=None)
    args = parser.parse_args()

    run_dir = Path(args.run_dir)
    out_path = Path(args.out) if args.out else run_dir / "backtest_results.csv"

    results = run_backtest(
        events_path=str(run_dir / "observed_events.csv"),
        ground_truth_events_path=str(run_dir / "ground_truth_events.csv"),
        config_path=args.config,
        horizon_minutes=args.horizon_minutes,
        n_rollouts=args.n_rollouts,
        step_minutes=args.step_minutes,
        warmup_minutes=args.warmup_minutes,
        seed=args.seed,
    )
    results.to_csv(out_path, index=False)
    print(f"wrote {len(results)} rows to {out_path}")


if __name__ == "__main__":
    main()
