"""Return from one authorized Windows file picker on one ExecutionClient.

Construct while the original app is foreground, before opening the picker.
The caller inspects bind_picker()'s original image, enters the authorized path,
checks it, and sends a single Enter with confirmation_id and detail="full".
Pass that receipt to verify_return(). This helper never sends any input, takes
focus, chooses a file, or submits a form. An uncertain result is a stop.
"""
from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
from inspect import isawaitable
from pathlib import PureWindowsPath
from uuid import uuid4

from app.agent.native_identity import validate_native_identity_fact
from app.core.artifact_paths import read_artifact_bytes
from app.execution.task_plan_contract import validate_task_plan_target
from app.function_memory.studio_shortcuts import read_window_identity


class FileDialogError(ValueError):
    """Inspect the original request before any further action. Never replay Enter."""

    def __init__(self, reason, request_id=None):
        self.reason = reason
        self.request_id = request_id
        super().__init__(reason)


def _require(condition, reason, request_id=None):
    if not condition:
        raise FileDialogError(reason, request_id)


async def _invoke(fn, *args):
    value = fn(*args)
    return await value if isawaitable(value) else value


def _owned_picker(handle, parent):
    # Discovery has no owner metadata. Do not infer ownership from the title,
    # the browser PID, or a newly appearing foreground window alone.
    import win32gui
    return (win32gui.GetClassName(handle) == "#32770"
            and bool(win32gui.GetWindow(handle, 4))  # GW_OWNER
            and win32gui.GetAncestor(handle, 3) == parent)  # GA_ROOTOWNER


def _gone(handle):
    import win32gui
    return not win32gui.IsWindow(handle)


def _confirmed(receipt, expected, picker):
    """The original dialog can vanish before the normal after-image is available."""
    step = receipt["result"]
    identity = validate_native_identity_fact(step.get("target_identity"),
        target_window_handle=picker["handle"], expected_process_id=picker["process_id"])
    response = step["response"]
    key = response["data"]
    dispatch = key["key_dispatch"]
    condition = (receipt.get("agent_review") or {}).get("after", {}).get("result_condition")
    return (receipt.get("request_id") == expected and receipt.get("original_request_id", expected) == expected
            and receipt.get("status") == "returned" and receipt.get("client_state", "terminal") == "terminal"
            and receipt.get("operation_succeeded") is True and receipt.get("input_route_succeeded") is True
            and receipt.get("action_executed", True) is True and step.get("action_executed", True) is True
            and condition in (None, "condition_met")
            and not (receipt.get("decision_judgment") or step.get("decision_judgment"))
            and step.get("contract_version") == "local_direct_step_v1" and step.get("operation") == "press_key"
            and step.get("local_input_scope_closed") is True and step.get("automatic_retry_allowed") is False
            and (step.get("phase"), step["observation"].get("status")) in {
                ("returned_observation_unavailable", "unavailable"), ("returned", "captured")}
            and identity is not None and identity["process_create_time"] == picker["process_create_time"]
            and response.get("success") is True and key.get("pressed") is True
            and key.get("key") == "Enter" and key.get("window_handle") == picker["handle"]
            and dispatch.get("schema") == "key_dispatch.v1" and dispatch.get("key") == "Enter"
            and dispatch.get("dispatch") == "completed" and dispatch.get("action_executed") is True)


