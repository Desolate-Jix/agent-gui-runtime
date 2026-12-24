"""Local learning UI controller over one maintained Runtime session.

Editing and image reads never dispatch input. Long actions are submitted once;
state polling reads their original receipts so cancellation remains available.
"""
from copy import deepcopy
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from threading import RLock
from uuid import uuid4

from app.core.json_snapshot import read_json_snapshot, write_json_snapshot
from app.desktop_review.external_mapping import canonical_json_bytes
from .catalog import FunctionMemoryCatalog, _definition, _exclusive, _text, _STUDIO_DEFAULT_COPY as _DEFAULT_COPY
from .capability import validate_function_contract
from .image_editor import read_step_edit_context, propose_step_edit
from .result_review import apply_result_instruction
from .service import FunctionMemoryService
from .studio_shortcuts import RecordingShortcut
from .automation_settings import (learning_enabled, learning_preferences, live_assistance_enabled,
                                  set_learning_enabled, set_live_assistance_enabled)


def _same_application(left, right):
    return {key: value.casefold() for key, value in left.items()} == {key: value.casefold() for key, value in right.items()}


def _generated_fields(draft):
    """Keep only explicitly sourced defaults still bound to their original value."""
    result = {}
    sources = draft.get("generated_content")
    for field, source in (sources if type(sources) is dict else {}).items():
        if field not in _DEFAULT_COPY or type(source) is not dict:
            continue
        key, *values = _DEFAULT_COPY[field]
        current = draft.get(field)
        if type(current) is list:
            index = source.get("index")
            current = current[index] if type(index) is int and 0 <= index < len(current) else None
        if source.get("key") == key and source.get("value") in values and source["value"] == current:
            result[field] = deepcopy(source)
    return result


