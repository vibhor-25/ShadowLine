# ShadowLine: Prototype Demo Video Script

Product-led screen recording of the working prototype, as required for Round 2 (unlike Round 1's
concept-only video). Target length: 3 minutes. Two voices max, one primary narrator. No em dashes were
used in this script by rule; read the hyphenated pauses as a beat, not a rush.

Do not re-explain the problem statement. The judges wrote it. State it in one sentence and move straight
to what was built. This is the sharpest correction from Round 1's process; do not repeat the mistake.

Screen source for every shot: `app/index.html` at `http://localhost:8000/app/` unless noted otherwise.
Start the local server and `python -m app.build_demo_data` before recording so the dashboard reflects
the current run.

---

## 0:00 to 0:15 - Cold open, one sentence, straight to the product

**Screen:** Terminal, dark background, large font. Type live (or fake-type, pre-recorded) the run
commands from the README, section 5, steps 1 to 3, sped up 4x with timestamps burned in showing real
elapsed time.

**Narration:**
"Most digital twins are a mirror: they show you the line as it is. ShadowLine runs the line's own model
forward, so a bottleneck is visible before it happens. Here it is actually running, not a slide."

## 0:15 to 0:45 - The mechanism: forecast rising with the fault

**Screen:** Cut to the Supervisor tab. Point at the "S24 weld (drift source)" alert card and let it sit
for two seconds, then pan to the confidence-over-time chart. Slowly trace the S24 drift ramp shaded
region with the cursor, then trace the S17 paint booth line rising through it.

**Narration:**
"We inject one fault: a weld station's cycle time drifts up four percent over thirty minutes, the kind
of tool wear a real line sees constantly. The twin never gets told this happens. It only reads the same
station start and stop timestamps a real historian already logs. Watch the paint booth's starve risk:
it climbs from near zero before the drift to eighty-seven percent after it, with a real time-to-impact
estimate, twenty-six minutes, not just a red light."

**Screen note:** if the live number at recording time differs slightly from 87%/26 min (it is a
stochastic rollout, re-run each time `build_demo_data.py` runs), read the number actually on screen, not
this script's placeholder. Never state a number the screen does not show at that moment.

## 0:45 to 1:05 - The honesty beat: this is noisy, and we say so

**Screen:** Stay on the same chart, but now scroll to the paragraph beneath it.

**Narration:**
"This is also genuinely noisy. It's a stochastic line, not a scripted animation, so a single forecast can
swing. We are not going to ask you to trust one curve. That's exactly why the next part exists."

## 1:05 to 1:35 - Validation: the number that answers "why should I believe this"

**Screen:** Switch to the Leadership tab. Show the four metric tiles (precision, recall, false-alarm
rate, median lead time), then the calibration plot, tracing the diagonal with the cursor and pointing at
where the dots sit relative to it.

**Narration:**
"The brief specifically asks how you'd validate a predictive claim before trusting it. Because we
generate this line ourselves, we know the ground truth, so we backtested the twin: two thousand and
eighty forecasts across a full eight-hour run, checked against what actually happened next. Forty-three
percent precision, fifty-two percent recall, a median lead time of almost nineteen minutes when it's
right. And this calibration plot shows something we didn't have to show you: the twin is currently
overconfident at the high end. We're reporting that ourselves, because a checked claim that's imperfect
is worth more than an unchecked one that sounds perfect."

## 1:35 to 2:00 - The confidence map: admitting blindness on purpose

**Screen:** Back to Supervisor tab, confidence map grid. Hover over a green cell then a red cell to show
the tooltip. Point at the "next best sensor" callout box.

**Narration:**
"Thirty percent of this line's stations are deliberately sensor-poor, manual checklist only, matching
real mixed-vintage lines. The twin doesn't hide that. It publishes exactly where it's blind, and
computes which single station, if you added one clip-on sensor, would buy the most certainty across the
whole line. Right now, that's this one."

## 2:00 to 2:20 - Containment: the "dozens of vehicles" answer

**Screen:** Scroll to the Containment section. Point at the summary sentence, then scroll the table of
units still in plant.

**Narration:**
"When a defect surfaces late, the brief asks how you trace back who else was built the same way. Here,
thirty units were built while that station was drifting. Nineteen have already shipped. Eleven are still
inside the plant right now, and we know exactly which stations they're sitting at."

## 2:20 to 2:40 - Plant Manager view: the second persona

**Screen:** Switch to Plant Manager tab. Show the alert-recurrence-by-station chart.

**Narration:**
"A floor supervisor and a plant manager need different views of the same model. This is the same
backend, aggregated over the whole run instead of one moment: which station is the recurring constraint,
not just today's incident."

## 2:40 to 3:00 - Close: what's real, what's next, one line

**Screen:** Cut back to the terminal or a simple title card with the repo URL.

**Narration:**
"Everything you just saw is computed, not scripted: the simulation, the forecast, the backtest, all in
the public repository, with the README explaining exactly how to run it yourself. The next step is
calibrating that overconfidence and validating the same mechanism on real production data. ShadowLine
doesn't watch the line. It runs ahead of it."

---

## Shot list checklist (for whoever records)

- [ ] Terminal run-through, steps 1 to 3 of the README, sped up
- [ ] Supervisor tab: alert cards, then confidence-over-time chart with drift region visible
- [ ] Leadership tab: metric tiles, then calibration plot
- [ ] Supervisor tab: confidence map grid with a tooltip hover, then the sensor recommendation callout
- [ ] Supervisor tab: containment summary and table
- [ ] Plant Manager tab: alert-by-station chart
- [ ] Closing title card with the GitHub URL

## Before recording

1. `python -m sim.emit --out data/run_001 --seed 1 --hours 8`
2. `python -m eval.backtest --run-dir data/run_001`
3. `python -m eval.report --results data/run_001/backtest_results.csv`
4. `python -m app.build_demo_data`
5. `python -m http.server 8000` from the repo root, open `http://localhost:8000/app/`
6. Read every number the narration states directly off the screen at recording time; do not read this
   script's placeholder numbers if the live run produced different ones.
