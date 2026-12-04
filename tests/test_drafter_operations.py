"""The drafter writes plans as operations (pipeline/operations.py): its prompt lists them, an operation call it gets
wrong goes back to it, and a good one is expanded on the resolved deck into steps, operations and expectations."""
import io
import json
import sys

from pipeline import operations, outcomes
from pipeline.deck import INSTRUMENT_DECK, ROOT, load_deck_config
from pipeline.stage0_drafter import build_prompt, structural_errors

NEEDS = {
    "tips": {"kind": "tip_rack", "tip_volume_ul": 300, "filter": True},
    "dilution_plate": {"kind": "plate", "wells": 96, "min_capacity_ul": 150},
    "saline": {"kind": "reservoir", "min_capacity_ul": 6000},
    "culture": {"kind": "reservoir", "min_capacity_ul": 500},
    "waste": {"kind": "waste"},
}
CALL = {"op": "serial_dilution", "sample": "culture", "diluent": "saline", "plate": "dilution_plate",
        "columns": [1, 2, 3, 4, 5, 6], "factor": 10, "well_volume_ul": 100, "sop": "R1"}
PLAN = {"protocol_name": "dilution", "labware": NEEDS, "reagents": {"saline": "saline", "culture": "culture"},
        "initial_volumes_ul": {"saline": 6000, "culture": 400}, "operations": [CALL]}
REQS = {"requirements": [{"id": "R1", "kind": "step", "what": "serially dilute the culture in saline", "values": [],
                          "quote": "Serially dilute the culture 1:10 in saline."}]}


def base():
    return load_deck_config(str(ROOT / INSTRUMENT_DECK))


def test_the_prompt_offers_the_operations_the_deck_can_do():
    deck = base()
    prompt = build_prompt("Serially dilute the culture.", deck)
    assert "# Writing the plan as operations (preferred)" in prompt
    assert "- serial_dilution:" in prompt and "factor (number" in prompt
    if not deck.get("devices") and not deck.get("machines"):
        assert "- incubate:" not in prompt  # no heater-shaker on this deck


def test_operation_calls_are_checked_before_the_deck_is_built():
    assert structural_errors(PLAN) == []
    bad = {**PLAN, "operations": [{**CALL, "plate": "saline"}]}
    assert any("must be a plate" in e for e in structural_errors(bad))
    both = {**PLAN, "steps": [{"action": "tips_off", "labware": "waste"}]}
    assert any("not both" in e for e in structural_errors(both))
    assert any("'op' must be one of" in e for e in structural_errors({**PLAN, "operations": [{"op": "pour"}]}))
    # a list of requirements, as a step may carry (the real drafter wrote this in a verification run)
    assert structural_errors({**PLAN, "operations": [{**CALL, "sop": ["R1", "R2"]}]}) == []
    assert any("a list of them" in e for e in structural_errors({**PLAN, "operations": [{**CALL, "sop": 3}]}))
    # also from the verification runs: a description on any operation, and a manual step names its labware
    assert structural_errors({**PLAN, "operations": [{**CALL, "description": "the series"}]}) == []
    unnamed = {**PLAN, "operations": [CALL, {"op": "manual", "instruction": "Plate each dilution"}]}
    assert any("(manual): 'labware' is required" in e for e in structural_errors(unnamed))


def test_the_drafter_expands_an_operations_plan_and_sends_a_bad_call_back(tmp_path, monkeypatch):
    import pipeline.stage0_drafter as drafter

    wrong = {**PLAN, "operations": [{**CALL, "ratio": 10}]}
    prompts = tmp_path / "prompts.jsonl"
    fake = tmp_path / "claude"
    fake.write_text(f"""#!{sys.executable}
import json, sys
prompt = sys.stdin.read()
open({str(prompts)!r}, "a").write(json.dumps(prompt) + "\\n")
plan = {json.dumps(PLAN)!r} if "could not be used" in prompt else {json.dumps(wrong)!r}
if "list what the experiment requires" in prompt:
    plan = {json.dumps(REQS)!r}
print(json.dumps({{"type": "result", "is_error": False, "result": "```json\\n" + plan + "\\n```", "session_id": "s"}}))
""")
    fake.chmod(0o755)
    monkeypatch.setattr(drafter, "CLAUDE_BIN", str(fake))

    d = drafter.draft("Serially dilute the culture 1:10 in saline.", base(), out=io.StringIO(),
                      drafts_dir=tmp_path / "drafts", decks_dir=tmp_path / "decks", stem="dilution")
    sent = [json.loads(line) for line in prompts.read_text().splitlines()]
    assert len(sent) == 3 and "unknown parameter(s) ['ratio']" in sent[2]
    p = d.protocol
    assert p["operations"][0]["ir_steps"] == [1, len(p["steps"])] and len(p["expectations"]) == 12
    assert all(s.get("sop") == "R1" for s in p["steps"] if s["action"] in ("aspirate", "dispense"))
    deck = load_deck_config(str(d.deck_path))
    assert outcomes.check_outcomes(p, deck, physical=False)["passed"]
    # built again from its own operations (a revision does), it is the same protocol
    again = operations.build({k: v for k, v in p.items() if k != "steps"}, deck)
    assert again["steps"] == p["steps"] and again["expectations"] == p["expectations"]
