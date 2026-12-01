"""Read-only settlement of original manual clicks in the existing input catalog.

Control receipts are not zero-input proof: a returned start can be followed by
manual dispatches. Only final atomic recording states plus their original event
receipts establish known input and hook cleanup. No retry or business judgment.
"""
from pathlib import PurePosixPath
from math import isfinite
import re

from app.agent.native_identity import validate_native_identity_fact


def _require(value, code):
    if not value:
        raise ValueError("session_input_recording_" + code)


def _clean(state):
    _require(state.get("contract_version") == "function_memory_recording_runtime.v1"
        and state.get("state") in {"idle", "stopped"} and state.get("owns_input") is False
        and state.get("processing") is False and state.get("settlement_pending") is False
        and state.get("queue_size") == 0 and type(state.get("queue_size")) is int
        and state.get("active_event_id") is None and state.get("hook_cleanup_verified") is True,
        "active_or_cleanup_unverified")
    hook = state.get("hook")
    if hook is None:
        _require(state.get("hook_start_attempted") is False, "hook_unverified")
    else:
        _require(type(hook) is dict and hook.get("cleanup_verified") is True
                 and hook.get("native_thread_alive") is False, "hook_unverified")


def _observed_event(rid, eid, row, receipt, reference, next_start):
    _require(row == receipt and row.get("recording_id") == rid and row.get("event_id") == eid,
             "observed_event_unsettled")
    _require(reference == {"event_id": eid, "path": f"function-recordings/{rid}/events/{eid}.json",
                           "status": "observed", "action_executed": None}, "event_reference_invalid")
    validate_observed_evidence(row, next_start=next_start)
    return {"action_executed": None, "terminal_status": "observed", "runtime_input_dispatched": False}


def validate_observed_evidence(row, *, next_start=float("inf")):
    """Validate a finalized, passive observation at its original event boundary."""
    from app.function_memory.mixed_recording import CONTRACT, KINDS
    _require(row.get("contract_version") == CONTRACT and row.get("source") == "observed_input"
        and row.get("status") == "observed" and row.get("finalized") is True
        and row.get("dispatch_attempted") is False and row["action_executed"] is None
        and row["original_dispatch"] is None and row["task_effect_verified"] is None
        and row.get("replay_status") == "requires_review", "observed_event_unsettled")
    action = row.get("action")
    _require(type(action) is dict and action.get("kind") in KINDS, "action_invalid")
    start, end = row.get("occurred_at"), row.get("finished_at")
    _require(all(type(t) in (int, float) and isfinite(t) for t in (start, end)) and start <= end,
             "observed_time_invalid")
    if row.get("native_identity") is not None:
        identity = row["window_identity"]
        fact = validate_native_identity_fact(row["native_identity"], target_window_handle=identity.get("handle"),
            expected_process_id=identity.get("process_id"))
        _require(fact is not None and fact["process_create_time"] == identity.get("process_create_time"),
                 "native_identity_invalid")
    for key in ("before", "after", "stability_witness"):
        if key == "stability_witness" and key not in row:
            continue
        frame = row[key]
        _require(type(frame) is dict, "frame_invalid")
        if frame.get("status") == "missing":
            continue
        first, last = frame.get("capture_started_at"), frame.get("capture_finished_at")
        _require(row.get("native_identity") is not None and frame.get("status") == "referenced"
            and frame.get("window_identity") == row["window_identity"] and frame.get("window_rect") == row["window_rect"]
            and all(type(t) in (int, float) and isfinite(t) for t in (first, last)) and first <= last
            and (last <= start if key == "before" else first >= end and last <= next_start), "frame_binding_invalid")
    if row.get("observation_settled") is True:
        a, b = row.get("stability_witness", {}), row["after"]
        _require(a.get("status") == b.get("status") == "referenced" and a["capture_id"] != b["capture_id"]
            and a["sha256"] == b["sha256"] and a["capture_finished_at"] <= b["capture_started_at"],
            "observed_stability_unproven")


