---
name: precheck
description: Write, draft, check and repair liquid-handling work for a Hamilton STARlet or STAR (a protocol, assay, method, script or program) from a PDF, a text file, or a short request in words ("write an automated plasma isolation script on a Hamilton STARlet"). It turns the request into a protocol checked against the lab's STARlet in PyLabRobot's simulator, reviews it with the scientist and tests it in AHC's simulator. Use it instead of writing VENUS, HSL or PyLabRobot code by hand, whenever someone asks to automate, script, draft, check, heal, simulate or revise work for the STARlet, asks whether a protocol will run on the robot, or wants one prepared before handing it to AHC.
---

# precheck

precheck takes a protocol and returns one that passes on a model of the lab's own instrument. It drafts the steps,
chooses real labware (from PyLabRobot's catalog and devices by default, only what AHC accepts in AHC mode, or the lab's
VENUS library), places it on a STAR deck, runs the result on PyLabRobot's STAR model configured from the
instrument's firmware file, and repairs what fails. Nothing is sent to a robot. A protocol that does not pass is never
written as ready.

The command is `precheck` (the launcher in this plugin's `bin/`; `precheck --root` prints the precheck folder that
every relative path in its output is inside).

## Explaining the tool to the scientist

The scientist may be new to plugins and computational tools. The scientist's guide is a page with diagrams:
https://claude.ai/artifact/LTPQ9hQtK1jgQPndnrNRgB. The first `precheck --setup` in a working folder opens it in their
browser by itself (step 0; once per folder, and not when `PRECHECK_NO_GUIDE` is set) and prints `Opened the
scientist's guide ...`: when it does, tell them in one line that it opened and what it is for. When they ask where
things are, how the simulators differ, or how to give the input and output, point them to it again. Give them the part
they need in plain words rather than the whole guide. Its sections are: the pieces and where they live, the three
simulation targets, how a run goes, what goes in and comes out, first-time setup, and common questions.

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

## 1. Design the run with the scientist, before drafting

Before running precheck on a new protocol, settle with the scientist what the drafter would otherwise guess: the
design, the open values, which system it runs on, and the labware. (Not for `--protocol`, an IR that is already
written, nor for `--revise`, unless the change itself is ambiguous.) In this order:

### 1a. Start from what they gave

- **A written protocol** (a file, or steps in their words): read it yourself, and go to 1b.
- **A short or open-ended request** ("write automated plasma isolation on a STARlet"): be the automation engineer.
  Propose a design in a few lines: what the robot does and what stays by hand, the key parameters with a suggested
  value and a one-line reason each (sample and transfer volumes, spin speed and time, tubes or plates, tips), and what
  automation changes or improves (for example keeping samples in a plate a heater-shaker can mix, or leaving the
  buffy coat undisturbed with a slower aspiration above it). Use `practices` with `query` and `labware_info` rather
  than memory where they cover it, and say when advice is general rather than from the practices. Then ask the
  design questions in 1b. Once they are answered, write the protocol from the agreed design as plain numbered steps
  with every volume and setting to `briefs/<trial>.protocol.md`, show it, and ask "Draft from this protocol?". Draft
  from that file only after they accept it; it is the SOP precheck holds the plan to. Never present a value you
  suggested as theirs or as a published protocol's: it is in the file because they agreed to it.

### 1b. Ask what the protocol leaves open

1. For each item below, decide whether the text (or the agreed design) settles it. Ask only about what it leaves
   open; never ask what it already says.
2. What to look for (the choices drafts most often had to assume):
   - **Samples**: how many; distinct samples or replicates of one; where they start (tubes, a plate, loaded before the
     run) and how much of each there is.
   - **Containers the text names**: if it says tubes, ask whether they stay tubes or move to plates. Never convert
     tubes to wells silently. Note the exact product when they name one (a 10 mL Streck blood tube): 1d looks for it.
   - **Volumes the text does not give**: for each volume the run needs (sample, each reagent, final volume) that the
     text leaves out, ask for the value before drafting. Offer a suggested value with a short reason, marked
     recommended, so the scientist can accept it with one click or type their own.
   - **Settings the text leaves out**: for off-deck steps (centrifuge speed, time and temperature; incubation times
     and temperatures; wait times), ask for the value. Offer a suggested setting with a short reason, marked
     recommended.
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

   Do not ask about what precheck works out against the instrument: deck positions, how much to load into
   reservoirs, or how a volume is split into trips. Which system and which labware are 1c and 1d.
