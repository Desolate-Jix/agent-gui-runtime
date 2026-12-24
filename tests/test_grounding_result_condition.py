"""A click can settle visually before the application has produced the requested result."""
import asyncio

import pytest

from app.core.json_snapshot import read_json_snapshot, write_json_snapshot
from app.execution import local_direct_step as direct
from app.function_memory.automatic_step import settle_automatic_step
from app.instant_mcp import InstantCommand, write_json
from app.instant_receipt import compact_receipt
from tests.test_automatic_grounding_step import grounded, recorded, standalone
from tests.test_conditional_observation import match
from tests.test_current_agent_client import CLICK, CurrentSDK, client, found, verification
from tests.test_grounding_execution_observation import (
    dropdown, observation_route, session, sharing_route, timed_scene,
)


EXPECTED = {"control_type": "Button", "text": "Review details"}


def enabled_control():
    return {**match(), "enabled": True, "target_window_handle": 11, "process_id": 22}


def final_control_proof():
    return {"baseline": {"status": "absent"}, "timeout_ms": 2000, "elapsed_ms": 2090,
            "deadline_scope": "grace_then_final_check", "capture_started_ms": 2000,
            "samples": [{**enabled_control(), "elapsed_ms": t} for t in (1640, 1780, 2090)]}


@pytest.mark.parametrize("outcome", ["condition_met", "timed_out", "missing", "other_image"])
def test_automatic_learning_requires_requested_result_on_the_final_frame(grounded, outcome):
    response = read_json_snapshot(grounded.response_path)
    response["command"]["observation_condition"] = EXPECTED
    observation = response["result"]["observation"]
    observation["readiness"] = "timed_out" if outcome == "timed_out" else "condition_met"
    if outcome != "missing":
        observation["condition"] = {
            **final_control_proof(), "expected": EXPECTED, "status": observation["readiness"],
            "after_sha256": "0" * 64 if outcome == "other_image" else observation["capture"]["sha256"],
            "after_capture_rechecked": outcome != "timed_out", "deadline_exceeded": False,
        }
    handoff = read_json_snapshot(grounded.grounding_path)
    handoff["execution_result"] = response["result"]
    write_json_snapshot(grounded.session / "commands" / "public-click.json", response["command"])
    write_json_snapshot(grounded.response_path, response)
    write_json_snapshot(grounded.grounding_path, handoff)
    result = settle_automatic_step(grounded.session, grounded.root, "public-click")
    assert result["status"] == ("learned" if outcome == "condition_met" else "needs_review"), result
    assert len(grounded.catalog.list()) == int(outcome == "condition_met")
    assert len(grounded.calls) == 1


@pytest.mark.parametrize("mode", [None, "loading", "local_transition"])
def test_same_early_visual_change_does_not_cut_short_unknown_load(dropdown, mode):
    if mode is not None:
        dropdown.command["observation_mode"] = mode
    assert InstantCommand.model_validate(dropdown.command).command() == dropdown.command
    result = dropdown.execute()
    observation = result["observation"]
    assert observation["render_grace_ms"] == 2000
    post = next(s["elapsed_ms"] for s in result["local_step_timings"]["steps"]
                if s["name"] == "post_action_observation")
    if mode == "local_transition":
        assert observation["adaptive_wait"]["early"] and 400 <= post < 2000
    else:
        assert "adaptive_wait" not in observation and post >= 2000
    assert result["effect_verified"] is False and observation["readiness"] == "unassessed"
    assert dropdown.state.events.count("dispatch") == 1


@pytest.mark.parametrize("mode", ["local_transition", "loading", "guess"])
def test_conflicting_mode_cannot_consume_original_target(dropdown, mode):
    dropdown.command.update(observation_mode=mode, observation_condition=EXPECTED)
    with pytest.raises(ValueError):
        InstantCommand.model_validate(dropdown.command).command()
    with pytest.raises(ValueError):
        dropdown.execute()
    assert dropdown.store.get("offline-grounding").get("execution_id") is None
    assert dropdown.state.events.count("dispatch") == 0