def settle_function_recordings(values, commands):
    """Validate the already frozen JSON/image catalog; do not read new evidence."""
    paths = {path: value for path, value in values.items() if path.startswith("function-recordings/")}
    controls = {key: command for key, command in commands.items() if command.get("kind") == "function_recording"}
    if not paths and not controls:
        return {}
    report = values.get("report.json", {}).get("function_recording")
    _require(type(report) is dict, "report_missing")
    _clean(report)
    states, events = {}, {}
    for path, value in paths.items():
        parts = PurePosixPath(path).parts
        _require(len(parts) in {3, 4} and re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,79}", parts[1]), "layout_invalid")
        rid = parts[1]
        if len(parts) == 3:
            _require(parts[2] == "state.json" and rid not in states, "layout_invalid")
            states[rid] = value
        else:
            _require(parts[2] == "events" and re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,79}\.json", parts[3]), "layout_invalid")
            events[(rid, parts[3][:-5])] = value
    if report.get("recording_id") is None:
        _require(not states and not events and report.get("events") == [], "state_missing")
    else:
        _require(states.get(report["recording_id"]) == report, "report_state_mismatch")
    starts = {(command.get("request") or {}).get("recording_id") for command in controls.values()
              if (command.get("request") or {}).get("action") == "start"}
    settled = {}
    for rid, state in states.items():
        _require(rid in starts and state.get("recording_id") == rid, "start_binding_missing")
        _clean(state)
        _require(state.get("state") == "stopped", "state_not_stopped")
        rows, references = state.get("events"), state.get("receipts")
        _require(type(rows) is list and type(references) is list, "events_invalid")
        row_map = {row["event_id"]: row for row in rows}
        ref_map = {row["event_id"]: row for row in references}
        actual = {eid for recording, eid in events if recording == rid}
        _require(len(row_map) == len(rows) and len(ref_map) == len(references)
                 and set(row_map) == set(ref_map) == actual, "event_catalog_mismatch")
        facts = {}
        mixed = state.get("click_kind") == "auto"
        if mixed:
            _require(all(command["request"].get("click_kind") == "auto" for command in controls.values()
                if command["request"].get("action") == "start" and command["request"].get("recording_id") == rid),
                "start_binding_missing")
        for index, (eid, row) in enumerate(row_map.items()):
            receipt = events[(rid, eid)]
            if mixed:
                _require(row.get("observed_order") == index + 1, "event_state_mismatch")
                next_start = rows[index+1]["occurred_at"] if index + 1 < len(rows) else float("inf")
                facts[eid] = _observed_event(rid, eid, row, receipt, ref_map[eid], next_start)
                continue
            _require(receipt.get("contract_version") == "function_memory_demonstration_receipt.v1"
                and receipt.get("recording_id") == rid and receipt.get("event_id") == eid
                and receipt.get("source") == row.get("source") == "manual_click", "event_binding_invalid")
            for key in ("recording_id", "action", "window_identity", "before", "after", "dispatch_attempted",
                        "action_executed", "observation_settled", "status", "gaps", "timings"):
                _require(receipt.get(key) == row.get(key), "event_state_mismatch")
            _require(receipt.get("status") in {"recorded", "incomplete", "not_recorded"}
                and type(receipt.get("action_executed")) is bool
                and type(receipt.get("dispatch_attempted")) is bool
                and type(row.get("action_executed")) is bool
                and type(row.get("dispatch_attempted")) is bool, "event_unsettled")
            fact = receipt.get("action_executed")
            _require(ref_map[eid] == {"event_id": eid, "path": f"function-recordings/{rid}/events/{eid}.json",
                "status": receipt["status"], "action_executed": fact}
                and type(ref_map[eid].get("action_executed")) is bool, "event_reference_invalid")
            identity, native = receipt.get("window_identity"), receipt.get("native_identity")
            _require(type(identity) is dict and type(native) is dict, "native_identity_invalid")
            observed = validate_native_identity_fact(native, target_window_handle=identity.get("handle"),
                expected_process_id=identity.get("process_id"))
            _require(observed is not None and observed["process_create_time"] == identity.get("process_create_time"),
                     "native_identity_invalid")
            action = receipt.get("action")
            _require(type(action) is dict and set(action) == {"kind", "click_kind", "position"}
                and action["kind"] == "click" and type(action["click_kind"]) is str
                and action["click_kind"] in {"single", "double"}
                and type(action["position"]) is list and len(action["position"]) == 2
                and all(type(number) is int for number in action["position"]), "action_invalid")
            if action["click_kind"] == "double":
                from app.function_memory.recording import _double_click_physical, valid_double_dispatch
                _double_click_physical(receipt)
                for key in ("physical_clicks", "double_click_settings", "click_semantics_preserved"):
                    _require(receipt.get(key) == row.get(key), "event_state_mismatch")
                if receipt["status"] == "recorded":
                    _require(valid_double_dispatch(receipt.get("original_dispatch")), "double_click_unproven")
            dispatch = row.get("dispatch_result")
            original = dispatch.get("original_dispatch") if type(dispatch) is dict else None
            _require(receipt.get("original_dispatch") == original, "dispatch_binding_invalid")
            _require(receipt.get("error") == (row.get("error") or
                (dispatch.get("error") if type(dispatch) is dict else None)), "error_binding_invalid")
            if fact:
                _require(receipt["dispatch_attempted"] is True and type(original) is dict
                    and original.get("clicked") is True, "dispatch_unproven")
                if action["click_kind"] == "double":
                    _require(type(original.get("click_count")) is int and original["click_count"] == 2,
                        "double_dispatch_unproven")
            else:
                _require(not (type(original) is dict and (original.get("clicked") is True
                    or type(original.get("click_sequence")) is dict
                    and original["click_sequence"].get("input_attempted") is True)), "dispatch_contradiction")
            for view in ("before", "after"):
                frame = receipt[view]
                _require(type(frame) is dict, "frame_invalid")
                if frame.get("status") == "missing":
                    continue
                _require(frame.get("status") == "referenced"
                    and frame.get("window_identity") == identity
                    and frame.get("window_rect") == receipt.get("window_rect"), "frame_binding_invalid")
            facts[eid] = {"action_executed": fact, "terminal_status": receipt["status"]}
        settled[rid] = {"state": "stopped", "hook_cleanup_verified": True, "events": facts}
    _require(all(rid in states for rid, _eid in events), "orphan_event")
    return settled


__all__ = ["settle_function_recordings"]
