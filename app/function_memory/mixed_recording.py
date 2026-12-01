"""Correlate physical input with target-only screenshots on the session owner."""
from collections import deque
from copy import deepcopy
from math import isfinite
from queue import Empty, Full, Queue
import re
from threading import Lock


CONTRACT = "function_memory_observed_input.v1"
KINDS = ("click", "drag", "scroll", "press_key", "text_input", "window_change", "unknown")
PHYSICAL_FIELDS = ("physical_clicks", "double_click_settings", "physical_down_at",
                   "physical_up_at", "intent_ready_at", "click_semantics_preserved")


def missing(reason):
    return {"status": "missing", "reason": reason}


class MixedRecording:
    def __init__(self, directory, target, goal, *, sample, save, interrupt, clock, budgets):
        self.id = directory.name
        self.images = directory.parent.parent / "captures" / "mixed-recordings" / self.id
        self.target, self.goal = deepcopy(target), goal
        self.sample, self.save, self.interrupt, self.clock = sample, save, interrupt, clock
        self.before_age = budgets["max_before_age_ms"] / 1000
        self.after_age = budgets["max_after_capture_ms"] / 1000
        self.inbox = Queue(maxsize=2048)
        self.admission = Lock()
        self.accepting = True
        self.rows = {}
        self.pending = None
        self.pending_samples = []
        self.pending_ceiling = float("inf")
        self.frames = deque(maxlen=24)
        self.capture_gaps = deque(maxlen=32)
        self.last_sample = float("-inf")
        self.last_end = float("-inf")

    def offer(self, event):
        # Callback runs on the native observer. Storage, screenshots and
        # validation run on the host; pass-through delivery never waits for them.
        try:
            with self.admission:
                if not self.accepting:
                    return False
                self.inbox.put_nowait(event)
                return True
        except Full:
            self.interrupt("mixed_recording_queue_overflow")
            return False

    def _capture(self):
        start = self.clock()
        if start - self.last_sample < .12:
            return
        self.last_sample = start
        try:
            frame, png = self.sample()
        except (ValueError, PermissionError, OSError):
            # Missing foreground, visibility or identity is an evidence gap.
            self._capture_gap(start)
            return
        end = self.clock()
        if frame.get("window_identity") != self.target["window_identity"] or end < start:
            self._capture_gap(start)
            return
        if self.frames and self.frames[-1][0]["window_rect"] != frame["window_rect"]:
            self._capture_gap(start)
        item = ({**frame, "capture_started_at": start, "capture_finished_at": end}, png)
        self.frames.append(item)
        if self.pending and end <= self.pending["finished_at"] + self.after_age:
            self.pending_samples.append(item)

    def _capture_gap(self, at):
        self.capture_gaps.append(at)
        if self.pending and self.pending["finished_at"] <= at:
            self.pending_ceiling = min(self.pending_ceiling, at)

    def _reference(self, sample):
        frame, png = sample
        capture_id = frame["capture_id"]
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", capture_id) or not re.fullmatch("[0-9a-f]{64}", frame["sha256"]):
            raise ValueError("mixed_recording_invalid_capture_id")
        self.images.mkdir(parents=True, exist_ok=True)
        # Distinct timed acquisitions can share immutable, identical PNG bytes.
        path = self.images / (frame["sha256"] + ".png")
        if not path.exists():
            staging = path.with_suffix(".tmp")
            staging.write_bytes(png)
            staging.replace(path)
        return {**deepcopy(frame), "image_path": str(path), "status": "referenced"}

    def _accept(self, event):
        eid, action = event["event_id"], event["action"]
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,79}", eid) or eid in self.rows:
            raise ValueError("mixed_recording_invalid_or_duplicate_event")
        start, end = event["occurred_at"], event["finished_at"]
        if (any(type(t) not in (float, int) or not isfinite(t) for t in (start, end)) or end < start
                or action.get("kind") not in KINDS):
            raise ValueError("mixed_recording_event_invalid")
        self._finish(start)
        identity = event["window_identity"]
        geometry = event["window_rect"]
        bound = identity == self.target["window_identity"]
        if action["kind"] == "text_input":
            # A recorded input slot never contains literal text or clipboard data.
            method = action.get("method")
            action = {"kind": "text_input", "method": method if method in ("paste", "typing") else "unavailable",
                      "value_source": "parameter", "commit_status": "unverified"}
        row = {"contract_version": CONTRACT, "source": "observed_input", "recording_id": self.id,
            "event_id": eid, "goal": self.goal, "action": deepcopy(action), "observed_order": len(self.rows) + 1,
            "window_identity": deepcopy(identity), "window_rect": deepcopy(geometry),
            "native_identity": deepcopy(self.target["native_identity"]) if bound else None,
            "occurred_at": start, "finished_at": end, "finalized": False,
            "before": missing("no_eligible_pre_input_frame"), "after": missing("awaiting_next_input_boundary"),
            "observation_settled": None, "status": "observed", "replay_status": "requires_review",
            "dispatch_attempted": False, "action_executed": None, "original_dispatch": None,
            "task_effect_verified": None, "automatic_retry_allowed": False,
            **{key: deepcopy(event[key]) for key in PHYSICAL_FIELDS if key in event}}
        if not bound or action["kind"] in ("window_change", "unknown", "text_input"):
            row["before"] = missing("no_visual_evidence_for_event")
        else:
            for sample in reversed(self.frames):
                frame = sample[0]
                if (frame["window_rect"] == geometry and self.last_end <= frame["capture_started_at"] and
                        0 <= start - frame["capture_finished_at"] <= self.before_age and
                        not any(frame["capture_started_at"] < gap <= start for gap in self.capture_gaps)):
                    row["before"] = self._reference(sample)
                    break
        row["gaps"] = [r["reason"] for r in (row["before"], row["after"]) if r["status"] == "missing"]
        self.pending = self.rows[eid] = row
        self.pending_ceiling = min((gap for gap in self.capture_gaps if gap >= end), default=float("inf"))
        self.pending_samples = [sample for sample in self.frames if sample[0]["capture_started_at"] >= end
                                and sample[0]["capture_finished_at"] <= end + self.after_age]
        self.last_end = max(self.last_end, end)
        self.save(row)

    def _finish(self, boundary):
        if self.pending is None:
            return
        row = self.pending
        boundary = min(boundary, self.pending_ceiling)
        after = missing("no_eligible_post_input_frame")
        if row["before"].get("reason") == "no_visual_evidence_for_event":
            after = missing("no_visual_evidence_for_event")
        else:
            samples = [sample for sample in self.pending_samples if
                       sample[0]["window_rect"] == row["window_rect"] and
                       row["finished_at"] <= sample[0]["capture_started_at"] and
                       sample[0]["capture_finished_at"] <= boundary]
            if samples:
                # Pick the last real frame within the action's observation
                # window. Two independent acquisitions must agree to claim stability.
                after = self._reference(samples[-1])
                if len(samples) >= 2:
                    previous = samples[-2][0]
                    stable = (previous["capture_id"] != after["capture_id"] and
                              previous["capture_finished_at"] <= after["capture_started_at"] and
                              previous["sha256"] == after["sha256"])
                    row["observation_settled"] = stable
                    if stable:
                        row["stability_witness"] = self._reference(samples[-2])
        row.update(after=after, finalized=True)
        row["gaps"] = [r["reason"] for r in (row["before"], after) if r["status"] == "missing"]
        if after["status"] == "referenced" and row["observation_settled"] is not True:
            row["gaps"].append("post_input_stability_unconfirmed")
        self.save(row)
        self.pending, self.pending_samples = None, []

    def tick(self, *, finish=False):
        if finish:
            with self.admission:
                self.accepting = False
        else:
            self._capture()
        changed = False
        while True:
            try:
                event = self.inbox.get_nowait()
            except Empty:
                break
            if event.get("observation_boundary") == "modifier_started":
                # Modifier-down can change the UI before the eventual key action.
                # Keep earlier frames available to that chord or lone modifier.
                self._finish(event["occurred_at"])
            elif event.get("observation_boundary") in ("left_target", "returned_to_target"):
                boundary = event["occurred_at"]
                self._finish(boundary)
                # An operator returning to the workbench and later to the
                # application starts a new visual context, not a learned step.
                self.frames = deque((s for s in self.frames if s[0]["capture_started_at"] >= boundary),
                                    maxlen=self.frames.maxlen)
                self.last_end = max(self.last_end, boundary)
            else:
                self._accept(event)
            changed = True
        if finish:
            self._finish(self.clock())
            self.frames.clear()
            self.capture_gaps.clear()
            self.last_sample = self.last_end = self.clock()
        return changed
