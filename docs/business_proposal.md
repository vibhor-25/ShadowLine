# ShadowLine: Business Proposal

**Accenture Innovation Challenge 2026, Round 2, Problem Statement 4: DigitalTwin.ai**

Team Meta, IIT Bombay: Subodh, Jash, Vibhor

---

## 1. Executive summary

A vehicle assembly line generates the data needed to see its own problems coming: PLC cycle timestamps,
torque and angle curves, robot telemetry, weld power traces, end-of-line test results. Almost none of it
is modelled forward. Plants find out about a bottleneck when a queue is already visible on the floor,
and find out about a defect dozens or hundreds of units after it was built.

**ShadowLine** is a digital twin that runs the line's own model forward, faster than real time, on the
data the plant already collects and currently discards. It forecasts where a bottleneck will form before
it forms, flags which units carry a genuine but as-yet-unproven quality risk, and, when a defect does
surface, names every other unit built under the same conditions so containment does not require a
recall of the entire day's output.

This proposal covers the problem, the solution design, who uses it, the business case, a phased rollout,
and the risks we see clearly enough to name. A working prototype accompanies this document: a simulated
40-station line, a forecasting twin that reads only observed data, and a validation harness that
measures the twin's own accuracy rather than asserting it. Concrete, measured numbers from that
prototype (not projections) are used throughout section 5 and section 8.

## 2. Problem framing

Two failure modes, both named explicitly in the brief:

**The line stops and nobody sees it coming.** A single stopped line on an automotive assembly costs
roughly ₹21 lakh (about $22,000) per minute, by an industry-surveyed estimate from a 101-executive
manufacturing survey (ATS/Nielsen). That figure is vendor-commissioned, self-reported, and dated, so we
use it as an order-of-magnitude anchor, not an audited fact; even discounted heavily it still puts every
minute of earlier warning in real money. A live dashboard shows the line as it is right now. It cannot
show a station that is fine this second but will starve its neighbour in 40 minutes, because that
requires running the line's model forward, which no dashboard does.

**The defect is invisible where it is made.** Cost of poor quality typically runs 10 to 30 percent of
revenue in manufacturing; mature Six Sigma operations push it below 10 percent. The 1:10:100 rule holds
broadly: a defect caught at the point of manufacture costs about 1 unit of spend to fix, 10 if caught
later in the plant, 100 once it reaches the customer, more once it is safety-critical. In EV battery pack
integration specifically, the process window is brutally narrow (published work on cell-to-busbar
welding shows a shift from 87W to 90W laser power was enough to cause overpenetration), the failure mode
is often subsurface and invisible on inspection, and the current answer at many plants is close to 100
percent manual visual inspection of welded modules, which cannot see what is not on the surface. The
consequence of a bad weld in a battery pack is a thermal event and a recall, not a rattle.

**The real-world complexity underneath both.** Lines mix legacy and modern equipment, so sensor coverage
is uneven: some stations report everything, others rely entirely on a manual checklist. Root causes are
multi-causal and intermittent (tool wear, operator variation, upstream part quality, ambient conditions),
hard to isolate from data alone. Live PLCs and control logic cannot be touched outside scheduled
maintenance windows. A defect introduced early may not surface until a much later inspection point, by
which time many downstream units carry the same undetected issue. Different stakeholders need
fundamentally different views of the same twin. And any predictive system has to prove its predictions
are worth trusting, or it gets ignored the first time it cries wolf.

## 3. Solution design

### 3.1 The core idea

> ShadowLine does not watch the line. It runs ahead of it.

The twin maintains a live stochastic model of the line as a flow graph (stations, buffers, cycle-time
distributions, current work-in-process), fed continuously by data the plant already produces, and rolls
that model forward via Monte Carlo simulation. Three outputs a static dashboard cannot produce:

1. **Bottleneck forecast.** "Station 24 has drifted. In N minutes the paint booth starves, at X percent
   confidence." Confidence is a literal frequency (the fraction of simulated futures in which the event
   occurs), not a tuned score, so it can be backtested and calibrated. See section 8.
2. **Counterfactuals in seconds.** "What if we move an operator to station 24 now versus in 20 minutes?"
   Already simulated before the question is finished being asked.
