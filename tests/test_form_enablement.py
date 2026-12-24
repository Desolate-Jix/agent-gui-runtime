"""Disabled controls are waiting evidence only, never dispatch authority."""
from types import SimpleNamespace

import pytest

from app.agent import windows_form_control_reader as uia
from tests.test_form_fill import CHECK, DROP, RADIO, control, option, reader, run
from tests.test_form_result_wait import ConfirmedClick, clock, dropdown
from tests.test_windows_form_control_reader import Node, TARGET, setup, compare_elements_boundary


@pytest.mark.parametrize("field", [CHECK, RADIO, DROP])
def test_disabled_value_is_not_evidence_even_when_it_matches(clock, monkeypatch, field):
    co = ConfirmedClick()
    pending = control(kind=field["kind"], label=field["label"], checked=True, value="NZ", enabled=False)
    reader(monkeypatch, *([pending] * 24))
    result = run(co, field, CHECK)
    assert not co.calls and result["completed_fields"] == []
    assert result["unattempted_fields"] == [1]
    assert result["error"]["code"] == "form_control_disabled"
    assert 0 < clock.now <= 2


@pytest.mark.parametrize("field", [CHECK, RADIO])
def test_wait_for_reenable_before_and_after_dispatch(clock, monkeypatch, field):
    co = ConfirmedClick()
    old = control(kind=field["kind"], label=field["label"], enabled=True)
    new = {**old, "checked": True}
    reader(monkeypatch, {**old, "enabled": False}, old, {**new, "enabled": False}, new, new, new)
    result = run(co, field)
    assert result["completed_fields"] == [0] and len(co.calls) == 1
    assert result["fields"][0]["result_checks"][-1]["samples"] == 4
    assert .2 < clock.now < 2


@pytest.mark.parametrize("already_open", [False, True])
@pytest.mark.parametrize("outcome", ["ready", "disabled", "replaced", "duplicate"])
def test_dropdown_waits_only_for_same_enabled_option(clock, monkeypatch, already_open, outcome):
    co = ConfirmedClick()
    old, opened, closed = dropdown()
    pending = {**opened, "options": [{**option(), "enabled": False}, option("Other")]}
    observed = {
        "disabled": [pending] * 24,
        "ready": [opened, closed, closed, closed],
        "replaced": [{**opened, "options": [{**option(), "runtime_id": [44]}]}],
        "duplicate": [{**opened, "options": [*pending["options"], option()]}],
    }[outcome]
    reader(monkeypatch, *([] if already_open else [old]), pending, *observed)
    result = run(co, DROP)
    assert len(co.calls) == int(not already_open) + int(outcome == "ready")
    if outcome == "ready":
        assert result["completed_fields"] == [0] and .2 < clock.now < 2
    else:
        assert result["completed_fields"] == [] and not result["automatic_retry_allowed"]
        assert result["error"]["code"] == {"disabled": "form_option_disabled",
            "replaced": "form_option_identity_changed", "duplicate": "form_option_ambiguous"}[outcome]


def test_disabled_option_remains_visible_for_readiness_and_ambiguity(setup, compare_elements_boundary):
    child = Node("NZ", "ListItem", (1, 4), enabled=False)
    combo = Node("Country", "ComboBox", children=[child])
    combo.iface_expand_collapse = SimpleNamespace(CurrentExpandCollapseState=1)
    co = setup(combo)
    result = uia.read_form_control(co, TARGET, "Country", "dropdown", observe_disabled=True)
    assert result["enabled"] is True
    assert [(o["label"], o["enabled"]) for o in result["options"]] == [("NZ", False)]


@pytest.mark.parametrize("field", [CHECK, RADIO, DROP])
def test_dispatch_rechecks_enabled_even_after_ready_sample(clock, monkeypatch, field):
    from app.core.local_control_target import LocalControlTargetError

    class Guarded(ConfirmedClick):
        def execute_local_step(self, **kwargs):
            point = {"x": 10, "y": 35 if field == DROP else 20}
            try:
                kwargs["control_target"](point)
            except LocalControlTargetError as exc:
                return {"phase": "returned", "response": {"success": False,
                    "data": {"result": {"action_executed": False}}, "error": {"code": exc.reason_code}}}
            return super().execute_local_step(**kwargs)

    co = Guarded()
    if field == DROP:
        _, before, _ = dropdown()
        blocked = {**before, "options": [{**option(), "enabled": False}]}
    else:
        before = control(kind=field["kind"], label=field["label"])
        blocked = {**before, "enabled": False}
    reads = reader(monkeypatch, before, blocked)
    result = run(co, field, CHECK)
    assert result["error"]["code"] == ("form_option_not_ready" if field == DROP else "form_control_disabled")
    assert result["action_executed"] is False and not co.calls and not clock.sleeps
    assert len(reads) == 2 and result["unattempted_fields"] == [1]


def test_disabling_after_first_matching_read_stops_without_replay(clock, monkeypatch):
    co = ConfirmedClick()
    reads = reader(monkeypatch, control(), control(checked=True),
                   control(checked=True, enabled=False), control(checked=True))
    result = run(co, CHECK, DROP)
    assert result["error"]["code"] == "form_control_result_reverted"
    assert len(reads) == 3 and len(co.calls) == 1
    assert result["unattempted_fields"] == [1]


@pytest.mark.parametrize("reason", ["cancelled", "replacement", "unknown"])
def test_wait_must_not_authorize_cancellation_replacement_or_unknown_state(clock, monkeypatch, reason):
    co = ConfirmedClick()
    co.form_wait_cancelled = lambda: reason == "cancelled" and bool(clock.sleeps)
    if reason == "unknown":
        reads = reader(monkeypatch, control(enabled=None))
    else:
        reads = reader(monkeypatch, control(enabled=False), control(checked=True, runtime_id=[44]))
    result = run(co, CHECK)
    assert result["error"]["code"] == {"cancelled": "agent_command_cancelled",
        "replacement": "form_control_runtime_id_changed", "unknown": "form_control_unavailable"}[reason]
    assert not co.calls and len(reads) == (2 if reason == "replacement" else 1)
