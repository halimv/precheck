"""PreCheck's tools, for an agent: each a function with a JSON-shaped input and a JSON answer.

    precheck tool list                                   every tool, what it does and what it takes
    precheck tool <name> '{"protocol": "drafts/x.json", ...}'
    precheck tool <name> --args-file args.json

The answer is one JSON object on stdout ({"error": "..."} and exit status 1 when the call fails). PyLabRobot's own
output goes to stderr, so stdout is only the answer.

Protocols and decks are named by path, relative to the working folder (where precheck writes) or to the plugin. A
protocol's deck is the one it names in "deck_config" unless "deck" is given. Tools that change a protocol (the
sign-off tools, build_from_operations) write it back to the file they were given, or to "out".

Each tool's `params` is a JSON schema, so this registry can be served as MCP tools as it stands.
"""

import contextlib
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from pipeline import paths


@dataclass
class Tool:
    name: str
    description: str
    params: Dict[str, Any]  # JSON schema of the arguments
    run: Callable[[Dict[str, Any]], Any]


def _path(name: str) -> Path:
    p = Path(name)
    return p if p.is_absolute() else paths.resolve(name)


def _load_protocol(args: Dict[str, Any]) -> Dict[str, Any]:
    if "protocol" not in args:
        raise ValueError("'protocol' (the path of a protocol IR) is required")
    return json.loads(_path(args["protocol"]).read_text())


def _deck(args: Dict[str, Any], protocol: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    from pipeline.deck import deck_config_for, load_deck_config
    if args.get("deck"):
        return load_deck_config(str(_path(args["deck"])))
    if protocol is not None:
        return deck_config_for(protocol)
    raise ValueError("name a 'deck' (a deck config or .lay) or a 'protocol' whose deck to use")


def _write(args: Dict[str, Any], protocol: Dict[str, Any]) -> str:
    out = Path(args.get("out") or args["protocol"])
    target = out if out.is_absolute() else paths.WORK / out
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(protocol, indent=2))
    return paths.in_work(target)


# --- the tools -------------------------------------------------------------------------------------------------------

def _labware_info(a):
    from pipeline.geometry import labware_info
    protocol = _load_protocol(a) if a.get("protocol") else None
    deck = _deck(a, protocol) if (a.get("deck") or protocol) else None
    info = labware_info(a["labware"], deck)
    if a.get("sketch") and info.get("kind") in ("plate", "tip_rack", "container"):
        from pipeline import labware_sketch
        from pipeline.geometry import _resource
        resource, _ = _resource(a["labware"], deck)
        drawn = labware_sketch.sketch(resource, info["kind"], a["labware"], info.get("source", ""))
        info.update(labware_sketch.write(drawn["svg"], a["labware"], width_px=900))
    return info


def _fits(a):
    from pipeline.geometry import fits
    protocol = _load_protocol(a) if a.get("protocol") else None
    return fits(_deck(a, protocol), a["labware"], float(a["volume_ul"]), int(a.get("channels", 1)),
                a.get("tip_volume_ul"))


def _fit_check(a):
    from pipeline.geometry import fit_check
    p = _load_protocol(a)
    return fit_check(p, _deck(a, p))


def _simulate(a):
    from pipeline.step_sim import simulate
    p = _load_protocol(a)
    return simulate(p, _deck(a, p), keep_going=a.get("keep_going", True), include_steps=a.get("include_steps", False))


def _state_at(a):
    from pipeline.step_sim import state_at
    p = _load_protocol(a)
    return state_at(p, _deck(a, p), int(a["step"]))


def _check_outcomes(a):
    from pipeline.outcomes import check_outcomes
    p = _load_protocol(a)
    return check_outcomes(p, _deck(a, p), expectations=a.get("expectations"), physical=a.get("physical", True),
                          derive=a.get("derive", True))


def _list_operations(a):
    from pipeline.operations import list_operations
    return {"operations": list_operations()}


def _describe_operation(a):
    from pipeline.operations import describe_operation
    return describe_operation(a["op"])


