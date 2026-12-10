"""The agent-facing tools: step-by-step simulation, geometry before simulation, the operation library, the outcome
check, the SOP-to-script trace, and the scientist's sign-off (pipeline/step_sim.py, geometry.py, operations.py,
outcomes.py, trace.py, signoff.py, tools.py)."""
import copy
import json
from pathlib import Path

import pytest

from pipeline import geometry, operations, outcomes, signoff, step_sim, tools, trace
from pipeline.flow import NotFaithful, finish
from pipeline.self_heal import apply_valid_edits

FIX = Path(__file__).parent / "fixtures"
DECK = json.loads((FIX / "serial_deck.json").read_text())
KINDS = {lid: spec["kind"] for lid, spec in DECK["labware"].items()}
SALINE = "0.9% normal saline (sterile)"
CULTURE = "Bacterial culture at optimum growth (sample to dilute)"


def passing():
    return json.loads((FIX / "serial_passing.json").read_text())


def ops_plan(**over):
    call = {"op": "serial_dilution", "sample": "culture", "diluent": "diluent", "plate": "dilution_plate",
            "columns": [1, 2, 3, 4, 5, 6], "factor": 10, "well_volume_ul": 100}
    call.update(over)
    return {"protocol_name": "serial from operations", "deck_config": "tests/fixtures/serial_deck.json",
            "reagents": {"diluent": "saline", "culture": "culture"},
            "initial_volumes_ul": {"diluent": 6000, "culture": 400}, "operations": [call]}


# --- step-by-step simulation ------------------------------------------------------------------------------------------

def test_simulate_runs_every_step_and_says_what_each_well_holds():
    out = step_sim.simulate(passing(), DECK)
    assert out["status"] == "PASSED" and out["steps_run"] == 50 and out["violations"] == []
    a2 = out["steps"][20]["touched"][0]  # step 21: 10 uL from column 1 into column 2
    assert a2["where"] == "dilution_plate:A2" and a2["ul"] == 100.0
    assert a2["contents"] == {SALINE: 99.0, CULTURE: 1.0}
    assert out["final_state"]["containers"]["culture"]["ul"] == 320.0


def test_simulate_finds_the_same_failure_as_the_gate_and_carries_on():
    failing = json.loads((FIX / "serial_piston_failing.json").read_text())
    out = step_sim.simulate(failing, DECK)
    assert out["status"] == "FAILED"
    assert out["violations"][0]["step"] == 11 and out["violations"][0]["error_code"] == "PISTON_TRAVEL"
    assert out["steps_run"] == len(failing["steps"])  # it went on past the failure
    assert all(v.get("after_earlier_failure") for v in out["violations"][1:])


def test_state_at_is_the_deck_after_that_step():
    s = step_sim.state_at(passing(), DECK, 3)
    assert s["this_step"]["action"] == "dispense"
    assert s["state"]["wells"]["dilution_plate:A1"] == {"ul": 90.0, "contents": {SALINE: 90.0}}
    assert "dilution_plate:A2" not in s["state"]["wells"]
    with pytest.raises(ValueError, match="not in the protocol"):
        step_sim.state_at(passing(), DECK, 999)


# --- geometry ---------------------------------------------------------------------------------------------------------

def test_labware_info_gives_the_numbers_a_plan_needs():
    plate = geometry.labware_info("dilution_plate", DECK)
    assert plate["kind"] == "plate" and plate["well_capacity_ul"] == 289.7 and plate["usable_ul"]["min"] == 30
    tips = geometry.labware_info("tips", DECK)
    assert tips["tip_max_volume_ul"] == 360.0 and tips["filter"] is True
    trough = geometry.labware_info("diluent", DECK)
    assert trough["channels_fit"] == 8 and trough["volume_for_min_depth_ul"] > 0
    with pytest.raises(KeyError):
        geometry.labware_info("no_such_labware", DECK)