3. **Per-unit risk and containment.** The twin keeps every unit's build genealogy (station, timestamp,
   inferred condition at each step). When a defect surfaces, it names every other unit built under the
   same condition and, of those, which are still inside the plant versus already shipped.

### 3.2 Three layers

**SENSE, no new hardware.** For bottleneck detection there is no missing-sensor problem: every automated
station already reports when it started and finished a cycle, because that is how machines coordinate.
Nobody models it forward. This is the cheapest, highest-confidence layer, and it is what the working
prototype implements end to end today.

**INFER, virtual sensors for genuine blind spots.** For quality state at un-instrumented stations, three
methods depending on the case: a physics-informed reduced-order model calibrated once at commissioning
for blind spots that are physically continuous with measured points (thermal soak, cure, coating); a
learned mapping from process signals to downstream end-of-line outcomes for machine processes with
indirect signals, since the labels already exist in the plant's own inspection records and simply have
not been connected backwards; and an explicitly stochastic, uncertainty-first model for manual stations
where no physics applies, built from cycle-time distribution, rework counts, and tool-torque variance.

The differentiator here is the **confidence map**: the twin publishes where it is blind, station by
station, and computes which single additional sensor would buy the most whole-line certainty. Admitting
blindness is the less obvious pitch, and it is more credible than claiming full visibility, because every
plant floor already knows some of its stations are dark.

**SIMULATE, the twin runs ahead.** Covered in 3.1.

### 3.3 What we deliberately do not build

Stated explicitly, because the brief asks what a team would choose to skip and this doubles as the
feasibility argument: no CAD-accurate 3D geometry or photorealistic rendering (expensive, demo-friendly,
useless to a supervisor); no CFD or full finite-element analysis (wrong time scale, answers are needed in
seconds, not overnight); no molecular or crystallographic simulation (beyond what available production
data can constrain); nothing that requires new plant hardware in version one. **We model the line's
behaviour, not its geometry.**

### 3.4 Integration, without touching the control loop

The brief flags OT risk explicitly, so the architecture answers it directly rather than leaving it
implicit:

- **Read-only by default.** ShadowLine is a passive consumer of data. It never writes to a PLC and never
  sits inside the control loop, so it cannot introduce a new failure mode into production.
- It taps existing historian, OPC UA, or MQTT feeds, or an MES export. No change to line control logic
  is required to deploy it.
- Where a station is genuinely worth instrumenting, the confidence map recommends one clip-on,
  non-invasive sensor (current clamp, accelerometer, or thermal), installed in a scheduled maintenance
  window rather than requiring a line stoppage to add.
- Deployable on-prem or at the edge; no production dependency on cloud availability.

### 3.5 What exists today

A working prototype accompanies this proposal, not a mockup: a 40-station synthetic line (SimPy),
30 percent of stations deliberately marked sensor-poor, a scripted tool-wear fault, a forecasting twin
that reads only observed events, a rule-based confidence map, a containment query, and a backtest
harness that checks the twin's forecasts against the line's own ground truth. See the README in the
accompanying repository for architecture detail, and section 8 below for what the validation actually
found. Not yet built: a learned virtual-sensor model (the current prototype uses a wider-uncertainty
statistical fallback at sensor-poor stations, stated as such) and a defect-risk model trained on real
production data.

## 4. Target users

Same underlying model, three different surfaces, because the brief asks for this explicitly and because
a floor supervisor and a plant manager genuinely need different things from the same twin.

| Persona | Horizon | What they need |
|---|---|---|
| **Floor supervisor** | Now to plus 4 hours | Live forecast cards, an alert with lead time and confidence, a counterfactual ("act now versus wait"), and a containment list when a defect is confirmed. This is the surface built first, since it is where a false alarm costs trust fastest. |
| **Plant manager** | This week to this month | Which station is recurring as the real constraint, not just today's incident; OEE trend; effect of past interventions; where to schedule the next maintenance window. |
| **Leadership** | This quarter to this year | Rollout business case: units and downtime saved, cost of poor quality avoided, sensor spend avoided versus a blanket retrofit, confidence-map coverage as a maturity metric across lines and sites. |

The accompanying prototype includes a dashboard for all three, driven by the same underlying pipeline
output, not three separately hand-built views.

## 5. Business case and impact

