"""Read-only return to a previously selected Windows owner after a modal exit.

The live host supplies the original in-process result, never a caller-supplied
receipt. A new frame of the owner says nothing about the effect of the key.
"""
from __future__ import annotations

from math import isfinite

from app.agent.native_identity import validate_native_identity_fact
from app.function_memory.studio_shortcuts import read_window_identity, window_pair


def _relationship(parent, dialog, *, closed):
    """Require one visible standard modal dialog, or its complete disappearance."""
    import win32gui

    owner, child = parent["handle"], dialog["handle"]
    if (read_window_identity(owner) != parent or read_window_identity() != (parent if closed else dialog)
            or bool(win32gui.IsWindowEnabled(owner)) != closed
            or (closed and win32gui.IsWindow(child))):
        return False
    owned = []

    def collect(handle, _):
        # Do not infer the owner from the title or process. System dialogs
        # can run in another process; nested confirmation dialogs are a stop.
        if (handle != owner and win32gui.IsWindowVisible(handle)
                and win32gui.GetClassName(handle) == "#32770"
                and win32gui.GetWindow(handle, 4)  # GW_OWNER
                and win32gui.GetAncestor(handle, 3) == owner):  # GA_ROOTOWNER
            owned.append(handle)
        return True

    win32gui.EnumWindows(collect, None)
    return (not owned if closed else owned == [child] and bool(win32gui.IsWindowEnabled(child)))


def _completed(step, dialog, request):
    """As for FileDialogReturn, include the vanished-dialog observation case."""
    if request is None:
        # Only the existing protected close route can supply this in-process
        # receipt. A close request, modal wait or failed cleanup is insufficient.
        return (step.get("status") == "window_closed" and step.get("success") is True
                and step.get("close_requested") is True and step.get("automatic_retry_allowed") is False
                and step.get("window_cleanup_verified", True) is True)
    identity = validate_native_identity_fact(step.get("target_identity"),
        target_window_handle=dialog["handle"], expected_process_id=dialog["process_id"])
    response = step["response"]
    data = response["data"]
    dispatch = data["key_dispatch"]
    events = dispatch["events"]
    if not isinstance(events, list) or len(events) != 2:
        return False
    previous = 0
    for row, expected in zip(events, ("started", "completed")):
        elapsed = row.get("elapsed_ms")
        if (row.get("status") != expected or type(elapsed) not in (float, int)
                or not isfinite(elapsed) or elapsed < previous):
            return False
        previous = elapsed
    return (identity is not None and identity["process_create_time"] == dialog["process_create_time"]
            and step.get("contract_version") == "local_direct_step_v1" and step.get("operation") == "press_key"
            and step.get("status") in (None, "returned", "completed", "success")
            and all(step["request"].get(k) == request[k] for k in ("key", "x", "y"))
            and step.get("local_input_scope_closed") is True and step.get("automatic_retry_allowed") is False
            and all(row.get("action_executed", True) is True for row in
                    (step, data, data.get("execution_path") or {}))
            and not step.get("decision_judgment") and data.get("text_retyped") is False
            and not step.get("result_unknown") and not step.get("observation", {}).get("condition")
            and (step["phase"], step["observation"]["status"]) in {
                ("returned_observation_unavailable", "unavailable"), ("returned", "captured")}
            and response.get("success") is True and data.get("pressed") is True
            and data.get("window_handle") == dialog["handle"]
            and data.get("key") == dispatch.get("key") == request["key"]
            and dispatch.get("point") == {k: request[k] for k in ("x", "y")}
            and dispatch.get("schema") == "key_dispatch.v1" and dispatch.get("dispatch") == "completed"
            and dispatch.get("input_started") is True and dispatch.get("action_executed") is True
            and dispatch.get("artifact_is_authorization") is False)