def _build(a):
    from pipeline.operations import build
    plan = a.get("plan")
    if isinstance(plan, str):
        plan_path = plan
        plan = json.loads(_path(plan).read_text())
    else:
        plan_path = None
    if not isinstance(plan, dict):
        raise ValueError("'plan' is a plan written as operations, or the path of one")
    deck = _deck(a, plan)
    protocol = build(plan, deck)
    out = a.get("out") or (str(Path(plan_path).with_name(Path(plan_path).stem + "_ir.json")) if plan_path else None)
    if not out:
        raise ValueError("give 'out': where to write the protocol IR")
    written = _write({"out": out}, protocol)
    return {"written": written, "steps": len(protocol["steps"]),
            "operations": [{"id": o["id"], "op": o["op"], "ir_steps": o["ir_steps"]} for o in protocol["operations"]],
            "expectations": len(protocol["expectations"]),
            "next": f"precheck tool check_outcomes '{{\"protocol\": \"{written}\"}}', then "
                    f"precheck --protocol {written} --heal --yes"}


def _trace(a):
    from pipeline import trace
    p = _load_protocol(a)
    deck = _deck(a, p)
    if a.get("step") is not None:
        return trace.trace_step(p, deck, int(a["step"]))
    if a.get("requirement"):
        return trace.trace_requirement(p, deck, a["requirement"])
    t = trace.trace(p, deck)
    return {"markdown": trace.markdown(t)} if a.get("format") == "markdown" else t


def _ahc_handoff(a):
    """Everything an agent needs to run a protocol through AHC's own MCP tools, in order, with AHC's arguments."""
    import yaml
    from pipeline import ahc_replay as ahc

    path = _path(a["protocol"])
    p = json.loads(path.read_text())
    layout_path = _path(a["layout"]) if a.get("layout") else path.with_name(f"{path.stem}.ahc_layout.yaml")
    if not layout_path.exists():
        raise ValueError(f"no AHC layout at {paths.in_work(layout_path)}: a protocol written to healed/ has one next "
                         "to it (<stem>.ahc_layout.yaml), or name it with 'layout'")
    layout = yaml.safe_load(layout_path.read_text())
    kinds = ahc._kinds(layout)
    calls = ahc.calls_for(p, kinds)  # NotForAHC: a device step; --to-ahc first
    plan, step_of = ahc.plan_for(p)
    expected = ahc.expected_volumes(p, kinds)
    name = ahc.layout_name(path.stem)
    sequence = [
        {"tool": "report_decision", "args": {"decision": f"Run PreCheck's protocol {path.name} in simulation",
                                             "plan": plan, "layout": layout}},
        {"tool": "load_layout", "args": {"plan_step": 1, "layout": layout, "name": name}},
        {"tool": "verify", "args": {"check": "deck_matches_layout", "plan_step": 2}},
    ]
    sequence += [{"ir_step": n, "tool": tool, "args": {**args, "plan_step": step_of[n]}} for n, tool, args in calls]
    if expected:
        sequence.append({"tool": "verify", "args": {"check": "volumes_match", "plan_step": len(plan),
                                                    "expected": expected, "tolerance_ul": 0.5}})
    sequence.append({"tool": "report_decision", "args": {"decision": "PreCheck's protocol finished", "plan_done": True}})
    return {
        "protocol": paths.in_work(path), "layout_file": paths.in_work(layout_path), "layout_name": name,
        "ahc_calls": len(sequence), "manual_steps": sum(t == "request_manual_step" for _, t, _ in calls),
        "expected_wells": len(expected),
        "before": "Set AHC up first as its own instructions say (lab_overview, then configure_devices with a simulated "
                  "hamilton.starlet and confirm_config with the person). Simulation only.",
        "sequence": sequence,
        "rules": ["Call AHC's tools in this order with these arguments; do not change an argument to get past a "
                  "refusal: report AHC's message to the scientist and stop.",
                  "A verify that answers pending (ask_person) and every request_manual_step wait for the person: "
                  "record_verdict with their answer, never your own.",
                  "The last verify (volumes_match) is AHC's digital twin judging the final volumes PreCheck's "
                  "protocol leaves; report its verdict."],
    }


def _signoff_list(a):
    from pipeline import signoff
    return signoff.summary(_load_protocol(a))


