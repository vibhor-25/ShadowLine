"""Per-unit build genealogy and containment queries.

The question this answers: "station X was running under an abnormal condition
between times t_start and t_end; which units passed through it then, and of
those, which ones are still inside the plant right now versus already shipped
to end-of-line and beyond?"

This deliberately uses only observed_events.csv, the same file twin/flow.py
restricts itself to. Station-and-timestamp-of-arrival is exactly the kind of
signal the project's core thesis says every automated station already reports
(see PROJECT_CONTEXT.md section 2, SENSE layer) regardless of sensor tier: a
sensor-poor station still emits a checklist event carrying unit_id, station_id
and timestamp_s, it just lacks cycle-time detail. So containment works
uniformly across rich and poor stations; only defect *inference* needs the
richer signal.

"Still in plant" is read off each unit's own last observed event: if the
highest station_id it has reached by t_now_s is the line's final station, it
has exited; otherwise it is still somewhere on the line.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from sim.topology import LineTopology


@dataclass(frozen=True)
class ContainmentReport:
    station_id: int
    window_start_s: float
    window_end_s: float
    now_s: float
    affected_unit_ids: list[int]
    units_in_plant: list[dict]  # [{unit_id, last_known_station_id, last_seen_s}]
    units_shipped: list[int]


def affected_units(events_df: pd.DataFrame, station_id: int, window_start_s: float, window_end_s: float) -> list[int]:
    """Units with any observed event at station_id timestamped inside the window."""
    at_station = events_df[events_df["station_id"] == station_id]
    in_window = at_station[
        (at_station["timestamp_s"] >= window_start_s) & (at_station["timestamp_s"] <= window_end_s)
    ]
    return sorted(in_window["unit_id"].dropna().unique().tolist())


def containment_report(
    events_df: pd.DataFrame,
    topology: LineTopology,
    station_id: int,
    window_start_s: float,
    window_end_s: float,
    now_s: float,
) -> ContainmentReport:
    unit_ids = affected_units(events_df, station_id, window_start_s, window_end_s)
    df_now = events_df[(events_df["timestamp_s"] <= now_s) & (events_df["unit_id"].isin(unit_ids))]

    units_in_plant = []
    units_shipped = []
    last_seen = df_now.sort_values("timestamp_s").groupby("unit_id").tail(1)
    last_seen_by_unit = {row.unit_id: (row.station_id, row.timestamp_s) for row in last_seen.itertuples()}

    for uid in unit_ids:
        if uid not in last_seen_by_unit:
            continue  # not yet observed anywhere by now_s; shouldn't happen if now_s >= window_end_s
        last_station_id, last_seen_s = last_seen_by_unit[uid]
        if last_station_id >= topology.n_stations:
            units_shipped.append(uid)
        else:
            units_in_plant.append({
                "unit_id": uid,
                "last_known_station_id": last_station_id,
                "last_seen_s": last_seen_s,
            })

    return ContainmentReport(
        station_id=station_id,
        window_start_s=window_start_s,
        window_end_s=window_end_s,
        now_s=now_s,
        affected_unit_ids=unit_ids,
        units_in_plant=units_in_plant,
        units_shipped=units_shipped,
    )


if __name__ == "__main__":
    import argparse

    from sim.topology import load_config, load_topology

    parser = argparse.ArgumentParser(description="Run a containment query against one synthetic run's observed events.")
    parser.add_argument("--run-dir", default="data/run_001")
    parser.add_argument("--config", default="sim/config.yaml")
    parser.add_argument("--station", type=int, default=24)
    parser.add_argument("--window-start", type=float, default=7200.0)
    parser.add_argument("--window-end", type=float, default=9000.0)
    parser.add_argument("--now", type=float, default=9600.0)  # 10 min after the drift window closes:
    # late enough that some affected units have shipped, early enough that others are still in plant,
    # which is the demo-relevant case. Pass a larger --now to see the containment list shrink to zero.
    args = parser.parse_args()

    cfg = load_config(args.config)
    topo = load_topology(cfg)
    events = pd.read_csv(f"{args.run_dir}/observed_events.csv")

    report = containment_report(events, topo, args.station, args.window_start, args.window_end, args.now)
    print(
        f"station {report.station_id}, drift window [{report.window_start_s:.0f}s, {report.window_end_s:.0f}s], "
        f"as of t={report.now_s:.0f}s:"
    )
    print(f"  {len(report.affected_unit_ids)} units built while station {report.station_id} was in the flagged window")
    print(f"  {len(report.units_shipped)} already past the final station")
    print(f"  {len(report.units_in_plant)} still in plant:")
    for u in report.units_in_plant:
        print(f"    unit {int(u['unit_id'])}: last seen at station {u['last_known_station_id']} (t={u['last_seen_s']:.0f}s)")
