"""Fixture bookkeeping only: no Tk instance, window or synthetic input."""
import json

import pytest

from tests.fixtures.function_learning_window import FixtureState, JsonEvidence


def test_wrong_order_and_duplicate_callbacks_remain_visible_without_extra_completion():
    ticks = iter(range(100, 1000))
    state = FixtureState(clock=lambda: next(ticks))
    assert state.activate("confirm_apply")["accepted"] is False
    assert state.activate("choose_blue")["accepted"] is False
    for key in ("open_style", "choose_blue", "confirm_apply"):
        assert state.activate(key)["accepted"] is True
    assert state.activate("confirm_apply")["accepted"] is False
    assert state.completed_count == 1 and state.phase == "applied"
    assert state.counts == {"open_style": 1, "choose_blue": 2, "confirm_apply": 3, "reset": 0}
    assert [e["monotonic_ns"] for e in state.events] == list(range(101, 107))
    assert [e["sequence"] for e in state.events] == list(range(1, 7))


def test_reset_keeps_lifetime_counts_and_second_run_and_close_are_distinct():
    state = FixtureState()
    state.ready()
    for key in ("open_style", "choose_blue", "confirm_apply"):
        state.activate(key)
    state.activate("reset")
    assert state.phase == "idle" and state.completed_count == 1
    assert state.color == "#e2e8f0" and state.counts["reset"] == 1
    for key in ("open_style", "choose_blue", "confirm_apply"):
        state.activate(key)
    assert state.completed_count == 2
    assert state.counts == {"open_style": 2, "choose_blue": 2, "confirm_apply": 2, "reset": 1}
    closed = state.close()
    assert closed["action_id"] == "closed" and closed["after"]["closed"] is True
    count = len(state.events)
    assert state.close() is None and len(state.events) == count
    with pytest.raises(ValueError, match="already_closed"):
        state.activate("reset")


def test_evidence_replaces_only_its_reserved_run_and_preserves_the_previous_file_on_write_failure(tmp_path, monkeypatch):
    output = tmp_path / "live-evidence.json"
    state = FixtureState()
    evidence = JsonEvidence(output, state)
    initial = output.read_bytes()
    with pytest.raises(FileExistsError):
        JsonEvidence(output, FixtureState())
    assert output.read_bytes() == initial
    state.activate("open_style")
    evidence.save()
    saved = json.loads(output.read_text(encoding="utf-8"))
    assert saved["state"]["counts"]["open_style"] == 1
    assert saved["events"][-1]["action_id"] == "open_style"
    previous = output.read_bytes()
    state.activate("choose_blue")
    def failed_replace(*_args):
        raise OSError("simulated evidence write failure")
    monkeypatch.setattr("tests.fixtures.function_learning_window.os.replace", failed_replace)
    with pytest.raises(OSError):
        evidence.save()
    assert output.read_bytes() == previous
    assert list(tmp_path.glob("*.tmp")) == []


def test_native_double_probe_logs_os_message_order_without_claiming_human_origin(tmp_path):
    from tests.fixtures.function_learning_window import NativeDoubleProbeState, NATIVE_DOUBLE_TITLE
    model = NativeDoubleProbeState(clock=lambda: 1234)
    model.window_handle = 7
    evidence = JsonEvidence(tmp_path / "native.json", model)
    for index, message in enumerate(("left_down", "left_up", "left_double", "left_up")):
        model.record(message, window_handle=7, message_time_ms=0xfffffff0 + index*20,
            client_position=[-1, 12], screen_position=[99, 212])
    evidence.save()
    saved = json.loads(evidence.path.read_text(encoding="utf-8"))
    assert saved["schema_version"] == "function_learning_native_double_probe.v1"
    assert saved["window"] == {"title": NATIVE_DOUBLE_TITLE, "handle": 7, "class_style": 8}
    assert saved["counts"] == {"left_down": 1, "left_double": 1, "left_up": 2}
    assert [row["message_time_ms"] for row in saved["events"]] == [0xfffffff0, 4, 24, 44]
    assert all(row["client_position"] == [-1, 12] and row["screen_position"] == [99, 212] for row in saved["events"])
    assert saved["evidence_scope"] == "native_window_messages_only" and "human" not in saved
    model.closed = True
    with pytest.raises(ValueError):
        model.record("left_up", window_handle=7, message_time_ms=100, client_position=[0, 0], screen_position=[0, 0])


@pytest.mark.parametrize("native", [False, True])
def test_fixture_cli_selects_one_explicit_window_route_without_starting_it(tmp_path, monkeypatch, native):
    from tests.fixtures import function_learning_window as module
    calls = []
    monkeypatch.setattr(module, "run", lambda output: calls.append(("tk", output)))
    monkeypatch.setattr(module, "run_native_double_probe", lambda output: calls.append(("native", output)))
    output = tmp_path / "new-evidence.json"
    module.main(["--output", str(output), *(["--native-double-probe"] if native else [])])
    assert calls == [("native" if native else "tk", output)]
    assert not output.exists()
