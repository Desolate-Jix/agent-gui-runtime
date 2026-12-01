"""Reduce observed target-window activity to an ordered, non-executing timeline."""
from threading import RLock
from time import monotonic
from uuid import uuid4


class MixedGestures:
    def __init__(self, window_identity, window_rect, on_event, on_interrupt, *, clock=monotonic):
        self.root = {"window_identity": window_identity, "window_rect": list(window_rect),
                     "receiver": window_identity.get("handle", window_identity.get("target_window_handle"))}
        self.on_event, self.on_interrupt, self.clock = on_event, on_interrupt, clock
        self.lock = RLock()
        self.state = "idle"
        self.pointer = self.pending = self.modifier_tap = None
        self.modifier_start = None
        self.last_window = self.root
        self.inside_target = True
        self.count = 0
        self.settings = {"time_ms": 500, "width_px": 4, "height_px": 4}
        self.drag_width, self.drag_height = 4, 4

    def _configure_double_click(self, milliseconds, pixels, *, width, height):
        self.settings = {"time_ms": milliseconds, "width_px": width or pixels, "height_px": height or pixels}

    def start(self):
        with self.lock:
            self.state = "recording"

    def snapshot(self):
        with self.lock:
            return {"state": self.state, "offered_intents": self.count, "passive": True,
                    "pending_pair": self.pointer is not None, "pending_gesture": self.pending is not None,
                    "swallowed_down_pending_up": False}

    def _offer(self, event):
        if self.state != "recording":
            return False
        try:
            accepted = self.on_event(event)
        except Exception:
            self._notify_interruption("mixed_event_sink_failed")
            return False
        if accepted is False:
            self._notify_interruption("mixed_event_sink_rejected")
            return False
        return True

    def _send(self, context, action, start, end, **details):
        if self._offer({"event_id": "event-" + uuid4().hex, "window_identity": dict(context["window_identity"]),
                        "window_rect": list(context["window_rect"]), "action": action,
                        "occurred_at": start, "finished_at": end, **details}):
            self.count += 1

    def _notify_interruption(self, reason):
        self.state = "paused"
        try:
            self.on_interrupt(reason, None)
        except Exception:
            pass  # The input must still reach the application.

    def _flush(self):
        item, self.pending = self.pending, None
        if item is not None:
            self._send(item["context"], item["action"], item["start"], item["end"], **item["details"])

    def _hold(self, context, action, start, end, **details):
        self.pending = {"context": context, "action": action, "start": start, "end": end, "details": details}

    @staticmethod
    def _same_window(left, right):
        return left is not None and right is not None and left["window_identity"] == right["window_identity"]

    def _window(self, context, now):
        self.focus(context is not None, now)
        if context is None or self._same_window(context, self.last_window):
            return
        self._flush()
        self._send(context, {"kind": "window_change", "direction": "entered_target"}, now, now)
        self.last_window = context

    def _interrupt_pointer(self, now, reason):
        if self.pointer is not None:
            p, self.pointer = self.pointer, None
            self._flush()
            self._send(p["context"], {"kind": "unknown", "reason": reason}, p["start"], now)

    def _settle(self, now, reason):
        self.modifier_tap = None
        self.modifier_start = None
        self._interrupt_pointer(now, reason)
        self._flush()

    def pause(self):
        with self.lock:
            self._settle(self.clock(), "paused_during_gesture")
            self.state = "paused"
            return self.snapshot()

    def resume(self, *, click_kind=None):
        with self.lock:
            if self.state != "paused":
                raise ValueError("function_memory_hook_cannot_resume")
            self.state = "recording"
            return self.snapshot()

    def close(self):
        with self.lock:
            self._settle(self.clock(), "stopped_during_gesture")
            self.state = "stopped"

    def interrupt(self, reason):
        with self.lock:
            if self.state == "recording":
                self._settle(self.clock(), reason)
                self._notify_interruption(reason)

    def focus(self, inside, now):
        """Fence screenshots and click pairing without adding a demonstration step."""
        with self.lock:
            if self.state != "recording" or self.inside_target == inside:
                return
            self.inside_target = inside
            self.modifier_tap = None
            self.modifier_start = None
            if not inside:
                self._settle(now, "pointer_target_changed")
            self._offer({"observation_boundary": "returned_to_target" if inside else "left_target", "occurred_at": now})

    def tick(self, now):
        with self.lock:
            if self.state != "recording" or not self.pending or self.pointer:
                return
            kind = self.pending["action"]["kind"]
            # Keep text edits together until another physical action or stop.
            if kind == "click" and now - self.pending["start"] > self.settings["time_ms"] / 1000 + .035:
                self._flush()
            elif kind == "scroll" and now - self.pending["end"] > .3:
                self._flush()

    def _second_down(self, context, point, stamp, modifiers):
        last = self.pending
        if not last or last["action"].get("click_kind") != "single" or modifiers:
            return False
        if context != last["context"] or "modifiers" in last["action"]:
            return False
        pair = last["details"]["physical_clicks"][0]
        delta = (stamp - pair["native_down_time_ms"]) & 0xffffffff
        if (stamp - pair["native_up_time_ms"]) & 0x80000000:
            return False
        old = pair["down_position"]
        return (delta <= self.settings["time_ms"]
                and all(2 * abs(point[i] - old[i]) < self.settings[field]
                        for i, field in enumerate(("width_px", "height_px"))))

    @staticmethod
    def _position(context, x, y):
        left, top, _, _ = context["window_rect"]
        return [x - left, y - top]

    def mouse(self, kind, context, x, y, *, stamp, now, modifiers=(), delta=0):
        with self.lock:
            if self.state != "recording":
                return
            if kind == "move":
                if self.pointer:
                    p = self.pointer
                    if abs(x - p["x"]) >= self.drag_width or abs(y - p["y"]) >= self.drag_height:
                        p["dragged"] = True
                return
            self.modifier_tap = None
            self.modifier_start = None
            if kind.endswith("_up") and self.pointer:
                self._release(kind[:-3], context, x, y, stamp, now, modifiers)
                return
            if kind.endswith("_up"):
                return  # Gesture began before recording or outside this window.
            self._interrupt_pointer(now, "overlapping_pointer_gesture")
            self._window(context, now)
            if context is None:
                return
            point = self._position(context, x, y)
            if kind.endswith("_down"):
                button = kind[:-5]
                if button != "left" or not self._second_down(context, point, stamp, modifiers):
                    self._flush()
                self.pointer = {"button": button, "context": context, "x": x, "y": y, "point": point,
                                "start": now, "stamp": stamp, "modifiers": tuple(modifiers), "dragged": False}
            elif kind in ("wheel", "horizontal_wheel"):
                axis = "vertical" if kind == "wheel" else "horizontal"
                previous = self.pending
                if (previous and previous["action"]["kind"] == "scroll" and previous["context"] == context
                        and previous["action"]["axis"] == axis and previous["action"]["delta"] * delta > 0
                        and previous["action"]["position"] == point and previous["action"].get("modifiers", []) == list(modifiers)
                        and now - previous["end"] <= .3):
                    previous["action"]["delta"] += delta
                    previous["end"] = now
                    return
                self._flush()
                action = {"kind": "scroll", "axis": axis, "delta": delta, "position": point}
                if modifiers:
                    action["modifiers"] = list(modifiers)
                self._hold(context, action, now, now)
            else:
                self._flush()
                self._send(context, {"kind": "unknown", "reason": "other_pointer_action"}, now, now)

    def _release(self, button, context, x, y, stamp, now, modifiers):
        p, self.pointer = self.pointer, None
        if button != p["button"] or not self._same_window(context, p["context"]) or context["window_rect"] != p["context"]["window_rect"]:
            self._flush()
            self._send(p["context"], {"kind": "unknown", "reason": "pointer_target_changed"}, p["start"], now)
            self._window(context, now)
            return
        point = self._position(context, x, y)
        first = p["point"]
        mods = list(dict.fromkeys((*p["modifiers"], *modifiers)))
        pair = {"down_at": p["start"], "up_at": now, "down_position": first, "up_position": point,
                "native_down_time_ms": p["stamp"], "native_up_time_ms": stamp}
        dragged = p["dragged"] or abs(x - p["x"]) >= self.drag_width or abs(y - p["y"]) >= self.drag_height
        held = (stamp - p["stamp"]) & 0xffffffff
        left, top, right, bottom = context["window_rect"]
        if not (left <= p["x"] < right and top <= p["y"] < bottom and left <= x < right and top <= y < bottom):
            action = {"kind": "unknown", "reason": "outside_capture_surface"}
        elif dragged:
            action = {"kind": "drag", "button": button, "from": first, "to": point}
        elif context["receiver"] != p["context"]["receiver"]:
            action = {"kind": "unknown", "reason": "pointer_target_changed"}
        elif held > 600:
            action = {"kind": "unknown", "reason": "long_press", "button": button, "position": first}
        elif button not in ("left", "right"):
            action = {"kind": "unknown", "reason": "other_mouse_button", "button": button, "position": first}
        else:
            action = {"kind": "click", "click_kind": "single" if button == "left" else "right", "position": first}
        if mods:
            action["modifiers"] = mods
        if action["kind"] != "click":
            self._flush()
            self._send(p["context"], action, p["start"], now)
            return
        last = self.pending
        if action["click_kind"] == "single" and self._second_down(p["context"], first, p["stamp"], mods):
            self.pending = None
            first_pair = last["details"]["physical_clicks"][0]
            self._send(p["context"], {"kind": "click", "click_kind": "double", "position": first_pair["down_position"]},
                       last["start"], now, physical_clicks=[first_pair, pair], double_click_settings=dict(self.settings),
                       physical_down_at=last["start"], physical_up_at=now, intent_ready_at=now)
            return
        self._flush()
        details = dict(physical_clicks=[pair], physical_down_at=p["start"], physical_up_at=now, intent_ready_at=now)
        if button == "left" and not mods:
            self._hold(p["context"], action, p["start"], now, **details)
        else:
            self._send(p["context"], action, p["start"], now, **details)

    def key(self, context, kind, label, now):
        """Only semantic names or parameter placeholders reach this layer."""
        with self.lock:
            if self.state != "recording":
                return
            modifier_start, self.modifier_start = self.modifier_start, None
            self.modifier_tap = None
            start = modifier_start[1] if modifier_start and modifier_start[0] == context else now
            self._interrupt_pointer(now, "key_during_pointer_gesture")
            self._window(context, start)
            if context is None:
                return
            pending = self.pending
            if kind == "text_input":
                if (pending and pending["action"].get("kind") == kind and context == pending["context"]
                        and pending["action"]["method"] == label and label != "paste"):
                    pending["end"] = now
                    return
                self._flush()
                self._hold(context, {"kind": kind, "method": label, "value_source": "parameter",
                                     "commit_status": "unverified"}, start, now)
                return
            self._flush()
            action = {"kind": "press_key", "key": label} if kind == "press_key" else {"kind": "unknown", "reason": label}
            self._send(context, action, start, now)

    def modifier(self, context, name, pressed, held, now):
        with self.lock:
            if self.state != "recording":
                return
            if pressed:
                if self.pointer:
                    mods = self.pointer["modifiers"]
                    if name not in mods:
                        self.pointer["modifiers"] = (*mods, name)
                elif context is not None:
                    if self.modifier_start is None or self.modifier_start[0] != context:
                        self.modifier_start = (context, now)
                    # Alt and similar keys may change the screen before a chord
                    # completes. Close the preceding action's visual interval now.
                    # Shift within pending typing remains part of that text edit.
                    if not self.pending or self.pending["action"]["kind"] != "text_input":
                        self._flush()
                        self._offer({"observation_boundary": "modifier_started", "occurred_at": now})
                if self.pointer or any(other != name for other in held):
                    self.modifier_tap = None
                elif self.modifier_tap is None:
                    self.modifier_tap = (name, context, now)
            else:
                tap, self.modifier_tap = self.modifier_tap, None
                if not any(other != name for other in held):
                    self.modifier_start = None
                if tap and tap[:2] == (name, context):
                    self._window(context, tap[2])
                    self._flush()
                    self._send(context, {"kind": "press_key", "key": name}, tap[2], now)
