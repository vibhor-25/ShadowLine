"""Turns eval/backtest.py's raw results into the validation story the brief
explicitly asks for: precision/recall/false-alarm rate on bottleneck
forecasts, and a calibration check ("when the twin says 82% confidence, is it
actually right about 82% of the time").
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")  # headless: no display needed to save a PNG
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd


def compute_metrics(results_df: pd.DataFrame, alert_threshold: float = 0.5) -> dict:
    df = results_df.copy()
    predicted_positive = df["predicted_confidence"] >= alert_threshold
    actual_positive = df["actual_occurred"].astype(bool)

    tp = int((predicted_positive & actual_positive).sum())
    fp = int((predicted_positive & ~actual_positive).sum())
    fn = int((~predicted_positive & actual_positive).sum())
    tn = int((~predicted_positive & ~actual_positive).sum())

    precision = tp / (tp + fp) if (tp + fp) else None
    recall = tp / (tp + fn) if (tp + fn) else None
    false_alarm_rate = fp / (fp + tn) if (fp + tn) else None

    duration_hours = (df["t_s"].max() - df["t_s"].min()) / 3600.0 if len(df) else 0.0
    false_alarms_per_hour = fp / duration_hours if duration_hours > 0 else None

    tp_mask = predicted_positive & actual_positive
    tp_lead_times = df.loc[tp_mask, "lead_time_minutes"]

    eta_errors = (df.loc[tp_mask, "predicted_eta_minutes"] - df.loc[tp_mask, "lead_time_minutes"]).abs().dropna()

    brier_score = float(np.mean((df["predicted_confidence"] - actual_positive.astype(float)) ** 2))

    return {
        "alert_threshold": alert_threshold,
        "n_forecasts": len(df),
        "true_positives": tp,
        "false_positives": fp,
        "false_negatives": fn,
        "true_negatives": tn,
        "precision": precision,
        "recall": recall,
        "false_alarm_rate": false_alarm_rate,
        "false_alarms_per_simulated_hour": false_alarms_per_hour,
        "median_lead_time_minutes_true_positives": float(tp_lead_times.median()) if len(tp_lead_times) else None,
        "mean_lead_time_minutes_true_positives": float(tp_lead_times.mean()) if len(tp_lead_times) else None,
        "eta_mae_minutes_true_positives": float(eta_errors.mean()) if len(eta_errors) else None,
        "brier_score": brier_score,
    }


def calibration_table(results_df: pd.DataFrame, n_buckets: int = 10) -> pd.DataFrame:
    df = results_df.copy()
    bins = np.linspace(0.0, 1.0, n_buckets + 1)
    df["bucket"] = pd.cut(df["predicted_confidence"], bins=bins, include_lowest=True)
    # observed=False deliberately keeps empty buckets (n=0) in the table: telling the truth about a
    # confidence range we never predicted into is on-brand for a product whose differentiator is
    # publishing where it is blind, even at the eval-metric level.
    grouped = (
        df.groupby("bucket", observed=False)
        .agg(
            mean_predicted_confidence=("predicted_confidence", "mean"),
            empirical_hit_rate=("actual_occurred", "mean"),
            n=("actual_occurred", "size"),
        )
        .reset_index()
    )
    return grouped


def plot_calibration(table: pd.DataFrame, out_path: str) -> None:
    fig, ax = plt.subplots(figsize=(6, 6))
    ax.plot([0, 1], [0, 1], linestyle="--", color="gray", label="perfect calibration")

    plottable = table.dropna(subset=["mean_predicted_confidence", "empirical_hit_rate"])
    sizes = np.clip(plottable["n"] * 3, 20, 400)
    ax.scatter(plottable["mean_predicted_confidence"], plottable["empirical_hit_rate"], s=sizes, zorder=3)
    for _, row in plottable.iterrows():
        ax.annotate(f"n={int(row['n'])}", (row["mean_predicted_confidence"], row["empirical_hit_rate"]),
                    fontsize=8, xytext=(4, 4), textcoords="offset points")

    ax.set_xlabel("predicted confidence")
    ax.set_ylabel("empirical hit rate")
    ax.set_xlim(-0.02, 1.02)
    ax.set_ylim(-0.02, 1.02)
    ax.set_title("ShadowLine forecast calibration")
    ax.legend(loc="upper left")
    fig.tight_layout()
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


def main() -> None:
    parser = argparse.ArgumentParser(description="Summarize eval/backtest.py results into metrics and a calibration plot.")
    parser.add_argument("--results", default="data/run_001/backtest_results.csv")
    parser.add_argument("--out-dir", default=None)
    parser.add_argument("--alert-threshold", type=float, default=0.5)
    parser.add_argument("--n-buckets", type=int, default=10)
    args = parser.parse_args()

    results_path = Path(args.results)
    out_dir = Path(args.out_dir) if args.out_dir else results_path.parent

    df = pd.read_csv(results_path)
    metrics = compute_metrics(df, alert_threshold=args.alert_threshold)
    table = calibration_table(df, n_buckets=args.n_buckets)

    (out_dir / "metrics_summary.json").write_text(json.dumps(metrics, indent=2))
    table.to_csv(out_dir / "calibration_table.csv", index=False)
    plot_calibration(table, str(out_dir / "calibration_plot.png"))

    print(json.dumps(metrics, indent=2))
    print(f"wrote {out_dir / 'metrics_summary.json'}, {out_dir / 'calibration_table.csv'}, {out_dir / 'calibration_plot.png'}")


if __name__ == "__main__":
    main()
