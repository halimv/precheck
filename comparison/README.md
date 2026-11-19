# AHC alone, AHC + PreCheck, and PreCheck alone

This tests what PreCheck's role, compiling an SOP into a fixed, checked protocol, adds, against the alternative it
competes with: an agent that reads the SOP and drives AHC directly. There are three arms. All get the same SOP text
and use the same model for planning (the Claude Code default), and all are scored by the same answer key, written by
hand from the SOP, not from PreCheck's own requirement reader.

## The arms

| Arm | What runs | Scored from | Script |
|---|---|---|---|
| AHC alone | A Claude agent whose instructions are AHC's own `lab-hardware` skill and whose only tools are AHC's (every tool AHC's server offers, including `request_manual_step`), on AHC's STARlet forced to simulation, in a fresh task folder. | AHC's run log | `run_agent_ahc.py` |
| AHC + PreCheck | `pipeline.py <sop.txt> --target ahc --yes`: PreCheck in AHC mode (only the labware AHC accepts; written only when AHC's own loader accepts the deck). The written protocol then runs in AHC's simulator, step by step, through AHC's tools with no model (`plugin/pipeline/ahc_replay.py`). | AHC's run log | `run_precheck.py --arm precheck_ahc` |
| PreCheck alone | `pipeline.py <sop.txt> --target plr --yes`: PyLabRobot's labware and devices (a heater-shaker does the incubations and vortexing), not limited by AHC. | Its written protocol | `run_precheck.py --arm precheck` |

Both AHC arms use the same AHC: the checkout passed to `run_eval.py --ahc` (the record names its version and commit).

AHC asks a person to confirm the deck of a new layout, and each manual step. In this benchmark the harness (or the
replay) records those verdicts with a note that says no person was there, so no record claims a person approved.
Nothing else is changed. Refusals are AHC's; the agent replans on its own, as it would with a scientist, and the
replay stops at the first one.

## What is measured

- **Fidelity.** Every arm is reduced to the liquid moves AHC records (container and volume, channel by channel), and
  each tip remembers the reagent it carries. `score.py` then checks the SOP's key against them:
  - DNA extraction: 180 µL ATL, 20 µL proteinase K, 200 µL AL, 200 µL ethanol, the lysate onto a column, 500 µL AW1,
    500 µL AW2 and 100 µL TE, per sample, in that order (±2%).
  - Serial dilution: every dilution well at 1:10, or 1:11 by the SOP's "1 ml in 10 ml" (±3%), over at least two
    steps. A plan with fewer than two steps is not a serial dilution, so its fidelity is 0 however right its wells are.
  - Steps done by hand count as not done by the robot; the table reports them separately.
- **Steps left to a person.** AHC alone: its `request_manual_step` calls. AHC + PreCheck: the manual steps AHC asked
  for in the replay. PreCheck alone: its manual steps. **Steps a device does** (PreCheck alone): incubate and shake
  steps that ran on a simulated heater-shaker instead.
- **Repeatability.** Three trials per arm and SOP. Two trials are the same plan when every key item has the same
  per-sample volume and the same number of wells, in the same order. PreCheck's written protocols are also compiled
  twice, to show the protocol itself is fixed.
- **Problems found before a session.** PreCheck: draft attempts sent back (unusable, changed the SOP, no labware) and
  repair rounds. AHC arms: AHC calls refused during the session.
- **Final volumes** (AHC + PreCheck): AHC's digital twin checks the volumes the protocol should leave
  (`volumes_match`).
- **Time and pricing.** Wall time, and what the models were paid, in USD: the Agent SDK's total for AHC alone;
  PreCheck's own count for the PreCheck arms, which includes reading the requirements, drafting and every repair round.
  The report has a pricing table per SOP and arm (mean, range, total, drafting against repairs).

## Run it

```bash
cd comparison
python3 run_eval.py --ahc <ahc checkout> --agent-python <python with ahc, mcp, claude_agent_sdk> --trials 3 --jobs 4
```

It runs every trial (each in its own folder under `results_3arm/`, git-ignored), then `report.py`, which writes
`comparison/RESULTS.md`. One trial at a time:

```bash
python3 run_precheck.py dna_extraction 1 --arm precheck_ahc --out results_3arm --ahc-python <ahc>/.venv/bin/python
<agent python> run_agent_ahc.py dna_extraction 1 --out results_3arm --ahc-mcp <ahc>/.venv/bin/ahc-mcp \
    --skill <ahc>/skills/lab-hardware
cd ../plugin && uv run python ../comparison/report.py ../comparison/results_3arm
```

Trial 0 is a smoke test and is left out of the report.

## Limits of this comparison

- Two SOPs and three trials per arm: enough to see a difference, not to estimate a rate.
- The key covers liquid handling. Whether the off-deck steps are right (vortex, 56 °C, the spins) is not scored for
  any arm; the heater-shaker steps of PreCheck alone are counted, not scored.
- Everything runs in simulation. AHC's twin and PyLabRobot's model track volumes and positions, not liquid physics.
- The AHC-alone arm is AHC as its plugin is meant to be used, with no extra prompting. A better prompt or a
  PreCheck-like checker in front of AHC would change its numbers. That is the point being tested: whether the
  checking is worth having as its own step.
