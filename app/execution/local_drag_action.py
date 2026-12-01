"""A fresh, session-bound drag through the maintained owner and input gates."""
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from threading import get_ident
import json
import time

from PIL import Image, ImageChops

from app.api.models.response import APIResponse, ErrorModel
from app.execution.local_action_contract import LocalDragRequest


_DRAG_SCOPE = ContextVar("local_session_drag", default=None)
_TTL_SECONDS = 180


def load_session_drag_target(session_directory, request, target, execution_request_id):
    """Host-only binding; public requests never supply a screenshot path or permit."""
    from app.core.instant_attachment_transport import _validate_request_id
    _validate_request_id(execution_request_id)
    return SessionDragTarget(session_directory, request, target, execution_request_id)


class SessionDragTarget:
    def __init__(self, session_directory, request, target, execution_request_id):
        self.root = Path(session_directory).resolve()
        self.request = LocalDragRequest.model_validate(request).model_dump()
        self.target = deepcopy(target)
        self.execution_request_id = execution_request_id
        self._claimed = False
        self._validated = False
        self._source = None
        self._expires_at = None

    def _read_source(self):
        from app.core.json_snapshot import read_json_snapshot
        source_id = self.request["source_request_id"]
        response_path = self.root / "responses" / (source_id + ".json")
        source = read_json_snapshot(response_path)
        if (source.get("status") != "returned"
                or (source.get("command") or {}).get("kind") not in {"capture", "select"}):
            raise ValueError("drag_original_capture_receipt_required")
        capture = source.get("observation")
        if (not isinstance(capture, dict)
                or capture.get("capture_id") != self.request["source_capture_id"]
                or capture.get("sha256") != self.request["source_sha256"]):
            raise ValueError("drag_original_capture_binding_mismatch")
        finished = datetime.fromisoformat(source["finished_at"])
        if finished.tzinfo is None:
            raise ValueError("drag_capture_time_invalid")
        self._expires_at = finished.timestamp() + _TTL_SECONDS
        if not finished.timestamp() <= time.time() < self._expires_at:
            raise ValueError("drag_original_capture_expired")
        image_path = Path(capture["image_path"]).resolve()
        if image_path.parent != (self.root / "captures").resolve():
            raise ValueError("drag_original_capture_session_mismatch")
        if capture.get("roi") is not None:
            raise ValueError("drag_full_window_capture_required")
        self._source = deepcopy(capture)

    def _original(self):
        capture = self._source
        pixels = Path(capture["image_path"]).read_bytes()
        if sha256(pixels).hexdigest() != self.request["source_sha256"]:
            raise ValueError("drag_original_capture_hash_mismatch")
        with Image.open(BytesIO(pixels)) as image:
            if image.format != "PNG":
                raise ValueError("drag_original_png_required")
            image.load()
            return image.convert("RGB")

    def validate(self, manager, identity, window_rect, capture):
        """Validate at the original owner, before any movement or button input."""
        from app.core.local_input_policy import require_local_operator_input
        if not require_local_operator_input(manager):
            raise PermissionError("drag_local_input_scope_required")
        if self._claimed:
            raise ValueError("drag_original_capture_already_consumed")
        self._read_source()
        source = self._source
        expected = {"handle": identity["target_window_handle"], "process_id": identity["process_id"],
                    "process_create_time": identity["process_create_time"]}
        if (not isinstance(self.target, dict)
                or any(self.target.get(k) != expected[k] for k in ("handle", "process_id"))
                or source.get("window_identity") != expected):
            raise ValueError("drag_original_window_identity_changed")
        if source.get("window_rect") != list(window_rect) or capture.get("window_rect") != list(window_rect):
            raise ValueError("drag_original_window_geometry_changed")
        width, height = window_rect[2] - window_rect[0], window_rect[3] - window_rect[1]
        for frame in (source, capture):
            visibility = frame.get("capture_visibility") or {}
            if (frame.get("image_width") != width or frame.get("image_height") != height
                    or frame.get("roi") is not None or visibility.get("allowed") is not True
                    or visibility.get("masked") is not False
                    or visibility.get("coordinate_space") != "window"):
                raise ValueError("drag_visible_full_window_required")
        if self.request["start"] == self.request["end"]:
            raise ValueError("drag_distinct_endpoints_required")
        for point in (self.request["start"], self.request["end"]):
            if not 0 <= point["x"] < width or not 0 <= point["y"] < height:
                raise ValueError("drag_endpoint_outside_original_capture")
        self._compare(capture)
        self._validated = True

    def _compare(self, capture):
        before = self._original()
        current_bytes = Path(capture["image_path"]).read_bytes()
        if sha256(current_bytes).hexdigest() != capture.get("sha256"):
            raise ValueError("drag_current_capture_hash_mismatch")
        with Image.open(BytesIO(current_bytes)) as image:
            after = image.convert("RGB")
        if before.size != after.size:
            raise ValueError("drag_original_viewport_changed")
        for point in (self.request["start"], self.request["end"]):
            x, y = point["x"], point["y"]
            box = (max(0, x - 16), max(0, y - 16), min(before.width, x + 17), min(before.height, y + 17))
            diff = ImageChops.difference(before.crop(box), after.crop(box))
            r, g, b = diff.split()
            maximum = ImageChops.lighter(ImageChops.lighter(r, g), b)
            changed = sum(maximum.histogram()[13:]) / ((box[2] - box[0]) * (box[3] - box[1]))
            if changed > .02:
                raise ValueError("drag_endpoint_region_changed")

    def claim(self):
        if not self._validated or self._claimed or time.time() >= self._expires_at:
            raise ValueError("drag_original_capture_unavailable")
        directory = self.root / "drag-claims"
        directory.mkdir(exist_ok=True)
        claim = directory / (self.request["source_capture_id"] + ".json")
        # Reserve durably before entering the backend. An interrupted attempt is
        # never recovered by replaying the same screenshot under another ID.
        with claim.open("x", encoding="utf-8") as stream:
            json.dump({"schema": "session_drag_claim.v1", "execution_request_id": self.execution_request_id,
                "request": self.request, "claimed_at": datetime.now(timezone.utc).isoformat()}, stream)
            stream.flush()
            import os
            os.fsync(stream.fileno())
        self._claimed = True