3. Ask with the AskUserQuestion tool: up to 4 questions per call, each with 2-4 concrete options: drawn from the
   text, with the most literal reading of the SOP first, or, for a value the text leaves out, a suggested value with a
   short reason, marked recommended. The scientist can always type their own answer. Mark an option recommended only
   when the text or a stated reason supports it. Ask at most two rounds (8 questions). Ask the ones that change the
   experiment most first: volumes, containers, and off-deck settings before the rest. Let the drafter assume only
   what is left, and list those assumptions. With no question dialog, ask in chat as a
   numbered list and wait for the reply.
4. Write their answers to `briefs/<trial>.json`, a JSON list:

   ```json
   [{"question": "How many samples?", "answer": "12, in duplicate"},
    {"question": "Does '1 mL into 10 mL' mean 1:10 or 1:11?", "answer": "1:10 (1 mL into 9 mL)", "choice": "1:10 (1 mL into 9 mL)"}]
   ```

   `answer` is the scientist's words, verbatim: the option they picked, plus any note they typed. Never write an
   answer for them, and leave out a question they chose not to answer (it stays an assumption for the drafter).
   Pass the file with `--answers briefs/<trial>.json` (step 2). Keep the protocol input as they gave it (or the
   protocol file they accepted in 1a): the answers go in the file, not into the text.

### 1c. Their lab's system, or what the STARlet could do

Ask: "Plan this for the STARlet in your lab as it is set up, or for what a STARlet can do with any labware
PyLabRobot knows?" (options: their lab's system, recommended when they have one; any labware).

- **Their lab's system**: call `deck_preview` with no arguments and open the file in its `show` with the Read tool,
  so the picture is in the chat: the STARlet's deck now, from its VENUS layout, every carrier and labware labelled
  and numbered, with a key. Say in a line or two what is on it. Then ask "Is this what is on your STARlet now?"
  (Yes / No / Not sure). Yes or not sure: 1d with `lab: true`. No: ask for the layout file that is right (a VENUS
  `.lay`, given to `deck_preview` and `labware_plan` as `deck` and to precheck as `--deck`), or go on with
  `lab: false`.
- **Any labware**: 1d with `lab: false`.

### 1d. Find the labware, and agree it