def test_labware_info_reads_a_name_from_the_labs_venus_library():
    rack = geometry.labware_info("Car24_Cup17x75")  # a VENUS tube rack, in neither PyLabRobot nor AHC
    assert rack["kind"] == "plate" and rack["wells"] == 24 and 11000 < rack["well_capacity_ul"] < 11300
    assert rack["source"].startswith("VENUS ML_STAR/Car24_Cup17x75.rck")
    assert geometry.labware_info("ml_star/car24_cup17x75.rck")["wells"] == 24


def test_fits_says_eight_channels_do_not_go_into_a_tube():
    tube = geometry.fits(DECK, "eppendorf_tube_1500uL_Vb", 100, channels=8)
    assert not tube["ok"] and any("only 1 channel" in p for p in tube["problems"])
    assert geometry.fits(DECK, "dilution_plate", 200, channels=8)["ok"]
    assert not geometry.fits(DECK, "dilution_plate", 300, channels=8)["ok"]


def test_fit_check_finds_too_little_liquid_before_any_simulation():
    p = passing()
    assert geometry.fit_check(p, DECK)["ok"]
    p["initial_volumes_ul"]["culture"] = 60  # the plan draws 8 x 10 uL
    out = geometry.fit_check(p, DECK)
    err = out["errors"][0]
    assert err["code"] == "TOO_LITTLE_LIQUID" and err["step"] == 16 and err["numbers"]["needed_ul"] == 80.0


def test_fit_check_finds_a_dispense_of_more_than_the_tip_holds_and_warns_once_per_shallow_trough():
    p = passing()
    p["steps"][2]["volume_ul"] = 250  # 90 aspirated, 250 dispensed
    out = geometry.fit_check(p, DECK)
    assert [e["code"] for e in out["errors"]] == ["DISPENSE_MORE_THAN_TIP_HOLDS"]
    shallow = [w["labware"] for w in out["warnings"] if w["code"] == "LIQUID_TOO_SHALLOW"]
    assert len(shallow) == len(set(shallow))


# --- operations -------------------------------------------------------------------------------------------------------

def test_a_serial_dilution_operation_expands_to_a_protocol_that_does_what_it_says():
    p = operations.build(ops_plan(), DECK)
    assert p["operations"][0]["ir_steps"] == [1, len(p["steps"])]
    assert all(s["op"] == "O1" for s in p["steps"])
    out = outcomes.check_outcomes(p, DECK)
    assert out["passed"], out["errors"]
    fractions = [r for r in out["results"] if r["kind"] == "fraction"]
    assert [r["expected"] for r in fractions] == pytest.approx([10.0 ** -k for k in range(1, 7)])
    assert out["physical"]["trace_vs_simulator"] == []


def test_a_volume_larger_than_a_tip_is_split_into_trips_never_scaled():
    plan = {**ops_plan(), "operations": [{"op": "distribute", "source": "diluent", "dest": "dilution_plate",
                                          "columns": [1], "volume_ul": 250, "sop": "R1"}]}
    plan["max_tip_ul"] = 100
    p = operations.build(plan, DECK)
    dispenses = [s for s in p["steps"] if s["action"] == "dispense"]
    assert [s["volume_ul"] for s in dispenses] == [83.3333, 83.3333, 83.3334]
    assert sum(s["volume_ul"] for s in dispenses) == pytest.approx(250, abs=1e-9)
    assert all(s["sop"] == "R1" for s in dispenses)
    assert outcomes.check_outcomes(p, DECK, physical=False)["passed"]


def test_an_operation_call_is_checked_before_it_is_expanded():
    with pytest.raises(operations.OperationError, match="not on the deck"):
        operations.build(ops_plan(plate="nowhere"), DECK)
    with pytest.raises(operations.OperationError, match="must be a plate"):
        operations.build(ops_plan(plate="diluent"), DECK)
    with pytest.raises(operations.OperationError, match="unknown parameter"):
        operations.build(ops_plan(ratio=10), DECK)
    with pytest.raises(operations.OperationError, match="out of tips"):
        operations.build({**ops_plan(), "tips": [{"rack": "tips", "columns": [1, 2]}]}, DECK)