@contextmanager
def session_drag_scope(target, manager, identity, window_rect, capture, cancelled):
    if type(target) is not SessionDragTarget or _DRAG_SCOPE.get() is not None:
        raise ValueError("drag_session_target_required")
    state = {"target": target, "manager": manager, "identity": identity, "window_rect": window_rect,
             "capture": capture, "cancelled": cancelled, "thread": get_ident(), "active": True}
    token = _DRAG_SCOPE.set(state)
    try:
        yield
    finally:
        state["active"] = False
        _DRAG_SCOPE.reset(token)


def drag_local_action(request: LocalDragRequest) -> APIResponse:
    from app.core.input_controller import input_controller
    state = _DRAG_SCOPE.get()
    result = {"contract_version": "drag_action.v1", "automatic_retry_allowed": False,
              "start": request.start.model_dump(), "end": request.end.model_dump(),
              "duration_ms": request.duration_ms,
              "source_binding": {"source_request_id": request.source_request_id,
                  "source_capture_id": request.source_capture_id, "source_sha256": request.source_sha256},
              "execution_path": {"input_backend": "SendInput", "action_type": "drag", "action_executed": False}}
    try:
        if (state is None or not state["active"] or state["thread"] != get_ident()
                or state["target"].request != request.model_dump()):
            raise PermissionError("drag_session_owner_required")
        if state["cancelled"]():
            raise PermissionError("drag_cancelled_before_input")
        target = state["target"]
        target.validate(state["manager"], state["identity"], state["window_rect"], state["capture"])
        target.claim()

        def before_down():
            from app.core.local_input_policy import require_local_operator_input
            if not require_local_operator_input(state["manager"]) or state["cancelled"]():
                raise PermissionError("drag_input_authority_revoked")
            if time.time() >= target._expires_at:
                raise ValueError("drag_original_capture_expired")
            # Cursor positioning may change hover UI. Reobserve both endpoints
            # at the final down boundary rather than using the prior frame.
            from app.core.screenshot import ScreenshotService
            capture = ScreenshotService(window_manager=state["manager"],
                capture_dir=target.root / "captures").capture_window(focus_window=False, purpose="drag-pre-down")
            capture["sha256"] = sha256(Path(capture["image_path"]).read_bytes()).hexdigest()
            if (capture.get("window_rect") != list(state["window_rect"])
                    or capture.get("roi") is not None
                    or (capture.get("capture_visibility") or {}).get("allowed") is not True
                    or (capture.get("capture_visibility") or {}).get("masked") is not False):
                raise ValueError("drag_original_window_geometry_changed")
            target._compare(capture)

        result["drag_result"] = input_controller.drag_path(
            [(request.start.x, request.start.y), (request.end.x, request.end.y)],
            duration_ms=request.duration_ms, pre_input_validator=before_down, cancelled=state["cancelled"])
        result["execution_path"]["action_executed"] = True
        result["dispatch_status"] = "completed"
        result["source_capture_id"] = request.source_capture_id
        return APIResponse(success=True, message="Drag dispatched; inspect the original result image", data=result)
    except Exception as error:
        sequence = getattr(error, "drag_sequence", None)
        if isinstance(sequence, dict):
            result["drag_sequence"] = deepcopy(sequence)
        attempted = sequence is not None and (sequence.get("input_attempted") is True
            or sequence.get("pointer_move_attempted") is True)
        result["execution_path"]["action_executed"] = None if attempted else False
        result["dispatch_status"] = "unknown" if attempted else "not_dispatched"
        result["input_started"] = None if attempted else False
        result["reason"] = str(error)
        return APIResponse(success=False, message="Drag stopped; inspect the original receipt without replaying input",
            data=result, error=ErrorModel(code="drag_dispatch_failed", details=str(error)))


def drag_rejected_before_dispatch(response):
    data = response.get("data") or {}
    return (response.get("success") is False and data.get("contract_version") == "drag_action.v1"
        and (response.get("error") or {}).get("code") == "drag_dispatch_failed"
        and data.get("dispatch_status") == "not_dispatched" and data.get("input_started") is False
        and (data.get("execution_path") or {}).get("action_executed") is False)