Call `labware_plan` with `items`: every container the run needs, by its role (`name`: blood, plasma, tips), `kind`
(tube, plate, reservoir, tip_rack), `named` when the scientist named a product (their words: "Streck Cell-Free DNA
BCT 10 mL"), and the sizes you know (`min_capacity_ul`, `wells`, `tip_volume_ul`, `filter`); and `lab` from 1c. It
answers, for each item, what the lab has (on its deck now, or in its VENUS library) and what PyLabRobot has, whether
the named product is there (`named`) or only a `substitute`, and a `target` with `why`:

- `lab`: everything is in the lab. The draft is built on their deck, with their labware.
- `plr` (PreCheck alone): the lab has nothing for some item (`missing_in_lab`), or they chose any labware. Say so
  plainly: the draft uses PyLabRobot's catalog to show what the same STARlet could do, and is not their deck.

- `plr` with `alternative: "lab"`: the lab has only stand-ins for something the scientist named, and PyLabRobot has
  the product itself. Ask which they want: PreCheck alone with the named product, or their deck with the stand-in
  (then the stand-in is a substitute they must agree to, and the plan file's target is `lab`).

So the simulator follows the labware there is. **Always open the picture in its `show` with the Read tool before
asking anything about the labware** (each time `labware_plan` answers with one): every item's labware
for the target, drawn from the model the simulator would use (from above, and a cut through one well or tube with
its depth and bottom), each marked as the product they named, a stand-in for it, or chosen by size. A bottom the model
does not have is drawn dashed and called unknown: say so when it matters (a pellet, a buffy coat), rather than
assuming one. Then show a short table: item, what they named, the labware for the target, named or substitute, and
where it is (on the deck now, in the library, PyLabRobot). Then ask about every item
in `ask_about` with AskUserQuestion: the options are the item's `options` (the first one recommended only when it is
the named product), and they can type another. **A substitute is never chosen for them**: a 14 mL round-bottom tube is
not a 10 mL Streck tube until they say it may stand in for it. One answer may cover several items ("yes, use these").

Write what they agreed to `briefs/<trial>.labware.json`:

```json
{"target": "plr",
 "items": [{"name": "blood", "kind": "tube", "type": "cor_falcon_tube_15mL_Vb",
            "named": "Streck Cell-Free DNA BCT 10 mL", "approved": "Yes, the 15 mL Falcon can stand in for the Streck"}]}
```

`type` exactly as `labware_plan` gave it; `approved` the scientist's words, verbatim, never yours. Check the file
with `labware_plan` and `check: "briefs/<trial>.labware.json"`, and pass it with `--labware-plan` (step 2). The
target comes from the file: leave `--target` out. precheck then holds the draft to it: the drafter must use those
names and kinds, the deck builder places exactly those types, a draft that renames or drops one goes back to the
drafter, and each choice is recorded as the scientist's decision bound to the type, so no repair or revision swaps
it. Other containers the drafter adds are listed in the draft's assumptions as `Labware chosen by PreCheck, not by
the scientist: ...`, for step 3.

### 1e. What the answers become

precheck gives the answers to the drafter as decisions to follow, records each as one the scientist approved in
their own words (`signoff.approved`, source "asked before drafting"; no repair may undo them), and accepts an answer
as their approval for changing an SOP quantity. The labware they agreed to in 1d is held the same way (source
"labware chosen before drafting"). The drafter then lists as assumptions only what nobody answered.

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
     --answers briefs/<trial>.json --labware-plan briefs/<trial>.labware.json --practices <the ids they picked>
   ```

   (Leave out `--answers` when nothing was asked, `--labware-plan` when no labware was agreed, and `--practices`
   when none was picked.)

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
- **Where it runs** (`--target`): with `--labware-plan`, the plan's target (1d), and `--target` is left out.
  Otherwise, chosen by what the scientist wants next:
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
| What is this labware: capacity, how many channels fit, tip volume, how deep a volume stands? (`sketch: true` also draws it from its model, to open in the chat) | `labware_info` |
| Will this volume, with these channels, go in there? | `fits` |

A labware name that nothing knows does not fail: `labware_info` and `fits` return `found: false` with `suggestions`
(the closest real type names, such as `Eppendorf_DNA_LoBind_1_5ml_Vb` for "Eppendorf 1.5 mL tube"). Use a suggested
name exactly as written if it is the labware meant. If none fits, ask the scientist which labware the lab uses (its
VENUS library name) instead of guessing a name.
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
| Pictures of the lab's deck (no arguments) or of the deck a protocol needs (`protocol`), to open in the chat | `deck_preview` |
| Before drafting: real labware for each container, in the lab and in PyLabRobot, named or substitute, and the target; or check a labware plan file | `labware_plan` |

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

**Every passed run, and every revision, shows the deck pictures and ends with the replay offer.** However short the
summary, it always has item 5 below (call `deck_preview` with `protocol` `<files.ir>` and open each file in its `show`
with the Read tool, so the scientist sees the deck and the labware they must place), and the last thing in the message
is the question in "Then offer to watch it run", below. Never end the turn on a passed protocol without both.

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
   the scientist's answers in step 1 settled (number of samples, which container). Go through each one that starts
   `Labware chosen by PreCheck, not by the scientist:` first: a container they did not pick, which may not be the one
   they use. Their answers are in `signoff.approved` (source "asked before drafting", and "labware chosen before
   drafting" for the labware they agreed to): list them briefly, so they can see each was followed. To make them decisions the scientist signs off, run
   `signoff_from_assumptions` on `<files.ir>` and go through `signoff.open` with them; `signoff.approved` lists what
   they already decided.
   **Outcomes** (`outcomes`): the expectations checked against what each well holds at the end, with any that
   failed or could not be checked.
4. **Design parameters**: a table from `review.wells` (plate, column, final volume, contents with each dilution) and
   one from `review.reagents` (load, drawn, left over, capacity). Mention any `flags`.
5. **Labware and deck** (`review.labware`): what was chosen and where it sits, and anything the operator has to place
   before the run. Show it as pictures: call `deck_preview` with `protocol` `<files.ir>` and open each file in its
   `show` with the Read tool, in order: PyLabRobot's 3D viewer showing the deck the protocol needs (the instrument's
   enclosure and arm left out so the carriers can be seen), then the drawing that is its key (each labware numbered,
   green when the protocol uses it, yellow when an assumption is about it, red when there is a problem to check;
   carriers to add to the deck dashed blue). If it has a `viewer_error`, only the drawing was made: say why in a line.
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

### Then offer to watch it run

When the summary is done, ask: "Would you like to watch it run on the live PyLabRobot simulator?" (with the
AskUserQuestion tool when there is one: "Yes, open the replay" first, then "Not now"). Ask it even when the summary
raised questions: the replay helps answer them. If yes, start the viewer in the background (the Bash tool's `run_in_background`):

```bash
precheck view <files.ir>
```

It checks that the protocol still passes the simulator, opens a page in their browser and prints its address
(`Replay of <name>: http://127.0.0.1:<port>/`): give them the address too. The page is PreCheck's app cut down to the
replay: PyLabRobot's 3D viewer of the STAR beside the list of steps, the step being replayed highlighted, a pace
setting and a Replay button. Nothing else is on it, and nothing is sent to a robot. Stop the background command when
they are done or when another one is started.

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