def _signoff_from_assumptions(a):
    from pipeline import signoff
    p = signoff.from_assumptions(_load_protocol(a))
    return {"written": _write(a, p), **signoff.summary(p)}


def _signoff_ask(a):
    from pipeline import signoff
    p, iid = signoff.ask(_load_protocol(a), a["question"], a.get("options"), a.get("binds"))
    return {"written": _write(a, p), "id": iid}


def _signoff_approve(a):
    from pipeline import signoff
    p = signoff.approve(_load_protocol(a), a["id"], a["words"], a.get("choice"), a.get("binds"))
    return {"written": _write(a, p), **signoff.summary(p)}


def _signoff_reopen(a):
    from pipeline import signoff
    p = signoff.reopen(_load_protocol(a), a["id"], a["words"])
    return {"written": _write(a, p), **signoff.summary(p)}


def _practices(a):
    from pipeline import practices
    mine = str(practices.personal_file())
    if a.get("text"):  # before drafting: the few to offer
        return {**practices.relevant(a["text"], int(a.get("limit") or practices.MAX_OFFER)), "yours_in": mine}
    if a.get("protocol"):  # after drafting: how the plan stands against them
        p = _load_protocol(a)
        return {**practices.assess(p, _deck(a, p)), "hand_off": practices.general(), "yours_in": mine}
    if a.get("general"):
        return {"practices": practices.general(), "yours_in": mine}
    return {"practices": practices.search(a.get("query")), "yours_in": mine}


def _practice_add(a):
    from pipeline import practices
    return practices.add(a)


def _practice_remove(a):
    from pipeline import practices
    return practices.remove(a["id"])


def _deck_preview(a):
    """Pictures of a deck for the chat (pipeline/deck_preview.py): the lab's deck now, or the deck a protocol needs."""
    from pipeline.deck import INSTRUMENT_DECK, ROOT, load_deck_config
    from pipeline.deck_preview import preview
    from pipeline.plr_catalog import target_of
    view = a.get("view") or "iso"
    if a.get("protocol"):
        path = _path(a["protocol"])
        protocol = _load_protocol(a)
        deck = _deck(a, protocol)
        report_file = path.with_name(path.stem + "_report.json")
        report = json.loads(report_file.read_text()) if report_file.exists() else None
        to_add = [c.get("venus_type") or c.get("factory") for c in deck["carriers"] if c.get("added")]
        target = {"plr": "PreCheck alone", "ahc": "AHC mode", "lab": "the lab's deck"}[target_of(deck)]
        subtitle = (f"{target}; {len(deck['carriers'])} carrier(s)"
                    + (f", {len(to_add)} to add to the deck (dashed blue)" if to_add else "") + ".")
        return preview(deck, protocol, report, name=path.stem, title=f"The deck {path.stem} needs",
                       subtitle=subtitle, viewer=a.get("viewer", True), view=view)
    lay = a.get("deck") or INSTRUMENT_DECK
    deck = load_deck_config(str(_path(lay) if a.get("deck") else ROOT / lay))
    answer = preview(deck, name="lab", title=f"The lab's deck now ({Path(lay).name})",
                     subtitle="The STARlet's deck as its VENUS layout has it.", viewer=bool(a.get("viewer")), view=view)
    answer["note"] = ("A new draft for PreCheck alone (the default) or AHC mode starts from an empty STAR deck and adds the "
                      "carriers it needs; only --target lab drafts on this deck as it is.")
    return answer


def _labware_plan(a):
    """Before drafting: real labware for what the protocol needs, in the lab and in PyLabRobot (pipeline/labware_plan.py)."""
    from pipeline import labware_plan
    from pipeline.deck import INSTRUMENT_DECK
    if a.get("check"):  # the plan the scientist agreed to, as --labware-plan will read it
        return {"ok": True, **labware_plan.load(str(_path(a["check"])))}
    lay = a.get("deck") or INSTRUMENT_DECK
    if a.get("deck"):
        lay = str(_path(lay))
    found = labware_plan.find(a.get("items"), a.get("lab", True), deck_file=lay)
    if a.get("sketches", True):
        found.update(labware_plan.sketches(found))
    return found


