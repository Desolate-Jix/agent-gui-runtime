"""Author manual demonstrations without inventing recognition-plan receipts."""
from copy import deepcopy
from pathlib import Path
import re

from app.agent.native_identity import validate_native_identity_fact
from app.agent.packaged_application_identity import application_from_native_fact
from app.core.function_recording_terminal import validate_observed_evidence
from app.core.json_snapshot import read_json_snapshot
from app.learning_memory.event_store import LearningEventStore
from app.learning_memory.receipt_adapter import content_hash
from .authoring import _box, _build_candidate, _image
from .recording import _identity, _double_click_physical, valid_double_dispatch


def _id(value):
    if type(value) is not str or re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,79}", value) is None:
        raise ValueError("function_demonstration_id_invalid")
    return value


def read_demonstration(session_dir, recording_id, event_id, *, observed=False):
    session = Path(session_dir).resolve()
    path = session / "function-recordings" / _id(recording_id) / "events" / (_id(event_id) + ".json")
    if not path.resolve().is_relative_to(session):
        raise ValueError("function_demonstration_source_outside_session")
    receipt = read_json_snapshot(path)
    contract, source = (("function_memory_observed_input.v1", "observed_input") if observed else
                        ("function_memory_demonstration_receipt.v1", "manual_click"))
    if (receipt.get("contract_version") != contract or receipt.get("source") != source
            or receipt.get("recording_id") != recording_id or receipt.get("event_id") != event_id):
        raise ValueError("function_demonstration_source_invalid")
    if observed:
        validate_observed_evidence(receipt)
    return receipt, path


def validate_observed_click(receipt):
    """Only promote complete, unmodified physical left clicks with isolated frame evidence."""
    validate_observed_evidence(receipt)
    action = receipt.get("action")
    if (not isinstance(action, dict) or set(action) != {"kind", "click_kind", "position"}
            or action["kind"] != "click" or action["click_kind"] not in ("single", "double")
            or receipt.get("observation_settled") is not True or receipt.get("gaps") != []
            or receipt.get("error") is not None):
        raise ValueError("function_observed_click_requires_review")
    if any(receipt[role].get("status") != "referenced" for role in ("before", "after")):
        raise ValueError("function_observed_click_frame_mismatch")
    if action["click_kind"] == "double":
        _double_click_physical(receipt)
        if receipt["physical_up_at"] != receipt["finished_at"]:
            raise ValueError("function_observed_click_physical_invalid")
    else:
        validate_physical_single(receipt)
    return deepcopy(action)


def validate_physical_single(receipt):
    """Check the physical pair only. Frame and settlement checks remain with the caller."""
    action = receipt["action"]
    pairs = receipt.get("physical_clicks")
    if type(pairs) is not list or len(pairs) != 1 or type(pairs[0]) is not dict or "double_click_settings" in receipt:
        raise ValueError("function_observed_click_physical_invalid")
    sample = pairs[0]
    start, end = sample.get("down_position"), sample.get("up_position")
    stamps = [sample.get("native_down_time_ms"), sample.get("native_up_time_ms")]
    if (any(type(point) is not list or len(point) != 2 or any(type(i) is not int for i in point)
            for point in (action["position"], start, end))
            or start != action["position"] or max(abs(a - b) for a, b in zip(start, end)) > 5
            or sample.get("down_at") != receipt["occurred_at"] or sample.get("up_at") != receipt["finished_at"]
            or any(type(i) is not int or not 0 <= i <= 0xffffffff for i in stamps)
            or ((stamps[1] - stamps[0]) & 0xffffffff) > 600):
        raise ValueError("function_observed_click_physical_invalid")


class _DemonstrationSource:
    _verify_review_frames = LearningEventStore._verify_review_frames

    def __init__(self, session, path, receipt, event, record):
        self.session, self.path = session, path
        self.receipt, self.event, self.record = receipt, event, record

    def _event(self, learning_id, event_id):
        if (read_json_snapshot(self.path) != self.receipt
                or self.event["learning_id"] != learning_id or self.event["request_id"] != event_id):
            raise ValueError("function_demonstration_source_changed")
        return deepcopy(self.event)

    def _review(self, learning_id, event_id):
        self._event(learning_id, event_id)
        return deepcopy(self.record)


def validate_demonstration_action(receipt):
    """Read the original physical action; never infer or downgrade its kind."""
    physical = receipt.get("action")
    if (type(physical) is not dict or set(physical) != {"kind", "click_kind", "position"}
            or physical["kind"] != "click" or type(physical["click_kind"]) is not str
            or physical["click_kind"] not in {"single", "double"}
            or type(physical["position"]) is not list or len(physical["position"]) != 2
            or any(type(v) is not int for v in physical["position"])):
        raise ValueError("function_demonstration_action_unsupported")
    if physical["click_kind"] == "double":
        _double_click_physical(receipt)
        if not valid_double_dispatch(receipt.get("original_dispatch")):
            raise ValueError("function_demonstration_double_click_unproven")
    elif (any(key in receipt for key in ("physical_clicks", "double_click_settings"))
            or type(receipt.get("original_dispatch")) is dict
            and receipt["original_dispatch"].get("click_count") == 2):
        raise ValueError("function_demonstration_action_unsupported")
    return deepcopy(physical)


