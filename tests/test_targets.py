"""The three targets (pipeline/plr_catalog.py): PreCheck alone with PyLabRobot's labware and devices, AHC mode with
only what AHC accepts, and the lab's own labware.

AHC mode is checked against AHC's own rules: its list, its tracks, and its height rule (a deep plate on a carrier with
high sites stands above the channels' travel height). PreCheck alone may put a plate on a Hamilton Heater Shaker,
and its incubate and shake steps run in the simulator.
"""

import json
import warnings

import pytest

from pipeline import ahc_check, deck_builder, plr_catalog
from pipeline.deck import INSTRUMENT_DECK, build_deck
from pipeline.flow import NotAHCReady, device_steps, finish
from pipeline.self_heal import SelfHealer, heal_with_ladder

warnings.simplefilter("ignore", DeprecationWarning)

TIPS = {"kind": "tip_rack", "tip_volume_ul": 300, "filter": True}
WASTE = {"kind": "waste"}
ALL = list(range(8))


def _ahc_names():
    from pipeline.ahc_export import load_ahc_types
    from pipeline.deck import ROOT
    ahc = load_ahc_types(ROOT)
    return set(ahc["carriers"]), set(ahc["labware"])


def test_precheck_alone_is_the_default_target():
    assert plr_catalog.DEFAULT_TARGET == "plr"
    base = plr_catalog.starting_deck(INSTRUMENT_DECK)
    assert base["catalog"] == "plr" and base["devices"] == ["heater_shaker"] and not base["carriers"]


def test_ahc_mode_builds_only_from_what_ahc_accepts():
    carriers, labware = _ahc_names()
    base = plr_catalog.starting_deck(INSTRUMENT_DECK, "ahc")
    assert base["catalog"] == "ahc" and "devices" not in base
    needs = {"tips": TIPS, "diluent": {"kind": "reservoir", "min_capacity_ul": 40000},
             "lysate": {"kind": "plate", "wells": 96, "min_capacity_ul": 1500}, "waste": WASTE}
    resolution = deck_builder.resolve(needs, base)
    assert resolution.ok, resolution.unresolved
    config = resolution.deck_config
    assert {c["venus_type"] for c in config["carriers"]} <= carriers
    assert {s["venus_type"] for lid, s in config["labware"].items() if s["kind"] != "trash"} <= labware
    build_deck(config)


def test_ahc_mode_never_puts_a_deep_plate_where_it_stands_too_high():
    base = plr_catalog.starting_deck(INSTRUMENT_DECK, "ahc")
    needs = {"tips": TIPS, "deep": {"kind": "plate", "wells": 96, "min_capacity_ul": 1500}, "waste": WASTE}
    config = deck_builder.resolve(needs, base).deck_config
    spec = config["labware"]["deep"]
    carrier = next(c for c in config["carriers"] if c["name"] == spec["carrier"])
    assert carrier["venus_type"] != "PLT_CAR_L5MD_A00"  # AHC refuses it there: 254 mm, above 245
    assert plr_catalog._too_tall("PLT_CAR_L5MD_A00", 0, "cor_96_wellplate_2mL_Vb")
    assert not plr_catalog._too_tall(carrier["factory"], spec["slot"], spec["factory"])


def test_precheck_alone_keeps_everything_below_the_channels_travel_height():
    """The STAR's channels travel at the deck's safe height: PreCheck alone never places labware above it either
    (PyLabRobot only warns)."""
    base = plr_catalog.starting_deck(INSTRUMENT_DECK, "plr")
    needs = {"tips": TIPS, "deep": {"kind": "plate", "wells": 96, "min_capacity_ul": 1500},
             "lysis": {"kind": "plate", "wells": 96, "min_capacity_ul": 1000, "on": "heater_shaker"},
             "culture": {"kind": "tube", "min_capacity_ul": 10000}, "waste": WASTE}
    resolution = deck_builder.resolve(needs, base)
    assert resolution.ok, resolution.unresolved
    deck, res = build_deck(resolution.deck_config)
    for lid in ("deep", "lysis", "culture"):
        assert res[lid].get_location_wrt(deck, z="top").z <= deck.safe_deck_height, lid


