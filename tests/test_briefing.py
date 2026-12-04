"""The scientist's answers to the questions asked before drafting (pipeline.py --answers)."""

import json

import pytest

from pipeline import signoff
from pipeline.stage0_drafter import DraftError, briefing_text, load_briefing, record_briefing

ANSWERS = [{"question": "How many samples?", "answer": "12, in duplicate", "choice": "Other"},
           {"question": "Does '1 mL into 10 mL' mean 1:10 or 1:11?", "answer": "1:10, so 1 mL into 9 mL"}]


def test_answers_are_loaded_verbatim_and_must_have_words(tmp_path):
    f = tmp_path / "answers.json"
    f.write_text(json.dumps(ANSWERS))
    assert load_briefing(str(f))[1]["answer"] == "1:10, so 1 mL into 9 mL"
    f.write_text(json.dumps([{"question": "How many samples?", "answer": " "}]))
    with pytest.raises(DraftError):
        load_briefing(str(f))


def test_the_drafter_is_told_to_follow_them_not_assume():
    text = briefing_text(ANSWERS)
    assert "Q: How many samples?\n  A: 12, in duplicate" in text and "not \\\nassumptions" not in text
    assert "do not list it in \"assumptions\"" in text
    assert briefing_text([]) == ""


def test_each_answer_is_a_decision_the_scientist_approved():
    plan = record_briefing({"steps": []}, ANSWERS)
    assert plan["briefing"] == ANSWERS
    s = signoff.summary(plan)
    assert s["open"] == [] and [a["words"] for a in s["approved"]] == ["12, in duplicate", "1:10, so 1 mL into 9 mL"]
    assert all(i["source"] == "asked before drafting" for i in plan["signoff"])
    assert len(record_briefing(plan, ANSWERS)["signoff"]) == 2  # recorded once, also when a revision carries them
