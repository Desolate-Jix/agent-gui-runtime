from copy import deepcopy
from hashlib import sha256

import pytest

from app.function_memory.live_observer import interpret_demo


_ANSWER = ("Title: Units by region.\nPrepare: choose the desired monthly batch.\n"
           "Steps: Analyze then Group totals then By region. Check: a summary is ready.")


def delta(text, start=0):
    return {"type": "session.output_transcript.delta", "current": "extract",
            "delta": text, "t0": start, "t1": start + 200}


def demo(*, early="", answer=_ANSWER, labels=("March", "Analyze", "Group totals", "By region")):
    records = []
    events = [{"type": "session.started"}, {"type": "speak", "current": "watch"},
              {"type": "spoke", "current": "watch"}]
    for step, label in enumerate(labels, 1):
        rid = f"click-{step}"
        record = {"id": rid, "entry": {"label": label, "execution_request_id": rid}}
        for kind, side in (("pointer", "before"), ("result", "after")):
            digest = sha256((rid + side).encode()).hexdigest()
            record[side + "_sha256"] = digest
            events.append({"type": kind, "current": "watch", "step": step, "sha": digest})
        records.append(record)
    events.append({"type": "speak", "current": "extract"})
    if early:
        events.append(delta(early))
    events.extend([{"type": "spoke", "current": "extract"}, delta(answer, 800),
                   {"type": "session.closed"}, {"type": "end", "reason": "complete", "closed": True}])
    return events, records


@pytest.mark.parametrize("fragment", ["Title: Units by region Prepare", "Title: Units by reg"])
def test_partial_title_before_prompt_ended_does_not_leak_into_restarted_answer(fragment):
    events, records = demo(early=fragment)
    original = deepcopy((events, records))
    result = interpret_demo(events, records)
    assert result["transcript"] == _ANSWER
    assert result["title"] == "Units by region"
    assert result["slug"] == "units-by-region"
    assert result["prepare"] == "choose the desired monthly batch"
    assert result["check"] == "a summary is ready"
    assert result["labels"] == ["Analyze", "Group totals", "By region"]
    assert result["source_ids"] == ["click-1", "click-2", "click-3", "click-4"]
    assert result["step_source_ids"] == ["click-2", "click-3", "click-4"]
    assert (events, records) == original


def test_uninterrupted_sentence_can_start_during_question_and_duplicate_delta_is_idempotent():
    events, records = demo(early="Title: Summarize units. Prepare: the relevant",
                           answer=" order data. Steps: ANALYZE, then Group totals, then By region. Check: totals.")
    events.insert(-2, deepcopy(events[-3]))
    result = interpret_demo(events, records)
    assert result["title"] == "Summarize units"
    assert result["prepare"] == "the relevant order data"
    assert result["labels"] == ["Analyze", "Group totals", "By region"]


def test_different_workflow_with_non_ascii_and_symbolic_targets():
    events, records = demo(answer="Title: 导入文件。 Prepare: 选择文件。 Steps: 预览 then C++. Check: 出现导入按钮。",
                           labels=("C#", "预览", "C++"))
    result = interpret_demo(events, records)
    assert result["labels"] == ["预览", "C++"]
    assert result["slug"].isascii() and result["slug"]
    records[-1]["entry"]["label"] = "C"
    with pytest.raises(ValueError, match="ambiguous_sequence"):
        interpret_demo(events, records)


@pytest.mark.parametrize("early", ["Title: Different operation", _ANSWER, _ANSWER.split(" Check:")[0]])
def test_does_not_choose_between_competing_or_duplicated_answers(early):
    with pytest.raises(ValueError, match="conflicting_answers"):
        interpret_demo(*demo(early=early))


@pytest.mark.parametrize("answer", [
    "", "Title: Header", _ANSWER.split(" Check:")[0], _ANSWER + " Check: something else.",
    "Title: Another operation Prepare" + _ANSWER,
    _ANSWER + _ANSWER, _ANSWER.replace("a summary is ready", ""), _ANSWER.replace("ready", "uncertain"),
    _ANSWER.replace("Group totals", "Group counts"), _ANSWER.replace("Analyze then ", "Analyze then Analyze then "),
    _ANSWER.replace("Group totals then ", ""), _ANSWER.replace(" then By region", ""),
    _ANSWER.replace("Group totals then By region", "By region then Group totals"),
])
def test_partial_malformed_or_hallucinated_steps_cannot_be_saved(answer):
    with pytest.raises(ValueError):
        interpret_demo(*demo(answer=answer))


@pytest.mark.parametrize("event", [
    {"type": "error-local"}, {"type": "session.delegation.created"}, {"type": "session.interrupted"},
    {"type": "session.started"}, {"type": "session.closed"}, {"type": "session.cancelled"},
    {"type": "speak", "current": "next"}, {"type": "spoke", "current": "extract"},
    delta(" different", 800), delta(" different", 810),
])
def test_interruption_or_inconsistent_turn_cannot_create_proposal(event):
    events, records = demo()
    events.insert(-2, event)
    with pytest.raises(ValueError):
        interpret_demo(events, records)


def test_refuse_timed_out_or_unclosed_session():
    events, records = demo()
    with pytest.raises(ValueError):
        interpret_demo(events[:-2], records)
    events[-1]["reason"] = "timeout"
    with pytest.raises(ValueError):
        interpret_demo(events, records)


@pytest.mark.parametrize("key,value", [
    ("id", "click-1"), ("status", "failed"), ("status", "pending"), ("action_executed", False),
    ("success", False), ("error", "lost session"), ("before_sha256", "1"*64), ("after_sha256", None),
])
def test_unexecuted_or_wrong_source_rejected(key, value):
    events, records = demo()
    records[1][key] = value
    with pytest.raises(ValueError):
        interpret_demo(events, records)


def test_no_implicit_alignment_of_frames_or_duplicate_control_names():
    events, records = demo()
    with pytest.raises(ValueError, match="frame_mismatch"):
        interpret_demo(events[:4] + events[5:], records)
    with pytest.raises(ValueError, match="frame_mismatch"):
        interpret_demo(events, records[::-1])
    records[0]["entry"]["label"] = "ANALYZE"
    with pytest.raises(ValueError, match="ambiguous_sequence"):
        interpret_demo(events, records)