def test_precheck_alone_offers_only_labware_pyLabRobot_can_pipette_into():
    """PyLabRobot's STAR model places a tip from a cavity's floor: labware with no floor thickness cannot be pipetted
    in the simulator, so it is not offered (a draft that chose it could never pass)."""
    import pylabrobot.resources as plr
    names = {e["venus_type"] for e in plr_catalog.catalog()}
    assert "Qiagen_Plate_96_Well" not in names and "DeepWell_96_Well" not in names
    for e in plr_catalog.catalog():
        if e["kind"] in ("plate", "reservoir", "tube_rack"):
            r = getattr(plr, e["factory"])(name="x")
            assert plr_catalog._pipettable(r.get_item("A1") if e["kind"] == "plate" else r), e["venus_type"]


def test_ahc_mode_sends_a_tube_need_back_saying_why():
    base = plr_catalog.starting_deck(INSTRUMENT_DECK, "ahc")
    resolution = deck_builder.resolve({"tips": TIPS, "culture": {"kind": "tube", "min_capacity_ul": 5000},
                                       "waste": WASTE}, base)
    assert "culture" in resolution.unresolved and "AHC mode" in resolution.unresolved["culture"]


def test_ahc_mode_has_its_own_reagent_carrier():
    """RGT_CAR_5R60_A00 is AHC's own definition (PyLabRobot has none): AHC mode places a 60 mL trough on it."""
    base = plr_catalog.starting_deck(INSTRUMENT_DECK, "ahc")
    resolution = deck_builder.resolve({"tips": TIPS, "buffer": {"kind": "reservoir", "min_capacity_ul": 50000},
                                       "waste": WASTE}, base)
    assert resolution.ok, resolution.unresolved
    spec = resolution.deck_config["labware"]["buffer"]
    assert spec["venus_type"] == "hamilton_1_trough_60mL_Vb"
    build_deck(resolution.deck_config, {"buffer": 40000})


def test_a_plate_on_a_device_is_refused_where_there_is_none():
    errors = deck_builder.need_errors({"p": {"kind": "plate", "wells": 96, "on": "heater_shaker"}}, devices=())
    assert errors and "manual step" in errors[0]
    assert not deck_builder.need_errors({"p": {"kind": "plate", "wells": 96, "on": "heater_shaker"}},
                                        devices=("heater_shaker",))


def _heater_shaker_deck():
    base = plr_catalog.starting_deck(INSTRUMENT_DECK, "plr")
    needs = {"tips": TIPS, "buffer": {"kind": "reservoir", "min_capacity_ul": 30000},
             "lysis_plate": {"kind": "plate", "wells": 96, "min_capacity_ul": 1000, "on": "heater_shaker"},
             "waste": WASTE}
    resolution = deck_builder.resolve(needs, base)
    assert resolution.ok, resolution.unresolved
    return resolution


def test_precheck_alone_puts_a_plate_on_a_heater_shaker():
    resolution = _heater_shaker_deck()
    config = resolution.deck_config
    on = config["labware"]["lysis_plate"]["on"]
    assert config["machines"][on]["kind"] == "heater_shaker"
    carrier = next(c for c in config["carriers"] if c["name"] == config["machines"][on]["carrier"])
    assert carrier["factory"] == "MFX_CAR_L4_SHAKER" and carrier["modules"]
    assert resolution.mapping["labware"]["lysis_plate"]["device"]["model"] == "Hamilton Heater Shaker"
    _, res = build_deck(config)
    assert type(res["lysis_plate"].parent).__name__ == "HeaterShaker"