class FileDialogReturn:
    """Single-use read-only handoff for a local Windows ExecutionClient.execute."""

    def __init__(self, execute, *, parent, expected_filename):
        _require(isinstance(expected_filename, str) and expected_filename.strip()
                 and PureWindowsPath(expected_filename).name == expected_filename
                 and expected_filename != ".." and ":" not in expected_filename, "filename_invalid")
        try:
            self._parent = validate_task_plan_target(parent)
        except ValueError as exc:
            raise FileDialogError("parent_identity_invalid") from exc
        _require(read_window_identity() == self._parent, "parent_not_foreground")
        self._execute = execute
        self._filename = expected_filename
        self._picker = None
        self._state = "parent"
        self.confirmation_id = "file-confirm-" + uuid4().hex
        self._request_id = None

    @property
    def picker(self):
        return self._picker.copy() if self._picker else None

    async def _read(self, kind, **fields):
        self._request_id = "file-" + kind + "-" + uuid4().hex
        reply = await _invoke(self._execute, {"request_id": self._request_id, "detail": "full",
                              "command": {"kind": kind, **fields}})
        _require(reply.get("request_id") == self._request_id and reply.get("status") == "returned"
                 and reply.get("operation_succeeded") is True, kind + "_unconfirmed", self._request_id)
        return reply

    def _check_windows(self, target, opening):
        _require(read_window_identity(self._parent["handle"]) == self._parent
                 and read_window_identity() == target, "window_changed", self._request_id)
        if opening:
            _require(_owned_picker(target["handle"], self._parent["handle"]),
                     "picker_owner_changed", self._request_id)
        else:
            _require(_gone(self._picker["handle"]), "picker_not_closed", self._request_id)

    async def _bind(self, *, opening):
        result = (await self._read("discover"))["result"]
        windows = result["running_windows"]
        parent = self._parent["handle"]
        by_handle = {row["handle"]: row["process_id"] for row in windows}
        _require(result.get("contract_version") == "native_application_discovery_v1"
                 and len(by_handle) == len(windows) and by_handle.get(parent) == self._parent["process_id"],
                 "parent_not_unique", self._request_id)
        owned = [h for h in by_handle if h != parent and _owned_picker(h, parent)]
        if opening:
            target = read_window_identity()
            _require(target and owned == [target["handle"]] and by_handle[owned[0]] == target["process_id"],
                     "picker_not_unique_or_foreground", self._request_id)
        else:
            target = self._parent
            _require(not owned and self._picker["handle"] not in by_handle, "picker_not_closed", self._request_id)
        self._check_windows(target, opening)
        # This variant binds an already foreground window. It never steals focus
        # from a different tab, application or intervening confirmation dialog.
        selected = (await self._read("select", handle=target["handle"], process_id=target["process_id"],
                                    expected_window_identity=target.copy()))["result"]
        _require(selected.get("status") == "bound_foreground"
                 and all(selected["window"].get(k) == v for k, v in target.items()),
                 "selection_mismatch", self._request_id)
        captured = await self._read("capture")
        image = captured["observation"]
        _require(image.get("window_identity") == target and image.get("capture_id")
                 and sha256(read_artifact_bytes(image["image_path"])).hexdigest() == image.get("sha256"),
                 "capture_mismatch", self._request_id)
        self._check_windows(target, opening)
        if opening:
            self._picker = target
        return captured

    async def bind_picker(self):
        """Return the original capture for the caller's file-dialog and path checks."""
        _require(self._state == "parent", "picker_already_attempted", self._request_id)
        self._state = "stopped"
        try:
            captured = await self._bind(opening=True)
        except FileDialogError:
            raise
        except Exception as exc:
            raise FileDialogError("picker_unconfirmed", self._request_id) from exc
        self._state = "picker"
        return captured

    async def verify_return(self, enter_receipt, *, verify_attachment):
        """Require an explicit positive check of the correct page, field and file.

        The callback receives (fresh full capture receipt, expected basename).
        Missing, duplicate, stale or still-uploading attachments are uncertain.
        Nothing here can establish that the website persisted or submitted a form.
        """
        _require(self._state == "picker", "return_not_available", self._request_id)
        self._state = "stopped"
        self._request_id = self.confirmation_id
        try:
            _require(_confirmed(enter_receipt, self.confirmation_id, self._picker),
                     "confirmation_unproven", self.confirmation_id)
            returned = enter_receipt["result"].get("window_return")
            if returned is None:
                captured = await self._bind(opening=False)
            else:
                # New hosts can provide an owner frame on the original Enter
                # receipt. Never discard conflicting evidence or repeat Enter.
                self._check_windows(self._parent, False)
                frame = returned.get("capture") or {}
                _require(returned.get("status") == "parent_restored"
                         and returned.get("operation") == "press_key" and returned.get("key") == "Enter"
                         and returned.get("effect_verified") is False and returned.get("authorizes_action") is False
                         and returned.get("dialog") == self._picker and returned.get("window") == self._parent
                         and frame == enter_receipt.get("observation")
                         and frame.get("window_identity") == self._parent and frame.get("capture_id")
                         and frame.get("observation_stage") == "parent_return"
                         and sha256(read_artifact_bytes(frame["image_path"])).hexdigest() == frame["sha256"],
                         "return_unconfirmed", self.confirmation_id)
                captured = enter_receipt
            image = captured["observation"]
            path, digest = image["image_path"], image["sha256"]
            verdict = await _invoke(verify_attachment, deepcopy(captured), self._filename)
            _require(verdict is True, "attachment_unconfirmed", self._request_id)
            _require(sha256(read_artifact_bytes(path)).hexdigest() == digest,
                     "capture_changed", self._request_id)
            self._check_windows(self._parent, False)
        except FileDialogError:
            raise
        except Exception as exc:
            raise FileDialogError("return_unconfirmed", self._request_id) from exc
        return {"status": "verified", "verified": True, "scope": "visible_attachment",
                "capture": captured, "confirmation_id": self.confirmation_id}