We separate what is **measured** (from the prototype, on synthetic data) from what is **illustrative**
(an assumption-based projection), and label each accordingly. Conflating the two is exactly the kind of
unchecked claim the brief warns erodes trust.

**Measured, from the prototype's backtest (one 8-hour synthetic run, 2,080 forecasts):** median lead
time on a correctly forecast disruption of 18.8 minutes; recall of 52 percent and precision of 43 percent
at an unfitted 0.5 confidence threshold; a Brier score of 0.141, meaningfully better than an uninformative
baseline's 0.25. The full result, including where the twin is currently overconfident, is in section 8.

**Illustrative, stated with its inputs:** a caught bottleneck with 18.8 minutes of lead time, even if only
enough is used to pre-position an operator or reroute a batch rather than fully avoid the stoppage, is
worth pricing against the ₹21 lakh/minute anchor from section 2. Taking a conservative 10 minutes of
downtime avoided per correctly caught event and applying it to the 161 true positives in this one 8-hour
backtest gives an illustrative avoided-downtime value in the tens of crores of rupees for that single
run. This is an order-of-magnitude sense-check on why lead time matters economically, not a savings
guarantee, and it is computed transparently in `app/build_demo_data.py` alongside the assumptions that
drive it so it can be re-priced with a plant's real numbers rather than ours.

**Cost avoided on the quality side scales with the 1:10:100 rule.** Every defect the twin's inference
layer catches at the point of manufacture, instead of at end-of-line or in the field, moves spend
leftward on that curve. In EV battery integration specifically, where up to 100 percent of welds are
currently manually inspected and the failure mode is frequently invisible to that inspection, catching
even a fraction of what visual inspection structurally cannot see closes a gap that inspection cannot
close by adding more inspectors.

**Scalability.** The architecture is station-count and line-count agnostic by construction: the
simulation engine and the twin's forecasting mechanism take a topology as configuration, not as
hardcoded structure. Extending to a second line means a new configuration file and a new set of
sensor-tier assignments, not new code. Extending to a second plant means the same, plus a fresh
calibration of the confidence map to that plant's actual sensor coverage. The marginal cost of a second
line is materially lower than the first, which is standard for a software-defined layer over existing
instrumentation rather than a capital retrofit.

## 6. Phased roadmap

| Phase | Timeframe | Scope | Exit criterion |
|---|---|---|---|
| **0. Prototype (delivered)** | Now | Synthetic 40-station line, forecasting twin, backtest and calibration harness, confidence map, containment query, three-persona dashboard, all on illustrative data. | This submission. |
| **1. Calibration and real-data credibility** | 0-3 months | Fix the calibration gap this backtest surfaces (see section 8) with a proper reliability recalibration; build the virtual-sensor layer (`twin/virtual_sensors.py`) so sensor-poor stations get a calibrated estimate instead of a generic fallback; validate the defect-inference approach on a real public dataset (Bosch Production Line Performance, Kaggle) to show the method transfers off synthetic data. | Calibration curve within a stated tolerance of the diagonal; a defect-prediction result on real data with a stated precision/recall, not just synthetic. |
| **2. Pilot on one real line** | 3-6 months | Deploy read-only against one real line's historian/MES export at a design partner, during normal production, no control-system changes. Supervisor view only. Track false-alarm rate against the floor's own tolerance, not our default threshold. | A plant supervisor uses the alert in a real shift and it changes at least one real decision, with the false-alarm rate the floor is willing to accept. |
| **3. Full three-persona rollout, one plant** | 6-12 months | Add the plant-manager and leadership views against real trend data; add the recommended-next-sensor workflow tied to an actual scheduled maintenance window; formal ROI tracking against that plant's own downtime and COPQ baselines. | Plant manager and leadership sign-off that the twin's numbers match their own accounting, independently. |
| **4. Multi-line, multi-plant** | 12-24 months | Generalise the configuration and calibration process across lines with different layouts, equipment vintages, and sensor maturity; package the sensor-recommendation workflow as a repeatable retrofit-planning tool. | A second plant onboarded with materially less integration effort than the first, evidencing the "software-defined, not a fresh build" claim in section 5. |

