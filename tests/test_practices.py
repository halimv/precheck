"""Automation practices (pipeline/practices.py): offered before drafting, followed by the drafter, checked after."""

import json

import pytest

from pipeline import practices


@pytest.fixture(autouse=True)
def own_file(tmp_path, monkeypatch):
    f = tmp_path / "practices.json"
    monkeypatch.setenv("PRECHECK_PRACTICES", str(f))
    return f


def serial(mix=True, fresh_tips=False, culture_ul=2000, **extra):
    """Saline into plate columns 2-3, culture into column 2, then column 2 into column 3, on channel 0."""
    steps = [("tips_on", "tips", None, None),
             ("aspirate", "saline", None, 900), ("dispense", "plate", 2, 900),
             ("aspirate", "saline", None, 900), ("dispense", "plate", 3, 900),
             ("tips_off", "tips", None, None), ("tips_on", "tips", None, None)]
    if mix:  # a culture settles: mix it right before drawing from it
        steps += [("aspirate", "culture", None, 500), ("dispense", "culture", None, 500)]
    steps += [("aspirate", "culture", None, 100), ("dispense", "plate", 2, 100)]
    if mix:
        steps += [("aspirate", "plate", 2, 500), ("dispense", "plate", 2, 500)]
    if fresh_tips:
        steps += [("tips_off", "tips", None, None), ("tips_on", "tips", None, None)]
    steps += [("aspirate", "plate", 2, 100), ("dispense", "plate", 3, 100)]
    return {"protocol_name": "dilution",
            "labware": {"tips": {"kind": "tip_rack", "tip_volume_ul": 1000, "filter": True},
                        "saline": {"kind": "reservoir"}, "culture": {"kind": "reservoir"}, "plate": {"kind": "plate"}},
            "reagents": {"saline": "0.9% saline", "culture": "E. coli culture"},
            "initial_volumes_ul": {"saline": 5000, "culture": culture_ul},
            "steps": [{"step": n, "action": a, "labware": lw, "channels": [0],
                       **({"column": c} if c else {}), **({"volume_ul": v} if v else {})}
                      for n, (a, lw, c, v) in enumerate(steps, 1)], **extra}


def by_id(items):
    return {x["id"]: x for x in items}


def test_the_plugins_practices_load_and_are_valid():
    items = practices.load()
    assert {"hamilton_overaspirates", "tips_and_contamination", "filter_tips", "first_runs"} <= {p["id"] for p in items}
    for p in items:
        practices._validate(p)


def test_before_drafting_only_the_few_most_relevant_are_offered():
    r = practices.relevant("Make a 1:10 serial dilution of the bacterial culture in saline, 1 mL into 9 mL.")
    ids = [o["id"] for o in r["offer"]]
    assert len(ids) == practices.MAX_OFFER and ids[0] == "hamilton_overaspirates"
    assert "serial_dilution_fresh_tips" in ids and "tips_and_contamination" not in ids  # one per check
    assert "filter_tips" in ids  # a culture
    assert "first_runs" not in ids + r["more"]  # hand-off advice is not offered before drafting
    assert "small_volumes" in [o["id"] for o in practices.relevant("Add 2 uL of primer to each well.", limit=10)["offer"]]


def test_a_plan_that_follows_a_practice_is_not_told_to():
    a = practices.assess(serial(mix=True, fresh_tips=True))
    assert a["suggested"] == []
    assert {"hamilton_overaspirates", "tips_and_contamination", "mix_before_transfer", "filter_tips"} <= set(a["also_followed"])


def test_a_plan_that_does_not_gets_the_evidence_and_steps():
    a = by_id(practices.assess(serial(mix=False, fresh_tips=False, culture_ul=120))["suggested"])
    assert a["hamilton_overaspirates"]["steps"] == [8] and "'culture': loaded 120 uL" in a["hamilton_overaspirates"]["evidence"][0]
    tips = a.get("serial_dilution_fresh_tips") or a.get("tips_and_contamination")
    assert tips["steps"] == [10]
    assert "mix_before_transfer" in a and a["mix_before_transfer"]["steps"] == [10]
    assert len(a) <= practices.MAX_OTHER