@pytest.mark.parametrize("case", ["late", "never", "old", "flash", "cancel", "rollback", "disabled", "enables"])
def test_explicit_result_outweighs_stable_pixels(dropdown, session, monkeypatch, case):
    dropdown.command["observation_condition"] = EXPECTED
    assert InstantCommand.model_validate(dropdown.command).command() == dropdown.command
    times = []

    def probe():
        times.append(direct.perf_counter())
        at = times[-1] - times[0] if len(times) > 1 else None
        if case == "old" or (case == "late" and at is not None and at >= 1.1):
            return enabled_control()
        if case == "flash" and len(times) in (2, 3):
            return {**match(), "enabled": True}
        if case == "rollback" and at is not None and at < 1.55:
            return {**match(), "enabled": True}
        if case in {"disabled", "enables"} and at is not None:
            return {**enabled_control(), "enabled": case == "enables" and at >= 1.4}
        if case == "cancel" and len(times) == 2:
            dropdown.co._cancel_wait.set()
        return {"status": "absent"}

    monkeypatch.setattr(direct, "UIATextConditionProbe", lambda *args: probe)
    result = dropdown.execute()
    assert dropdown.state.events.count("dispatch") == 1
    assert "adaptive_wait" not in result["observation"]
    write_json(session._path("execute", "responses"),
        {"status": "returned", "command": dropdown.command, "result": result})
    review = compact_receipt(session.result("execute"))["agent_review"]
    assert review["verified"] is None and review["automatic_retry_allowed"] is False
    if case == "cancel":
        assert result["phase"] == "returned_observation_unavailable"
        assert not review["after"]["available"]
        return
    condition = result["observation"]["condition"]
    assert condition["expected"] == EXPECTED
    assert condition["after_sha256"] == review["after"]["sha256"]
    ready = case in {"late", "enables"}
    assert condition["status"] == ("condition_met" if ready else "timed_out")
    assert review["after"]["result_condition"] == condition["status"]
    assert condition["after_capture_rechecked"] is ready
    assert condition["elapsed_ms"] >= 2000
    assert not result["effect_verified"]


@pytest.mark.parametrize("change", [{"text": "", "control_type": "Text"},
                                    {"text": "Review", "control_type": "Unknown"}])
def test_invalid_result_condition_cannot_claim_click(dropdown, change):
    dropdown.command["observation_condition"] = change
    with pytest.raises(ValueError):
        InstantCommand.model_validate(dropdown.command).command()
    with pytest.raises(ValueError):
        dropdown.execute()
    assert dropdown.state.events.count("dispatch") == 0
    assert dropdown.store.get("offline-grounding").get("execution_id") is None


@pytest.mark.parametrize("outcome", ["condition_met", "timed_out", "no_check", "other_image", "other_goal", "failed_capture", "early", "disabled", "unknown_state"])
def test_agent_click_requires_declared_result_and_bound_final_image(tmp_path, outcome):
    class SimulatedSDK(CurrentSDK):
        def _run(self, request_id, command):
            response = super()._run(request_id, command)
            if command["kind"] == "agent_command_continue" and outcome != "no_check":
                observation = response["result"]["observation"]
                if outcome == "failed_capture":
                    observation["status"] = "failed"
                observation["condition"] = {
                    **final_control_proof(), "status": "timed_out" if outcome == "timed_out" else "condition_met",
                    "expected": EXPECTED if outcome != "other_goal" else {**EXPECTED, "text": "Other"},
                    "after_sha256": observation["capture"]["sha256"] if outcome != "other_image" else "0"*64,
                    "after_capture_rechecked": True, "deadline_exceeded": False}
                proof = observation["condition"]
                if outcome == "early":
                    proof["capture_started_ms"] = 1850
                if outcome == "disabled":
                    proof["samples"][-1]["enabled"] = False
                if outcome == "unknown_state":
                    proof["samples"][0].pop("enabled")
            return response

    sdk = SimulatedSDK(tmp_path / "sandbox")
    async def exercise():
        async with client(tmp_path, sdk) as opened:
            ready = await opened.agent_prepare({**CLICK, "observation_condition": EXPECTED}, "start")
            await opened.agent_resolve(found(ready["current_agent"]), "resolve")
            receipt = await opened.agent_continue("continue")
            state = receipt["current_agent"]
            assert state["phase"] == "verification_required"
            assert state["result_condition"] == (outcome if outcome in {"condition_met", "timed_out"} else "unconfirmed")
            if outcome == "condition_met":
                assert (await opened.agent_verify("success", verification(state)))["status"] == "verified"
            else:
                with pytest.raises(ValueError, match="condition_unconfirmed"):
                    await opened.agent_verify("success", verification(state))
                await opened.agent_verify("uncertain", verification(state))
                with pytest.raises(ValueError, match="verification_or_terminal_required"):
                    await opened.agent_prepare(CLICK)
            assert sdk.inputs == ["start"]
    asyncio.run(exercise())