def test_a_sop_tag_can_name_each_part_of_an_operation():
    p = operations.build(ops_plan(sop={"diluent": "R1", "sample": "R2", "transfers": "R3"}), DECK)
    first = {}
    for s in p["steps"]:
        if "sop" in s:
            first.setdefault(s["sop"], s["step"])
    assert list(first) == ["R1", "R2", "R3"]
    assert not any("sop" in s for s in p["steps"] if s["action"] in ("tips_on", "tips_off"))
    d = operations.describe_operation("serial_dilution")
    assert "factor" in {x["name"] for x in d["params"]} and d["sop_parts"]


# --- outcomes ---------------------------------------------------------------------------------------------------------

def test_the_outcome_check_tells_one_to_ten_from_one_to_eleven():
    p = passing()  # 10 uL into 90 uL: 1:10
    ten = {"id": "E1", "kind": "fraction", "where": "dilution_plate:col3", "reagent": "culture", "value": 1e-3}
    eleven = {**ten, "id": "E2", "value": 11.0 ** -3, "why": "the SOP's 1 mL in 10 mL"}
    out = outcomes.check_outcomes(p, DECK, [ten, eleven], physical=False)
    assert [r["status"] for r in out["results"]] == ["pass", "fail"]
    assert out["errors"][0].startswith("E2: expected fraction") and "1 mL in 10 mL" in out["errors"][0]


def test_expectations_cover_volume_added_absent_and_bad_input():
    p = passing()
    exps = [{"id": "V", "kind": "volume", "where": "dilution_plate:A1:H1", "volume_ul": 90},
            {"id": "A", "kind": "added", "where": "dilution_plate:col2", "reagent": "diluent", "volume_ul": 90,
             "since": {"before_step": 5}, "at": {"after_step": 5}},
            {"id": "N", "kind": "absent", "where": "diluent", "reagent": "culture"},
            {"id": "X", "kind": "volume", "where": "dilution_plate", "volume_ul": 1}]
    out = outcomes.check_outcomes(p, DECK, exps, physical=False)
    assert [r["status"] for r in out["results"]] == ["pass", "pass", "pass", "error"]
    assert "name its wells" in out["results"][3]["error"]


def test_sop_additions_become_expectations_on_the_wells_they_reach():
    p = passing()
    p["requirements"] = [{"id": "R1", "kind": "addition", "what": "saline", "volume_ul": 90, "quote": "90 ul saline"}]
    for s in p["steps"][:13]:
        if s["action"] == "dispense":
            s["sop"] = "R1"
    derived = outcomes.derive_from_requirements(p, KINDS)
    assert len(derived) == 1 and len(derived[0]["where"]) == 48 and derived[0]["reagent"] == SALINE
    assert outcomes.check_outcomes(p, DECK, physical=False)["passed"]
    p["requirements"][0]["volume_ul"] = 100  # the SOP said 100: the wells got 90
    assert not outcomes.check_outcomes(p, DECK, physical=False)["passed"]


# --- trace ------------------------------------------------------------------------------------------------------------