def _schema(required: List[str], **props: Dict[str, Any]) -> Dict[str, Any]:
    return {"type": "object", "properties": props, "required": required}


PROTOCOL = {"type": "string", "description": "path of a protocol IR (JSON)"}
DECK = {"type": "string", "description": "path of a deck config or VENUS .lay (default: the protocol's deck)"}
OUT = {"type": "string", "description": "where to write the changed protocol (default: back to 'protocol')"}

TOOLS: Dict[str, Tool] = {t.name: t for t in [
    Tool("labware_info", "What a piece of labware is in the numbers a plan needs: capacity, size, how many channels fit "
         "at once, tip volume, a plate well's usable range, how deep a volume stands. Ask before choosing labware.",
         _schema(["labware"], labware={"type": "string", "description": "a labware ID on the deck, a PyLabRobot "
                                                                         "type name, or a name from the lab's VENUS "
                                                                         "labware library (Car24_Cup17x75)"},
                 protocol=PROTOCOL, deck=DECK,
                 sketch={"type": "boolean", "description": "also draw it from its model (from above, and a cut "
                                                           "through one well or tube with its bottom), as a PNG to "
                                                           "open in the chat ('show')"}), _labware_info),
    Tool("fits", "Will this volume, with these channels, go into this labware (and these tips)?",
         _schema(["labware", "volume_ul"], labware={"type": "string"}, volume_ul={"type": "number"},
                 channels={"type": "integer"}, tip_volume_ul={"type": "number"}, protocol=PROTOCOL, deck=DECK), _fits),
    Tool("fit_check", "Every geometry problem in a plan before it is simulated, each with its step, numbers and a fix: "
         "channels that do not fit, too little liquid loaded, volumes past a tip or a well, liquid too shallow to draw.",
         _schema(["protocol"], protocol=PROTOCOL, deck=DECK), _fit_check),
    Tool("simulate", "Run the plan step by step on the simulated STAR and list every failure (not only the first), "
         "with lab-concept diagnostics, and the deck at the end. include_steps adds what each step left.",
         _schema(["protocol"], protocol=PROTOCOL, deck=DECK, keep_going={"type": "boolean"},
                 include_steps={"type": "boolean"}), _simulate),
    Tool("state_at", "The deck after one step: every container and non-empty well, with volumes and contents by "
         "reagent, and the failures before it. Use it to see why a step failed.",
         _schema(["protocol", "step"], protocol=PROTOCOL, deck=DECK, step={"type": "integer"}), _state_at),
    Tool("check_outcomes", "Does the plan leave on the deck what the experiment needs? Holds the traced contents of "
         "every well to the plan's expectations (from its operations), to ones derived from its SOP additions, and to "
         "any passed in; with physical, also simulates it.",
         _schema(["protocol"], protocol=PROTOCOL, deck=DECK, expectations={"type": "array", "items": {"type": "object"}},
                 physical={"type": "boolean"}, derive={"type": "boolean"}), _check_outcomes),
    Tool("list_operations", "The assay operations a plan can be written in (distribute, transfer, mix, "
         "serial_dilution, wash, incubate, shake, manual).", _schema([]), _list_operations),
    Tool("describe_operation", "One operation's parameters, the invariants it guarantees, and an example call.",
         _schema(["op"], op={"type": "string"}), _describe_operation),
    Tool("build_from_operations", "Expand a plan written as operations into a protocol IR (steps tagged with their "
         "operation and SOP requirement, and the expectations its operations guarantee), and write it.",
         _schema(["plan"], plan={"description": "the plan (an object) or the path of one"}, deck=DECK, out=OUT),
         _build),
    Tool("trace", "The translation, traceable: each SOP requirement with its quote, how it is carried out, its "
         "operations, IR steps and script lines; or one step, or one requirement, with its script.",
         _schema(["protocol"], protocol=PROTOCOL, deck=DECK, step={"type": "integer"}, requirement={"type": "string"},
                 format={"type": "string", "enum": ["json", "markdown"]}), _trace),
    Tool("ahc_handoff", "Run a healed protocol through AHC's own tools: the AHC calls in order (report_decision, "
         "load_layout, the deck check, each step as pick_up_tips / aspirate / dispense / drop_tips / "
         "request_manual_step, then volumes_match against the volumes PreCheck's protocol leaves), with AHC's "
         "arguments. The protocol must be AHC-ready (AHC mode, or moved with --to-ahc).",
         _schema(["protocol"], protocol=PROTOCOL,
                 layout={"type": "string", "description": "the AHC layout (default: <stem>.ahc_layout.yaml next to it)"}),
         _ahc_handoff),
    Tool("signoff_list","The scientist's decisions on this protocol: open questions, approved choices, and any "
         "approved value the protocol no longer keeps.", _schema(["protocol"], protocol=PROTOCOL), _signoff_list),
    Tool("signoff_from_assumptions", "Turn the drafter's assumptions into open sign-off items for the scientist.",
         _schema(["protocol"], protocol=PROTOCOL, out=OUT), _signoff_from_assumptions),
    Tool("signoff_ask", "Add a question for the scientist, with options and the protocol values it decides (binds).",
         _schema(["protocol", "question"], protocol=PROTOCOL, question={"type": "string"},
                 options={"type": "array", "items": {"type": "string"}},
                 binds={"type": "array", "items": {"type": "string"},
                        "description": "paths into the IR, e.g. initial_volumes_ul/culture, operations/O1/factor"},
                 out=OUT), _signoff_ask),
    Tool("signoff_approve", "Record the scientist's answer, in their own words (never write them yourself). From then "
         "on no repair or revision may change the values it binds.",
         _schema(["protocol", "id", "words"], protocol=PROTOCOL, id={"type": "string"},
                 words={"type": "string", "description": "the scientist's words, verbatim"},
                 choice={"type": "string"}, binds={"type": "array", "items": {"type": "string"}}, out=OUT),
         _signoff_approve),
    Tool("signoff_reopen", "The scientist takes an approval back, in their own words.",
         _schema(["protocol", "id", "words"], protocol=PROTOCOL, id={"type": "string"}, words={"type": "string"},
                 out=OUT), _signoff_reopen),
    Tool("practices", "Automation practices for the Hamilton STAR: the plugin's and the person's own. With 'text' (the "
         "SOP and the scientist's answers, before drafting): the few most relevant to offer, most important first. With "
         "'protocol' (a drafted IR): each practice the scientist adopted, followed or not (with evidence and steps), the "
         "few others it does not follow, setup notes, and the hand-off advice. With 'general': the hand-off advice. "
         "With 'query': those on a topic. Advise from this, not from memory.",
         _schema([], text={"type": "string"}, limit={"type": "integer"}, protocol=PROTOCOL, deck=DECK,
                 general={"type": "boolean"}, query={"type": "string"}), _practices),
    Tool("practice_add", "Save an automation practice for this person only (private: their own file, outside the "
         "plugin). Only with their agreement, in the substance they gave. The same id as a plugin practice replaces "
         "it for them; disabled: true turns that one off.",
         _schema(["id"], id={"type": "string", "description": "lowercase_with_underscores"},
                 title={"type": "string"}, advice={"type": "string", "description": "what to do, in plain words"},
                 why={"type": "string"}, request={"type": "string", "description": "the change to a plan, in words, "
                                                                                   "if it is one"},
                 applies_when={"description": "conditions (see the plugin's knowledge/practices.json 'fields'): "
                                              "action, volume_below_ul, volume_above_ul, matches, operation, "
                                              "multi_dispense, device_step, manual_step; a list means any of them"},
                 draft={"type": "boolean", "description": "the drafter follows it unless the SOP says otherwise"},
                 check={"type": "string", "description": "a built-in check that tells whether a plan follows it: "
                                                         "source_margin, tip_reuse, filter_tips, mix_before_transfer, "
                                                         "small_volume_tips, multi_dispense_samples, suspension_mixed, "
                                                         "manual_grouping"},
                 cue={"type": "string", "description": "regular expression: offer it before drafting when the SOP "
                                                       "or answers match"},
                 source={"type": "string"}, disabled={"type": "boolean"}), _practice_add),
    Tool("practice_remove", "Remove one of this person's own practices.",
         _schema(["id"], id={"type": "string"}), _practice_remove),
    Tool("labware_plan", "Before drafting, after the scientist said whether to use their lab's system: real labware for "
         "each container the protocol needs, in the lab (its deck now, then its VENUS library) and in PyLabRobot's "
         "catalog. Says whether the product the scientist named is there ('named') or only a 'substitute', and where to "
         "draft ('target': the lab when every item is there, else PreCheck alone). Ask the scientist about every item in "
         "'ask_about'; never choose a substitute for them. With 'check' (a labware plan file): validates it.",
         _schema([], items={"type": "array", "description": "what the protocol needs: {name (its role, e.g. blood), "
                                                            "kind (tube, plate, reservoir, tip_rack), named (the "
                                                            "product in the scientist's words, e.g. 'Streck Cell-Free "
                                                            "DNA BCT 10 mL'), min_capacity_ul, wells, tip_volume_ul, "
                                                            "filter}",
                                 "items": {"type": "object"}},
                 lab={"type": "boolean", "description": "the scientist wants their lab's system and the deck picture "
                                                        "is right or they do not know (default true); false: "
                                                        "PyLabRobot's catalog only"},
                 deck={"type": "string", "description": "the lab's deck (.lay) if not the instrument's"},
                 check={"type": "string", "description": "path of a labware plan file to validate"},
                 sketches={"type": "boolean", "description": "draw each item's choice on one sheet, from the model the "
                                                             "simulator uses, for the chat ('show'; default true)"}),
         _labware_plan),
    Tool("deck_preview", "Pictures of a deck to show in the chat (open each file in 'show' with the Read tool). With no "
         "'protocol': the lab's deck now (its VENUS layout), drawn from above with every carrier and labware labelled; "
         "show it before a new draft. With 'protocol' (a drafted or healed IR): the deck that protocol needs, as a "
         "picture of PyLabRobot's 3D viewer (headless Chrome) with that drawing as its key, each labware numbered and "
         "coloured by what the protocol does with it; carriers to add are dashed. Without Chrome, only the drawing "
         "('viewer_error' says why). Takes a few seconds.",
         _schema([], protocol=PROTOCOL, deck=DECK,
                 viewer={"type": "boolean", "description": "the 3D viewer's picture too (default: with a protocol)"},
                 view={"type": "string", "enum": ["iso", "top", "front"],
                       "description": "the viewer's angle (default iso: from the front left, above)"}),
         _deck_preview),
]}


