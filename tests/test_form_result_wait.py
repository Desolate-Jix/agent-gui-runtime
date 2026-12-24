"""Delayed controls and window changes. No desktop input, wall-clock sleeps or real data."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from app.execution import form_fill
from app.instant_receipt import compact_receipt
from tests.test_form_fill import CHECK, DROP, RADIO, Coordinator, control, option, reader, run


class ConfirmedClick(Coordinator):
    def execute_local_step(self, **kwargs):
        receipt = super().execute_local_step(**kwargs)
        receipt.update(contract_version="local_direct_step_v1", local_input_scope_closed=True)
        return receipt


@pytest.fixture
def clock(monkeypatch):
    state = SimpleNamespace(now=0., sleeps=[], cancelled=False)

    def sleep(seconds):
        assert seconds > 0
        state.sleeps.append(seconds)
        state.now += seconds

    monkeypatch.setattr(form_fill, "perf_counter", lambda: state.now)
    monkeypatch.setattr(form_fill, "sleep", sleep, raising=False)
    return state


@pytest.mark.parametrize("field", [CHECK, RADIO, {**CHECK, "checked": False}])
def test_waits_for_stable_state_before_moving_on(clock, monkeypatch, field):
    co = ConfirmedClick()
    desired = field.get("checked", True)
    old = control(kind=field["kind"], label=field["label"], checked=not desired)
    new = {**old, "checked": desired}
    reads = reader(monkeypatch, old, old, old, new, new, new, control(checked=True))
    result = run(co, field, CHECK)
    assert result["completed_fields"] == [0, 1], result["error"]
    assert len(co.calls) == 1 and len(reads) == 7
    assert all(item["expected_runtime_id"] == old["runtime_id"] for item in reads[1:-1])
    summary = compact_receipt({"result": result})["form"]["fields"][0]
    wait, = summary["result_checks"]
    assert wait["status"] == "confirmed" and wait["samples"] == 5
    assert 0 < wait["elapsed_ms"] < wait["budget_ms"]
    assert all("value" not in item for item in summary["result_checks"])


def dropdown():
    before = control(kind="dropdown", label="Country", value="AU")
    opened = {**before, "expanded": True, "options": [option()]}
    closed = {**before, "value": "NZ"}
    return before, opened, closed


def test_dropdown_delayed_menu_then_delayed_commit(clock, monkeypatch):
    co = ConfirmedClick()
    old, opened, closed = dropdown()
    reader(monkeypatch, old, old, {**old, "expanded": True}, opened, opened, old, closed, closed, closed,
           control(checked=True))
    result = run(co, DROP, CHECK)
    assert result["completed_fields"] == [0, 1], result["error"]
    assert len(co.calls) == 2
    checks = result["fields"][0]["result_checks"]
    assert [c["action"] for c in checks] == ["open_dropdown", "select_option"]
    assert all(c["status"] == "confirmed" for c in checks)
    assert result["fields"][0]["check"]["status"] == "matched"


@pytest.mark.parametrize("case", ["timeout", "reverted", "different", "replaced", "window",
                                  "ambiguous", "conflict", "cancel", "still_open"])
def test_unconfirmed_selection_cannot_advance_or_retry(clock, monkeypatch, case):
    co = ConfirmedClick()
    old, opened, closed = dropdown()
    after = {
        "timeout": [old] * 40, "reverted": [closed, closed, old], "different": [{**old, "value": "US"}],
        "replaced": [old, {**closed, "runtime_id": [9]}],
        "window": [old, {**closed, "window_rect": [0, 0, 880, 600]}],
        "ambiguous": [{**opened, "options": [option(), option()]}],
        "conflict": [{**closed, "options": [option("US", True)]}],
        "cancel": [old, closed], "still_open": [{**opened, "value": "NZ"}] * 40,
    }[case]
    if case == "cancel":
        co.form_wait_cancelled = lambda: bool(clock.sleeps)
    reads = reader(monkeypatch, old, *([] if case == "ambiguous" else [opened]), *deepcopy(after))
    result = run(co, DROP, CHECK)
    assert result["status"] == "interrupted" and not result["completed_fields"], result
    assert not result["automatic_retry_allowed"] and result["unattempted_fields"] == [1]
    assert len(co.calls) == (1 if case == "ambiguous" else 2)
    assert all(item["label"] == "Country" for item in reads)
    wait = result["fields"][0]["result_checks"][-1]
    if case in {"timeout", "still_open"}:
        assert wait["status"] == "timed_out" and 2 < wait["samples"] <= 16
        assert 0 < clock.now <= wait["budget_ms"] / 1000
    elif case == "cancel":
        assert result["error"]["code"] == "agent_command_cancelled" and len(reads) == 3
    else:
        assert wait["status"] == "rejected" and len(reads) <= (5 if case == "reverted" else 4)


def test_unconfirmed_dispatch_never_waits_for_control(clock, monkeypatch):
    co = ConfirmedClick(dispatched=False)
    reads = reader(monkeypatch, control())
    result = run(co, CHECK, DROP)
    assert not clock.sleeps and len(co.calls) == len(reads) == 1
    assert result["error"]["code"] == "form_input_not_confirmed"


@pytest.mark.parametrize("case", ["slow", "timeout", "cancel"])
def test_text_slow_publication_reads_only_and_exits_on_cancel(monkeypatch, clock, case):
    from app.execution import input_sequence
    from tests.test_form_batch_readback import REQUEST, TARGET, simulated_text_form
    from tests.test_input_sequence import Coordinator as TextCoordinator

    co = TextCoordinator()
    monkeypatch.setattr(input_sequence, "sleep", form_fill.sleep)
    monkeypatch.setattr(input_sequence, "perf_counter", lambda: clock.now)
    co.form_wait_cancelled = lambda: case == "cancel" and clock.now >= .1
    reads = simulated_text_form(monkeypatch, co, second="slow" if case == "slow" else "unchanged")
    result = form_fill.run_form_fill(co, TARGET, REQUEST)
    types = [call for call in co.calls if call["operation"] == "type_text"]
    assert .1 <= clock.now <= 2.0 and result["automatic_retry_allowed"] is False
    if case == "slow":
        assert result["completed_fields"] == [0, 1, 2] and len(types) == 3
        assert result["fields"][1]["check"]["unchanged_reads"] == 6
        assert .7 < clock.now < .8
    else:
        assert result["completed_fields"] == [0] and len(types) == 2
        assert result["unattempted_fields"] == [2]
        assert result["error"]["code"] == ("agent_command_cancelled" if case == "cancel" else "input_value_mismatch")
        assert reads.count(1) == (4 if case == "cancel" else 14)