def test_adopted_practices_are_reported_followed_or_not():
    adopted = practices.adopt(["serial_dilution_fresh_tips", "mix_before_transfer", "viscous_liquids"])
    good = practices.assess(serial(mix=True, fresh_tips=True, practices_adopted=adopted))["adopted"]
    assert [p["status"] for p in good] == ["followed", "followed", "not checkable"]
    bad = serial(mix=True, fresh_tips=False, practices_adopted=adopted)
    rows = by_id(practices.assess(bad)["adopted"])
    assert rows["serial_dilution_fresh_tips"]["status"] == "not followed" and rows["serial_dilution_fresh_tips"]["steps"] == [14]
    hints = practices.as_suggestions(bad)
    assert hints[0]["origin"] == "adopted" and hints[0]["id"] == "practice:serial_dilution_fresh_tips"
    assert not any(h["id"] == "practice:tips_and_contamination" for h in hints)  # the same check, already reported
    assert "In a dilution series, use fresh tips for every transfer" in practices.drafting_text(adopted)


def test_setup_notes_come_from_what_the_plan_pipettes_not_the_sop():
    p = serial(source={"name": "sop", "text": "Wash the bench with ethanol before starting."})
    assert "volatile_liquids" not in by_id(practices.assess(p)["setup_notes"])
    p["reagents"]["saline"] = "70% ethanol"
    assert "volatile_liquids" in by_id(practices.assess(p)["setup_notes"])


def test_a_persons_own_practice_is_private_replaces_and_turns_off(own_file):
    saved = practices.add({"id": "lab_pre_wet", "title": "We pre-wet tips", "advice": "Pre-wet every tip once.",
                           "draft": True})
    assert saved["saved"] == str(own_file) and saved["replaces"] is None
    assert "We pre-wet tips" in practices.drafting_text()
    assert practices.relevant("anything")["always"][0]["id"] == "lab_pre_wet"
    assert practices.add({"id": "mix_before_transfer", "disabled": True})["replaces"] == "the plugin's entry"
    assert "mix_before_transfer" not in by_id(practices.assess(serial(mix=False))["suggested"])
    practices.remove("mix_before_transfer")
    assert json.loads(own_file.read_text())["practices"][0]["id"] == "lab_pre_wet"
    with pytest.raises(practices.PracticeError):
        practices.remove("hamilton_overaspirates")  # the plugin's: turned off, not removed


def test_a_bad_practice_or_id_is_refused():
    for bad in ({"id": "x", "title": "t", "advice": "a", "applies_when": {"colour": "red"}},
                {"id": "Bad Id", "title": "t", "advice": "a"},
                {"id": "y", "title": "t", "advice": "a", "check": "nonexistent"}):
        with pytest.raises(practices.PracticeError):
            practices.add(bad)
    with pytest.raises(practices.PracticeError):
        practices.adopt(["no_such_practice"])


def test_the_tools_offer_and_assess(tmp_path):
    from pipeline import tools
    offer = tools.call("practices", {"text": "serial dilution of a culture"})
    assert offer["offer"] and offer["yours_in"].endswith("practices.json")
    f = tmp_path / "p.json"
    f.write_text(json.dumps(serial(mix=False)))
    a = tools.call("practices", {"protocol": str(f)})
    assert "mix_before_transfer" in by_id(a["suggested"]) and any(h["id"] == "first_runs" for h in a["hand_off"])


def test_going_back_to_a_reagent_after_filling_with_it_is_fine():
    p = {"labware": {"tips": {"kind": "tip_rack"}, "saline": {"kind": "reservoir"}, "tube": {"kind": "tube"}},
         "initial_volumes_ul": {"saline": 5000},
         "steps": [{"step": 1, "action": "tips_on", "labware": "tips", "channels": [0]}]
         + [{"step": n, "action": a, "labware": lw, "volume_ul": 900, "channels": [0]}
            for n, (a, lw) in enumerate([("aspirate", "saline"), ("dispense", "tube")] * 3, 2)]}
    assert practices._tip_reuse(p, practices._kinds(p, None))["followed"]


def test_a_vortex_or_shake_counts_as_mixing():
    p = serial(mix=False, fresh_tips=True)
    p["steps"].insert(11, {"step": 99, "action": "manual", "labware": "plate", "instruction": "Seal and vortex the plate."})
    assert practices._mix_before_transfer(p, practices._kinds(p, None))["followed"]