def test_the_trace_joins_sop_quote_steps_and_script_lines():
    p = operations.build({**ops_plan(sop={"diluent": "R1", "sample": "R2", "transfers": "R2"}),
                          "requirements": [{"id": "R1", "kind": "step", "what": "diluent", "quote": "Fill with saline."},
                                           {"id": "R2", "kind": "step", "what": "dilute", "quote": "Dilute 1:10."},
                                           {"id": "R3", "kind": "step", "what": "plate it", "quote": "Plate it."}]},
                         DECK)
    t = trace.trace(p, DECK)
    rows = {r["id"]: r for r in t["requirements"]}
    assert rows["R1"]["operations"] == ["O1"] and rows["R1"]["how"] == "on the robot"
    assert t["unrealized"] == ["R3"] and t["untraced_steps"] == []
    lines, ranges = trace.script_lines(p, DECK)
    for n, (a, _) in ranges.items():
        assert lines[a - 1].strip().startswith(f"# step {n}:")
    one = trace.trace_step(p, DECK, 3)
    assert one["requirements"][0]["id"] == "R1" and "dispense" in one["script"]
    assert "| R3 |" in trace.markdown(t) and "Not carried out: R3" in trace.markdown(t)
    with pytest.raises(ValueError):
        trace.trace_requirement(p, DECK, "R9")


# --- sign-off ---------------------------------------------------------------------------------------------------------

def test_assumptions_become_open_items_and_an_approval_needs_the_scientists_words():
    p = signoff.from_assumptions(passing())
    load = next(i for i in signoff.items(p) if "400 uL is loaded" in i["question"])
    assert "initial_volumes_ul/culture" in load["binds"] and load["binds_guessed"]
    with pytest.raises(signoff.SignoffError, match="own words"):
        signoff.approve(p, load["id"], "  ")
    p = signoff.approve(p, load["id"], "400 uL of culture, yes.")
    assert signoff.guard(p) == []
    p["initial_volumes_ul"]["culture"] = 500
    assert "400" in signoff.guard(p)[0] and "400 uL of culture, yes." in signoff.guard(p)[0]
    p = signoff.reopen(p, load["id"], "Use whatever is needed.")
    assert signoff.guard(p) == []


def test_a_repair_may_not_change_a_load_the_scientist_approved():
    p, iid = signoff.ask(passing(), "How much culture is loaded?", binds=["initial_volumes_ul/culture"])
    p = signoff.approve(p, iid, "Load 400 uL.")
    new, applied, errors = apply_valid_edits(p, [{"op": "set_initial_volume", "labware": "culture", "volume_ul": 900}],
                                             KINDS)
    assert applied == [] and "the scientist approved" in errors[0]
    new, applied, errors = apply_valid_edits(p, [{"op": "set_initial_volume", "labware": "diluent", "volume_ul": 6000}],
                                             KINDS)
    assert applied == [0] and errors == []


def test_nothing_is_written_while_an_approved_decision_or_an_expectation_is_broken(tmp_path):
    p, iid = signoff.ask(passing(), "Saline load?", binds=["initial_volumes_ul/diluent"])
    p = signoff.approve(p, iid, "5000 uL of saline.")
    p["initial_volumes_ul"]["diluent"] = 5500
    with pytest.raises(NotFaithful, match="5000 uL of saline"):
        finish(p, DECK, "broken_signoff", [], healed=tmp_path)
    q = passing()
    q["expectations"] = [{"id": "E1", "kind": "fraction", "where": "dilution_plate:col1", "reagent": "culture",
                          "value": 1 / 11}]
    with pytest.raises(NotFaithful, match="E1: expected fraction"):
        finish(q, DECK, "wrong_ratio", [], healed=tmp_path)
    assert not list(tmp_path.glob("*.json"))
    q["expectations"][0]["value"] = 0.1
    report = finish(q, DECK, "right_ratio", [], healed=tmp_path)
    assert report["outcomes"]["counts"]["pass"] == 1 and report["signoff"]["broken"] == []


# --- the tool registry ------------------------------------------------------------------------------------------------

def test_every_tool_has_a_schema_and_bad_calls_answer_with_an_error(capsys):
    assert set(tools.TOOLS) >= {"labware_info", "fit_check", "simulate", "state_at", "check_outcomes",
                                "build_from_operations", "trace", "signoff_approve"}
    for t in tools.TOOLS.values():
        assert t.params["type"] == "object" and t.description
    assert tools.main(["nope", "{}"]) == 1
    assert "no tool 'nope'" in json.loads(capsys.readouterr().out)["error"]
    assert tools.main(["fit_check", "{}"]) == 1
    assert "needs protocol" in json.loads(capsys.readouterr().out)["error"]
    assert tools.main(["describe_operation", '{"op": "wash"}']) == 0
    assert json.loads(capsys.readouterr().out)["op"] == "wash"