class FunctionStudio:
    def __init__(self, root, data_root, *, session_factory=None, shared_session=None):
        self.root, self.data_root = Path(root).resolve(), Path(data_root).resolve()
        self.library_root = self.data_root / "memory-library"
        self.catalog = FunctionMemoryCatalog(self.library_root / "function-memory")
        self.draft_root = self.data_root / "function-studio" / "drafts"
        if shared_session is not None and session_factory is not None:
            raise ValueError("studio_session_source_ambiguous")
        if shared_session is not None and Path(shared_session.data_root).resolve() != self.data_root:
            raise ValueError("studio_shared_session_data_root_mismatch")
        self._factory = session_factory
        self._shared_session = shared_session is not None
        self.lock = RLock()
        self.session = shared_session
        self.windows, self.images, self.pending = [], {}, {}
        self._receipt_states = {}
        self.draft, self.entry, self.run = None, None, None
        self.recording = {"state": "idle", "event_count": 0}
        self.runtime_import = {"sessions": [], "session_id": None, "sources": []}
        self.error, self.read_only = None, False
        self._status = {}
        self._last_run_id = None
        self._connect_failed = False
        self._recovery_connect_failed = False
        self._recovery_binding = None
        self._storage_depth = 0
        self._saved_state = None
        self._working_titles = {}
        self._editor_id = uuid4().hex
        self._auto_recording = None
        self._learning_result = None
        self._recording_shortcut = RecordingShortcut(self)
        self._ui_language = "zh-CN"
        self._restore()

    def set_ui_language(self, language, *, recording_id=None):
        """Update presentation only, without draft storage or command admission."""
        if language not in ("zh-CN", "en"):
            raise ValueError("studio_ui_language_invalid")
        with self.lock:
            self._ui_language = language
            published = False
            if (self.session and self.session.session and recording_id
                    and self.recording.get("recording_indicator") == "visible"
                    and (self.draft or {}).get("recording_editor_id") == self._editor_id):
                live = self.session.status().get("function_recording") or {}
                if (live.get("recording_id") == recording_id and live.get("state") == "recording"
                        and live.get("recording_indicator") == "visible" and live.get("display_language_supported") is True):
                    write_json_snapshot(Path(self.session.session) / "function-recording-display.json",
                        {"recording_id": recording_id, "ui_language": language})
                    published = True
            return {"ui_language": language, "recording_indicator_updated": published}

    def set_learning_enabled(self, enabled):
        """Persist the shared opt-in without editing drafts or submitting input."""
        with self.lock:
            set_learning_enabled(self.library_root, enabled)
            return {"automation": {"learning_enabled": learning_enabled(self.library_root)}}

    def set_live_assistance_enabled(self, enabled):
        """Only store the preference. No recording, model calls or input permissions."""
        with self.lock:
            set_live_assistance_enabled(self.library_root, enabled)
            learning, live = learning_preferences(self.library_root)
            return {"automation": {"learning_enabled": learning}, "live_assistance_enabled": live}

    def _recording_language_fields(self):
        # An attached older executor must keep receiving its original protocol.
        return {"ui_language": self._ui_language} if (
            self._status.get("function_recording") or {}).get("display_language_supported") is True else {}

    def _read_saved_draft(self, state):
        if state is None:
            return None, None, {}
        if type(state) is not dict:
            raise ValueError("studio_saved_draft_invalid")
        name = state["draft_id"]
        import re
        if type(name) is not str or not re.fullmatch(r"draft-[0-9a-f]{32}", name):
            raise ValueError("studio_saved_draft_invalid")
        # Old installations stored the draft separately. New snapshots publish
        # content and image bindings with one atomic current.json replacement.
        try:
            draft = deepcopy(state["draft"]) if "draft" in state else read_json_snapshot(
                self.draft_root / (name + ".json"))
        except FileNotFoundError as error:
            raise ValueError("studio_saved_draft_missing") from error
        required = {"draft_id", "memory_id", "title", "goal", "agent_prepares", "business_checklist", "steps", "dirty"}
        if (type(draft) is not dict or not required <= set(draft) or draft.get("draft_id") != name
                or type(draft["steps"]) is not list or any(type(row) is not dict or "step_id" not in row for row in draft["steps"])):
            raise ValueError("studio_saved_draft_invalid")
        images = {}
        registry = state.get("images", {})
        if type(registry) is not dict:
            raise ValueError("studio_saved_draft_invalid")
        for identity, item in registry.items():
            image = Path(item["path"]).resolve()
            if not image.is_relative_to(self.data_root):
                raise ValueError("studio_image_outside_data_root")
            images[identity] = (image, item["sha256"])
        entry = None
        if draft.get("revision_sha256"):
            try:
                entry = self.catalog.get(draft["memory_id"], draft["revision_sha256"])
            except (OSError, ValueError, KeyError, TypeError):
                # The editable snapshot and its original image bindings remain
                # readable; state() decides which catalog actions are available.
                pass
        return draft, entry, images

    def _restore(self):
        pointer = self.draft_root.parent / "current.json"
        if not pointer.is_file():
            return
        try:
            state = read_json_snapshot(pointer)
            self.draft, self.entry, self.images = self._read_saved_draft(state)
            self._saved_state = state
            if self.draft.get("retake"):
                self.pending.update(self.draft["retake"].get("pending_requests", {}))
                self._refresh_retake_archive()
        except (OSError, ValueError, KeyError, TypeError):
            self.draft = self.entry = None
            self.error = "上次草稿无法恢复，原文件已保留；可以打开已保存的功能。"

    @contextmanager
    def _storage(self):
        # Reentrant within this controller; the existing OS-backed lock also
        # serializes independent editors using the same data directory.
        if self._storage_depth:
            yield
            return
        with _exclusive(self.draft_root.parent):
            self._storage_depth = 1
            try:
                pointer = self.draft_root.parent / "current.json"
                try:
                    try:
                        saved = read_json_snapshot(pointer)
                    except FileNotFoundError:
                        saved = None
                    if saved != self._saved_state:
                        draft, entry, images = self._read_saved_draft(saved)
                        self.draft, self.entry = draft, entry
                        self.images.update(images)
                        self._saved_state = saved
                except (ValueError, KeyError, TypeError):
                    self.draft = self.entry = None
                    self._saved_state = None
                    self.error = "上次草稿无法恢复，原文件已保留；可以打开已保存的功能。"
                # Runtime/session ownership, pending original IDs and active
                # recording state belong to this controller, not the editor.
                yield
            finally:
                self._storage_depth = 0

    def _persist(self, *, draft=None, images=None):
        with self.lock, self._storage():
            implicit = draft is None
            draft = self.draft if implicit else draft
            images = self.images if images is None else images
            if draft is None:
                return
            saved = {"draft_id": draft["draft_id"], "draft": deepcopy(draft),
                "images": {key: {"path": str(path), "sha256": digest}
                    for key, (path, digest) in images.items()}}
            try:
                write_json_snapshot(self.draft_root.parent / "current.json", saved)
            except OSError:
                if implicit:
                    self.draft, self.entry, images = self._read_saved_draft(self._saved_state)
                    self.images.update(images)
                raise
            self._saved_state = saved

    def _image(self, frame, *, images=None, session_dir=None):
        if not frame or not frame.get("image_path"):
            return None
        path = Path(frame["image_path"])
        if session_dir is None and self.session:
            session_dir = self.session.session
        if not path.is_absolute() and session_dir:
            path = Path(session_dir) / path
        path = path.resolve()
        if not path.is_relative_to(self.data_root):
            raise ValueError("studio_image_outside_data_root")
        digest = frame["sha256"]
        identity = sha256((str(path) + digest).encode()).hexdigest()
        size = frame.get("image_size") or frame.get("window_size") or frame
        registry = self.images if images is None else images
        registry[identity] = (path, digest)
        return {"url": "/api/images/" + identity,
                "width": size.get("width"), "height": size.get("height")}

    def _working_drafts(self):
        """List explicitly saved timelines independently of runnable revisions."""
        directory = self.draft_root / "working"
        result = []
        for path in directory.glob("draft-*.json"):
            try:
                stamp = path.stat().st_mtime_ns
                cached = self._working_titles.get(path.stem)
                if not cached or cached[0] != stamp:
                    state = read_json_snapshot(path)
                    draft = state["draft"]
                    if draft["draft_id"] != path.stem or state["draft_id"] != path.stem:
                        continue
                    cached = (stamp, {"draft_id": path.stem, "title": draft["title"],
                                      **({"memory_id": draft["memory_id"]} if draft.get("memory_id") else {}),
                                      **({"generated_title": True} if draft.get("generated_title") else {}),
                                      "step_count": len(draft["steps"]), "saved_at_ms": stamp // 1_000_000})
                    self._working_titles[path.stem] = cached
                result.append(cached[1])
            except (OSError, KeyError, ValueError, TypeError):
                continue
        return sorted(result, key=lambda item: item["saved_at_ms"], reverse=True)

    def _save_timeline(self):
        draft = deepcopy(self.draft)
        draft["timeline_saved_token"] = self._draft_edit_token()
        path = self.draft_root / "working" / (self.draft["draft_id"] + ".json")
        path.parent.mkdir(parents=True, exist_ok=True)
        write_json_snapshot(path, {**self._saved_state, "draft": draft})
        self._persist(draft=draft)
        self.draft = draft

    def _timeline_requires_work(self):
        for row in self.draft["steps"]:
            if (row.get("source") or {}).get("kind") != "observed_input":
                continue
            boxes = row.get("boxes")
            if (row.get("replay_status") != "candidate" or not isinstance(boxes, dict)
                    or any(boxes.get(name) is None for name in ("target_bbox", "anchor_bbox", "after_bbox"))):
                return True
        return False

    def image_bytes(self, image_id):
        with self.lock:
            if image_id not in self.images:
                raise ValueError("studio_image_unknown")
            path, digest = self.images[image_id]
            raw = path.read_bytes()
            if not path.resolve().is_relative_to(self.data_root) or sha256(raw).hexdigest() != digest:
                raise ValueError("studio_image_changed")
            return raw

    def _submit(self, command, purpose):
        if (self.session is None or not self.session.allow_local_input
                or self._connect_failed or self._recovery_connect_failed):
            raise PermissionError("请先勾选允许操作，再点「连接桌面」。")
        request_id = "studio-" + uuid4().hex
        # Register before submitting: an exception is not proof of no input.
        self.pending[request_id] = purpose
        retake = self.draft.get("retake") if self.draft else None
        if retake and purpose.startswith("recording"):
            retake.setdefault("pending_requests", {})[request_id] = purpose
            self._persist()
        elif purpose == "recording_start" and self.draft:
            self.draft["recording_start_request_id"] = request_id
            try:
                self._persist()
            except OSError:
                self.pending.pop(request_id, None)  # No submission was attempted.
                raise
        try:
            receipt = self.session.submit(request_id, command)
        except Exception as error:
            from app.core.instant_attachment_transport import InstantAdmissionError
            if isinstance(error, InstantAdmissionError):
                self.pending.pop(request_id, None)  # explicitly rejected before enqueue
                if retake:
                    retake["pending_requests"].pop(request_id, None)
                    if purpose == "recording_start":
                        retake["start_rejected"] = True
                    self._persist()
                elif purpose == "recording_start" and self.draft:
                    self.draft.pop("recording_session_dir", None)
                    self.draft.pop("recording_editor_id", None)
                    self.draft.pop("recording_start_request_id", None)
                    self.draft.pop("recording_host_identity", None)
                    self._persist()
            raise
        self._adopt(request_id, receipt)
        return request_id

    def _adopt(self, request_id, receipt):
        self._receipt_states[request_id] = receipt.get("status")
        if receipt.get("status") == "pending":
            return
        if receipt.get("status") in {"result_unknown", "not_found"}:
            return
        purpose = self.pending.pop(request_id, None)
        self._receipt_states.pop(request_id, None)
        retake = self.draft.get("retake") if self.draft else None
        if retake and request_id in retake.get("pending_requests", {}):
            retake["pending_requests"].pop(request_id)
            self._persist()
        if receipt.get("status") != "returned":
            self.error = receipt.get("error") or receipt.get("status") or "运行回执不可用，请检查原记录。"
            return
        result = receipt.get("result") or {}
        if purpose == "discover":
            self.windows = result.get("running_windows", [])
        elif purpose == "start_run":
            self._last_run_id = result.get("run_id") or (result.get("state") or {}).get("run_id")
        elif purpose and purpose.startswith("recording"):
            self.recording = deepcopy(result)
            self._adopt_events(result)

    def _refresh(self):
        if self.session:
            for request_id in list(self.pending):
                try:
                    receipt = self.session.result(request_id)
                except (OSError, ValueError):
                    # A receipt read failure says nothing about input. Keep the
                    # original ID and recover by reading it on the next poll.
                    self._receipt_states[request_id] = "read_interrupted"
                    continue
                self._adopt(request_id, receipt)
            self._status = self.session.status()
            recording = self._status.get("function_recording")
            if recording:
                if (self.draft and not self.draft.get("retake") and self.session.session
                        and self.recording.get("state") not in {"idle", "stopped", None}
                        and recording.get("state") == "stopped"
                        and recording.get("recording_id") == self.draft.get("recording_id")):
                    self.draft["teaching_pending_recording"] = {
                        "session_dir": str(Path(self.session.session).resolve()),
                        "recording_id": recording["recording_id"]}
                    self._persist()
                self.recording = deepcopy(recording)
                self._adopt_events(recording)
            self.run = deepcopy(self._status.get("task_plan_run"))
            if self.run:
                self._last_run_id = self.run.get("run_id", self._last_run_id)
        else:
            self._refresh_retake_archive()
        self._prepare_pending_teaching()

    def _activity(self):
        """Project existing receipts/run state; never submit or advance input."""
        pending = [{"request_id": request_id, "purpose": purpose,
                    "status": self._receipt_states.get(request_id, "pending")}
                   for request_id, purpose in self.pending.items()]
        known = set(self.pending)
        pending.extend({"request_id": request_id, "status": "pending"}
                       for request_id in self._status.get("pending_ids", []) if request_id not in known)
        run = self.run or {}
        reason = run.get("wait_reason") or (run.get("wait") or {}).get("reason")
        phase = self._status.get("phase")
        if any(row["status"] in {"result_unknown", "not_found", "read_interrupted"} for row in pending):
            stage = "result_unknown"
        elif phase == "host_exited_without_cleanup_proof" or self._connect_failed or self._recovery_connect_failed:
            stage = "connection_interrupted"
        elif phase == "starting":
            stage = "connecting"
        elif reason == "result_unknown":
            stage = "result_unknown"
        elif reason == "verification_required" and run.get("review_scope") == "before_dispatch":
            stage = "reviewing_before_input"
        elif reason == "verification_required":
            stage = "verifying"
        elif reason == "grounding_required":
            stage = "locating"
        elif reason and reason != "execution_pending":
            stage = "waiting"
        elif pending or run and not self._run_settled():
            stage = "executing"
        else:
            stage = "idle"
        return {"stage": stage, "pending_requests": pending, "wait_reason": reason,
                "run_id": run.get("run_id"), "step_id": run.get("current_step_id"),
                "active_command_id": run.get("active_command_id")}

    def _pending_error(self):
        states = {self._receipt_states.get(request_id) for request_id in self.pending}
        if "read_interrupted" in states:
            return "原请求回执暂时无法读取，正在读取同一请求；不会重发操作。"
        if states & {"result_unknown", "not_found"}:
            return "原请求结果尚未确认。请检查原会话；不会自动重发操作。"
        return None

    def _teaching_recording(self, source, *, verified_recordings=None):
        """Require the original recorder's final cleanup; never contact input."""
        from .demonstration import _id, read_demonstration
        from app.core.function_recording_terminal import _clean
        session = Path(source["session_dir"]).resolve()
        if not session.is_relative_to(self.data_root):
            raise ValueError("studio_source_outside_data_root")
        recording_id = _id(source["recording_id"])
        key = (session, recording_id)
        if verified_recordings is not None and key in verified_recordings:
            return session, verified_recordings[key][0]
        recording = read_json_snapshot(session / "function-recordings" / recording_id / "state.json")
        _clean(recording)
        if recording.get("state") != "stopped" or recording.get("recording_id") != recording_id:
            raise ValueError("原示范尚未结算，请先结束示范并确认资源释放。")
        events = recording.get("events")
        if (type(events) is not list or any(type(event) is not dict for event in events)
                or len({event["event_id"] for event in events}) != len(events)):
            raise ValueError("原示范记录不完整，请重新核对原证据。")
        for index, event in enumerate(events):
            if recording.get("click_kind") == "auto":
                from app.core.function_recording_terminal import validate_observed_evidence
                receipt, _ = read_demonstration(session, recording_id, event["event_id"], observed=True)
                if receipt != event or event.get("observed_order") != index + 1:
                    raise ValueError("原始操作与本轮时间线不一致。")
                if index + 1 < len(events):
                    validate_observed_evidence(receipt, next_start=events[index + 1]["occurred_at"])
                continue
            receipt, _ = read_demonstration(session, recording_id, event["event_id"])
            if (receipt.get("status") not in {"recorded", "incomplete", "not_recorded"}
                    or type(receipt.get("action_executed")) is not bool
                    or type(receipt.get("dispatch_attempted")) is not bool
                    or any(receipt.get(key) != event.get(key) for key in
                        ("status", "source", "recording_id", "action", "window_identity", "before", "after",
                         "gaps", "dispatch_attempted", "action_executed", "observation_settled"))):
                raise ValueError("原示范仍有未确认输入或不一致的事件，不能准备教学。")
        if verified_recordings is not None:
            verified_recordings[key] = (recording, {event["event_id"]: event for event in events})
        return session, recording

    def _teaching_source(self, row, *, verified_recordings=None):
        from .demonstration import read_demonstration, validate_demonstration_action, validate_observed_click
        from app.learning_memory.receipt_adapter import content_hash
        source = row.get("source") or {}
        observed = source.get("kind") == "observed_input"
        if not observed and (row.get("kind") != "click" or source.get("kind") is not None):
            raise ValueError("此步骤不是可核对的原始手动示范。")
        if not source:
            from .image_editor import _context
            from app.learning_memory.workspace import MemoryWorkspace
            with MemoryWorkspace(self.library_root) as library:
                context = _context(library, self.draft["definition"], row["step_id"])
            if context["event"].get("kind") != "manual_demonstration" or context["after_frame"] is None:
                raise ValueError("此归档步骤缺少完整的原始手动示范证据，请重新示范。")
            receipt = context["event"]["original_demonstration"]
            if (row.get("before") != self._image(context["before_frame"])
                    or row.get("after") != self._image(context["after_frame"])):
                raise ValueError("归档步骤的原始前后图绑定已改变。")
            physical = (validate_observed_click(receipt) if receipt.get("source") == "observed_input"
                        else validate_demonstration_action(receipt))
            if row.get("click_kind", physical["click_kind"]) != physical["click_kind"]:
                raise ValueError("归档步骤的单击或双击绑定已改变。")
            return None, receipt, physical
        session, recording = self._teaching_recording(source, verified_recordings=verified_recordings)
        receipt, _ = read_demonstration(session, source["recording_id"], source["event_id"], observed=observed)
        event = (verified_recordings[(session, source["recording_id"])][1].get(source["event_id"])
            if verified_recordings is not None else
            next((event for event in recording["events"] if event["event_id"] == source["event_id"]), None))
        if observed:
            action = receipt["action"]
            if (event != receipt or row.get("receipt_sha256") != content_hash(receipt)
                    or row.get("kind") != action.get("kind") or row.get("observed_action") != action
                    or row.get("click_kind") != action.get("click_kind")):
                raise ValueError("原始操作与教学步骤不一致。")
            for role in ("before", "after"):
                frame = receipt[role]
                expected = None
                if frame.get("status") == "referenced":
                    path = (session / frame["image_path"]).resolve()
                    if not path.is_relative_to(session):
                        raise ValueError("studio_source_outside_session")
                    expected = self._image({**frame, "image_path": str(path)})
                if row.get(role) != expected:
                    raise ValueError("原始操作的截图绑定已改变。")
            return session, receipt, deepcopy(action)
        if event is None or any(receipt.get(key) != event.get(key) for key in
                ("status", "source", "recording_id", "action", "window_identity", "before", "after",
                 "gaps", "dispatch_attempted", "action_executed", "observation_settled")):
            raise ValueError("原示范步骤与结算记录不一致。")
        physical = validate_demonstration_action(receipt)
        candidate = self._demonstration_candidate(session, source["recording_id"], source["event_id"],
            expected_mode=physical["click_kind"])
        if (row.get("before") != candidate["before"] or row.get("after") != candidate["after"]
                or row.get("click_kind", physical["click_kind"]) != physical["click_kind"]
                or row.get("receipt_sha256", content_hash(receipt)) != content_hash(receipt)):
            raise ValueError("原示范图像或物理点击绑定已改变。")
        return session, receipt, physical

    def _check_teaching_context(self, library, context, physical):
        from .image_editor import _archived_resolution
        from app.learning_memory.image_verification import match_image_check
        step = context["step"]
        resolution = _archived_resolution(library, context, step["action"]["target_memory"], step["action"])
        matched = (resolution.get("candidate") or {}).get("bbox")
        px, py = physical["position"]
        if (resolution.get("status") != "matched" or resolution.get("archived_context_verified") is not True
                or type(matched) is not dict
                or not (matched["x"] <= px < matched["x"] + matched["w"]
                    and matched["y"] <= py < matched["y"] + matched["h"])):
            raise ValueError("原图无法唯一匹配到包含实际点击位置的目标，请由 Agent 核对。")
        proofs = {}
        for role in ("after", "before"):
            frame = context[role + "_frame"]
            proofs[role] = match_image_check(context["check"], context["after_raw"],
                {**frame, "image_size": {"width": frame["width"], "height": frame["height"]},
                 "window_rect": [0, 0, frame["width"], frame["height"]]}, current_raw=context[role + "_raw"])
        if (proofs["after"].get("matched") is not True or proofs["after"].get("ambiguous") is not False
                or proofs["before"].get("matched") is not False
                or proofs["before"].get("ambiguous") is not False
                or proofs["before"].get("reason") != "image_not_matched"):
            raise ValueError("完成区域无法证明操作后的变化，请由 Agent 核对前后图。")

    def _validate_teaching_boxes(self, row, label, boxes, *, verified_recordings=None):
        """Use production archive matching in a disposable authoring workspace."""
        from tempfile import TemporaryDirectory
        from .authoring import _box, _distinct_target_anchor
        from .demonstration import propose_demonstration_step, read_demonstration, validate_observed_click
        from .image_editor import _context
        from app.learning_memory.workspace import MemoryWorkspace
        if type(boxes) is not dict or set(boxes) != {"target_bbox", "anchor_bbox", "after_bbox"}:
            raise ValueError("请提供目标、定位参照和完成区域三个选框。")
        session, receipt, physical = self._teaching_source(row, verified_recordings=verified_recordings)
        observed = receipt.get("source") == "observed_input"
        if observed:
            validate_observed_click(receipt)
        for name, box in boxes.items():
            size = receipt["after" if name == "after_bbox" else "before"]["image_size"]
            _box(box, [size["width"], size["height"]], name)
        _distinct_target_anchor(boxes["target_bbox"], boxes["anchor_bbox"])
        def contains(box):
            x, y, width, height = box
            px, py = physical["position"]
            return x <= px < x + width and y <= py < y + height
        if not contains(boxes["target_bbox"]):
            raise ValueError("目标选框未包含原示范的物理点击位置。")
        if session is None:
            definition = self.draft["definition"]
            context = read_step_edit_context(self.library_root, definition, row["step_id"])
            if any(boxes[name] != context[name] for name in boxes):
                definition = propose_step_edit(self.library_root, definition, row["step_id"], **boxes)["definition"]
            with MemoryWorkspace(self.library_root) as library:
                context = _context(library, definition, row["step_id"])
            from app.learning_memory.target_read import target_read_scope
            with target_read_scope(self.library_root, context["step"]["action"]["target_memory"]) as library:
                self._check_teaching_context(library, context, physical)
            return
        source = row["source"]
        with TemporaryDirectory(prefix="function-teaching-") as temporary:
            candidate = propose_demonstration_step(session, temporary,
                {"recording_id": source["recording_id"], "event_id": source["event_id"], "goal": label, **boxes},
                observed=observed)
            step = candidate["step"]
            definition = {"schema_version": "function_memory.v1", "memory_id": self.draft["memory_id"],
                "title": self.draft["title"], "application": candidate["application"], "parameters": {},
                "plan": {"schema_version": "task_plan.v3", "title": self.draft["title"], "goal": self.draft["goal"],
                    "steps": [step], "completion": {"step_id": step["step_id"], "verification": step["verification"]}}}
            with MemoryWorkspace(temporary) as library:
                context = _context(library, definition, step["step_id"])
            from app.learning_memory.target_read import target_read_scope
            with target_read_scope(temporary, context["step"]["action"]["target_memory"]) as library:
                self._check_teaching_context(library, context, physical)
        if read_demonstration(session, source["recording_id"], source["event_id"], observed=observed)[0] != receipt:
            raise ValueError("核对期间原示范证据已改变。")

    def _prepare_teaching_rows(self, rows, *, verified_recordings=None):
        # Keep one validated recording snapshot per batch, never across requests.
        # Each selected event is still reread and checked against that snapshot.
        if verified_recordings is None:
            verified_recordings = {}
        updates = []
        for row in rows:
            source = row.get("source") or {}
            boxes = row.get("boxes")
            if (not source.get("recording_id") or source.get("kind") not in (None, "observed_input")
                    or row.get("replay_status") == "needs_agent" or "teaching" in row
                    or type(boxes) is not dict or any(value is not None for value in boxes.values())):
                continue
            teaching = {"status": "needs_review", "reason": "原示范证据暂不可核对，请由 Agent 检查原始前后图。"}
            proposed_boxes = None
            try:
                from .teaching_proposal import propose_recorded_click
                session, _, _ = self._teaching_source(row, verified_recordings=verified_recordings)
                options = {"observed": True} if source.get("kind") == "observed_input" else {}
                proposal = propose_recorded_click(session, source["recording_id"], source["event_id"], **options)
                if (type(proposal) is not dict or proposal.get("status") not in {"suggested", "needs_review"}
                        or type(proposal.get("reason")) is not str or not proposal["reason"].strip()):
                    raise ValueError("教学提案不可用，请由 Agent 核对原图。")
                teaching = {"status": proposal["status"], "reason": proposal["reason"]}
                if teaching["status"] == "suggested":
                    proposed_boxes = proposal.get("boxes")
                    self._validate_teaching_boxes(row, row["label"], proposed_boxes,
                        verified_recordings=verified_recordings)
                    proposed_boxes = deepcopy(proposed_boxes)
            except Exception:
                teaching = {"status": "needs_review", "reason": "原图未通过自动教学核对，请由 Agent 检查原始点击及前后图。"}
                proposed_boxes = None
            updates.append((row, teaching, proposed_boxes))
        for (session, recording_id), (snapshot, _) in verified_recordings.items():
            current = read_json_snapshot(session / "function-recordings" / recording_id / "state.json")
            if current != snapshot:
                raise ValueError("核对期间原示范证据已改变。")
        for row, teaching, proposed_boxes in updates:
            row["teaching"] = teaching
            if proposed_boxes is not None:
                row["boxes"] = proposed_boxes
        return bool(updates)

    def _prepare_runtime_rows(self, rows):
        """Suggest boxes from pinned history; never replace a manual or partial edit."""
        updates = []
        for row in rows:
            source, boxes = row.get("source") or {}, row.get("boxes")
            if (source.get("kind") != "runtime_receipt" or row.get("kind") != "click"
                    or "teaching" in row or type(boxes) is not dict
                    or set(boxes) != {"target_bbox", "anchor_bbox", "after_bbox"}
                    or any(value is not None for value in boxes.values())):
                continue
            from .automatic import suggest_runtime_click
            proposal = suggest_runtime_click(self.data_root / source["session_id"], source["execution_request_id"],
                expected_source_fingerprint=source["source_fingerprint"])
            teaching = {"status": proposal["status"], "reason": proposal.get("reason", "")}
            updates.append((row, teaching, deepcopy(proposal.get("boxes"))))
        for row, teaching, boxes in updates:
            row["teaching"] = teaching
            if teaching["status"] == "suggested":
                row["boxes"] = boxes
        return bool(updates)

    def _try_learn_recording(self, session, recording):
        """Promote only this editor's untouched, newly opted-in passive timeline."""
        draft = self.draft
        rid = recording["recording_id"]
        if self._auto_recording != (draft["draft_id"], session, rid):
            return False
        self._auto_recording = None
        if (not self.session or not self.session.session or Path(self.session.session).resolve() != session
                or self.recording.get("state") != "stopped" or self.recording.get("recording_id") != rid
                or recording.get("click_kind") != "auto" or not recording["events"]
                or not learning_enabled(self.library_root) or draft.get("revision_sha256")
                or draft.get("recording_id") != rid or draft.get("teaching_decisions")
                or "replace_completion" in draft or not draft.get("generated_title")
                or set(_generated_fields(draft)) != set(_DEFAULT_COPY)
                or len(draft["agent_prepares"]) != 1 or len(draft["business_checklist"]) != 1):
            return False
        history = {rid: sorted(row["event_id"] for row in recording["events"])}
        # A removed/reordered step, renamed label, corrected box or imported row
        # belongs to the user. Never replace those edits with the original menu.
        if (draft.get("adopted_recording_events") != history
                or draft["steps"] != [self._observed_step(row, rid, session_dir=session)
                                      for row in recording["events"]]):
            return False
        try:
            result = FunctionMemoryService(self.session, library_root=self.library_root).handle(
                {"action": "learn_recording", "recording_id": rid})
        except Exception:
            # Local vision backends can raise their own native exception types.
            # Keep the original timeline available for ordinary teaching.
            return False
        if (result.get("status") == "live_assistance_required" and result.get("recording_id") == rid
                and live_assistance_enabled(self.library_root)):
            self._learning_result = {"status": "live_assistance_required", "recording_id": rid}
            return False
        if result.get("status") not in {"saved_for_trial", "enabled"}:
            return False
        try:
            functions = [{"memory_id": row["memory_id"], "revision_sha256": row["revision_sha256"]}
                         for row in result.get("functions", [])]
            self._open(result["memory_id"], result["revision_sha256"], draft_id=draft["draft_id"],
                       history={"adopted_recording_events": history})
            if len(functions) > 1:
                self._learning_result = {"status": "saved", "recording_id": rid, "functions": functions}
        except (OSError, ValueError, KeyError, TypeError, RuntimeError):
            return False
        return True

    def _prepare_pending_teaching(self):
        marker = (self.draft or {}).get("teaching_pending_recording")
        if not marker or not self._idle() or self.draft.get("retake"):
            return
        if self._auto_recording and self._status.get("pending_ids"):
            return
        verified_recordings = {}
        draft = deepcopy(self.draft)
        original_images = dict(self.images)
        try:
            session, recording = self._teaching_recording(marker, verified_recordings=verified_recordings)
            if self._try_learn_recording(session, recording):
                return
            rows, changed = [], False
            for row in draft["steps"]:
                source = row.get("source")
                if type(source) is not dict or source.get("recording_id") != recording["recording_id"]:
                    continue
                try:
                    matches = Path(source["session_dir"]).resolve() == session
                except (OSError, ValueError, KeyError, TypeError):
                    matches = False
                if matches:
                    rows.append(row)
                elif ("teaching" not in row and type(row.get("boxes")) is dict
                        and all(value is None for value in row["boxes"].values())):
                    row["teaching"] = {"status": "needs_review", "reason": "步骤来源与本轮原示范不一致，请由 Agent 核对原始记录。"}
                    changed = True
            changed = self._prepare_teaching_rows(rows, verified_recordings=verified_recordings) or changed
            draft.pop("teaching_pending_recording")
            if changed:
                draft["dirty"] = True
            self._persist(draft=draft)
        except (OSError, ValueError, KeyError, TypeError):
            # A state read must remain usable. The original marker and rows stay
            # intact so another read can retry once the original source recovers.
            self.images = original_images
            return
        self.draft = draft

    def _apply_teaching_decision(self, request):
        step_id, kind = request.get("step_id"), request.get("kind")
        if type(kind) is not str or kind not in {"fixed_control", "task_input"}:
            raise ValueError("studio_teaching_decision_kind_invalid")
        row = next((row for row in self.draft["steps"] if row["step_id"] == step_id), None)
        if row is None:
            # Repeating an acknowledged task-input decision must not add the
            # preparation text again or resurrect the original recorded click.
            if kind == "task_input" and any(decision.get("step_id") == step_id
                    and decision.get("preparation_instruction") == request.get("preparation_instruction")
                    for decision in self.draft.get("teaching_decisions", [])):
                return
            raise ValueError("所选教学步骤已改变，请重新读取草稿。")
        self._teaching_source(row)
        draft = deepcopy(self.draft)
        edited = next(item for item in draft["steps"] if item["step_id"] == step_id)
        if kind == "fixed_control":
            label = _text(request.get("label"), "step_label", 200)
            instruction = request.get("result_instruction", row.get("result_instruction"))
            if instruction is not None:
                instruction = _text(instruction, "result_instruction")
            self._validate_teaching_boxes(row, label, request.get("boxes"))
            edited.update(label=label, boxes=deepcopy(request["boxes"]),
                teaching={"status": "suggested", "reason": "Agent 已核对原始点击、唯一目标和前后图变化。"})
            edited.pop("label_generated", None)
            if instruction is not None:
                edited["result_instruction"] = instruction
            edited.pop("preview", None)
        else:
            if self.draft["steps"][0]["step_id"] != step_id:
                raise ValueError("此任务数据步骤位于固定操作之后，不能前移到准备阶段；请先拆分功能并核对中途交接。")
            instruction = _text(request.get("preparation_instruction"), "preparation_instruction")
            draft.setdefault("teaching_decisions", []).append({"step_id": step_id, "kind": kind,
                "preparation_instruction": instruction, "original_step": deepcopy(row),
                **({"original_revision_sha256": draft["revision_sha256"]}
                    if not row.get("source") and draft.get("revision_sha256") else {})})
            draft["steps"] = [item for item in draft["steps"] if item["step_id"] != step_id]
            if instruction not in draft["agent_prepares"]:
                draft["agent_prepares"].append(instruction)
            source = row.get("source")
            if source:
                adopted = draft.setdefault("adopted_recording_events", {}).setdefault(source["recording_id"], [])
                if source["event_id"] not in adopted:
                    adopted.append(source["event_id"])
        draft["dirty"] = True
        self._persist(draft=draft)
        self.draft = draft

    def _retake_session(self):
        path = Path(self.draft["retake"]["session_dir"]).resolve()
        if not path.is_relative_to(self.data_root):
            raise ValueError("studio_source_outside_data_root")
        return path

    def _step_click_kind(self, step):
        if step.get("kind") != "click" or step.get("replay_status") == "needs_agent":
            return None
        original = next((row for row in (self.draft.get("definition") or {}).get("plan", {}).get("steps", [])
            if row["step_id"] == step["step_id"]), None)
        click_kind = step.get("click_kind")
        if original is not None and "source" not in step:
            bound = original["action"].get("click_kind", "single")
            if click_kind is not None and click_kind != bound:
                raise ValueError("原步骤的单击或双击绑定已改变，请重新打开功能。")
            return bound
        if click_kind is None and (step.get("source") or {}).get("recording_id"):
            from .demonstration import read_demonstration, validate_demonstration_action
            source = step["source"]
            session = Path(source["session_dir"]).resolve()
            if not session.is_relative_to(self.data_root):
                raise ValueError("studio_source_outside_data_root")
            receipt, _ = read_demonstration(session, source["recording_id"], source["event_id"])
            click_kind = validate_demonstration_action(receipt)["click_kind"]
        return click_kind if click_kind in {"single", "double"} else None

    def _retake_supported(self, step):
        return self._step_click_kind(step) in {"single", "double"}

    def _refresh_retake_archive(self):
        """Recover only original files; a UI restart never resubmits input."""
        if not self.draft or not self.draft.get("retake"):
            return
        retake, session = self.draft["retake"], self._retake_session()
        try:
            from .demonstration import _id
            _id(retake["recording_id"])
            for request_id in list(retake.get("pending_requests", {})):
                import re
                if re.fullmatch(r"studio-[0-9a-f]{32}", request_id) is None:
                    raise ValueError("studio_saved_request_invalid")
                response = session / "responses" / (request_id + ".json")
                if response.is_file():
                    self._adopt(request_id, read_json_snapshot(response))
            path = session / "function-recordings" / retake["recording_id"] / "state.json"
            if path.is_file():
                recording = read_json_snapshot(path)
                self.recording = deepcopy(recording)
                self._adopt_events(recording)
        except (OSError, ValueError, KeyError, TypeError):
            retake.pop("recording", None)
            self.error = "原示范证据暂不可读；原步骤已保留，不会重发操作。"

    def _retake_receipt(self, recording_id, event_id):
        from .demonstration import read_demonstration
        return read_demonstration(self._retake_session(), recording_id, event_id)[0]

    def _retake_settled(self):
        """Require final hook cleanup and original, known input facts."""
        from app.core.function_recording_terminal import _clean
        retake = self.draft.get("retake") if self.draft else None
        if not retake or self.pending:
            return False
        if retake.get("start_rejected"):
            return True
        recording = retake.get("recording") or {}
        try:
            _clean(recording)
            if recording.get("state") != "stopped" or recording.get("recording_id") != retake["recording_id"]:
                return False
            rows = recording["events"]
            if len({row["event_id"] for row in rows}) != len(rows):
                return False
            for row in rows:
                receipt = self._retake_receipt(retake["recording_id"], row["event_id"])
                if (receipt.get("status") not in {"recorded", "incomplete", "not_recorded"}
                        or type(receipt.get("action_executed")) is not bool
                        or type(receipt.get("dispatch_attempted")) is not bool
                        or any(receipt.get(key) != row.get(key) for key in
                            ("status", "action", "window_identity", "before", "after", "gaps",
                             "dispatch_attempted", "action_executed", "observation_settled"))):
                    return False
            return True
        except (OSError, ValueError, KeyError, TypeError):
            return False

    def _demonstration_candidate(self, session, recording_id, event_id, *, expected_mode):
        """Read genuine source images without creating templates or a revision."""
        from .authoring import _image
        from app.learning_memory.receipt_adapter import content_hash
        from .demonstration import demonstration_binding, read_demonstration
        session = Path(session).resolve()
        if not session.is_relative_to(self.data_root):
            raise ValueError("studio_source_outside_data_root")
        receipt, _ = read_demonstration(session, recording_id, event_id)
        if (receipt.get("status") != "recorded" or receipt.get("action_executed") is not True
                or receipt.get("dispatch_attempted") is not True or receipt.get("observation_settled") is not True
                or receipt.get("gaps") != [] or receipt.get("error") is not None):
            raise ValueError("studio_retake_candidate_incomplete")
        try:
            _, _, application = demonstration_binding(receipt)
        except ValueError as error:
            if str(error) == "function_demonstration_frame_identity_changed":
                raise ValueError("studio_retake_candidate_frame_changed") from error
            raise ValueError("studio_retake_candidate_identity_changed") from error
        from .demonstration import validate_demonstration_action
        action = validate_demonstration_action(receipt)
        if action["click_kind"] != expected_mode:
            raise ValueError("studio_retake_candidate_action_unsupported")
        images = {}
        for role in ("before", "after"):
            frame = receipt.get(role)
            _, size = _image(session, frame)
            if frame.get("image_size") != {"width": size[0], "height": size[1]}:
                raise ValueError("studio_retake_candidate_frame_changed")
            if role == "before" and not (0 <= action["position"][0] < size[0] and 0 <= action["position"][1] < size[1]):
                raise ValueError("studio_retake_candidate_position_invalid")
            images[role] = self._image(frame, session_dir=session)
        return {"event_id": event_id, **images, "kind": "click", "click_kind": action["click_kind"], "application": application,
                "receipt_sha256": content_hash(receipt),
                "source": {"recording_id": recording_id, "event_id": event_id, "session_dir": str(session)}}

    def _retake_candidate(self, event_id):
        retake = self.draft["retake"]
        expected_mode = retake.get("click_kind") or self._step_click_kind(next(
            row for row in self.draft["steps"] if row["step_id"] == retake["step_id"]))
        return self._demonstration_candidate(self._retake_session(), retake["recording_id"], event_id,
                                             expected_mode=expected_mode)

    def _adopt_retake_events(self, recording):
        retake = self.draft["retake"]
        if recording.get("recording_id") != retake["recording_id"]:
            return
        before = deepcopy(retake)
        retake["recording"] = deepcopy(recording)
        candidates = []
        for row in recording.get("events", []):
            if row.get("status") != "recorded":
                continue
            try:
                candidate = self._retake_candidate(row["event_id"])
                if any(c["event_id"] == candidate["event_id"] for c in candidates):
                    continue
                candidates.append(candidate)
            except (OSError, ValueError, KeyError, TypeError):
                continue
        retake["candidates"] = candidates
        if retake != before:
            self._persist()

    def _adopt_events(self, recording, *, session_dir=None, persist=True):
        if self.draft and self.draft.get("retake"):
            self._adopt_retake_events(recording)
            return
        if session_dir is None and self.session:
            session_dir = self.session.session
        if not self.draft or not session_dir:
            return
        session_dir = Path(session_dir).resolve()
        if not session_dir.is_relative_to(self.data_root):
            raise ValueError("studio_source_outside_data_root")
        claimed_session = self.draft.get("recording_session_dir")
        if claimed_session and Path(claimed_session).resolve() != session_dir:
            return
        recording_id = recording.get("recording_id")
        if not isinstance(recording_id, str) or recording_id != self.draft.get("recording_id"):
            return
        changed = False
        known = {s["step_id"] for s in self.draft["steps"]}
        # Polling re-reads the original event history. Keep import history
        # independently of the editable list so removing a step stays removed.
        imported = self.draft.setdefault("adopted_recording_events", {})
        seen = set(imported.get(recording_id, []))
        seen.update(s["source"]["event_id"] for s in self.draft["steps"]
                    if (s.get("source") or {}).get("recording_id") == recording_id)
        for row in recording.get("events", []):
            event_id = row["event_id"]
            if event_id in known or event_id in seen:
                continue
            if row.get("source") == "observed_input" and row.get("status") == "observed":
                if row.get("finalized") is False:
                    continue
                self.draft["steps"].append(self._observed_step(row, recording_id, session_dir=session_dir))
                known.add(event_id)
                seen.add(event_id)
                changed = True
                continue
            # Unfinished events remain visible in recording status; they cannot
            # silently become teachable steps or replace the last valid frame.
            if row.get("status") != "recorded":
                continue
            from .demonstration import validate_demonstration_action
            try:
                # Runtime snapshots retain the original controller result inside
                # dispatch_result; receipts expose the same facts at top level.
                dispatch = row.get("dispatch_result")
                evidence = {**row, "original_dispatch": row.get("original_dispatch",
                    dispatch.get("original_dispatch") if type(dispatch) is dict else None)}
                physical = validate_demonstration_action(evidence)
                candidate = None
                if physical["click_kind"] == "double":
                    if (any(row.get(key) is not True for key in ("action_executed", "dispatch_attempted", "observation_settled"))
                            or row.get("gaps") != [] or row.get("error") is not None):
                        continue
                    candidate = self._demonstration_candidate(session_dir, recording_id, event_id, expected_mode="double")
                else:
                    try:
                        candidate = self._demonstration_candidate(session_dir, recording_id, event_id, expected_mode="single")
                    except (OSError, ValueError, KeyError, TypeError):
                        # Legacy visible rows remain inspectable. Teaching and
                        # saving still require their complete original source.
                        pass
            except (OSError, ValueError, KeyError, TypeError):
                continue
            self.draft["steps"].append({"step_id": event_id, "label": "操作 " + str(len(known) + 1),
                "kind": "click", "click_kind": physical["click_kind"],
                "before": candidate["before"] if candidate else self._image(row.get("before"), session_dir=session_dir),
                "after": candidate["after"] if candidate else self._image(row.get("after"), session_dir=session_dir),
                "source": {"recording_id": recording_id, "event_id": event_id,
                           "session_dir": str(session_dir)},
                "boxes": {"target_bbox": None, "anchor_bbox": None, "after_bbox": None}})
            if candidate:
                self.draft["steps"][-1]["receipt_sha256"] = candidate["receipt_sha256"]
            known.add(event_id)
            seen.add(event_id)
            changed = True
        if changed:
            self.draft["dirty"] = True
        recorded_ids = sorted(seen)
        if changed or imported.get(recording_id) != recorded_ids:
            imported[recording_id] = recorded_ids
            if persist:
                self._persist()
        return changed

    def _observed_step(self, row, recording_id, *, session_dir=None):
        from .demonstration import validate_observed_click
        from app.learning_memory.receipt_adapter import content_hash
        session_dir = session_dir if session_dir is not None else self.session.session
        action = deepcopy(row["action"])
        kind = action["kind"]
        step = {"step_id": row["event_id"], "kind": kind, "observed_action": action, "label_generated": True,
                "source": {"kind": "observed_input", "session_dir": str(session_dir),
                           "recording_id": recording_id, "event_id": row["event_id"]},
                "receipt_sha256": content_hash(row), "gaps": list(row.get("gaps") or []),
                "boxes": {"target_bbox": None, "anchor_bbox": None, "after_bbox": None}}
        for side in ("before", "after"):
            frame = row.get(side) or {}
            step[side] = None
            if frame.get("status") == "referenced":
                try:
                    step[side] = self._image(frame, session_dir=session_dir)
                except (ValueError, KeyError, TypeError, OSError):
                    step["gaps"].append(side + "_reference_invalid")
        labels = {"drag": "拖动", "scroll": "滚动", "text_input": "输入文字", "press_key": "按键",
                  "window_change": "切换窗口"}
        if kind == "click":
            step["click_kind"] = action.get("click_kind")
            step["label"] = {"double": "双击", "single": "单击", "right": "右键单击"}.get(step["click_kind"], "点击")
        else:
            step["label"] = labels.get(kind, "其他操作")
        step["replay_status"] = "needs_agent"
        if kind == "click" and step["before"] and step["after"]:
            try:
                validate_observed_click(row)
            except (ValueError, KeyError, TypeError):
                pass
            else:
                step["replay_status"] = "candidate"
        return step

    def _run_settled(self):
        terminal = {"completed", "cancelled", "failed", "stopped"}
        return not self.run or (self.run.get("status") in terminal
            and self.run.get("runner_state", self.run["status"]) in terminal
            and not self.run.get("wait") and not self.run.get("active_command_id") and not self.run.get("pending")
            and not (self.run.get("caller_controls") or {}).get("continue"))

    def _idle(self):
        return (not self.pending and self.recording.get("state", "idle") in {"idle", "stopped"}
            and self._run_settled())

    def _other_recording_active(self):
        """Retain every unsettled claim; its active owner may still stop input."""
        draft = self.draft or {}
        source = draft.get("recording_session_dir")
        if not source:
            return False
        owner = draft.get("recording_editor_id") == self._editor_id
        if owner and self.recording.get("state") not in {"idle", "stopped"}:
            return False
        settled, recording = False, None
        try:
            from .demonstration import _id
            from app.core.function_recording_terminal import _clean
            recording_id = _id(draft["recording_id"])
            session = Path(source).resolve()
            if not session.is_relative_to(self.data_root):
                return True
            directory = session / "function-recordings" / recording_id
            if not directory.exists():
                import re
                request_id = draft.get("recording_start_request_id")
                if type(request_id) is not str or re.fullmatch(r"studio-[0-9a-f]{32}", request_id) is None:
                    return True
                receipt = read_json_snapshot(session / "responses" / (request_id + ".json"))
                command = receipt.get("command") or {}
                request = command.get("request") or {}
                report = read_json_snapshot(session / "report.json")["function_recording"]
                _clean(report)
                settled = (receipt.get("status") == "failed" and command.get("kind") == "function_recording"
                    and request.get("action") == "start" and request.get("recording_id") == recording_id
                    and report.get("state") == "idle" and report.get("recording_id") is None and report.get("events") == [])
            else:
                session, recording = self._teaching_recording({"session_dir": str(session), "recording_id": recording_id})
                settled = True
        except (OSError, ValueError, KeyError, TypeError):
            pass
        if settled:
            # Shutdown can finalize the last event after the last UI poll.
            # Publish its source, the teaching marker and claim release in one
            # snapshot. Failed publication leaves the original claim retryable.
            previous_draft, previous_images = self.draft, dict(self.images)
            self.draft = deepcopy(previous_draft)
            try:
                recovered_events = False
                if recording is not None and not self.draft.get("retake"):
                    recovered_events = self._adopt_events(recording, session_dir=session, persist=False)
                if recovered_events:
                    self.draft["teaching_pending_recording"] = {"session_dir": str(session), "recording_id": recording_id}
                for key in ("recording_session_dir", "recording_editor_id", "recording_start_request_id", "recording_host_identity"):
                    self.draft.pop(key, None)
                self._persist(draft=self.draft)
            except Exception:
                self.draft, self.images = previous_draft, previous_images
                raise
            if recording is not None and not self.session:
                self.recording = deepcopy(recording)
            if recovered_events:
                self._prepare_pending_teaching()
            return False
        return True

    def _can_retry_connect(self):
        # Retry only this instance's failed cold start. An existing session,
        # partial launch or unresolved input must retain its original owner.
        missing = object()
        return bool(self._connect_failed and not self._shared_session and self.session
            and not self.pending and self.run is None
            and self.recording.get("state", "idle") == "idle"
            and not self.recording.get("events") and not (self.draft or {}).get("retake")
            and all(getattr(self.session, key, missing) is None
                for key in ("session", "process", "host_identity", "log_file", "lock_file"))
            and self._status.get("host_alive") is False
            and self._status.get("phase") == "not_started"
            and self._status.get("pending_ids") == [])

    def _can_retry_recovery(self):
        binding = self._recovery_binding
        if (not self._recovery_connect_failed or self._shared_session or not self.session or not binding
                or getattr(self.session, "process", object()) is not None
                or getattr(self.session, "log_file", object()) is not None):
            return False
        try:
            pointer = read_json_snapshot(self.data_root / "latest-session.json")
            return (Path(self.session.session).resolve() == binding["session_dir"]
                and self.session.host_identity == binding["host_identity"]
                and (self.data_root / pointer["name"]).resolve() == binding["session_dir"]
                and pointer.get("host_identity") == binding["host_identity"])
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return False

    def _can_enable(self):
        if (not self.entry or not self.run or self.run.get("status") != "completed"
                or not self._run_settled() or self.entry["status"] not in {"reviewed", "enabled"}):
            return False
        outcome = self.run.get("function_outcome")
        if self.entry["definition"]["schema_version"] == "function_memory.v2":
            if (type(outcome) is not dict or outcome.get("run_id") != self.run.get("run_id")
                    or outcome.get("status") != "fixed_ui_sequence_completed"
                    or outcome.get("fixed_ui_sequence_completed") is not True):
                return False
            binding = outcome
        else:
            # Legacy runs have no function_outcome. Read only their frozen plan,
            # not the full receipt/image authentication repeated by enable().
            try:
                from app.execution.task_plan_backend import TaskPlanBackend
                binding = TaskPlanBackend(self.session.session)._source(self.run)["plan"]["function_memory"]
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                return False
        return (binding.get("memory_id") == self.entry["memory_id"]
            and binding.get("revision_sha256") == self.entry["revision_sha256"]
            and binding.get("mode") == "trial")

    def _draft_edit_token(self):
        if self.draft is None:
            return None
        fields = ("draft_id", "memory_id", "revision_sha256", "title", "goal", "generated_title", "generated_content",
                  "agent_prepares", "business_checklist", "replace_completion")
        content = {key: self.draft.get(key) for key in fields}
        content["steps"] = [{key: value for key, value in row.items() if key != "preview"}
                            for row in self.draft["steps"]]
        content["teaching_decisions"] = self.draft.get("teaching_decisions", [])
        return sha256(canonical_json_bytes(content)).hexdigest()

    def _fields(self):
        definition = self.draft.get("definition") if self.draft else None
        if not definition:
            return {"inputs": [], "prepared_context": []}
        contract = definition.get("function_contract") or {}
        def rows(specs, *, preparation=False):
            return [{"name": name, "label": "本次准备说明" if preparation and name == "preparation_summary" else name,
                     **({"label_generated": True, "label_key": "preparation_summary"}
                        if preparation and name == "preparation_summary" else {}),
                     "type": spec["type"], "required": spec["required"]} for name, spec in specs.items()]
        return {"inputs": rows(definition["parameters"]), "prepared_context": rows(contract.get("preparation", {}), preparation=True)}

    def _function_result(self):
        """Display the current run's frozen outcome; never substitute edit images."""
        if not self.run:
            return None
        outcome = self.run.get("function_outcome")
        if not isinstance(outcome, dict) or outcome.get("run_id") != self.run.get("run_id"):
            return None
        title = outcome.get("function_id", "本轮固定功能")
        title_generated = "function_id" not in outcome
        try:
            title = self.catalog.get(outcome["memory_id"], outcome["revision_sha256"])["definition"]["title"]
            title_generated = False
        except (OSError, ValueError, KeyError, TypeError):
            pass  # The original outcome can still be inspected without an editable catalog entry.
        evidence = outcome.get("evidence") or {}
        after = None
        message = "本轮原结果图不可用，请由原 Agent 读取原回执核对。"
        if evidence.get("status") == "available":
            try:
                after = self._image(evidence.get("after"))
                if after:
                    self.image_bytes(after["url"].removeprefix("/api/images/"))
            except (OSError, ValueError, KeyError, TypeError):
                after = None
            if after:
                message = "这是本轮操作保留的原结果图，不代表应用此刻的画面。"
        handoff, handoff_error = None, None
        if self.session:
            try:
                handoff = FunctionMemoryService(self.session).handle({"action": "handoff_get",
                    "source_run_id": outcome["run_id"]})
            except (OSError, ValueError, KeyError, TypeError) as error:
                if str(error) != "function_memory_handoff_not_found":
                    handoff_error = "交接记录暂不可读取，请由原 Agent 检查原运行。"
        checklist = (outcome.get("business_verification") or {}).get("checklist", [])
        return {"run_id": outcome["run_id"], "title": title,
            **({"title_generated": True, "title_key": "run_function"} if title_generated else {}),
            "memory_id": outcome.get("memory_id"), "revision_sha256": outcome.get("revision_sha256"),
            "status": outcome.get("status"), "fixed_ui_sequence_completed": outcome.get("fixed_ui_sequence_completed") is True,
            "checklist": deepcopy(checklist), "prepared_context": deepcopy(outcome.get("prepared_context", {})),
            "after": after, "evidence_status": "available" if after else "unavailable", "evidence_message": message,
            "handoff": handoff, "handoff_error": handoff_error}

    def state(self):
        with self.lock, self._storage():
            self._refresh()
            memories = []
            groups, unavailable = self.catalog.browse_revisions()
            selected_revision = (self.draft or {}).get("revision_sha256")
            selected_entry = None
            for entries in groups:
                if selected_revision and self.draft["memory_id"] == entries[0]["memory_id"]:
                    selected_entry = next((entry for entry in entries
                        if entry["revision_sha256"] == selected_revision), None)
                revisions = [{"memory_id": entry["memory_id"], "title": entry["definition"]["title"],
                    "revision_sha256": entry["revision_sha256"], "status": entry["status"],
                    "step_count": len(entry["definition"]["plan"]["steps"]),
                    "latest_revision_sha256": entry["latest_revision_sha256"],
                    "enabled_revision_sha256": entry["enabled_revision_sha256"]}
                    for entry in entries]
                # Revision rows share one catalog snapshot. The latest saved
                # draft and the currently enabled revision remain separate.
                memories.append({**revisions[0], "revisions": revisions})
            self.entry = selected_entry
            unavailable_selection = bool(selected_revision and not selected_entry)
            historical = bool(self.entry and self.entry["revision_sha256"] != self.entry["latest_revision_sha256"])
            other_recording = self._other_recording_active()
            actions = ["refresh"]
            if not self.session or self._can_retry_connect() or self._can_retry_recovery():
                actions.append("connect")
            ready = bool(self.session and self.session.allow_local_input
                and not self._connect_failed and not self._recovery_connect_failed
                and self._status.get("host_alive") and self._status.get("phase") == "ready")
            shortcut = self._recording_shortcut.snapshot(ready)
            if shortcut["armed"]:
                actions.append("disarm_recording_shortcut")
            retake = self.draft.get("retake") if self.draft else None
            working_drafts = self._working_drafts()
            if self._idle() and not retake and not other_recording:
                actions += ["new_draft", "open_memory"]
                if working_drafts:
                    actions.append("open_timeline")
                if ready:
                    actions += ["refresh_windows", "select_window"]
                if ready and not historical and not unavailable_selection and not self._status.get("pending_ids"):
                    if not shortcut["armed"]:
                        actions.append("arm_recording_shortcut")
                    if self._status.get("target"):
                        actions.append("start_recording")
                if self.draft and not unavailable_selection:
                    actions += ["preview_step", "list_runtime_sessions", "list_runtime_sources"]
                    if not historical:
                        actions += ["update_draft", "save_draft", "import_runtime_steps"]
                        manual = [row for row in self.draft["steps"] if
                            (row.get("source") or {}).get("recording_id")
                            and ((row.get("source") or {}).get("kind") is None
                                 or row.get("replay_status") == "candidate")]
                        teachable = manual + [row for row in self.draft["steps"]
                            if (row.get("source") or {}).get("kind") == "runtime_receipt" and row.get("kind") == "click"]
                        if any("teaching" not in row and type(row.get("boxes")) is dict
                                and all(value is None for value in row["boxes"].values()) for row in teachable):
                            actions.append("prepare_recording")
                        if (manual or self.draft.get("teaching_decisions")
                                or any((row.get("source") or {}).get("kind") == "observed_input"
                                       for row in self.draft["steps"])
                                or any(row.get("kind") == "click" and not row.get("source") for row in self.draft["steps"])):
                            actions.append("apply_teaching_decision")
                    if not historical and ready and self._status.get("target"):
                        if self.draft["steps"] and self.session.allow_local_input:
                            actions.append("begin_retake")
                    if (self.entry and not self.draft["dirty"]
                            and all(row.get("replay_status") != "needs_agent" for row in self.draft["steps"])):
                        actions.append("review_draft")
                        if ready and self._status.get("target") and self.entry["status"] in {"reviewed", "enabled"}:
                            actions.append("trial")
                        if self.entry["status"] == "enabled" and ready and self._status.get("target"):
                            actions.append("reuse")
                        if self.session and self._can_enable():
                            actions.append("enable")
            if retake and self._retake_settled():
                actions.append("cancel_retake")
                if retake.get("candidates"):
                    actions.append("confirm_retake")
            matching_recording = not retake or (self.recording.get("recording_id") == retake["recording_id"]
                and self.session and self.session.session
                and Path(self.session.session).resolve() == self._retake_session())
            connected = not self._connect_failed and not self._recovery_connect_failed
            if not self.pending and matching_recording and connected:
                record_state = self.recording.get("state")
                if record_state == "recording":
                    actions += ["pause_recording", "stop_recording"]
                if record_state == "paused":
                    actions += ["resume_recording", "stop_recording"]
            if connected and self.run and self.run.get("status") not in {"completed", "cancelled", "failed", "stopped"}:
                actions.append("cancel")
            if connected and self.run and (self.run.get("caller_controls") or {}).get("continue"):
                actions.append("continue")
            recording = deepcopy(self.recording)
            recording["event_count"] = len(recording.get("events", []))
            mode = recording.get("click_kind", "single")
            mode_label = {"double": "双击", "single": "单击", "auto": "操作"}.get(mode, "操作")
            descriptions = {"idle": "开始录制后，像平常一样操作软件。",
                "recording": "正在记录" + mode_label + "。可以继续示范。",
                "paused": "示范已暂停。先看最后一步是否已经完成，再决定是否继续。",
                "stopped": "示范已结束。选中一步即可查看当时点了哪里，以及点击后的画面。",
                "cleanup_pending": "正在结束示范，完成后即可开始下一次。"}
            recording["message"] = descriptions.get(recording.get("state"), "正在整理刚才的操作。")
            if (self.draft or {}).get("teaching_pending_recording"):
                recording["message"] = "教学建议尚未应用。请核对原示范记录后刷新，系统会继续处理。"
            incomplete = [row for row in recording.get("events", []) if row.get("status") not in {"recorded", "observed"}]
            if incomplete:
                recording["message"] += " 有 " + str(len(incomplete)) + " 步没有记全，已从可重复执行的步骤中排除。"
            learning, live = learning_preferences(self.library_root)
            if ((self._learning_result or {}).get("status") == "live_assistance_required"
                    and (not live or self._learning_result["recording_id"] != (self.draft or {}).get("recording_id"))):
                self._learning_result = None
            state = {"session": {"status": self._status.get("phase", "read_only" if self.read_only else "disconnected"),
                "allow_actions": bool(self.session and self.session.allow_local_input), "window": self._status.get("target"),
                "shared_session": self._shared_session,
                "message": ("已连接到助手当前的桌面任务，可以查看同一次操作的结果。" if self._status.get("host_alive")
                    else "正在等待助手连接桌面。你可以先编辑已有功能。") if self._shared_session
                    else ("已连接桌面。可以在目标软件中示范，也可以打开已有功能。"
                          if self._status.get("host_alive") else "已有功能可直接查看。要示范新操作，请先连接桌面。")},
                "windows": deepcopy(self.windows), "memories": memories, "unavailable_memories": unavailable,
                "draft": deepcopy(self.draft), "working_drafts": working_drafts,
                "recording": recording, "run": deepcopy(self.run), "actions": actions,
                "activity": self._activity(),
                "automation": {"learning_enabled": learning}, "live_assistance_enabled": live,
                "learning_result": deepcopy(self._learning_result),
                "recording_shortcut": shortcut,
                "run_fields": self._fields(), "runtime_import": deepcopy(self.runtime_import),
                "error": self.error or self._pending_error() or ("原示范尚未完成核对。请检查原会话是否已结束录制，并在原始记录完整后继续编辑。" if other_recording else None),
                "function_result": self._function_result()}
            if state["draft"]:
                state["draft"]["draft_edit_token"] = self._draft_edit_token()
                state["draft"]["timeline_requires_work"] = self._timeline_requires_work()
                for row in state["draft"]["steps"]:
                    if row.get("kind") == "click" and row.get("click_kind") is None:
                        try:
                            row["click_kind"] = self._step_click_kind(row)
                        except (OSError, ValueError, KeyError, TypeError):
                            pass  # Missing old metadata never authorizes a guessed mode.
                state["revision_read_only"] = historical or unavailable_selection
                state["revision_message"] = ("所选版本的目录记录不可读。请恢复原文件，或打开其他可用功能。"
                    if unavailable_selection else "正在查看历史版本；已启用的版本仍可运行。需要修改时，请选择最新保存的版本。"
                    if historical else "正在编辑最新保存的版本；保存修改不会替换正在使用的已启用版本。" if self.entry
                    else "新功能尚未保存。")
            if retake:
                public = state["draft"]["retake"]
                public["ready"] = self._retake_settled()
                public["skipped_count"] = len(retake.get("recording", {}).get("events", [])) - len(retake.get("candidates", []))
                public["message"] = ("请选择本轮的一项成功记录，再确认替换。原步骤仍保留。" if public["ready"]
                    else "原步骤仍保留。请先结束本轮示范；输入结果或资源释放未确认时不能替换或开始另一轮。")
                if not self.session and not public["ready"]:
                    public["message"] += " 重新连接只会读取和恢复原会话，不会重发示范。"
            if state["run"]:
                state["run"]["can_enable"] = "enable" in actions
            return state

    def action(self, request, *, require_switch_binding=False, shortcut_target=None):
        with self.lock, self._storage():
            if type(request) is not dict or type(request.get("action")) is not str:
                raise ValueError("studio_action_invalid")
            action = request["action"]
            if action in {"start_recording", "resume_recording", "arm_recording_shortcut", "begin_retake"}:
                language = request.get("ui_language", self._ui_language)
                if language not in ("zh-CN", "en"):
                    raise ValueError("studio_ui_language_invalid")
                self._ui_language = language
            current = self.state()
            if action not in current["actions"]:
                raise ValueError("当前状态不能执行此操作，请刷新后检查正在运行的步骤。")
            if action in {"new_draft", "open_memory", "open_timeline"} and (require_switch_binding or "previous_draft" in request):
                previous = request.get("previous_draft")
                expected = {"draft_id": self.draft.get("draft_id") if self.draft else None,
                    "revision_sha256": self.draft.get("revision_sha256") if self.draft else None,
                    "draft_edit_token": self._draft_edit_token()}
                if type(previous) is not dict or previous != expected:
                    raise ValueError("studio_draft_edit_conflict")
            if action in {"start_recording", "arm_recording_shortcut"} and not self.draft:
                if any(request.get(key) is not None for key in ("draft_id", "revision_sha256", "draft_edit_token")):
                    raise ValueError("studio_draft_edit_conflict")
                if request.get("click_kind", "auto") not in ("auto", "single", "double"):
                    raise ValueError("录制模式必须是自动、单击或双击。")
                english = self._ui_language == "en"
                self._new_draft("Untitled recording" if english else "未命名示范",
                                "Repeat the demonstrated steps." if english else "重复示范中的软件操作。",
                                english=english, generated_title=True, generated_goal=True)
                request = {**request, "click_kind": request.get("click_kind", "auto"),
                           "draft_id": self.draft["draft_id"], "draft_edit_token": self._draft_edit_token()}
            if action in {"update_draft", "preview_step", "save_draft", "review_draft", "trial", "reuse", "enable",
                          "start_recording", "pause_recording", "resume_recording", "stop_recording",
                          "arm_recording_shortcut",
                          "begin_retake", "confirm_retake", "cancel_retake",
                          "prepare_recording", "apply_teaching_decision",
                          "list_runtime_sessions", "list_runtime_sources", "import_runtime_steps"}:
                self._require_draft(request)
            if action in {"update_draft", "save_draft", "preview_step", "review_draft", "trial", "reuse", "enable",
                          "begin_retake", "import_runtime_steps", "prepare_recording", "apply_teaching_decision",
                          "arm_recording_shortcut"}:
                if request.get("draft_edit_token") != self._draft_edit_token():
                    raise ValueError("studio_draft_edit_conflict")
            if action in {"confirm_retake", "cancel_retake"} or (action in {
                    "pause_recording", "resume_recording", "stop_recording"} and self.draft.get("retake")):
                self._require_retake(request)
            if action in {"cancel", "continue"}:
                if not self.run or request.get("run_id") != self.run.get("run_id"):
                    raise ValueError("当前运行已改变，请读取原任务状态。")
                if action == "continue" and request.get("wait_id") != self.run["caller_controls"]["continue"]["request"]["wait_id"]:
                    raise ValueError("原等待已改变，请重新核对原任务证据。")
            self.error = None
            if (self._recording_shortcut.binding and shortcut_target is None and action in {
                    "new_draft", "open_memory", "open_timeline", "select_window", "begin_retake", "start_recording",
                    "stop_recording", "trial", "reuse"}):
                self._recording_shortcut.close("本次快捷键已取消。")
            if action == "arm_recording_shortcut":
                self._recording_shortcut.arm(request)
            elif action == "disarm_recording_shortcut":
                self._recording_shortcut.close("已取消录制快捷键。")
            elif action == "connect":
                if request.get("allow_actions") is not True:
                    self.read_only = True
                else:
                    if self._factory is None:
                        from app.instant_mcp import InstantSession
                        self._factory = InstantSession
                    retake = self.draft.get("retake") if self.draft else None
                    retrying_recovery = self._can_retry_recovery()
                    recovery_source = (self._recovery_binding["session_dir"] if retrying_recovery else
                        self._retake_session() if retake and not self._retake_settled() else None)
                    if recovery_source is None and self._other_recording_active():
                        recovery_source = Path(self.draft["recording_session_dir"]).resolve()
                    recovering = recovery_source is not None
                    if recovering:
                        pointer = read_json_snapshot(self.data_root / "latest-session.json")
                        expected_host = (self._recovery_binding["host_identity"] if retrying_recovery else
                            pointer.get("host_identity") if retake else self.draft.get("recording_host_identity"))
                        if (not recovery_source.is_relative_to(self.data_root)
                                or (self.data_root / pointer["name"]).resolve() != recovery_source
                                or pointer.get("host_identity") != expected_host):
                            raise ValueError("原示范会话已改变，请检查原会话；不会新开或重发操作。")
                    retrying = self._can_retry_connect() or retrying_recovery
                    session = self.session if retrying else self._factory(self.root, self.data_root, allow_local_input=True,
                        recognition_source="agent_current", inherit_decision_profile=False)
                    if recovering:
                        # Pin before start: even a concurrent latest-pointer
                        # change cannot turn this reattachment into a launch.
                        session.session = recovery_source
                        session.host_identity = pointer.get("host_identity")
                        self._recovery_binding = {"session_dir": recovery_source, "host_identity": session.host_identity}
                    self.session = session  # Keep ownership/evidence on every startup failure.
                    try:
                        session.start(new_session=not recovering)
                        if recovering:
                            current_pointer = read_json_snapshot(self.data_root / "latest-session.json")
                            if (Path(session.session).resolve() != recovery_source
                                    or (self.data_root / current_pointer["name"]).resolve() != recovery_source
                                    or current_pointer.get("host_identity") != self._recovery_binding["host_identity"]):
                                raise ValueError("原示范会话已改变，请检查原会话。")
                    except Exception:
                        self._connect_failed = not recovering
                        self._recovery_connect_failed = recovering
                        raise
                    self._connect_failed = False
                    self._recovery_connect_failed = False
                    self._recovery_binding = None
            elif action == "refresh_windows":
                self._submit({"kind": "discover"}, "discover")
            elif action == "select_window":
                if not any(w["handle"] == request.get("handle") and w["process_id"] == request.get("process_id") for w in self.windows):
                    raise ValueError("请选择刚刚发现的窗口。")
                self._submit({"kind": "select", "handle": request["handle"], "process_id": request["process_id"]}, "select")
            elif action == "new_draft":
                self._new_draft(request.get("title"), request.get("goal"), english=request.get("ui_language") == "en")
            elif action == "open_timeline":
                name = request.get("timeline_id")
                if not any(item["draft_id"] == name for item in current["working_drafts"]):
                    raise ValueError("所选录制草稿不可用，请刷新列表。")
                draft, entry, images = self._read_saved_draft(read_json_snapshot(
                    self.draft_root / "working" / (name + ".json")))
                self._persist(draft=draft, images=images)
                self.draft, self.entry, self.images = draft, entry, images
            elif action == "open_memory":
                if not any(memory["memory_id"] == request["memory_id"]
                           and any(row["revision_sha256"] == request["revision_sha256"] for row in memory["revisions"])
                           for memory in current["memories"]):
                    raise ValueError("所选功能版本不可用，请检查目录记录。")
                self._open(request["memory_id"], request["revision_sha256"])
            elif action == "update_draft":
                self._update(request)
            elif action == "prepare_recording":
                draft = deepcopy(self.draft)
                rows = [row for row in draft["steps"] if (row.get("source") or {}).get("recording_id")
                    and (row.get("source") or {}).get("kind") in (None, "observed_input")]
                verified_recordings = {}
                for row in rows:
                    self._teaching_recording(row["source"], verified_recordings=verified_recordings)
                changed = self._prepare_teaching_rows(rows, verified_recordings=verified_recordings)
                changed = self._prepare_runtime_rows(draft["steps"]) or changed
                if changed:
                    draft["dirty"] = True
                    self._persist(draft=draft)
                    self.draft = draft
            elif action == "apply_teaching_decision":
                self._apply_teaching_decision(request)
            elif action == "list_runtime_sessions":
                from .runtime_sources import list_runtime_sessions
                self.runtime_import = {"sessions": list_runtime_sessions(self.data_root), "session_id": None, "sources": []}
            elif action == "list_runtime_sources":
                from .runtime_sources import list_runtime_sources
                listing = list_runtime_sources(self.data_root, request.get("session_id"))
                rows = deepcopy(listing["sources"])
                for row in rows:
                    for role in ("before", "after"):
                        if row.get(role):
                            row[role] = self._image(row[role])
                self.runtime_import.update(session_id=listing["session_id"], sources=rows)
            elif action == "import_runtime_steps":
                self._import_runtime_steps(request)
            elif action == "begin_retake":
                step = next((row for row in self.draft["steps"] if row["step_id"] == request.get("step_id")), None)
                if step is None:
                    raise ValueError("所选步骤已改变，请重新选择要示范的步骤。")
                if not self._retake_supported(step):
                    raise ValueError("当前重新示范支持单击和双击步骤；文字输入暂不支持，原步骤及参数已保留。")
                if not self.session.session:
                    raise ValueError("请先连接原运行会话。")
                if not self.session.allow_local_input:
                    raise PermissionError("请先明确允许本轮目标应用操作。")
                self.draft["retake"] = {"retake_id": "retake-" + uuid4().hex, "step_id": step["step_id"],
                    "recording_id": "recording-" + uuid4().hex, "session_dir": str(Path(self.session.session).resolve()),
                    "click_kind": self._step_click_kind(step), "candidates": [], "pending_requests": {}}
                self._persist()
                self._submit({"kind": "function_recording", "request": {"action": "start",
                    "recording_id": self.draft["retake"]["recording_id"],
                    "click_kind": self.draft["retake"]["click_kind"], **self._recording_language_fields()}}, "recording_start")
            elif action == "cancel_retake":
                self.draft.pop("retake")
                self._persist()
            elif action == "confirm_retake":
                self._confirm_retake(request)
            elif action in {"start_recording", "pause_recording", "resume_recording", "stop_recording"}:
                verb = action.split("_")[0]
                payload = {"action": verb}
                if verb in {"start", "resume"}:
                    payload.update(self._recording_language_fields())
                    mode = request.get("click_kind", "single" if verb == "start" else self.recording.get("click_kind", "single"))
                    if type(mode) is not str or mode not in {"auto", "single", "double"}:
                        raise ValueError("录制模式必须是自动、单击或双击。")
                    retake = self.draft.get("retake")
                    if retake:
                        expected_mode = retake.get("click_kind") or self._step_click_kind(next(
                            row for row in self.draft["steps"] if row["step_id"] == retake["step_id"]))
                        if mode != expected_mode:
                            raise ValueError("重新示范需保留原步骤的单击或双击模式。")
                    if (verb == "resume" and mode != self.recording.get("click_kind", "single")
                            and self.recording.get("can_change_click_kind") is not True):
                        raise ValueError("本轮输入尚未结算，不能切换单击／双击模式。")
                    payload["click_kind"] = mode
                if verb == "start":
                    if shortcut_target is not None:
                        payload["expected_window_identity"] = deepcopy(shortcut_target)
                    self.draft["recording_id"] = "recording-" + uuid4().hex
                    self.draft["recording_session_dir"] = str(Path(self.session.session).resolve())
                    self.draft["recording_editor_id"] = self._editor_id
                    self.draft["recording_host_identity"] = deepcopy(getattr(self.session, "host_identity", None))
                    self._auto_recording = None
                    self._learning_result = None
                    if (mode == "auto" and self.draft.get("generated_title") and not self.draft["steps"]
                            and not self.draft.get("adopted_recording_events") and learning_enabled(self.library_root)):
                        self._auto_recording = (self.draft["draft_id"], Path(self.session.session).resolve(),
                                                self.draft["recording_id"])
                    self._persist()
                    payload["recording_id"] = self.draft["recording_id"]
                elif verb == "stop" and not self.draft.get("retake"):
                    self.draft["teaching_pending_recording"] = {
                        "session_dir": str(Path(self.session.session).resolve()),
                        "recording_id": self.recording["recording_id"]}
                    self._persist()
                self._submit({"kind": "function_recording", "request": payload}, "recording_" + verb)
            elif action == "preview_step":
                self._require_draft(request)
                step = next((s for s in self.draft["steps"] if s["step_id"] == request.get("step_id")), None)
                if step is None:
                    raise ValueError("步骤列表已改变，请重新读取。")
                definition, candidates = self._build(only_step=step["step_id"])
                candidate = candidates[step["step_id"]]
                step["preview"] = candidate.get("preview") or self._preview(definition, step["step_id"])
                self._persist()
            elif action == "save_draft":
                self._require_draft(request)
                if self._timeline_requires_work():
                    self._save_timeline()
                    return self.state()
                definition, _ = self._build()
                entry = self.catalog.save(definition,
                    parent_revision_sha256=self.entry["revision_sha256"] if self.entry else None)
                history = {key: deepcopy(self.draft[key]) for key in
                    ("teaching_decisions", "adopted_recording_events") if key in self.draft}
                self._open(entry["memory_id"], entry["revision_sha256"], draft_id=self.draft["draft_id"], history=history)
            elif action == "review_draft":
                self.entry = self.catalog.review(self.entry["memory_id"], self.entry["revision_sha256"],
                    reviewer_kind="user", reviewer_id="local-function-studio",
                    reason="用户在本机学习界面确认固定步骤、截图区域和功能边界。")
            elif action in {"trial", "reuse"}:
                compile_request = {"action": "compile",
                    "memory_id": self.entry["memory_id"], "revision_sha256": self.entry["revision_sha256"],
                    "inputs": request.get("inputs", {}), "mode": action}
                prepared_context = request.get("prepared_context")
                if self.entry["definition"]["schema_version"] == "function_memory.v2":
                    compile_request["prepared_context"] = prepared_context if prepared_context is not None else {}
                elif prepared_context not in (None, {}):
                    raise ValueError("function_memory_prepared_context_unsupported")
                compiled = FunctionMemoryService(self.session).handle(compile_request)
                self._submit(compiled["start_command"], "start_run")
            elif action == "enable":
                result = FunctionMemoryService(self.session).handle({"action": "enable",
                    "memory_id": self.entry["memory_id"], "revision_sha256": self.entry["revision_sha256"],
                    "validation_run_id": self._last_run_id})
                self.entry = result["memory"]
            elif action == "cancel":
                self._submit({"kind": "task_plan", "request": {"action": "cancel", "run_id": self.run["run_id"]}}, "cancel")
            elif action == "continue":
                command = self.run["caller_controls"]["continue"]["request"]
                self._submit({"kind": "task_plan", "request": command}, "continue")
            return self.state()

    def _new_draft(self, title, goal, *, english=False, generated_title=False, generated_goal=False):
        draft = {"draft_id": "draft-" + uuid4().hex, "memory_id": "function-" + uuid4().hex,
                 "title": _text(title, "title"), "goal": _text(goal, "goal"),
                 **({"generated_title": True} if generated_title else {}),
                 "agent_prepares": ["Prepare the data for this task and open the feature’s starting screen."
                                    if english else "准备本次任务数据并进入该功能的起始界面。"],
                 "business_checklist": ["Check the data and results for this task."
                                        if english else "核对本次任务的实际数据和结果。"], "steps": [], "dirty": True}
        generated = {"agent_prepares", "business_checklist"}
        if generated_title:
            generated.add("title")
        if generated_goal:
            generated.add("goal")
        draft["generated_content"] = {field: {"key": _DEFAULT_COPY[field][0],
            "value": draft[field][0] if type(draft[field]) is list else draft[field],
            **({"index": 0} if type(draft[field]) is list else {})} for field in generated}
        self._persist(draft=draft)
        self.entry, self.draft = None, draft

    def _require_draft(self, request):
        if (not self.draft or request.get("draft_id") != self.draft["draft_id"]
                or request.get("revision_sha256") != self.draft.get("revision_sha256")):
            raise ValueError("当前草稿已改变，请重新读取。")

    def _require_retake(self, request):
        retake = self.draft.get("retake")
        if not retake or request.get("retake_id") != retake["retake_id"] or request.get("step_id") != retake["step_id"]:
            raise ValueError("本轮重新示范或原步骤已改变，请重新读取。")

    def _runtime_combination(self, rows):
        """Read every source before composing new manual or Runtime assets."""
        from .runtime_sources import read_runtime_source
        from .demonstration import demonstration_binding, read_demonstration
        from .recording import _identity
        from .image_editor import _context
        from app.learning_memory.workspace import MemoryWorkspace
        from app.learning_memory.receipt_adapter import content_hash
        import re
        application, identity, sources, current_sources, bindings = None, None, set(), set(), {}
        for row in rows:
            source = row.get("source") or {}
            key = None
            if source.get("kind") == "runtime_receipt":
                if type(source.get("source_fingerprint")) is not str or re.fullmatch(r"[a-f0-9]{64}", source["source_fingerprint"]) is None:
                    raise ValueError("原 Runtime 来源绑定缺失，请重新选择来源。")
                observed = read_runtime_source(self.data_root, source["session_id"], source["execution_request_id"],
                    expected_fingerprint=source["source_fingerprint"])
                app, window = observed["application"], observed["window_identity"]
                key = ("runtime_receipt", source["session_id"], source["execution_request_id"])
            elif source.get("kind") == "observed_input":
                from .demonstration import validate_observed_click
                session, receipt, _ = self._teaching_source(row)
                try:
                    validate_observed_click(receipt)
                except ValueError as error:
                    raise ValueError(f"“{row['label']}”仍需助手处理；已保留原始操作，不能直接回放。") from error
                window, _, app = demonstration_binding(receipt)
                key = ("observed_input", str(session), source["recording_id"], source["event_id"])
            elif source:
                session = Path(source["session_dir"]).resolve()
                if not session.is_relative_to(self.data_root):
                    raise ValueError("studio_source_outside_data_root")
                receipt, _ = read_demonstration(session, source["recording_id"], source["event_id"])
                if "receipt_sha256" in row and row["receipt_sha256"] != content_hash(receipt):
                    raise ValueError("原手工示范回执已改变，请重新核对原始点击证据。")
                if (receipt.get("status") != "recorded" or receipt.get("action_executed") is not True
                        or receipt.get("dispatch_attempted") is not True or receipt.get("observation_settled") is not True
                        or receipt.get("gaps") != [] or receipt.get("error") is not None):
                    raise ValueError("原手工示范尚未完整结算，不能与 Runtime 步骤组合。")
                window, _, app = demonstration_binding(receipt)
                key = ("manual_click", str(session), source["recording_id"], source["event_id"])
            else:
                with MemoryWorkspace(self.library_root) as library:
                    context = _context(library, self.draft["definition"], row["step_id"])
                app = context["recipe"]["scope"]["application"]
                event = context["event"]
                raw = _identity(event["before"].get("window_identity") or event.get("target_before"))
                window = {"handle": raw.get("handle", raw.get("target_window_handle")),
                    "process_id": raw["process_id"], "process_create_time": raw["process_create_time"]}
                if event.get("session_id") and event.get("kind") != "manual_demonstration":
                    key = ("runtime_receipt", event["session_id"], event["request_id"])
            # Existing archived steps may share one original template/source.
            # Adding that source again still requires a distinct demonstration.
            if key is not None and key in sources and (source or key in current_sources):
                raise ValueError("同一来源操作不能重复加入固定步骤。")
            sources.add(key)
            if source:
                current_sources.add(key)
            if application is None:
                application, identity = deepcopy(app), deepcopy(window)
            elif not _same_application(application, app):
                raise ValueError("所选来源的应用绑定不同，不能放入同一个固定功能。")
            elif identity != window:
                raise ValueError("所选来源并非同一个原窗口身份，请分别整理功能。")
            bindings[row["step_id"]] = {"application": deepcopy(app), "window_identity": deepcopy(window)}
        return bindings

    def _import_runtime_steps(self, request):
        from .runtime_sources import read_runtime_source
        import re
        supplied = request.get("sources")
        if (type(supplied) is not list or not supplied
                or any(type(row) is not dict or set(row) != {"execution_request_id", "source_fingerprint"}
                    or type(row["execution_request_id"]) is not str or type(row["source_fingerprint"]) is not str
                    or re.fullmatch(r"[a-f0-9]{64}", row["source_fingerprint"]) is None for row in supplied)):
            raise ValueError("请勾选至少一项可用的已完成操作。")
        selected = {row["execution_request_id"]: row["source_fingerprint"] for row in supplied}
        if len(selected) != len(supplied):
            raise ValueError("同一来源操作不能重复导入。")
        session_id = request.get("session_id")
        listing = self.runtime_import
        if session_id != listing["session_id"]:
            raise ValueError("来源会话已改变，请先选择会话并读取来源列表。")
        available = {row["execution_request_id"]: row["source_fingerprint"] for row in listing["sources"] if row["status"] == "available"}
        if not set(selected) <= set(available):
            raise ValueError("所选来源已不可用，请重新读取操作列表并查看原因。")
        if any(fingerprint != available[request_id] for request_id, fingerprint in selected.items()):
            raise ValueError("所选来源与已显示的记录不一致，请重新读取来源列表。")
        observed = [read_runtime_source(self.data_root, session_id, row["execution_request_id"],
            expected_fingerprint=selected[row["execution_request_id"]]) for row in listing["sources"]
            if row["execution_request_id"] in selected]
        names = {row.get("parameter_name") for row in self.draft["steps"]}
        rows = []
        for source in observed:
            label = _text(source["label"], "source_label")
            row = {"step_id": "runtime-" + uuid4().hex, "label": label if len(label) <= 200 else label[:197] + "…", "kind": source["kind"],
                "click_kind": source.get("click_kind"),
                "source": {"kind": "runtime_receipt", "session_id": session_id,
                    "execution_request_id": source["execution_request_id"], "source_fingerprint": source["source_fingerprint"]},
                "boxes": {"target_bbox": None, "anchor_bbox": None, "after_bbox": None}}
            if source["parameter_required"]:
                index = 1
                while "text_" + str(index) in names:
                    index += 1
                row["parameter_name"] = "text_" + str(index)
                names.add(row["parameter_name"])
            rows.append(row)
        self._runtime_combination(self.draft["steps"] + rows)
        for row, source in zip(rows, observed):
            row.update(before=self._image(source["before"]), after=self._image(source["after"]))
        self._prepare_runtime_rows(rows)
        self.draft["steps"].extend(rows)
        self.draft.update(draft_id="draft-" + uuid4().hex, dirty=True)
        self._persist()

    def _confirm_retake(self, request):
        retake = self.draft["retake"]
        chosen = next((row for row in retake["candidates"] if row["event_id"] == request.get("event_id")), None)
        if not chosen or request.get("receipt_sha256") != chosen["receipt_sha256"]:
            raise ValueError("请选择本轮的一项成功记录，并重新核对前后图。")
        candidate = self._retake_candidate(chosen["event_id"])
        if candidate != chosen:
            raise ValueError("原示范证据已改变，原步骤未替换。")
        rows = self.draft["steps"]
        index = next((index for index, row in enumerate(rows) if row["step_id"] == retake["step_id"]), None)
        if index is None:
            raise ValueError("所选步骤已改变，原步骤未替换。")
        for i, row in enumerate(rows):
            source = row.get("source") or {}
            if (i != index and source.get("recording_id") == candidate["source"]["recording_id"]
                    and source.get("event_id") == candidate["source"]["event_id"]
                    and Path(source["session_dir"]).resolve() == Path(candidate["source"]["session_dir"]).resolve()):
                raise ValueError("这项来源记录已用于其他步骤，请重新示范。")
        definition = self.draft.get("definition")
        if definition and not _same_application(candidate["application"], definition["application"]):
            raise ValueError("重新示范必须来自原功能的同一应用。")
        result_instruction = rows[index].get("result_instruction")
        rows[index] = {"step_id": rows[index]["step_id"], "label": rows[index]["label"], "kind": candidate["kind"], "click_kind": candidate["click_kind"],
            "before": candidate["before"], "after": candidate["after"], "source": candidate["source"],
            "receipt_sha256": candidate["receipt_sha256"],
            "boxes": {"target_bbox": None, "anchor_bbox": None, "after_bbox": None}}
        if result_instruction is not None:
            rows[index]["result_instruction"] = result_instruction
        self.draft.setdefault("adopted_recording_events", {})[retake["recording_id"]] = [row["event_id"] for row in retake["candidates"]]
        self.draft.pop("retake")
        self.draft["dirty"] = True
        self.draft["draft_id"] = "draft-" + uuid4().hex
        self._persist()

    def _open(self, memory_id, revision, *, draft_id=None, history=None):
        entry = self.catalog.get(memory_id, revision)
        definition = entry["definition"]
        contract = definition.get("function_contract") or {}
        steps, images = [], dict(self.images)
        for step in definition["plan"]["steps"]:
            context = read_step_edit_context(self.library_root, definition, step["step_id"])
            steps.append({"step_id": step["step_id"], "kind": step["action"]["kind"],
                "click_kind": step["action"].get("click_kind"),
                "label": definition.get("presentation", {}).get("step_labels", {}).get(step["step_id"],
                    step["action"].get("goal", step["action"].get("field_goal"))),
                "before": self._image(context["before"], images=images), "after": self._image(context["after"], images=images),
                "boxes": {key: context[key] for key in ("target_bbox", "anchor_bbox", "after_bbox")},
                "parameter_name": (step["action"].get("text") or {}).get("name") if step["action"]["kind"] == "input_sequence" else None})
            if context.get("after_evidence_only"):
                steps[-1]["result_instruction"] = step["verification"]["decision_condition"]
        draft = {"draft_id": draft_id or "draft-" + uuid4().hex, "memory_id": memory_id,
            "revision_sha256": revision, "title": definition["title"], "goal": definition["plan"]["goal"],
            "agent_prepares": contract.get("agent_prepares", []),
            "business_checklist": contract.get("return_to_agent", {}).get("checklist", []),
            "definition": deepcopy(definition), "steps": steps, "dirty": False}
        generated = definition.get("presentation", {}).get("generated_copy", {})
        fields = _generated_fields({**draft, "generated_content": generated.get("fields", {})})
        if fields:
            draft["generated_content"] = fields
            if "title" in fields:
                draft["generated_title"] = True
        generated_labels = generated.get("labels", {})
        for row in steps:
            if row["step_id"] in generated_labels and generated_labels[row["step_id"]] == row["label"]:
                row["label_generated"] = True
        draft.update(history or {})
        self._persist(draft=draft, images=images)
        self.entry, self.draft, self.images = entry, draft, images

    def _update(self, request):
        self._require_draft(request)
        current = {s["step_id"]: s for s in self.draft["steps"]}
        rows = request.get("steps")
        if (type(rows) is not list or len({s.get("step_id") for s in rows}) != len(rows)
                or any(s.get("step_id") not in current for s in rows)):
            raise ValueError("步骤列表已改变，请重新读取。")
        draft = deepcopy(self.draft)
        draft["title"], draft["goal"] = _text(request.get("title"), "title"), _text(request.get("goal"), "goal")
        authored = request.get("authored_fields", [])
        if type(authored) is not list or any(type(field) is not str or field not in _DEFAULT_COPY for field in authored):
            raise ValueError("studio_generated_content_invalid")
        if draft["title"] != self.draft["title"] or "title" in authored or request.get("generated_title") is False:
            draft.pop("generated_title", None)
        for key in ("agent_prepares", "business_checklist"):
            values = request.get(key)
            if type(values) is not list or not values:
                raise ValueError("请填写操作前准备和操作后的核对事项。")
            draft[key] = [_text(value, key) for value in values]
        generated = _generated_fields(self.draft)
        for field in list(generated):
            if draft[field] != self.draft[field] or field in authored or (field == "title" and request.get("generated_title") is False):
                generated.pop(field)
        if generated:
            draft["generated_content"] = generated
        else:
            draft.pop("generated_content", None)
        draft["steps"] = []
        for row in rows:
            step = deepcopy(current[row["step_id"]])
            step.update(label=_text(row.get("label"), "step_label", 200), boxes=deepcopy(row.get("boxes")),
                        parameter_name=row.get("parameter_name"))
            if step["label"] != current[row["step_id"]]["label"] or row.get("label_generated") is False:
                step.pop("label_generated", None)
            step.pop("preview", None)
            draft["steps"].append(step)
        draft["dirty"] = True
        if "replace_completion" in request:
            if type(request["replace_completion"]) is not bool:
                raise ValueError("studio_completion_choice_invalid")
            draft["replace_completion"] = request["replace_completion"]
        self._persist(draft=draft)
        self.draft = draft

    def _build(self, *, only_step=None):
        from .demonstration import propose_demonstration_step
        from .authoring import _box, _distinct_target_anchor
        if not self.draft["steps"]:
            raise ValueError("请先示范至少一个步骤。")
        base = deepcopy(self.draft.get("definition"))
        selected_rows = [row for row in self.draft["steps"] if only_step is None or row["step_id"] == only_step]
        strict_bindings = self._runtime_combination(selected_rows)
        candidates, steps, parameters, application, step_evidence = {}, [], {}, None, {}
        for row in selected_rows:
            boxes = row["boxes"]
            if type(boxes) is not dict or set(boxes) != {"target_bbox", "anchor_bbox", "after_bbox"}:
                raise ValueError("请框选点击目标、定位参照和完成区域。")
            for name in ("target_bbox", "anchor_bbox", "after_bbox"):
                frame = row["after"] if name == "after_bbox" else row["before"]
                _box(boxes[name], [frame["width"], frame["height"]], name)
            _distinct_target_anchor(boxes["target_bbox"], boxes["anchor_bbox"])
            if "source" in row:
                source = row["source"]
                if source.get("kind") == "runtime_receipt":
                    from .runtime_sources import read_runtime_source
                    from .authoring import propose_step
                    read_runtime_source(self.data_root, source["session_id"], source["execution_request_id"],
                        expected_fingerprint=source["source_fingerprint"])
                    candidate = propose_step(self.data_root / source["session_id"], self.library_root,
                        {"execution_request_id": source["execution_request_id"], **boxes},
                        expected_source_fingerprint=source["source_fingerprint"])
                    if candidate["source"].get("source_fingerprint") != source["source_fingerprint"]:
                        raise ValueError("原 Runtime 操作来源已改变，请重新读取；草稿未保存。")
                else:
                    source_session = Path(source["session_dir"]).resolve()
                    if not source_session.is_relative_to(self.data_root):
                        raise ValueError("studio_source_outside_data_root")
                    candidate = propose_demonstration_step(source_session, self.library_root,
                        {"recording_id": source["recording_id"], "event_id": source["event_id"],
                         "goal": row["label"], **boxes}, observed=source.get("kind") == "observed_input")
                    if source.get("kind") == "observed_input" and candidate["source"]["receipt_sha256"] != row["receipt_sha256"]:
                        raise ValueError("原录制操作在整理期间已改变，请重新读取草稿。")
                step = deepcopy(candidate["step"])
                if row["kind"] != step["action"]["kind"] or (row["kind"] == "click"
                        and row.get("click_kind") is not None and row["click_kind"] != step["action"].get("click_kind", "single")):
                    raise ValueError("原步骤的动作类型或单击／双击来源已改变，草稿未保存。")
                current_app = candidate["application"]
            else:
                context = read_step_edit_context(self.library_root, base, row["step_id"])
                if any(boxes[k] != context[k] for k in boxes):
                    candidate = propose_step_edit(self.library_root, base, row["step_id"], **boxes)
                    base = candidate["definition"]
                else:
                    candidate = {}
                step = deepcopy(next(s for s in base["plan"]["steps"] if s["step_id"] == row["step_id"]))
                current_app = base["application"]
            if strict_bindings:
                binding = strict_bindings[row["step_id"]]
                if (current_app != binding["application"] or row.get("source") and
                        candidate["source"]["window_identity"] != binding["window_identity"]):
                    raise ValueError("来源的应用或原窗口身份已改变，草稿未保存。")
            if application is None:
                application = current_app
            elif not _same_application(current_app, application):
                raise ValueError("一个固定功能需来自同一应用。")
            step["step_id"] = row["step_id"]
            if row.get("result_instruction") is not None:
                archived_check = (base or {}).get("presentation", {}).get("step_evidence", {})\
                    .get(row["step_id"], {}).get("after_image_check")
                step_evidence[row["step_id"]] = apply_result_instruction(
                    step, row["result_instruction"], archived_check=archived_check)
            if step["action"]["kind"] == "input_sequence":
                name = row.get("parameter_name")
                if not name or name in parameters:
                    raise ValueError("请为每个输入步骤设置不同的参数名。")
                parameters[name] = {"type": "string", "required": True}
                step["action"]["text"] = {"source": "input", "name": name}
            elif row.get("parameter_name"):
                raise ValueError("只有文字输入步骤可以设置输入参数。")
            steps.append(step)
            candidates[row["step_id"]] = candidate
        prior_contract = (base or {}).get("function_contract") or {}
        function_id = prior_contract.get("function_id", "studio.function_" + sha256(self.draft["memory_id"].encode()).hexdigest()[:32])
        contract = validate_function_contract({"function_id": function_id,
            "agent_prepares": self.draft["agent_prepares"],
            "preparation": {"preparation_summary": {"type": "string", "required": True}},
            "completion_scope": "fixed_ui_sequence",
            "return_to_agent": {"verification_required": True, "checklist": self.draft["business_checklist"]}})
        if base and base.get("function_contract"):
            contract["function_id"] = base["function_contract"]["function_id"]
            contract["preparation"] = base["function_contract"]["preparation"]
        completion = {"step_id": steps[-1]["step_id"], "verification": deepcopy(steps[-1]["verification"])}
        if base and only_step is None and not self.draft.get("replace_completion", False):
            if base["plan"]["completion"]["step_id"] != steps[-1]["step_id"]:
                raise ValueError("最后一步已改变，请明确勾选替换原完成条件后再保存。")
            completion = deepcopy(base["plan"]["completion"])
            original = next(row for row in base["plan"]["steps"] if row["step_id"] == completion["step_id"])
            if completion["verification"] == original["verification"]:
                completion["verification"] = deepcopy(steps[-1]["verification"])
        generated_fields = _generated_fields(self.draft)
        if (self.draft.get("generated_title") and self.draft["title"] in _DEFAULT_COPY["title"][1:]
                and "title" not in generated_fields):
            generated_fields["title"] = {"key": "recording_title", "value": self.draft["title"]}
        generated_labels = {row["step_id"]: row["label"] for row in selected_rows if row.get("label_generated") is True}
        definition = _definition({"schema_version": "function_memory.v2", "memory_id": self.draft["memory_id"],
            "title": self.draft["title"], "application": application, "parameters": parameters,
            "function_contract": contract,
            "presentation": {"step_labels": {row["step_id"]: row["label"] for row in selected_rows},
                **({"generated_copy": {"fields": generated_fields, "labels": generated_labels}}
                   if generated_fields or generated_labels else {}),
                **({"step_evidence": step_evidence} if step_evidence else {})},
            "plan": {"schema_version": "task_plan.v3", "title": self.draft["title"], "goal": self.draft["goal"],
                     "steps": steps, "completion": completion}})
        return definition, candidates

    def _preview(self, definition, step_id):
        from .image_editor import _context, _archived_resolution
        from app.learning_memory.workspace import MemoryWorkspace
        from app.learning_memory.target_read import target_read_scope
        with MemoryWorkspace(self.library_root) as library:
            context = _context(library, definition, step_id)
        with target_read_scope(self.library_root, context["step"]["action"]["target_memory"]) as library:
            resolution = _archived_resolution(library, context, context["step"]["action"]["target_memory"], context["step"]["action"])
        return {"scope": "original_archived_images", "live_trial": False, "can_authorize_input": False,
                "target_resolution": resolution}

    def close(self):
        with self.lock:
            self._recording_shortcut.close()
        if self.session and not self._shared_session:
            if self._recovery_connect_failed:
                # A pinned read binding is not an acquired input connection.
                # Rejected attachment must never stop the original owner's host.
                release = getattr(self.session, "release_attachment", None)
                if release:
                    release()
            else:
                self.session.close()