def demonstration_binding(receipt):
    """Check the recorded frames against their own original native observation."""
    identity = _identity(receipt.get("window_identity"))
    fact = validate_native_identity_fact(receipt.get("native_identity"),
        target_window_handle=identity["handle"], expected_process_id=identity["process_id"])
    if fact is None or fact["process_create_time"] != identity["process_create_time"]:
        raise ValueError("function_demonstration_native_identity_invalid")
    application = application_from_native_fact(fact)
    for role in ("before", "after", "stability_witness"):
        if role == "stability_witness" and role not in receipt:
            continue
        frame = receipt.get(role)
        if (type(frame) is not dict or frame.get("window_identity") != identity
                or frame.get("window_rect") != receipt.get("window_rect")
                or frame.get("application") != application):
            raise ValueError("function_demonstration_frame_identity_changed")
    return identity, fact, application


def propose_demonstration_step(session_dir, library_root, request, *, observed=False):
    required = {"recording_id", "event_id", "goal", "target_bbox"}
    if (type(request) is not dict or not required <= set(request)
            or set(request) - required - {"anchor_bbox", "after_bbox"}
            or type(request["goal"]) is not str or not request["goal"].strip()
            or len(request["goal"]) > 2000):
        raise ValueError("function_demonstration_request_invalid")
    session = Path(session_dir).resolve()
    receipt, path = read_demonstration(session, request["recording_id"], request["event_id"], observed=observed)
    if not observed and (receipt.get("status") != "recorded" or receipt.get("action_executed") is not True
            or receipt.get("dispatch_attempted") is not True
            or receipt.get("observation_settled") is not True or receipt.get("gaps") != []
            or receipt.get("error") is not None):
        raise ValueError("function_demonstration_incomplete")
    identity, fact, application = demonstration_binding(receipt)
    physical = validate_observed_click(receipt) if observed else validate_demonstration_action(receipt)
    if observed:
        # The first stable acquisition can have its own file. Check its bytes
        # before using the later matching acquisition as evidence of stability.
        _image(session, receipt["stability_witness"])
    frames = {}
    for view in ("before", "after"):
        frame = deepcopy(receipt.get(view))
        frame["status"] = "referenced"
        _, size = _image(session, frame)
        if frame.get("image_size") != {"width": size[0], "height": size[1]}:
            raise ValueError("function_demonstration_frame_size_changed")
        if observed:
            rect = frame.get("window_rect")
            if (not isinstance(rect, list) or len(rect) != 4 or any(type(value) is not int for value in rect)
                    or [rect[2] - rect[0], rect[3] - rect[1]] != size):
                raise ValueError("function_demonstration_frame_size_changed")
        if view == "before" and not (0 <= physical["position"][0] < size[0]
                                      and 0 <= physical["position"][1] < size[1]):
            raise ValueError("function_demonstration_position_outside_frame")
        frames[view] = frame
    if observed:
        size = frames["before"]["image_size"]
        x, y, width, height = _box(request["target_bbox"], [size["width"], size["height"]], "target_bbox")
        px, py = physical["position"]
        if not (x <= px < x + width and y <= py < y + height):
            raise ValueError("function_observed_click_outside_target")
    digest = content_hash(receipt)
    source_id = "learning-" + content_hash([session.name, request["recording_id"], digest])[:32]
    action = {"kind": "click", "goal": request["goal"], "click_kind": physical["click_kind"]}
    # This is an archive projection of a manual source, explicitly not a model
    # execution event. The goal is a human authoring annotation of that click.
    event = {"contract_version": "function_demonstration_event.v1", "kind": "manual_demonstration",
        "operation": "recorded_click", "learning_id": source_id, "request_id": request["event_id"],
        "recording_id": request["recording_id"], "source": receipt["source"], "receipt_sha256": digest,
        "original_demonstration": deepcopy(receipt), "action_hints": deepcopy(action),
        "target_before": deepcopy(fact), "action_executed": receipt["action_executed"],
        **({"dispatch_attempted": False} if observed else {}),
        "task_effect_verified": None, **frames}
    return _build_candidate(session, library_root, request, identity=request["event_id"], event=event,
        receipt_sha=digest, source_id=source_id, action=action, parameters={}, application=application,
        source_window_identity=identity,
        source_factory=lambda record: _DemonstrationSource(session, path, receipt, event, record),
        source_details={"source": receipt["source"], "recording_id": request["recording_id"],
                        "event_id": request["event_id"], "receipt_sha256": digest})
