"""A run's live event log (pipeline/events.py): what a person following it sees, rejections included."""

import io
import json

from pipeline import events


def _log(tmp_path, *evs, end=True):
    f = tmp_path / "run.jsonl"
    events.configure(f)
    for kind, data in evs:
        events.emit(kind, **data)
    if end:
        events.end(0)
    events._state.update(path=None)
    return f


def _watch(f, after=0):
    out = io.StringIO()
    code = events.watch(f, after=after, out=out, poll_s=0.01, wait_s=0.1)
    return code, out.getvalue()


def test_every_rejection_is_shown_with_its_reasons(tmp_path):
    f = _log(tmp_path,
             ("draft_rejected", {"attempt": 1, "reason": "fidelity", "errors": ["R2: 100 uL became 50 uL"]}),
             ("gate", {"round": 0, "stage": "simulate", "passed": False, "step": 4, "error_code": "TOO_LITTLE_LIQUID",
                       "summary": "trough_1 has 20 uL, step 4 draws 80 uL"}),
             ("model_reply", {"round": 0, "reasoning": "Load more saline.",
                              "edits": [{"op": "set_initial_volume", "labware": "trough_1", "volume_ul": 900},
                                        {"op": "replace_step", "step": 4, "new_steps": [
                                            {"action": "aspirate", "labware": "trough_1", "column": 1, "volume_ul": 40}]}]}),
             ("edits", {"round": 0, "accepted": False, "errors": ["replace_step 4 changes how much liquid moves"]}),
             ("edits", {"round": 1, "accepted": True, "description": "step 4 was fixed: load 900 uL", "step_count": 12,
                        "errors": ["replace_step 5: unknown labware 'x'"]}))
    code, text = _watch(f)
    assert code == 0
    assert "REJECTED draft attempt 1 (it changes the experiment)" in text and "R2: 100 uL became 50 uL" in text
    assert "FAILED simulate at step 4 [TOO_LITTLE_LIQUID]" in text
    assert "proposes: load 900 uL into trough_1 before the run" in text
    assert "proposes: replace step 4 with 1 step(s): aspirate 40 uL from trough_1 col 1" in text
    assert "REJECTED every edit" in text and "changes how much liquid moves" in text
    assert "but REJECTED" in text and "unknown labware 'x'" in text
    assert text.strip().splitlines()[-1].endswith("Finished")


def test_watch_resumes_after_an_event_number(tmp_path):
    f = _log(tmp_path, ("tier", {"model": "m1", "status": "GAVE_UP", "rounds": 5}),
             ("tier", {"model": "m2", "status": "HEALED", "rounds": 1}))
    _, text = _watch(f, after=1)
    assert "m1" not in text and text.startswith("#2 m2: HEALED")


def test_a_run_that_dies_without_ending_is_reported(tmp_path):
    f = _log(tmp_path, ("start", {"pid": 999999999, "what": "x", "target": "plr"}), end=False)
    code, text = _watch(f)
    assert code == 1 and "stopped without finishing" in text


def test_a_stop_message_ends_the_run(tmp_path):
    f = tmp_path / "run.jsonl"
    events.configure(f)
    events.end("\nnot written: the plan does not do what the SOP says")
    events.emit("gate", round=9)  # nothing after the end
    events._state.update(path=None)
    evs = [json.loads(x) for x in f.read_text().splitlines()]
    assert [e["kind"] for e in evs] == ["end"] and evs[0]["code"] == 1 and evs[0]["message"].startswith("not written")
