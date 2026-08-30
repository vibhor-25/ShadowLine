# ShadowLine

**A digital twin that runs ahead of the assembly line, not behind it.**

Team Meta (IIT Bombay) - Accenture Innovation Challenge 2026, Round 2, Problem Statement 4: DigitalTwin.ai.

> Most digital twins are a mirror: a prettier view of what already happened. ShadowLine works like a
> weather forecast for a factory line. It maintains a live model fed by data the plant already
> produces, and runs that model forward, faster than real time, so a bottleneck is visible before it
> happens rather than after.

This repository is the working prototype: a synthetic assembly line, a twin that forecasts it from
observed data only, and an evaluation harness that checks the twin's forecasts against ground truth so
the validation claim is a measured number, not an assertion.

---

## 1. What's actually in this repo

| Deliverable | Status |
|---|---|
| Discrete-event simulation of a 40-station mixed-model line, with injected drift and 30% sensor-poor stations | Built (`sim/`) |
| A twin that estimates line state from observed events only and Monte Carlo forecasts starve/block risk | Built (`twin/flow.py`) |
| Backtest + calibration harness: precision/recall, lead time, Brier score, reliability plot | Built (`eval/`) |
| Confidence map + next-sensor recommendation | Built (`twin/confidence.py`) |
| Per-unit build genealogy and containment query | Built (`twin/genealogy.py`) |
| Three-persona demo dashboard (supervisor / plant manager / leadership) | Built (`app/`) |
| Virtual sensors (learned soft-sensor models for sensor-poor stations) | Not built - `twin/flow.py` currently falls back to a wider-uncertainty baseline distribution at those stations. Named as the highest-value next increment in the roadmap. |
| Per-unit ML defect model on real data | Not built - see "Bosch dataset" in the roadmap. |

Everything below describes what exists and how to run it, not aspirations. Every number quoted here is
computed by the code in this repo against `data/run_001/`, regenerable with the commands in section 5.

---

## 2. The problem, in one paragraph

A modern assembly line mixes legacy and modern equipment: some stations report rich continuous
telemetry, others rely on a manual checklist with no cycle-time detail. Bottlenecks and defects have
multi-causal, intermittent root causes that are hard to isolate from a live dashboard, because a live
dashboard only ever shows you the instant it's queried, after the problem is already visible. By the
time a supervisor sees a queue building, the units that caused it are already built. The brief asks for
a twin that works with this uneven, imperfect data and validates its own predictions before anyone
trusts them. That validation step is the part almost every twin skips, and it's the part this prototype
was built to demonstrate first.

## 3. Architecture

```
sim/    -> generates a synthetic line and its event stream (the "plant")
              |
              v  observed_events.csv  (what a real historian would expose)
              |
twin/   -> flow.py estimates state, then rolls the same engine forward   (the "forecast")
        -> confidence.py scores how well each station can be seen        (the "blind-spot map")
        -> genealogy.py answers "who else was built like this"           (the "containment")
              |
              v
eval/   -> backtest.py replays the twin against ground truth over a full run
        -> report.py turns that into precision/recall/lead-time/calibration
              |
              v
app/    -> three persona dashboards, driven by real numbers from the above
```

### The hard rule that makes the validation meaningful

