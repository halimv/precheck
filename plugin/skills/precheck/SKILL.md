---
name: precheck
description: Turn a liquid-handling protocol (a PDF, a text file, or a description in words) into a protocol that has been checked and repaired against the lab's Hamilton STARlet, then review it with the scientist and test it in AHC's simulator. Use when someone wants to draft, check, heal, simulate or revise a protocol for the STARlet, asks whether a protocol will run on the robot, or wants a protocol prepared before handing it to AHC.
---

# precheck

precheck takes a protocol and returns one that passes on a model of the lab's own instrument. It drafts the steps,
chooses real labware (from PyLabRobot's catalog and devices by default, only what AHC accepts in AHC mode, or the lab's
VENUS library), places it on a STAR deck, runs the result on PyLabRobot's STAR model configured from the
instrument's firmware file, and repairs what fails. Nothing is sent to a robot. A protocol that does not pass is never
written as ready.

The command is `precheck` (the launcher in this plugin's `bin/`; `precheck --root` prints the precheck folder that
every relative path in its output is inside).

## 0. Set up the folder (once per task folder)

If the task folder has no `healed/` folder yet, run this first:

```bash
precheck --setup
```

It checks what precheck needs (the VENUS labware library, the Claude CLI, uv, and that the folder is writable) and
creates the folders a run writes into. If the VENUS labware library is marked missing, ask the scientist in chat for the
path of their VENUS Labware folder (the one with `ML_STAR` inside), then run
`precheck --setup --labware "<that path>"` and check the report again. If any other item is missing, tell the scientist
what it says and stop.

## 1. Check the protocol

```bash
precheck "<path to a PDF or text file, or the protocol text itself>" --yes
```

- Takes several minutes (drafting, then up to 5 repair rounds with Claude Haiku, then Sonnet and Opus if Haiku runs
  out). Give the command a 20 minute timeout.
- Pass the scientist's text as they wrote it. Do not rewrite, summarise or add steps to it first: precheck reads
  the requirements from it (every volume and number the experiment needs) and holds the plan to them, and the
  drafter records every other assumption it has to make for the scientist to review.
- precheck never scales the SOP's volumes. Precheck keeps the experiment as written; AHC keeps the hardware honest.
  When a volume does not fit, the plan uses larger labware, several dispenses that add up to it, or a manual step.
- Ground truth defaults to the lab's files in `config/`. Only when the scientist names others:
  `--instrument <file>`, `--labware <VENUS Labware folder>`, `--deck <.lay>`.
- `--model <name>` runs one model only; `--healer ollama` uses a local model.
- **Where it runs** (`--target`), chosen by what the scientist wants next:
  - `plr` (the default): **PreCheck alone**. Any labware PyLabRobot has a model of, and the devices PyLabRobot
    simulates on the STAR's deck (a Hamilton Heater Shaker incubates, heats, shakes and vortexes a plate, so those
    steps run on the robot instead of by hand). Not limited by AHC. Use it unless the scientist asks for AHC.
  - `ahc`: **AHC mode**. Only the labware AHC's STARlet accepts, no devices, and the protocol is written only when
    AHC's own layout loader would load its deck. Use it when the scientist wants every protocol to meet AHC's
    constraints from the start.
  - `lab`: the lab's own VENUS labware, on the deck that is on its STARlet.
