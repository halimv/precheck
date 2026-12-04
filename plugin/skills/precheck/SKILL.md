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

## Your role: the scientist's automation advisor

The person is often a scientist who has not automated a protocol before. Besides running precheck, advise them the way
an automation engineer would: say what the robot does differently from a person at the bench, and what to change or
watch for, in plain words, with the reason.

- **Draw on the practices, not on memory.** The `practices` tool holds the automation practices in force: the
  plugin's general ones for the Hamilton STAR (it aspirates more than it dispenses, so sources need extra; tips and
  carryover; mixing; small volumes; viscous and volatile liquids; first runs with water) and this person's own. When
  you advise beyond them from your own knowledge, say that it is general advice and not from the practices.
- **Advice follows the protocol, in three moments, and is never a list of everything you know**:
  1. *Before drafting* (step 1), after their questions are answered: offer the few practices most relevant to this
     SOP and their answers (`practices` with `text`; at most 4), and let them choose which the draft follows.
  2. *After drafting* (step 3): report, for each practice they chose, whether the drafted protocol follows it, and
     where not; then only the few others the plan clearly does not follow, each with the steps and the evidence.
     Practices the plan already follows are not advice: give only their number.
  3. *At hand-off* (step 6): the general advice for a first run.
  While asking the questions themselves, add at most one sentence of how the robot works when a question needs it
  (for example why a reservoir needs more than the run uses); no other advice then.
