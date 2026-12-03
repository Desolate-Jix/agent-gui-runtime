"""Printable Unicode input under the existing live-input authority.

This primitive never focuses a target, uses the clipboard, sends control keys,
or retries text after an incomplete native dispatch.
"""
from __future__ import annotations

import ctypes


KEYEVENTF_UNICODE = 0x0004
KEYEVENTF_KEYUP = 0x0002
_BATCH_UNITS = 64


class UnicodeTextDispatchError(RuntimeError):
    """Incomplete Unicode input; inspect ``unicode_dispatch`` and never replay."""


class _NativeBackend:
    def __init__(self):
        # Importing this module alone must not initialize a Windows backend.
        from app.core.input_controller import INPUT, INPUT_UNION, KEYBDINPUT, input_controller
        self.INPUT, self.INPUT_UNION, self.KEYBDINPUT = INPUT, INPUT_UNION, KEYBDINPUT
        self.ensure = input_controller._ensure_windows_input

    def build(self, events):
        return (self.INPUT * len(events))(*[
            self.INPUT(type=1, union=self.INPUT_UNION(ki=self.KEYBDINPUT(
                wVk=0, wScan=unit, dwFlags=flags, time=0, dwExtraInfo=None)))
            for unit, flags in events])

    def send(self, inputs):
        return ctypes.windll.user32.SendInput(len(inputs), ctypes.byref(inputs), ctypes.sizeof(self.INPUT))


def _batches(text):
    batch = []
    for char in text:
        encoded = char.encode("utf-16-le", errors="strict")
        units = [int.from_bytes(encoded[i:i + 2], "little") for i in range(0, len(encoded), 2)]
        if len(batch) + len(units) > _BATCH_UNITS:
            yield batch
            batch = []
        batch.extend(units)
    if batch:
        yield batch


def _attach(error, state):
    error.unicode_dispatch = dict(state)
    return error


def send_unicode_text(text, verify_target):
    """Send printable text in bounded, target-verified UTF-16 batches.

    ``verify_target()`` must raise on rejection; ``None`` and ``True`` mean the
    caller's target/cancellation checks passed. It runs before every batch.
    Native dispatch additionally uses the existing InputController singleton's
    live-input gate. A partial result raises with immutable-count diagnostics;
    only a proven final unmatched down may receive one cleanup up, never text.
    """
    if type(text) is not str or any(not char.isprintable() for char in text):
        raise ValueError("unicode_keyboard_requires_printable_text")
    if not callable(verify_target):
        raise ValueError("unicode_keyboard_target_verifier_required")
    # Validate all input before the first side effect, including lone surrogates.
    try:
        batches = list(_batches(text))
    except UnicodeEncodeError as error:
        raise ValueError("unicode_keyboard_invalid_utf16_text") from error
    total = sum(map(len, batches))
    state = {"input_attempted": False, "completed_batches": 0, "events_sent": 0,
             "requested_utf16_units": total, "outcome_unknown": False,
             "automatic_retry_allowed": False, "cleanup_attempted": False,
             "cleanup_verified": None}
    if not batches:
        return {"input_backend": "SendInput+Unicode", "characters": 0, "utf16_units": 0,
                "events_sent": 0, "batches": 0, "complete": True}
    backend = _NativeBackend()
    try:
        for units in batches:
            verified = verify_target()
            if verified is not None and verified is not True:
                raise UnicodeTextDispatchError("unicode_keyboard_target_not_verified")
            events = [(unit, flags) for unit in units for flags in
                      (KEYEVENTF_UNICODE, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP)]
            inputs = backend.build(events)
            backend.ensure()  # Same live authority/cancellation boundary as _send_key.
            state["input_attempted"] = True
            try:
                sent = backend.send(inputs)
            except BaseException:
                state["outcome_unknown"] = True
                raise
            if type(sent) is not int or not 0 <= sent <= len(events):
                state["outcome_unknown"] = True
                raise UnicodeTextDispatchError("unicode_keyboard_native_count_unknown")
            state["events_sent"] += sent
            if sent != len(events):
                error = UnicodeTextDispatchError("unicode_keyboard_partial_dispatch")
                if sent % 2:
                    # Only this call's known final down is eligible for cleanup.
                    # Like _send_key's release scope, revocation cannot strand it.
                    state["cleanup_attempted"] = True
                    try:
                        release = backend.build([(events[sent - 1][0], KEYEVENTF_UNICODE | KEYEVENTF_KEYUP)])
                        released = backend.send(release)
                        state["cleanup_verified"] = type(released) is int and released == 1
                    except BaseException:
                        state["cleanup_verified"] = False
                    if state["cleanup_verified"] is not True:
                        state["outcome_unknown"] = True
                        error.add_note("Unicode key release failed; key state is unknown")
                raise error
            state["completed_batches"] += 1
    except BaseException as error:
        raise _attach(error, state)
    return {"input_backend": "SendInput+Unicode", "characters": len(text), "utf16_units": total,
            "events_sent": state["events_sent"], "batches": state["completed_batches"], "complete": True}


__all__ = ["send_unicode_text", "UnicodeTextDispatchError"]