- When the scientist is ready to move a PreCheck-alone protocol to AHC's simulator: `precheck --to-ahc <files.ir>
  --yes`. It revises the protocol onto AHC's labware (device steps become manual steps with the same settings), checks
  it in AHC mode, and saves it as the next version (`_r2`, ...). Show what changed (the output lists it).

To see the same results in the web pages, run `precheck --ui` in the task folder (the Runs page lists every check).

The output ends with the result:

- **PASSED: ready (PreCheck alone ...)** or **PASSED: ready for AHC (AHC mode ...)**. The last line names the report:
  `Report (review, suggestions, files): <path>_report.json`. Read that file; it holds everything in step 2.
- **Not written: AHC mode, and AHC would not load this deck.** It passed, but AHC's loader refused the deck with the
  reason it gives. Nothing was written to `healed/`; show the scientist AHC's message.
- **Not written: the plan does not do what the SOP says.** It passed the simulator but lost an SOP volume or number,
  missed one of its expectations (`E1: expected fraction ...`: a well ends with the wrong contents), or undid a
  decision the scientist approved (`... but the scientist approved ...`). Nothing was written to `healed/`; show the
  scientist the listed differences.
- **NOT READY: did not pass the simulator.** Nothing was written to `healed/`. Show the scientist the summary
  (which models were tried, how many rounds, the final failure) and ask what to change. Never edit a protocol file
  by hand to make it pass, and never present a protocol that did not pass as ready.

## Tools: ask before you guess, check before you run

The plugin serves these as MCP tools (the `precheck` server: `mcp__..._precheck__fit_check` and so on). Call them
that way when they are listed. If they are not (the server did not start, or the plugin is used without it), the
same tool runs in the shell: `precheck tool <name> '<JSON arguments>'` (`precheck tool list` shows every tool and its
arguments). Either way the answer is JSON, and protocol and deck paths are relative to the task folder. Use them
instead of reasoning about labware or volumes from memory:

| Question | Tool |
|---|---|
| What is this labware: capacity, how many channels fit, tip volume, how deep a volume stands? | `labware_info` |
| Will this volume, with these channels, go in there? | `fits` |
| What will go wrong in this plan, before simulating it? | `fit_check` |
| Every failure in a plan (not just the first), with diagnostics | `simulate` |
| What was on the deck after step N (volumes and contents by reagent)? | `state_at` |
| Does the plan leave in each well what the experiment needs? | `check_outcomes` |
| Which assay operations exist, and what does one take and guarantee? | `list_operations`, `describe_operation` |
| Turn a plan written as operations into a protocol | `build_from_operations` |
| Which steps and script lines carry out each SOP sentence? | `trace` (`"format": "markdown"` for a table) |
| The scientist's open questions and approved decisions | `signoff_list`, `signoff_from_assumptions`, `signoff_ask`, `signoff_approve`, `signoff_reopen` |
| The AHC calls that run a healed protocol, in order, ending with the final volume check | `ahc_handoff` |

The drafter writes plans as these operations when it can, so a drafted protocol usually carries `operations` and
`expectations` already; the full check (`precheck "<protocol>" --yes`) still runs in the shell, since it takes
minutes.

- **Writing a plan yourself** (an SOP the drafter handles badly, or a part of one): write it as operations
  (`serial_dilution`, `distribute`, `transfer`, `mix`, `wash`, `incubate`, `shake`, `manual`), each tagged with the
  SOP requirement it carries out, and expand it with `build_from_operations`. The operations split volumes into
  trips the tips can take (never scaling them) and add the expectations `check_outcomes` and the gate hold the plan
  to. Then check it: `precheck --protocol <the IR> --heal --yes`.
- **A dilution factor the SOP leaves open** ("1 mL into 10 mL" is 1:11 by total volume, 1:10 by how people often say
  it): never choose silently. Ask with `signoff_ask` (options, and `binds` naming the value it decides, e.g.
  `operations/O1/factor`), and put the scientist's answer in with `signoff_approve`.
- **`signoff_approve` takes the scientist's own words, verbatim.** Never write them yourself and never approve for
  the scientist. Once approved, no repair or revision may change the bound values; only `signoff_reopen`, with the
  scientist's words, releases them.

## 2. Show the scientist what to review

From the report, briefly and in this order:

1. **Result**: passed, the repair rounds and models used, how many steps, and `simulated_on`.
2. **The SOP's requirements** (`fidelity`): a table of `fidelity.requirements` (requirement, how it is done, steps,
   uL per sample, the SOP's sentence), with `fidelity.scope` (what part of the SOP was covered and what was left
   out). Ask the scientist to confirm none is missing: the list was read from their text by a model. Any requirement
   done on the robot in another way than the SOP says (pipette mixing for vortexing), done outside the run, or changed
   at their request (`deviation`) is in `needs_review`, and so is every `fidelity.advisories` entry (a requirement
   with no tagged step, a number not on a device step or instruction, the SOP's order, an untagged addition). These
   did not hold the plan back: go through them with the scientist. An SOP quantity changes only when the scientist asks for it
   with a revision; never propose scaling one yourself.
   For a table that runs from each SOP sentence to the script lines that carry it out, run
   `precheck tool trace '{"protocol": "<files.ir>", "format": "markdown"}'` and show it.
3. **Assumptions** (`review.assumptions`): every one. These are choices the drafter made that the text did not settle
   (number of samples, which container). To make them decisions the scientist signs off, run
   `signoff_from_assumptions` on `<files.ir>` and go through `signoff.open` with them; `signoff.approved` lists what
   they already decided.
   **Outcomes** (`outcomes`): the expectations checked against what each well holds at the end, with any that
   failed or could not be checked.
4. **Design parameters**: a table from `review.wells` (plate, column, final volume, contents with each dilution) and
   one from `review.reagents` (load, drawn, left over, capacity). Mention any `flags`.
5. **Labware and deck** (`review.labware`): what was chosen and where it sits, and anything the operator has to place
   before the run.
6. **Manual steps** (`manual_steps`): the steps the operator does by hand because the robot cannot (centrifuge,
   vortex, incubate off deck), each with its instruction, labware, time and the wells it empties. Ask the scientist
   to check each instruction: the robot waits for it during the run, so it must be exact.
7. **Device steps** (`device_steps`): the steps a device does in the simulation (incubate or shake on a Hamilton
   Heater Shaker), with temperature, speed and time. Say what each stands in for (a hybridization oven, a vortexer).
8. **Suggestions** (`suggestions`): numbered, title then detail. They are improvements, not errors.
9. **AHC** (`ahc`): for PreCheck alone, how many items AHC would not load (`not_on_layout`), which `--to-ahc` changes;
   in AHC mode, AHC's loader's verdict (`loader`); and where AHC's labware model differs from VENUS
   (`differs_from_venus`).
10. **Cost** (`cost_usd`): what the models were paid for this protocol (requirements and drafting, repairs).

To let them watch the assay in PyLabRobot's 3D viewer, run it in the background and give them the address it prints:

```bash
precheck --protocol <files.ir> --visualize
```

## 3. Test it in AHC's simulator

Before the scientist decides, run the accepted protocol on AHC in simulate mode, using the AHC `lab-hardware`
skill. Simulate mode only: never a real robot in this step.

0. A PreCheck-alone protocol (target `plr`) is first moved to AHC: `precheck --to-ahc <files.ir> --yes`, and the
   steps below use that version's files. An AHC-mode protocol goes as it is.
1. Copy `<files.ahc_layout>` into the task folder's `.ahc/layouts/` (the precheck folder has its own `.ahc/`).
2. Set up a simulated STARlet (`configure_devices`, simulation), and have the scientist confirm the configuration.
3. Get the run from `ahc_handoff` on `<files.ir>`: AHC's calls in order, with AHC's arguments (the plan, the layout,
   the deck check, every step, and `volumes_match` with the final volumes PreCheck's protocol leaves). Make those
   calls with AHC's tools, in that order, changing no argument. A `request_manual_step` (and a verify that answers
   pending) is followed by `record_verdict` with the scientist's answer: they approve a manual step once it is done
   (in simulation they confirm they would do it). Report the `volumes_match` verdict: it is AHC's digital twin
   agreeing, or not, with what PreCheck says the run leaves.
4. Report what AHC accepted and what it refused, with AHC's own messages. A refusal is a finding: say so, and do not
   edit the protocol to get past it. Send the refusal back to the scientist as a change to make (step 4).

For an unattended check (no scientist at hand to confirm, e.g. a batch of protocols), the same run can be made with
no model in the loop: `<AHC's python> <precheck root>/pipeline/ahc_replay.py <files.ir> --task <task folder>` replays
every step through AHC's tools and records the person's verdicts as "no person". Say that it was unattended.

## 4. Ask for improvements, and revise

Ask whether they want anything changed. For a change in their words, or a suggestion they pick (use its `request`
text):

```bash
precheck --revise <files.ir> "<the change>" --yes
```

This saves the next version (`_r2`, `_r3`, ...) after the same check and repair, with its own report. Show what
changed, and repeat from step 2 (and step 3 when the change is to be tested) until the scientist accepts it.

## 5. Hand off

Tell the scientist the two ways to run the accepted protocol, and let them choose:

- **precheck alone**: `python <files.script> --backend chatterbox` rehearses it; `python demo/server.py` in the
  precheck folder, then the Execute page, walks through the deck checklist and runs it on the STARlet. A protocol
  with manual steps cannot run from the Execute page (it cannot pause for the operator): `python <files.script>
  --backend star` asks at the terminal before each one, or run it with AHC.
- **With AHC** (optional: a supervised run with error recovery and an on-site deck check): copy `<files.ahc_layout>`
  into the task folder's `.ahc/layouts/` and follow the AHC `lab-hardware` skill, using the steps in `<files.ir>` as
  the plan.

Do not start a run on a real instrument yourself. That is the scientist's decision, made on site.