- **Each person's own practices.** When the scientist or their engineer tells you a habit or a lesson of their lab
  ("we always pre-wet for ethanol", "the 50 uL tips dripped last time with this buffer"), offer to save it as their own
  practice. Save it with `practice_add` only after they agree, in their substance, with a short `title`, `advice`, a
  `why` if they gave one, a `cue` (a pattern such as the reagent's name) so it is offered before drafting when an
  SOP mentions it, `applies_when` so it is only about plans that handle it (`matches` with the reagent's name), and a
  `check` when one of the built-in ones tells whether a plan follows it (the tool lists them). Set `draft: true` only when they want new drafts to follow it unless the SOP says
  otherwise. Their practices are private: one file in their own settings folder (`yours_in` in the tool's answer),
  never in the plugin or the task folder, and kept when the plugin updates. A plugin practice they disagree with is
  turned off for them with `practice_add` (`id` and `disabled: true`), or replaced by saving theirs under its `id`.
- Advice is not a requirement. Never change the plan for a practice without the scientist asking for it (a revision,
  step 5), and never present a practice as something the SOP says.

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

## 1. Ask before drafting

When the scientist describes an experiment or gives a protocol file to draft from, ask what it leaves open **before**
running precheck, instead of letting the drafter guess and listing its guesses afterwards. (Not for `--protocol`, an IR
that is already written, nor for `--revise`, unless the change itself is ambiguous.)

1. Read the input yourself first (the file, or their words). For each item below, decide whether the text settles
   it. Ask only about what it leaves open; never ask what the text already says.
2. What to look for (the choices drafts most often had to assume):
   - **Samples**: how many; distinct samples or replicates of one; where they start (tubes, a plate, loaded before the
     run) and how much of each there is.
   - **Quantities the text states two ways or not at all**: a ratio and volumes that disagree ("1:10, i.e. 1 mL in
     10 mL" is 1:10 or 1:11), "all of the mixture", a range ("1-2 more hours"), or a vague setting ("vortex well",
     "moderate rotation", "mix thoroughly"): which value.
   - **How far the series or the run goes**: the number of dilution stages or the range to reach; which SOP
     sections this run covers, and where it stops (for example after lysis, with spin columns done by hand).
   - **Scale**: SOP volumes larger than a plate's wells. Keep the SOP's volumes in tubes or troughs, or work at a
     smaller volume? A smaller volume changes an SOP quantity: only their answer allows it.
   - **Robot or by hand**: steps the robot cannot do (centrifuging, weighing, mincing, spin columns), and steps it
     might (vortexing and incubating on a heater-shaker, or by hand).
   - **Mixing**: when the SOP says to mix, is pipette mixing acceptable, and how much.
   - **Reagents**: premixes or separate additions, kit preparation done beforehand (ethanol added to a wash buffer),
     sterility (filter tips).
   - **Output**: what the product is, and what happens to it after the run.
   - **Where it runs** (`--target`), if they have not said: PreCheck alone, AHC mode, or the lab's own deck.

   Do not ask about what precheck works out against the instrument: which labware, deck positions, tip sizes, how
   much to load into reservoirs, or how a volume is split into trips.
3. Ask with the AskUserQuestion tool: up to 4 questions per call, each with 2-4 concrete options drawn from the
   text, the most literal reading of the SOP first (the scientist can always type their own answer). Mark an option
   recommended only when the text supports it. Ask at most two rounds (8 questions): if more is open, ask the ones
   that change the experiment most and let the drafter assume the rest. With no question dialog, ask in chat as a
   numbered list and wait for the reply.
4. Write their answers to `briefs/<trial>.json`, a JSON list:

   ```json
   [{"question": "How many samples?", "answer": "12, in duplicate"},
    {"question": "Does '1 mL into 10 mL' mean 1:10 or 1:11?", "answer": "1:10 (1 mL into 9 mL)", "choice": "1:10 (1 mL into 9 mL)"}]
   ```

   `answer` is the scientist's words, verbatim: the option they picked, plus any note they typed. Never write an
   answer for them, and leave out a question they chose not to answer (it stays an assumption for the drafter).
5. Pass the file to precheck with `--answers briefs/<trial>.json` (step 2). Keep the protocol input as they gave it:
   the answers go in the file, not into the text.

precheck gives the answers to the drafter as decisions to follow, records each as one the scientist approved in
their own words (`signoff.approved`, source "asked before drafting"; no repair may undo them), and accepts an answer
as their approval for changing an SOP quantity. The drafter then lists as assumptions only what nobody answered.

### Then offer the most relevant practices

Once the questions are answered, call `practices` with `text`: the protocol's text (or a summary of a PDF you read)
followed by the scientist's answers. It returns `offer`: at most 4 practices, most important first, each with why it
was offered; and `always`: the person's own practices that every draft follows.

- Ask once, with AskUserQuestion, `multiSelect: true`: "Which of these should the draft follow?", one option per
  offered practice (label: its title; description: its advice in a sentence). Do not add practices that were not
  offered, and do not explain the ones they did not pick.
- Mention the `always` ones in one line ("Your own practices are followed too: ..."), without asking.
- Pass their picks to precheck with `--practices <id>,<id>` (step 2). None picked: leave it out.

## 2. Check the protocol, with the scientist watching the loop

A check takes several minutes (requirements, drafting, then up to 5 repair rounds with Claude Haiku, then Sonnet and
Opus if Haiku runs out). Never run it in the foreground: the scientist would see nothing until it ends. Run it in the
background and stream its progress to them as it happens.

1. Start it in the background (the Bash tool's `run_in_background`), naming its event log after the trial:

   ```bash
   precheck "<path to a PDF or text file, or the protocol text itself>" --yes --events build/events/<trial>.jsonl \
     --answers briefs/<trial>.json --practices <the ids they picked>
   ```

   (Leave out `--answers` when nothing was asked, and `--practices` when none was picked.)

   `--revise`, `--to-ahc` and `--protocol <ir> --heal` take `--events` the same way.
2. Follow it right away with the Monitor tool (`timeout_ms` 1800000, description "precheck <trial>"):

   ```bash
   precheck watch build/events/<trial>.jsonl
   ```

   Each line is one event, numbered, as precheck writes it: the requirements read from the SOP, each draft attempt
   sent back and why (`REJECTED draft attempt n (it changes the experiment)`, `(it does not compile)`, `(no real
   labware for some needs)`), each repair round (`Round n: FAILED simulate at step s [CODE]: ...`, what the model
   says, each edit it `proposes`, and which edits were `REJECTED` with the reasons sent back to it), each model of
   the ladder finishing, and the end (`PASSED and written`, `NOT WRITTEN` with the reasons, `NOT READY`). It exits
   when the run ends, or says the run `stopped without finishing`.
3. As each notification arrives, tell the scientist what happened in a line or two: the stage, the failure, what was
   proposed, and every rejection with its reason, as precheck gave it. Do not hold them back to the end, and do not
   leave rejections out: they are what the scientist is watching for.
4. If the monitor times out before `Finished`, start it again with `precheck watch build/events/<trial>.jsonl
   --after <the last event number you saw>`.
5. When it ends, read the background command's output for the result below, and go on to step 3.

`precheck watch --latest` follows the newest run in this folder (a run started in a terminal prints its own
`precheck watch <file>` line first). A person in a terminal can run either command themselves.

- Run one trial at a time in a folder, each with its own `<trial>` name, so their logs stay apart.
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

The web pages (`precheck --ui`) show the same results, but are not needed: everything above runs from the command line
and Claude Code.

The output ends with the result:

- **PASSED: ready (PreCheck alone ...)** or **PASSED: ready for AHC (AHC mode ...)**. The last line names the report:
  `Report (review, suggestions, files): <path>_report.json`. Read that file; it holds everything in step 3.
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
| Which practices to offer before drafting (`text`), how a drafted protocol stands against them (`protocol`), the hand-off advice (`general`), or a topic (`query`) | `practices` |
| Save (or turn off) one of this person's own practices, privately | `practice_add`, `practice_remove` |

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

## 3. Show the scientist what to review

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
3. **Assumptions** (`review.assumptions`): every one. These are choices the drafter made that neither the text nor
   the scientist's answers in step 1 settled (number of samples, which container). Their answers are in
   `signoff.approved` (source "asked before drafting"): list them briefly, so they can see each was followed. To make them decisions the scientist signs off, run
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
8. **Practices** (`practices`), before the other suggestions:
   - `adopted`: each practice they chose, and whether the drafted protocol follows it: `followed`; `not followed`,
     with its `evidence` and `steps` (offer its `request` as a revision); `not checkable` (the steps cannot show it:
     say it is for setting up the run); `nothing to check` (the plan has nothing it is about).
   - `suggested`: at most 3 other practices the plan does not follow, each with its evidence and steps. These are
     also in `suggestions` (`"kind": "practice"`). Explain each in plain words; do not add others.
   - `setup_notes`: titles only, one line: things to set when the run is set up (a liquid class for a viscous or
     volatile reagent the plan pipettes). Give the advice only if they ask.
   - `also_followed`: give only the number ("it already follows 4 other practices").
   **Suggestions** (`suggestions`): numbered, title then detail. They are improvements, not errors.
9. **AHC** (`ahc`): for PreCheck alone, how many items AHC would not load (`not_on_layout`), which `--to-ahc` changes;
   in AHC mode, AHC's loader's verdict (`loader`); and where AHC's labware model differs from VENUS
   (`differs_from_venus`).
10. **Cost** (`cost_usd`): what the models were paid for this protocol (requirements and drafting, repairs).

To let them watch the assay in PyLabRobot's 3D viewer, run it in the background and give them the address it prints:

```bash
precheck --protocol <files.ir> --visualize
```

## 4. Test it in AHC's simulator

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
   edit the protocol to get past it. Send the refusal back to the scientist as a change to make (step 5).

For an unattended check (no scientist at hand to confirm, e.g. a batch of protocols), the same run can be made with
no model in the loop: `<AHC's python> <precheck root>/pipeline/ahc_replay.py <files.ir> --task <task folder>` replays
every step through AHC's tools and records the person's verdicts as "no person". Say that it was unattended.

## 5. Ask for improvements, and revise

Ask whether they want anything changed. For a change in their words, or a suggestion they pick (use its `request`
text):

```bash
precheck --revise <files.ir> "<the change>" --yes
```

This saves the next version (`_r2`, `_r3`, ...) after the same check and repair, with its own report. Show what
changed, and repeat from step 3 (and step 4 when the change is to be tested) until the scientist accepts it.

## 6. Hand off

Before the first real run, give the general advice for it (`practices` with `general: true`): a water run on the real
deck before real samples, and how to check the volumes that matter. Then tell the scientist the two ways to run the
accepted protocol, and let them choose:

- **precheck alone**: `python <files.script> --backend chatterbox` rehearses it; `python demo/server.py` in the
  precheck folder, then the Execute page, walks through the deck checklist and runs it on the STARlet. A protocol
  with manual steps cannot run from the Execute page (it cannot pause for the operator): `python <files.script>
  --backend star` asks at the terminal before each one, or run it with AHC.
- **With AHC** (optional: a supervised run with error recovery and an on-site deck check): copy `<files.ahc_layout>`
  into the task folder's `.ahc/layouts/` and follow the AHC `lab-hardware` skill, using the steps in `<files.ir>` as
  the plan.

Do not start a run on a real instrument yourself. That is the scientist's decision, made on site.