def _incubation(speed=2000):
    return {"protocol_name": "lysis on a heater-shaker", "initial_volumes_ul": {"buffer": 20000},
            "steps": [
                {"step": 1, "action": "tips_on", "labware": "tips", "column": 1, "volume_ul": 0, "channels": ALL},
                {"step": 2, "action": "aspirate", "labware": "buffer", "volume_ul": 180, "channels": ALL},
                {"step": 3, "action": "dispense", "labware": "lysis_plate", "column": 1, "volume_ul": 180, "channels": ALL},
                {"step": 4, "action": "tips_off", "labware": "waste", "volume_ul": 0, "channels": ALL},
                {"step": 5, "action": "shake", "labware": "lysis_plate", "volume_ul": 0, "channels": [0],
                 "speed_rpm": speed, "duration_s": 15, "description": "vortex"},
                {"step": 6, "action": "incubate", "labware": "lysis_plate", "volume_ul": 0, "channels": [0],
                 "temperature_c": 56, "duration_s": 7200, "description": "lyse at 56 C"},
            ]}


def test_device_steps_run_in_the_simulator(tmp_path):
    config = _heater_shaker_deck().deck_config
    gate = SelfHealer(deck_config=config, work_dir=str(tmp_path)).evaluate(_incubation(), 0)
    assert gate.passed, gate.summary
    steps = device_steps(_incubation(), config)
    assert [s["action"] for s in steps] == ["shake", "incubate"] and steps[1]["temperature_c"] == 56
    assert steps[0]["device"] == "Hamilton Heater Shaker"


def test_a_device_refuses_what_the_hardware_would(tmp_path):
    config = _heater_shaker_deck().deck_config
    gate = SelfHealer(deck_config=config, work_dir=str(tmp_path)).evaluate(_incubation(speed=2500), 0)
    assert not gate.passed and "2000" in gate.feedback


def _ahc_protocol():
    base = plr_catalog.starting_deck(INSTRUMENT_DECK, "ahc")
    resolution = deck_builder.resolve({"tips": TIPS, "diluent": {"kind": "reservoir", "min_capacity_ul": 40000},
                                       "plate": {"kind": "plate", "wells": 96, "min_capacity_ul": 200},
                                       "waste": WASTE}, base)
    assert resolution.ok, resolution.unresolved
    protocol = {"protocol_name": "fill a column", "initial_volumes_ul": {"diluent": 20000},
                "steps": [{"step": 1, "action": "tips_on", "labware": "tips", "column": 1, "volume_ul": 0, "channels": ALL},
                          {"step": 2, "action": "aspirate", "labware": "diluent", "volume_ul": 100, "channels": ALL},
                          {"step": 3, "action": "dispense", "labware": "plate", "column": 1, "volume_ul": 100, "channels": ALL},
                          {"step": 4, "action": "tips_off", "labware": "waste", "volume_ul": 0, "channels": ALL}]}
    return protocol, resolution.deck_config


def test_ahc_mode_writes_a_protocol_ahc_would_load(tmp_path, monkeypatch):
    monkeypatch.setattr(ahc_check, "preview", lambda layout, **_: {"ran": True, "ok": True})
    protocol, config = _ahc_protocol()
    report = finish(protocol, config, "fill", [], healed=tmp_path, cost={"drafting": 0.5, "repairs": 0.25})
    assert report["target"] == "ahc" and not report["ahc"]["not_on_layout"] and report["ahc"]["loader"]["ok"]
    assert report["cost_usd"] == {"drafting": 0.5, "repairs": 0.25, "total": 0.75}
    assert (tmp_path / "fill.json").exists()


def test_ahc_mode_writes_nothing_ahc_would_refuse(tmp_path, monkeypatch):
    monkeypatch.setattr(ahc_check, "preview", lambda layout, **_: {"ran": True, "ok": False, "code": "labware_too_high",
                                                                   "message": "too high", "hint": None})
    protocol, config = _ahc_protocol()
    with pytest.raises(NotAHCReady, match="labware_too_high"):
        finish(protocol, config, "refused", [], healed=tmp_path)
    assert not tmp_path.exists() or not any(tmp_path.iterdir())