`twin/flow.py` imports `sim.topology` and `sim.engine` - never `sim.line`. `sim/line.py` is the only
module that knows the *true* drift schedule, true failure rates, and true station state. The twin
reconstructs everything it uses from `observed_events.csv` alone: cycle `start`/`stop` timestamps for
well-instrumented stations, a single coarse `checklist` timestamp per cycle for the 12 sensor-poor ones
(30% of the line, per the brief's "meaningful minority on manual checks"). This import boundary is
enforced by file structure, not just convention, so the backtest in section 4 is measuring the twin
against data it structurally could not have cheated from.

### Why Monte Carlo replay, not a closed-form queueing model

An M/M/1-style closed form needs steady-state and independence assumptions that break under a ramping
drift and finite buffers. Enumerating the full WIP state space across 40 stations is unnecessary
complexity for what has to run in seconds on a plant floor. So the twin reuses the exact same
discrete-event engine (`sim/engine.py`) that generates the true line, seeded from the twin's own
estimate of current state, and rolls it forward hundreds of times. The fraction of rollouts in which a
station starves or blocks within the horizon *is* its forecast confidence; the median time-to-first-
occurrence across those rollouts is its ETA. This is also why the confidence number is trustworthy
enough to backtest: it isn't a tuned score, it's a literal frequency over simulated futures.

### Stated approximations (twin/flow.py)

- **Failures are not modelled as a separate process inside a rollout.** `sim/engine.py` already folds a
  failure's downtime into the wall-clock cycle time of whichever cycle it interrupted, so a bootstrap of
  recently observed durations already carries that effect. Re-modelling failures on top would double-count them.
- **Mid-rollout restart.** A station caught mid-cycle at the snapshot time is treated as starting a
  fresh cycle at rollout start, rather than sampling a residual/conditional duration. Simpler, slightly biased.
- **Sensor-poor stations fall back to a wider baseline distribution** (double the coefficient of
  variation) when fewer than 5 recent observations exist. This is exactly the gap `twin/virtual_sensors.py`
  (not yet built) would close with a calibrated soft sensor instead of a generic fallback.

## 4. Validation - does the twin's stated confidence mean anything

This is the section the brief calls out explicitly: *"predictive claims must be validated against real
outcomes over time... false alarms erode floor-level trust fast."* Because the line is generated, ground
truth is known, so the twin's forecasts can be checked against what actually happened next, not just
asserted.

`eval/backtest.py` replays the twin every 15 simulated minutes across a full 8-hour run (26 snapshots x
40 stations x 2 event types = 2,080 forecasts), each checked against a 60-minute look-ahead of true
line behaviour. `eval/report.py` turns that into:

| Metric | Value | What it means |
|---|---|---|
| Precision (at confidence >= 0.5) | 0.43 | Under half of raised alerts corresponded to a real starve/block within the hour. |
| Recall | 0.52 | Just over half of real disruptions were flagged in advance. |
| False-alarm rate | 0.12 | Fraction of all non-events the twin incorrectly flagged. |
| Median lead time (true positives) | 18.8 min | When the twin is right, it's right with real warning time, not seconds. |
| ETA mean absolute error | 14.2 min | The stated ETA is in the right neighbourhood, not exact. |
| Brier score | 0.141 | Lower is better; 0.25 is what an uninformative "always guess 0.5" baseline scores. |

Regenerate these with `python -m eval.report --results data/run_001/backtest_results.csv`; see
`data/run_001/metrics_summary.json` and `data/run_001/calibration_plot.png`.

**Read this honestly, not as a highlight reel.** Precision 0.43 and recall 0.52 are a *first-pass*
result from a rule-based, unfitted mechanism, on one synthetic run, at an unfitted 0.5 alert threshold.
The calibration plot (`data/run_001/calibration_plot.png`) shows the twin is directionally well
calibrated - stations it says are riskier really are riskier, roughly monotonically - but it runs
*overconfident* at the top end: when it states 96% confidence, the empirical hit rate is only about 53%.
That is a genuine, non-hidden finding, and it is exactly the kind of check the brief is asking a team to
run before making any claim about trustworthiness. The honest conclusion is: **the mechanism produces a
real, checkable signal; it is not yet calibrated well enough to hand a supervisor an unqualified
percentage.** Recalibrating that top end (e.g. Platt scaling against a larger backtest set) is the
single highest-value next step before this could be trusted on a real floor, and is called out as such
in the roadmap in the business proposal.

We consider reporting this discrepancy, instead of only the flattering aggregate numbers, itself part of
the deliverable: the brief's own complaint is that most predictive claims aren't checked, and a checked
claim that turns out imperfect is more credible than an unchecked one that sounds perfect.

## 5. How to run it

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# 1. Generate a synthetic 8-hour run (~40 stations, seeded, deterministic)
python -m sim.emit --out data/run_001 --seed 1 --hours 8

# 2. Backtest the twin against it (takes a few minutes: 26 snapshots x 200 Monte Carlo rollouts each)
python -m eval.backtest --run-dir data/run_001

# 3. Turn the backtest into metrics + a calibration plot
python -m eval.report --results data/run_001/backtest_results.csv

# 4. Confidence map / next-sensor recommendation (rule-based, instant)
python -m twin.confidence

# 5. Containment example for the scripted S24 drift
python -m twin.genealogy

# 6. Build the dashboard's data file and open the demo (serve from repo root so the
#    dashboard's relative link to data/run_001/calibration_plot.png resolves)
python -m app.build_demo_data
python -m http.server 8000   # then open http://localhost:8000/app/
```

Runtime telemetry (so this is credibly floor-deployable, not just a laptop demo): one 60-minute-horizon,
200-rollout forecast for the full 40-station line takes ~8 seconds on a single core of a development
laptop, no GPU. A real deployment would run this on a cadence of minutes, not seconds, so this has
comfortable headroom.

## 6. The synthetic scenario

`sim/config.yaml` defines a 40-station mixed-model line (body construction 1-16, paint 17-26, final
assembly 27-40), takt 60.0s, with a scripted fault: station 24 (a weld station) develops tool wear that
pushes its cycle time from 60.0s to 62.5s (+4.1%), ramping linearly over 30 minutes starting 2 hours into
the run. Twelve stations (30%, matching the brief's "meaningful minority on manual checks") are marked
sensor-poor: they emit only a per-cycle checklist timestamp, no cycle-time detail, deliberately inducing
the uneven-sensor-coverage problem the brief names rather than assuming a perfectly instrumented line.

Forty stations and this specific drift/sensor-poor split are stated scoping choices, not hardcoded
limits: `sim/topology.py` and `twin/flow.py` never hardcode a station count, and everything is driven by
`sim/config.yaml`.

## 7. Repository layout

```
sim/
  topology.py        line topology, purely data (station specs, phases, buffer sizes)
  engine.py           the shared discrete-event mechanism (used by both the true line and the twin's rollouts)
  line.py             the TRUE generator: true drift schedule, true failure rates (twin never imports this)
  emit.py             CLI: runs the line, writes observed + ground-truth event CSVs
  config.yaml          all station/line parameters, including the scripted drift and sensor-poor list
twin/
  flow.py             estimates state from observed events, Monte Carlo forecasts starve/block risk
  confidence.py       rule-based confidence map + next-sensor recommendation
  genealogy.py        per-unit containment query from observed events
eval/
  backtest.py         replays the twin at intervals across a run, scores forecasts against ground truth
  report.py           precision/recall/lead-time/Brier/calibration, writes metrics_summary.json + a plot
app/
  build_demo_data.py  assembles demo_data.json from the real pipeline (no hand-typed numbers)
  index.html          the three-persona dashboard, reads demo_data.json
data/run_001/         one generated run's CSVs, metrics, and plot (regenerable, not hand-edited)
```

## 8. Dependencies

Python 3.11+. See `requirements.txt`: `simpy`, `numpy`, `pandas`, `pyyaml`, `matplotlib`,
`scikit-learn` (the last is a placeholder for the not-yet-built virtual-sensor model). No database, no
external service, no GPU. The dashboard is static HTML/JS with no build step and no external
dependency - `python -m http.server` is sufficient to view it.

## 9. What this prototype deliberately does not do

Stated once here so it isn't quietly assumed:

- No CAD-accurate geometry or photorealistic rendering. The twin models the line's *behaviour*
  (cycle times, buffers, failure rates), not its physical geometry.
- No writes to a PLC or line-control system. The architecture (see the business proposal) is read-only
  by design; that is a deployment-integration decision, not something this codebase enforces at runtime
  since there is no real PLC connection in a prototype.
- No claim that 0.43 precision / 0.52 recall is production-ready. It is a first honest measurement of an
  unfitted mechanism, reported so the next iteration has a number to improve against.
- `twin/virtual_sensors.py` and a defect-risk model trained on real data are not built; see the roadmap
  in the business proposal for what closes that gap next.

## 10. Team

Meta - Subodh, Jash, Vibhor. IIT Bombay.