## 7. Key risks and mitigations

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| **False alarms erode floor trust before the twin proves itself.** This is the brief's own stated concern, and this prototype's own backtest shows an unfitted false-alarm rate that would need tuning before deployment. | High if deployed untuned | High: a system ignored after one bad alert stays ignored | Ship the backtest and calibration tooling as a first-class part of the product, not an afterthought; tune the alert threshold per site against that site's own tolerance before go-live; report calibration continuously in production, not just once at launch. |
| **Sensor-poor stations produce genuinely low-confidence forecasts, which can look like a system failure rather than an honest limitation.** | Medium | Medium | The confidence map makes this visible and expected rather than hidden; the next-sensor recommendation gives a concrete, low-cost path to close the worst gaps instead of leaving them unaddressed. |
| **Multi-causal, intermittent root causes are hard to attribute correctly**, so a correct bottleneck forecast might come with the wrong explanation. | Medium | Medium: wrong root cause wastes an intervention, though the forecast itself is still useful | Version one forecasts the event, not a confident root cause; root-cause attribution is an explicit, separately-validated future capability, not bundled into the confidence score for the event itself. |
| **Integration resistance from OT/plant IT**, since anything touching a production line is treated with justified caution. | Medium | High if it blocks a pilot entirely | Read-only-by-default architecture (section 3.4) is the mitigation, not a policy promise: the twin cannot write to a PLC because nothing in the design gives it that path. |
| **The synthetic-only prototype does not generalise to a real line's actual statistics.** | Medium | Medium | Phase 1 explicitly validates the defect-inference approach on real public data before any real-line pilot; phase 2 is read-only against a real historian precisely to surface this gap early and cheaply. |
| **Data licensing and governance** for any real production data used in later phases. | Low at prototype stage, rising with each phase | Medium | Bosch/SECOM style public datasets used for methodology validation only, with their own licences respected; no proprietary plant data leaves the plant's own infrastructure in the on-prem/edge deployment model. |
| **Competitive commoditisation**: dashboarding vendors adding a forecasting feature. | Medium | Medium | The differentiator is not the forecast alone, it is the validated, calibrated, self-reporting confidence behind it, which requires the backtest discipline in section 8 as an ongoing practice, not a one-time claim. |

## 8. Validation: does this actually work, checked, not asserted

The brief asks explicitly how a team would validate a predictive claim before trusting its output. Our
answer: generate a line where ground truth is known, let the twin forecast it, and measure.

Over one 8-hour synthetic run, replayed every 15 simulated minutes with a 60-minute look-ahead
(2,080 forecasts total): **precision 0.43, recall 0.52, false-alarm rate 0.12, median lead time on
correct forecasts 18.8 minutes, Brier score 0.141** (an uninformative always-guess-0.5 baseline scores
0.25). The calibration curve is directionally correct (stations the twin says are riskier really are
riskier) but **overconfident at the top end**: a stated 96 percent confidence corresponds to an empirical
hit rate of about 53 percent in this run.

We report this discrepancy rather than only the flattering aggregate numbers on purpose. A checked claim
that turns out imperfect is more credible than an unchecked one that sounds perfect, and recalibrating
that overconfidence is named as the first item in the phase 1 roadmap precisely because we found it
ourselves before anyone else would need to point it out.

## 9. Assumptions

Stated explicitly, per the brief's own repeated instruction to do so:

- A representative mixed-model line of 40 stations across body construction, paint, and final assembly,
  within the brief's suggested 30 to 50 station range. The architecture does not hardcode this number.
- 30 percent of stations are sensor-poor (manual checklist only), matching the brief's "meaningful
  minority on manual checks."
- The downtime-cost figure (approximately ₹21 lakh per minute) is an industry-wide, vendor-commissioned
  survey average, used as an order-of-magnitude anchor, not a site-specific or audited number.
- The illustrative ROI figure in section 5 assumes 10 minutes of downtime avoided per correctly caught
  disruption; this is a stated, adjustable input, not a measured outcome.
- Production can only be paused for instrumentation changes during a small number of scheduled
  maintenance windows per year, which is why the sensor-recommendation workflow proposes one clip-on
  sensor at a time rather than a blanket retrofit.

---

*Accompanying materials: working prototype and source code (public repository), README with architecture
and run instructions, and a prototype demonstration video.*