class ModalReturn:
    """One session, one previously selected owner, one explicitly selected dialog."""

    def __init__(self):
        self.selected = self.parent = None

    def before_select(self, target):
        """Only an already foreground dialog can be a return candidate."""
        pinned = self.parent or self.selected
        current = self.selected
        self.selected = self.parent = None
        if current and window_pair(target) == window_pair(current):
            return pinned, read_window_identity()
        return None

    def on_selected(self, target, previous=None):
        current = read_window_identity()
        self.selected = current if (current and window_pair(current) == window_pair(target)
            and target.get("process_create_time", current["process_create_time"]) == current["process_create_time"]) else None
        self.parent = None
        if self.selected and previous:
            parent, foreground = previous
            if parent != current and current == foreground:
                try:
                    if _relationship(parent, current, closed=False):
                        self.parent = parent
                except Exception:
                    # A denied or racing Win32 query never upgrades a selection.
                    pass

    def prepare(self, target, command):
        """Consume before dispatch. Exceptions and unproven results cannot reuse the ticket."""
        if not self.parent:
            return None
        if command["kind"] == "close_launched_window":
            if window_pair(command) != window_pair(self.selected):
                return None
            request = None
        elif command["kind"] == "step" and command["operation"] == "press_key" and command["request"].get(
                "key") in ("Enter", "Escape"):
            request = command["request"].copy()
        else:
            return None
        parent, dialog = self.parent, self.selected
        self.parent = None
        if (window_pair(target) != window_pair(dialog)
                or any(command.get(k) is not None for k in ("decision_check", "action_review", "observation_condition"))
                or ((request or {}).get("metadata") or {}).get("decision_check") is not None):
            return None
        try:
            if _relationship(parent, dialog, closed=False):
                return parent, dialog, request
        except Exception:
            pass
        return None

    def finish(self, ticket, response, bind_and_capture):
        """Bind without activation, verify the new frame, then commit the session target."""
        parent, dialog, request = ticket
        step = response["result"]
        returned = step["window_return"] = {
            "status": "not_restored", "operation": "press_key" if request else "close_launched_window",
            "dialog": dialog, "reason": "dispatch_unconfirmed",
            "effect_verified": False, "authorizes_action": False, "automatic_retry_allowed": False}
        if request:
            returned["key"] = request["key"]
        try:
            if not _completed(step, dialog, request):
                return None
            returned["reason"] = "owner_not_confirmed"
            if not _relationship(parent, dialog, closed=True):
                return None
            returned["reason"] = "owner_capture_unconfirmed"
            window, image = bind_and_capture(parent)
            if (any(window.get(k) != v for k, v in parent.items()) or image.get("window_identity") != parent
                    or not all(image.get(k) for k in ("image_path", "capture_id", "sha256"))
                    or not _relationship(parent, dialog, closed=True)):
                return None
        except Exception:
            # Never replace the original input result with a capture error.
            return None
        image = {**image, "observation_stage": "parent_return"}
        returned.update(status="parent_restored", reason="owner_foreground", window=parent, capture=image)
        # instant_image(after) uses the top-level frame. Preserve the original
        # dialog observation, including its unavailable status, inside the step.
        response["observation"] = image
        self.selected = parent
        return window


def project_window_return(receipt):
    """Keep the public after-image and review instructions on the same frame."""
    returned = receipt["result"]["window_return"]
    review = receipt.setdefault("agent_review", {"verified": None, "judged_by": "agent",
        "automatic_retry_allowed": False})
    summary = review["window_return"] = {k: v for k, v in returned.items() if k != "capture"}
    frame = returned.get("capture")
    fields = ("image_path", "sha256", "capture_id", "window_identity")
    if (receipt["operation_succeeded"] is not True or returned.get("status") != "parent_restored"
            or not isinstance(frame, dict) or not all(frame.get(k) for k in fields)
            or frame != receipt.get("observation") or frame.get("window_identity") != returned.get("window")
            or frame.get("observation_stage") != "parent_return"):
        summary["status"] = "not_restored"
        review["status"] = "evidence_incomplete"
        review["next"] = ("Pause and inspect the original receipt. Return to the owner was not "
            "confirmed. Explicitly verify and select the intended window. Do not replay the action.")
        return
    review.pop("recovery", None)
    review["status"] = "awaiting_agent_review"
    review["after"] = {
        "tool": "instant_image", "arguments": {"request_id": receipt["request_id"], "view": "after"},
        "frame_id": "parent_return", "observation_stage": "parent_return",
        "available": True, "render_completion_verified": False, **{k: frame[k] for k in fields}}
    if "before" in review:
        review["comparison"] = {"frame_pair": ["before_input", "parent_return"],
            "diff_available": False, "reason": "different_windows"}
        if not review["before"].get("available"):
            review["status"] = "evidence_incomplete"
    review["next"] = ("The original owner is selected. Check its new image and the task effect "
        "before continuing. A closed dialog proves neither success nor cancellation. Do not replay.")
