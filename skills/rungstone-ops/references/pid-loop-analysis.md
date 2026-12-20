# PID loop analysis from exported data

> **No scripts here.** Where this page names a script (`pid_loop`), it describes a Rungstone script that is not part of these skills. Do that step by reading the files yourself, as the skill's workflow says, and never say the tool ran.

How Rungstone looks at one control loop from exported trend data: what it measures, what each number means,
and how vendor PID blocks differ in form and units. It describes the loop's behaviour and gives no tuning
values. `pid_loop` does all of this; this page is the method behind it and the vocabulary for the report.

## 1. Ground rules

- Exported data only: historian or trend CSV exports the user gives, and the PLC export for the PID block.
  Nothing reads live values and nothing is ever written to a controller.
- Behaviour, not tuning. The review gives no tuning values: no gains, integral or derivative times to try, and
  none worked out by hand or from rules of thumb either. Never call a finding "recommended", "optimal" or
  "safe", and never say a result is "verified" or "validated". Every report says the engineer decides, tests any change under the
  site's procedures and owns the result; that the analysis is from exported data and was not checked on the
  process; and what was not assessed.
- Safety-related loops are excluded: a loop in safety-rated logic (GuardLogix `Class="Safety"`, Siemens
  F-blocks) or named as a safety function (SIS, SIF, ESD, HIPPS, BMS, burner management, e-stop, safety, and the
  other terms of the PLC skill's list, `scripts/_shared/safety_names`, the same table and matcher) gets
  no analysis and no values. Matching by name is a heuristic on top of the block's safety marking. Say "excluded: safety-related" and point to the safety system's owner.
- A bump-test model is an observation of that test only: the apparent gain, time constant and dead time, with
  the fit quality and the conditions it was fitted under. Values are shown only for a good fit; a poor or
  unreliable fit gets the reasons and the data needed instead. It is not turned into settings.

## 2. What to ask the user for

| Need | Why |
|---|---|
| SP, PV and OP (CV) tags | The loop's three signals; OP is the controller output, not the valve position |
| Auto/manual mode tag, and what its values mean | Separates closed-loop behaviour from manual periods; bump tests are found in manual. Values that are not plain automatic or manual words (numbers, booleans, other words) count as neither until the user says what they mean |
| Raw (uncompressed) data at a fixed interval | Historian compression removes noise and smears dead time |
| PV transmitter range and output span | Percentages and thresholds; output limits are not the span |
| The PID block (PLC export) or its settings | Form, units, action and limits differ per vendor (section 6) |
| A bump test, if the process response is the question | Output stepped in manual, held until PV levels off, ideally stepped back |
| Related loops' tags | Only then can interaction or a shared disturbance be looked at |

## 3. Data quality first

For each tag: samples, median sample interval, gaps (5 intervals for regular data, 20 for irregular),
missing or bad-quality values, resolution (the smallest step the values sit on) and a white-noise estimate from
second differences (robust median; slow trends cancel).

Signs of historian compression (exception or swinging-door) on PV: irregular sample times, repeated values
while the signal moves, or samples lying exactly on straight lines between their neighbours. Compressed data
can still show steps and slow behaviour, but noise, valve stiction shape and the process model are refused.
Coarse resolution (a step at least half the noise) refuses the noise level and the stiction shape tests.

Every metric is reported as assessed, refused (the data cannot support it, with the reason) or not assessed
(nothing to measure). A refused metric is never estimated another way.

## 4. Loop behaviour

| Metric | Definition used |
|---|---|
| Time in manual | Valid samples with the mode tag not in the automatic values, over all valid samples |
| IAE | Integral of the absolute set-point error in automatic, also per hour of automatic time |
| Set-point step | SP change of at least 0.5% of scale and 5 noise sd, in automatic |
| Rise time | 10% to 90% of the step, on PV smoothed over a tenth of the rise (no lag: centred average) |
| Overshoot | Peak past the new SP as % of the step, with its noise resolution |
| Settling time | First time PV enters the band (5% of the step, wider if noise needs it) and stays for a quarter of the time taken |
| Steady-state error | Mean SP minus PV over the second half of the settled stretch |
| Decay ratio | Second overshoot over the first |
| Load disturbance | Excursion of the set-point error beyond max(4 noise sd, 1% of scale) while SP is constant and no step response is running |
| Oscillation | Up-crossings of the mean error with hysteresis; at least 4 cycles, 8 samples per period, regularity above 1 |
| Regularity | Mean period over 3 times its standard deviation (Thornhill, Huang and Zhang 2003) |
| Output saturation | Time with OP within 0.5% of span of a limit, in automatic |
| Windup | OP held at a limit for 10 samples or more after the error reversed |
| Idle index | Hagglund (1999): OP and PV increments moving together (near +1, sluggish) or against each other (near -1) |

## 5. Possible causes, stated as possibilities

Each is labelled *inferred* with its evidence and what else fits the same pattern. None is a diagnosis.

- **Valve stiction or hysteresis.** Horch (1999): the cross-correlation between OP and PV is odd (near zero at
  lag zero) for stiction in a self-regulating loop, even (near its peak at lag zero) for tuning or an external
  oscillation. Supporting shape: square-ish PV, sawtooth OP. Works best on flow and other fast loops; it cannot
  tell stiction from a positioner dead band or a logic deadband.
- **Aggressive tuning.** A regular, sine-like oscillation with OP roughly opposite PV, or set-point overshoot
  above 20% on a settled step. An external periodic disturbance looks the same; PV still oscillating in manual
  points to the outside.
- **Sluggish tuning.** No overshoot on settled steps and an idle index above 0.3 (OP creeps while PV creeps), or
  a set-point step in automatic that PV never finished (no rise to 90% or no settling within the data) with the
  output off its limits. A process slower than the record after the step looks the same. "Not indicated" needs
  a settled step or a measured load disturbance; without either the cause is not assessed.
- **Saturation or windup.** Output at a limit more than 5% of automatic time, or held at a limit after the
  error reversed.
- **Measurement noise.** PV noise above 0.5% of the PV span, or OP noise (in % of span) more than 3 times the
  PV noise: the controller passes noise to the output (high gain or derivative on a noisy PV).
- **Interaction or a shared disturbance.** A related tag oscillating at the same period (within 10%). The
  direction of cause is not known from the data.

## 6. Vendor PID forms and units

Canonical form: ISA standard (ideal, dependent), u = Kc (e + 1/Ti integral(e) + Td de/dt), with e = SP - PV
for reverse action. Parallel (independent): Kc = Kp, Ti = Kp / Ki, Td = Kd / Kp. Series (interacting)
Kc' (1 + 1/(Ti' s)) (1 + Td' s): Kc = Kc' (Ti' + Td') / Ti', Ti = Ti' + Td', Td = Ti' Td' / (Ti' + Td'); the
reverse exists only when Ti is at least 4 Td.

| Block | Form | Gain | Integral | Derivative | Action |
|---|---|---|---|---|---|
| Rockwell PIDE, dependent (DependIndepend 1, set) | ISA | PGain, % per % of span | IGain, minutes per repeat | DGain, minutes | ControlAction 1 = direct (E = PV - SP) |
| Rockwell PIDE, independent (DependIndepend 0, cleared, the default) | parallel | PGain, % per % | IGain, 1/min | DGain, minutes | as above |
| Rockwell PID, dependent (PE 1) | ISA | KP, % per % with MAXS/MINS scaling | KI, minutes per repeat | KD, minutes | CA 0 = reverse (E = SP - PV), CA 1 = direct (E = PV - SP) |
| Rockwell PID, independent (PE 0) | parallel | KP | KI, 1/s | KD, seconds | as above |
| Siemens PID_Compact | ISA with weighting | Gain, % output per PV unit | Ti, seconds (0 = off) | Td, seconds | InvertControl TRUE = direct |
| Siemens CONT_C (FB 41) | ISA | GAIN, output units per PV unit | TI, TIME (a plain number is milliseconds) | TD, TIME (D_SEL), on the error | negative GAIN = direct |
| CODESYS Util PID | ISA | KP, output units per PV unit | TN, seconds | TV, seconds | negative KP = direct |
| TwinCAT FB_CTRL_PID | ISA | fKp, output units per PV unit | tTn, TIME (a plain number is milliseconds) | tTv, TIME | negative fKp = direct |

Sources for the Rockwell rows: Logix 5000 Process Control and Drives Instructions (publication 1756-RM006,
PIDE: "When set, use the dependent form of the PID equation; when cleared, use the independent form", default
cleared) and the Studio 5000 Logix Designer PID instruction and PID structure pages (CA: 0 means E = SP - PV, 1
means E = PV - SP). Derivative on PV or on error is recorded where the block says (PIDE PVEDerivative, PID DOE;
CONT_C and CODESYS act on the error).

Output limits (PIDE CVHLimit and CVLLimit, PID MAXO and MINO, PID_Compact OutputUpperLimit and
OutputLowerLimit) are in percent and bound the output; they are never used as its span. PID, PIDE and
PID_Compact compute their output in percent of span, so the span is 100 % of the output, mapped to the export
through the OP scaling the user states.

Gain bases: in percent of span, Kc(% per %) = Kc(data units) x PV span / output span. In % of output per PV
unit, Kc = Kc(data units) x 100 / output span. Proportional band PB% = 100 / Kc. Integral as repeats per minute
is 60 / Ti(s); minutes per repeat is Ti(s) / 60.

Values in a project export are the values saved with the project. The running controller may hold others
(online edits, faceplates, autotune results): say so whenever block values are quoted.

## 7. Process model from a bump test (an observation)

A bump test is a stretch, in manual when the mode is known, where OP is held, stepped by at least 1% of span,
and held again for at least 20 samples. The first-order-plus-dead-time model
y(s)/u(s) = K e^(-theta s) / (tau s + 1) is fitted by least squares on the sampled data with an exact
zero-order-hold discretisation and fractional dead time; K and the offset in closed form, tau and theta by a
coarse grid and two local refinements.

Without a mode tag nothing counts as a bump test unless the user states the test was run open loop: in
automatic, a set-point step's proportional kick also looks like an output held, stepped and held, and fitting
it gives a wrong model. A window in which the set point moved is not an open-loop response either, whatever the
mode tag says, and the fit is marked poor. Samples
around a gap never join up (a run of samples stops at any interval longer than 1.5 sample intervals), and
stretches whose timestamps repeat or step back (a daylight-saving fall-back in local time without an offset)
are left out and refuse the model. When that leaves fewer than 10 PV samples the review stops with a message
asking for the trend in UTC or with the UTC offset on each timestamp.

Fit quality is **good** only when every check passes:

- R^2 at least 0.90, the fit not at a search bound, PV settled after the last step (theta + 3 tau), the
  response at least 10 noise sd, and the sample interval at most tau / 4;
- PV at steady state before each step: over the second half of the hold before the step, its drift over one
  response time (theta + tau) is under 5% of the response (or 3 noise sd);
- no structure left in the residual: the residual, averaged over half a time constant, stays under 8% of the
  response; a load change during the test or a process that is not first order leaves a slow error here;
- with two or more steps, each step fitted on its own (from halfway through the hold before it to the next
  step) is good, and the gains agree within 15% and the time constants within 30%. A valve or process that
  answers differently up and down, or a disturbance in one step, fails this;
- no first move of PV the wrong way (an inverse response: the process is not first order), and no set-point
  move in the window;
- the dead time identifiable: at least two sample intervals, with the band holding it within about half to one
  and a half times the best value. When it is not, the fit is **unreliable**.

A failed check makes the fit **poor**. A PV that keeps ramping and never levels off fits only at the time
constant's upper bound: the process looks integrating, and a self-regulating model does not apply.

Values are shown only for a good fit: the apparent K, tau and theta, the parameter band (every evaluated
(K, tau, theta) within 10% of the best residual) and theta / tau (above 1, dead time dominates). A poor or
unreliable fit shows no values at all, since its numbers describe the fitting rather than the process; the
report gives the reasons and the data needed: PV steady before each step, a larger step against the noise,
each step held until PV levels off, the loop in manual with the mode logged, no set-point or load changes
during the test, steps both ways and at the output levels used in operation, and faster sampling when the dead
time is only a few samples. Each step is also listed on its own, up or down, with its values when that step's
own fit is good, so a gain that differs with direction shows plainly.

Every model carries the note that an unmeasured disturbance during the test cannot be ruled out from the data:
the checks catch drift before a step, structure in the residual and steps that answer differently, not every
disturbance.

## 8. No tuning values

The review stops at describing the loop. It does not turn the bump-test model or the possible causes into
gains, integral or derivative times, in any method's terms. Published tuning methods differ in what they aim
for, and some (quarter-amplitude-decay rules) give oscillatory loops even on an exact model; choosing settings,
and testing them under the site's procedures, is the engineer's work.

## 9. Not assessed, every time

Valve, positioner, actuator and transmitter condition; behaviour at other operating points; tuning (no values
are given); cascade, feedforward, ratio, split-range and override structures;
the values in the running controller; safety functions; plus every metric the data could not support.
