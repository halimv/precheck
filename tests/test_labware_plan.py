"""Labware before drafting (pipeline/labware_plan.py): the search says when a named product is there and when only a
substitute is; a plan the scientist agreed to is held, so a draft cannot swap their tube for another; containers
nobody chose are listed for review. Also the labware pictures (problems with the photo rules) and the viewer."""
import io
import json
import sys

import pytest

from pipeline import deck_builder, labware_plan, signoff
from pipeline.deck import INSTRUMENT_DECK, load_deck_config
from pipeline.plr_catalog import starting_deck

STRECK = {"name": "blood", "kind": "tube", "named": "Streck Cell-Free DNA BCT 10 mL"}
FALCON = {"name": "falcon", "kind": "tube", "named": "Falcon 15 mL conical"}


def test_a_named_product_is_found_and_a_missing_one_is_only_a_substitute():
    r = labware_plan.find([STRECK, FALCON, {"name": "tips", "kind": "tip_rack", "tip_volume_ul": 1000}], lab=False)
    blood, falcon, tips = r["items"]
    assert falcon["plr"]["match"] == "named" and falcon["plr"]["choice"]["type"].lower() == "cor_falcon_tube_15ml_vb"
    assert blood["plr"]["match"] == "substitute" and not blood["plr"]["named_found"]
    assert blood["plr"]["choice"]["capacity_ul"] >= 9000  # holds what the named tube holds
    assert r["target"] == "plr" and "lab" not in blood
    # the scientist is asked about the substitute, and about what they named nothing for
    assert "blood" in r["ask_about"] and "tips" in r["ask_about"] and "falcon" not in r["ask_about"]
    assert len({o["type"].lower() for o in falcon["plr"]["options"]}) == len(falcon["plr"]["options"])


def test_the_target_follows_the_labware_the_lab_has():
    r = labware_plan.find([{"name": "tips", "kind": "tip_rack", "tip_volume_ul": 300}], lab=True)
    assert r["target"] == "lab" and r["items"][0]["lab"]["choice"]
    nothing = labware_plan.find([{"name": "huge", "kind": "tube", "min_capacity_ul": 5e6}], lab=True)
    assert nothing["target"] == "plr" and nothing["missing_in_lab"] == ["huge"]
    # the lab has only a stand-in for what the scientist named, and PyLabRobot has it: PreCheck alone, lab as the option
    epp = labware_plan.find([{"name": "plasma", "kind": "tube", "named": "Eppendorf 2 mL"}], lab=True)
    if epp["items"][0]["lab"]["match"] == "substitute":
        assert epp["target"] == "plr" and epp["alternative"] == "lab" and "stand-in" in epp["why"]


def test_a_plan_needs_the_scientists_words_and_real_types(tmp_path):
    good = {"target": "plr", "items": [{"name": "blood", "kind": "tube", "type": "cor_falcon_tube_15mL_Vb",
                                        "named": STRECK["named"], "approved": "Use the 15 mL Falcon for the Streck tubes"}]}
    assert labware_plan.check(good)["items"][0]["capacity_ul"] == 15000
    for broken, why in ((dict(good["items"][0], approved=""), "approved"),
                        (dict(good["items"][0], type="no_such_tube"), "not in the plr catalog"),
                        (dict(good["items"][0], kind="plate"), "not a plate")):
        with pytest.raises(labware_plan.LabwarePlanError, match=why):
            labware_plan.check({"target": "plr", "items": [broken]})


def test_the_deck_builder_places_only_the_chosen_type():
    base = starting_deck(INSTRUMENT_DECK, "plr")
    need = {"kind": "tube", "min_capacity_ul": 9000}
    assert deck_builder.resolve({"blood": need}, base).mapping["labware"]["blood"]["venus_type"].lower() \
        == "cor_falcon_tube_14ml_rb"  # left alone, the smallest tube that holds it
    pinned = deck_builder.resolve({"blood": {**need, "type": "cor_falcon_tube_15mL_Vb"}}, base)
    assert pinned.ok and pinned.mapping["labware"]["blood"]["venus_type"] == "cor_falcon_tube_15mL_Vb"
    small = deck_builder.resolve({"blood": {"kind": "tube", "min_capacity_ul": 9000,
                                            "type": "eppendorf_tube_1500uL_Vb"}}, base)
    assert not small.ok and "keep it" in small.unresolved["blood"] and "not the labware" in small.unresolved["blood"]