def call(name: str, args: Dict[str, Any]) -> Any:
    if name not in TOOLS:
        raise KeyError(f"no tool '{name}'; tools: {', '.join(TOOLS)}")
    missing = [k for k in TOOLS[name].params.get("required", []) if k not in args]
    if missing:
        raise ValueError(f"{name} needs {', '.join(missing)}")
    result = TOOLS[name].run(args)
    if isinstance(result, dict) and result.get("show"):  # pictures are for the scientist: say so first, where it is read
        result = {"next": "Open each file in 'show' with the Read tool now, so the scientist sees the picture in the "
                          "chat, then describe it in a line or two.", **result}
    return result


def main(argv: List[str]) -> int:
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    if argv[0] == "list":
        print(json.dumps([{"name": t.name, "description": t.description, "params": t.params}
                          for t in TOOLS.values()], indent=2))
        return 0
    name, rest = argv[0], argv[1:]
    try:
        if rest[:1] == ["--args-file"] and len(rest) == 2:
            args = json.loads(_path(rest[1]).read_text())
        elif len(rest) == 1:
            args = json.loads(rest[0])
        elif not rest:
            args = {}
        else:
            raise ValueError("give the arguments as one JSON object, or --args-file <file>")
        if not isinstance(args, dict):
            raise ValueError("the arguments must be a JSON object")
        with contextlib.redirect_stdout(sys.stderr):  # PyLabRobot's prints, kept off the answer
            result = call(name, args)
    except Exception as e:  # the answer says what went wrong; the agent reads it
        print(json.dumps({"error": f"{type(e).__name__}: {e}"}))
        return 1
    print(json.dumps(result, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