# --- the MCP server ---------------------------------------------------------------------------------------------------

def test_the_mcp_server_lists_and_calls_the_tools_over_stdio():
    import os
    import subprocess
    import sys

    plugin = Path(__file__).resolve().parent.parent / "plugin"
    msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
             "params": {"name": "fit_check", "arguments": {"protocol": str(FIX / "serial_passing.json"),
                                                           "deck": str(FIX / "serial_deck.json")}}},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "fit_check", "arguments": {}}},
            {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "nope", "arguments": {}}},
            {"jsonrpc": "2.0", "id": 6, "method": "resources/list"}]
    run = subprocess.run([sys.executable, str(plugin / "pipeline.py"), "mcp"], cwd=plugin,
                         input="\n".join(json.dumps(m) for m in msgs) + "\nnot json\n", capture_output=True, text=True,
                         timeout=300, env={**os.environ, "PRECHECK_WORKDIR": str(plugin.parent)})
    replies = [json.loads(line) for line in run.stdout.splitlines()]  # stdout holds protocol messages only
    by_id = {r["id"]: r for r in replies}
    assert len(replies) == 7 and by_id[None]["error"]["code"] == -32700  # six answers (no reply to a notification)
    assert by_id[1]["result"]["protocolVersion"] == "2025-06-18" and "tools" in by_id[1]["result"]["capabilities"]
    names = {t["name"] for t in by_id[2]["result"]["tools"]}
    assert {"fit_check", "check_outcomes", "ahc_handoff", "signoff_approve"} <= names
    ok = by_id[3]["result"]
    assert not ok["isError"] and json.loads(ok["content"][0]["text"])["ok"] is True
    assert by_id[4]["result"]["isError"] and "needs protocol" in by_id[4]["result"]["content"][0]["text"]
    assert by_id[5]["error"]["code"] == -32602 and by_id[6]["error"]["code"] == -32601


def test_the_plugin_declares_the_mcp_server():
    plugin = Path(__file__).resolve().parent.parent / "plugin"
    server = json.loads((plugin / ".mcp.json").read_text())["mcpServers"]["precheck"]
    assert server == {"command": "${CLAUDE_PLUGIN_ROOT}/bin/precheck", "args": ["mcp"]}


# --- the AHC handoff --------------------------------------------------------------------------------------------------

def test_the_ahc_handoff_gives_ahcs_calls_in_order_ending_with_the_volume_check(tmp_path):
    finish(passing(), DECK, "serial", [], healed=tmp_path)
    h = tools.call("ahc_handoff", {"protocol": str(tmp_path / "serial.json")})
    seq = h["sequence"]
    assert [s["tool"] for s in seq[:3]] == ["report_decision", "load_layout", "verify"]
    assert seq[1]["args"]["layout"] == seq[0]["args"]["layout"] and seq[2]["args"]["check"] == "deck_matches_layout"
    steps = [s for s in seq if "ir_step" in s]
    assert len(steps) == 50 and steps[0]["tool"] == "pick_up_tips" and steps[0]["args"]["tips"] == ["tips:A1:H1"]
    assert all(1 <= s["args"]["plan_step"] <= len(seq[0]["args"]["plan"]) for s in steps)
    check = seq[-2]
    assert check["args"]["check"] == "volumes_match" and check["args"]["expected"]["dilution_plate:A1"] == 90.0
    assert seq[-1]["args"]["plan_done"] is True
    with pytest.raises(ValueError, match="no AHC layout"):
        tools.call("ahc_handoff", {"protocol": str(FIX / "serial_passing.json")})