PLAN = {"protocol_name": "plasma", "assumptions": [],
        "labware": {"tips": {"kind": "tip_rack", "tip_volume_ul": 1000},
                    "blood": {"kind": "tube", "min_capacity_ul": 9000},
                    "plasma": {"kind": "tube", "min_capacity_ul": 1500}, "waste": {"kind": "waste"}},
        "reagents": {"blood": "whole blood"}, "initial_volumes_ul": {"blood": 9000},
        "steps": [{"action": "tips_on", "labware": "tips", "column": 1, "volume_ul": 0, "channels": [0]},
                  {"action": "aspirate", "labware": "blood", "volume_ul": 900, "channels": [0], "sop": "R1"},
                  {"action": "dispense", "labware": "plasma", "volume_ul": 900, "channels": [0], "sop": "R1"},
                  {"action": "tips_off", "labware": "waste", "volume_ul": 0, "channels": [0]}]}
REQS = {"requirements": [{"id": "R1", "kind": "step", "what": "transfer the plasma", "values": [],
                          "quote": "Transfer the plasma."}]}


def test_the_draft_keeps_the_scientists_tube_and_lists_what_they_did_not_choose(tmp_path, monkeypatch):
    import pipeline.stage0_drafter as drafter

    renamed = {**PLAN, "labware": {**{k: v for k, v in PLAN["labware"].items() if k != "blood"},
                                   "blood_tube": PLAN["labware"]["blood"]},
               "initial_volumes_ul": {"blood_tube": 9000},
               "steps": [dict(s, labware="blood_tube") if s["labware"] == "blood" else s for s in PLAN["steps"]]}
    prompts = tmp_path / "prompts.jsonl"
    fake = tmp_path / "claude"
    fake.write_text(f"""#!{sys.executable}
import json, sys
prompt = sys.stdin.read()
open({str(prompts)!r}, "a").write(json.dumps(prompt) + "\\n")
plan = {json.dumps(PLAN)!r} if "could not be used" in prompt else {json.dumps(renamed)!r}
if "list what the experiment requires" in prompt:
    plan = {json.dumps(REQS)!r}
print(json.dumps({{"type": "result", "is_error": False, "result": "```json\\n" + plan + "\\n```", "session_id": "s"}}))
""")
    fake.chmod(0o755)
    monkeypatch.setattr(drafter, "CLAUDE_BIN", str(fake))
    words = "Yes, use the 15 mL Falcon in place of the Streck tubes"
    chosen = labware_plan.check({"target": "plr", "items": [
        {"name": "blood", "kind": "tube", "type": "cor_falcon_tube_15mL_Vb", "named": STRECK["named"],
         "approved": words}]})

    d = drafter.draft("Transfer the plasma.", starting_deck(INSTRUMENT_DECK, "plr"), out=io.StringIO(),
                      drafts_dir=tmp_path / "drafts", decks_dir=tmp_path / "decks", stem="plasma", labware=chosen)
    sent = [json.loads(line) for line in prompts.read_text().splitlines()]
    assert "# Labware the scientist chose" in sent[1] and "type cor_falcon_tube_15mL_Vb" in sent[1]
    assert len(sent) == 3 and "no labware named 'blood'" in sent[2]  # the renamed tube went back
    p = d.protocol
    assert p["labware"]["blood"]["type"] == "cor_falcon_tube_15mL_Vb"
    assert load_deck_config(str(d.deck_path))["labware"]["blood"]["factory"] == "cor_falcon_tube_15mL_Vb"
    approved = signoff.summary(p)["approved"]
    assert any(a["words"] == words and a["binds"] == ["labware/blood/type"] for a in approved)
    # the plasma tube nobody chose is an assumption to review
    assert [a for a in p["assumptions"] if a.startswith(labware_plan.CHOSEN_PREFIX) and "'plasma'" in a]
    assert not [a for a in p["assumptions"] if "'blood'" in a]
    # and no repair may swap the scientist's tube
    swapped = json.loads(json.dumps(p))
    swapped["labware"]["blood"]["type"] = "cor_falcon_tube_14mL_Rb"
    assert any("labware/blood/type" in e for e in signoff.guard(swapped))