def test_ahc_mode_writes_nothing_with_an_item_ahc_does_not_list(tmp_path):
    config = {**_heater_shaker_deck().deck_config, "catalog": "ahc"}  # a heater-shaker AHC has no type for
    with pytest.raises(NotAHCReady, match="heater_shaker"):
        finish(_incubation(), config, "refused", [], healed=tmp_path)
    assert not tmp_path.exists() or not any(tmp_path.iterdir())


def test_ahcs_own_loader_refuses_a_deep_plate_on_a_high_carrier():
    if ahc_check.ahc_python() is None:
        pytest.skip("AHC is not installed here")
    layout = {"carriers": [{"name": "plates", "type": "PLT_CAR_L5MD_A00", "track": 5,
                            "sites": {"0": {"name": "p", "type": "cor_96_wellplate_2mL_Vb"}}}]}
    verdict = ahc_check.preview(layout)
    assert verdict["ran"] and not verdict["ok"] and verdict["code"] == "labware_too_high"


def test_moving_to_ahc_revises_onto_the_ahc_deck(tmp_path, monkeypatch):
    from pipeline import paths
    monkeypatch.setattr(paths, "WORK", tmp_path)
    (tmp_path / "decks").mkdir()
    (tmp_path / "decks" / "d.json").write_text(json.dumps(_heater_shaker_deck().deck_config))
    previous = {"deck_config": "decks/d.json"}
    assert plr_catalog.starting_deck(INSTRUMENT_DECK, "plr", previous)["catalog"] == "plr"  # a revision keeps it
    moved = plr_catalog.starting_deck(INSTRUMENT_DECK, "ahc", previous, keep_target=False)
    assert moved["catalog"] == "ahc" and "devices" not in moved


def test_each_repair_model_says_what_it_cost(tmp_path):
    class Paid:
        model, cost_usd = "paid", 0.0

        def propose_edits(self, system, prompt, schema=None):
            self.cost_usd += 0.125
            return {"reasoning": "nothing to change", "edits": []}

    import pipeline.self_heal as sh
    protocol, config = _ahc_protocol()
    protocol["steps"][2]["volume_ul"] = 400  # more than the tips took: fails, and the model is asked
    original = sh.make_backend
    sh.make_backend = lambda healer, model: Paid()
    try:
        _, tiers = heal_with_ladder(protocol, config, str(tmp_path), 1, models=("paid",))
    finally:
        sh.make_backend = original
    asked = len(tiers[0]["rounds"]) - 1
    assert asked >= 1 and tiers[0]["cost_usd"] == pytest.approx(0.125 * asked)


def test_the_ahc_replay_checks_trough_volumes_and_maps_every_step():
    from pipeline import ahc_replay
    protocol = {"initial_volumes_ul": {"diluent": 20000},
                "steps": [{"step": 1, "action": "tips_on", "labware": "tips", "column": 1, "channels": [0]},
                          {"step": 2, "action": "aspirate", "labware": "diluent", "volume_ul": 1000, "channels": [0]},
                          {"step": 3, "action": "dispense", "labware": "tube_1", "volume_ul": 1000, "channels": [0]},
                          {"step": 4, "action": "tips_off", "labware": "waste", "channels": [0]},
                          {"step": 5, "action": "manual", "labware": "tube_1", "instruction": "Vortex tube_1",
                           "duration_min": 1}]}
    kinds = {"tips": "tip_rack", "diluent": "container", "tube_1": "container"}
    assert ahc_replay.expected_volumes(protocol, kinds) == {"tube_1": 1000.0}
    calls = ahc_replay.calls_for(protocol, kinds)
    assert [c[1] for c in calls] == ["pick_up_tips", "aspirate", "dispense", "drop_tips", "request_manual_step"]
    assert calls[0][2]["tips"] == ["tips:A1"] and calls[2][2]["targets"] == ["tube_1"]
    with pytest.raises(ahc_replay.NotForAHC):
        ahc_replay.calls_for({"steps": [{"step": 1, "action": "shake", "labware": "p"}]}, {"p": "plate"})