def test_sketches_draw_what_the_model_says_and_never_guess_a_bottom():
    from pipeline import labware_sketch as ls
    # PyLabRobot's 14 mL tube has no bottom shape: drawn dashed and said to be unknown, whatever its name says
    tube = ls.sketch_type("cor_falcon_tube_14mL_Rb", "tube", "plr")
    assert tube["bottom"] is None and "not in the model" in tube["lines"][1] and "bottom?" in tube["svg"]
    assert tube["lines"][0] == "Tube Ø 17 mm, 95 mm tall · 14,000 µL"
    # a plate's bottom type, a trough's, and every well where the model puts it
    plate = ls.sketch_type("Cor_96_wellplate_2mL_Vb", "plate", "plr")
    assert plate["bottom"] == "conical" and "96 wells (8 × 12)" in plate["lines"][0]
    assert plate["svg"].count("<rect") >= 96 + 2
    assert ls.sketch_type("hamilton_1_trough_60mL_Vb", "reservoir", "plr")["bottom"] == "conical"
    tips = ls.sketch_type("hamilton_96_tiprack_1000uL_filter", "tip_rack", "plr")
    assert "96 tips of 1,065 µL, with filter" in tips["lines"][0]


def test_a_bottom_is_read_from_the_volume_curve():
    from types import SimpleNamespace as NS
    from pipeline.labware_sketch import bottom_of
    r, depth = 5.0, 40.0
    def well(volume):
        return NS(get_size_x=lambda: 2 * r, get_size_y=lambda: 2 * r, get_size_z=lambda: depth,
                  compute_volume_from_height=volume, cross_section_type=None, bottom_type=None)
    cone_h = 8.0  # a cone 8 mm high, then the cylinder
    cone = lambda h: 3.14159 * r * r * (h ** 3 / (3 * cone_h ** 2) if h <= cone_h else cone_h / 3 + h - cone_h)
    shape, source, rise = bottom_of(well(cone))
    assert shape == "conical" and source == "the model's volume curve" and abs(rise - cone_h) < 0.01
    sphere = lambda h: 3.14159 * h * h * (3 * r - h) / 3 if h <= r else 3.14159 * (2 / 3 * r ** 3 + r * r * (h - r))
    assert bottom_of(well(sphere))[0] == "round"
    assert bottom_of(well(lambda h: 3.14159 * r * r * h))[0] == "flat"
    def none(h):
        raise NotImplementedError
    assert bottom_of(well(none)) == (None, "not in the model", None)


def test_the_deck_view_carries_sketches_not_photos():
    from pipeline.deck_view import deck_view
    view = deck_view({"steps": []}, load_deck_config(str(__import__("pipeline.deck", fromlist=["ROOT"]).ROOT /
                                                         INSTRUMENT_DECK)))
    carrier = view["carriers"][0]
    assert carrier["sketch"]["svg"].startswith("<svg") and "positions (1 at the back)" in carrier["sketch"]["lines"][0]
    item = carrier["labware"][0]
    assert item["sketch"]["svg"].startswith("<svg") and "image" not in item and "image" not in carrier


def test_the_labware_plan_draws_its_choices_for_the_chat(tmp_path, monkeypatch):
    from pipeline import paths
    monkeypatch.setattr(paths, "BUILD", tmp_path / "build")
    found = labware_plan.find([STRECK, {"name": "tips", "kind": "tip_rack", "tip_volume_ul": 300}], lab=False)
    drawn = labware_plan.sketches(found)
    assert drawn["sketch_svg"].endswith("labware_plan_plr.svg") and drawn["show"]
    svg = (tmp_path / "build" / "previews" / "labware" / "labware_plan_plr.svg").read_text()
    assert "stands in for Streck Cell-Free DNA BCT 10 mL" in svg and "chosen by size" in svg


def test_the_viewer_replays_with_progress_and_nothing_else():
    from pipeline import viewer_app
    source = "async def run_protocol(lh, res):\n    # step 1: tips\n    await tips_on(lh)\n    # step 2: off\n    x()\n"
    out = viewer_app.progress_source(source)
    assert "    # step 1: tips\n    await __progress__(1)\n    await tips_on(lh)" in out
    assert "await __progress__(2)" in out
    protocol = {"steps": [dict(s, step=i) for i, s in enumerate(PLAN["steps"], 1)]}
    app = viewer_app.make_app(protocol, starting_deck(INSTRUMENT_DECK, "plr"), "plasma")
    client = app.test_client()
    assert client.get("/api/protocol").get_json()["steps"][1]["action"] == "aspirate"
    assert client.get("/api/progress").get_json() == {"step": 0, "running": False, "done": False, "error": None}
    routes = {r.rule for r in app.url_map.iter_rules()}
    assert routes == {"/", "/api/protocol", "/api/replay", "/api/progress", "/static/<path:filename>"}
