"""Unicode dispatch tests inject every native boundary; no desktop or clipboard."""
from types import SimpleNamespace

import pytest

from app.core import unicode_keyboard as keyboard


@pytest.fixture
def backend(monkeypatch):
    calls = []
    responses = []
    def ensure():
        calls.append(("authority",))
    def build(events):
        return list(events)
    def send(events):
        calls.append(("send", list(events)))
        answer = responses.pop(0) if responses else len(events)
        if isinstance(answer, BaseException):
            raise answer
        return answer
    fake = SimpleNamespace(ensure=ensure, build=build, send=send, calls=calls, responses=responses)
    monkeypatch.setattr(keyboard, "_NativeBackend", lambda: fake)
    return fake


def test_printable_unicode_balances_events_and_utf16_surrogate_pairs(backend):
    result = keyboard.send_unicode_text("A中😀", lambda: None)
    assert backend.calls == [("authority",), ("send", [
        (0x41, 4), (0x41, 6), (0x4E2D, 4), (0x4E2D, 6),
        (0xD83D, 4), (0xD83D, 6), (0xDE00, 4), (0xDE00, 6)])]
    assert result == {"input_backend": "SendInput+Unicode", "characters": 3,
        "utf16_units": 4, "events_sent": 8, "batches": 1, "complete": True}


def test_verifies_and_checks_authority_before_every_batch_without_splitting_pair(backend, monkeypatch):
    monkeypatch.setattr(keyboard, "_BATCH_UNITS", 4)
    def verify():
        backend.calls.append(("verify",))
        return True
    result = keyboard.send_unicode_text("abc😀z", verify)
    assert [c[0] for c in backend.calls] == ["verify", "authority", "send"] * 2
    sends = [c[1] for c in backend.calls if c[0] == "send"]
    assert [unit for unit, flags in sends[0] if flags == 4] == [97, 98, 99]
    assert [unit for unit, flags in sends[1] if flags == 4] == [0xD83D, 0xDE00, 122]
    assert result["utf16_units"] == 6 and result["batches"] == 2


@pytest.mark.parametrize("text", [None, 1, b"abc", "a\tb", "a\nb", "a\rb", "a\0b",
    "\b", "\x1b", "\x7f", "\x85", "\u2028", "\u2029", "\ud800", "\udfff"])
def test_nonprintable_or_invalid_text_rejected_before_verification_and_native(backend, text):
    with pytest.raises(ValueError):
        keyboard.send_unicode_text(text, lambda: pytest.fail("must validate all text first"))
    assert backend.calls == []


def test_empty_text_is_noop_but_still_requires_callable_verifier(backend):
    assert keyboard.send_unicode_text("", lambda: None)["events_sent"] == 0
    with pytest.raises(ValueError):
        keyboard.send_unicode_text("", None)
    assert not backend.calls


@pytest.mark.parametrize("verdict", [False, 0, "yes", {}])
def test_target_callback_must_succeed_and_cannot_return_ambiguous_value(backend, verdict):
    with pytest.raises(keyboard.UnicodeTextDispatchError) as caught:
        keyboard.send_unicode_text("A", lambda: verdict)
    assert caught.value.unicode_dispatch["input_attempted"] is False
    assert backend.calls == []


def test_callback_cancellation_after_complete_batch_stops_with_original_exception(backend, monkeypatch):
    monkeypatch.setattr(keyboard, "_BATCH_UNITS", 2)
    error = RuntimeError("cancelled")
    calls = 0
    def verify():
        nonlocal calls
        calls += 1
        if calls == 2:
            raise error
    with pytest.raises(RuntimeError) as caught:
        keyboard.send_unicode_text("abc", verify)
    assert caught.value is error
    assert error.unicode_dispatch["completed_batches"] == 1
    assert error.unicode_dispatch["events_sent"] == 4
    assert error.unicode_dispatch["outcome_unknown"] is False
    assert len([c for c in backend.calls if c[0] == "send"]) == 1


def test_authority_revocation_before_native_dispatch_does_not_attempt_input(backend):
    def revoked():
        raise PermissionError("revoked")
    backend.ensure = revoked
    with pytest.raises(PermissionError) as caught:
        keyboard.send_unicode_text("abc", lambda: None)
    assert caught.value.unicode_dispatch["input_attempted"] is False
    assert not backend.calls


@pytest.mark.parametrize("sent", [0, 2, 4])
def test_partial_even_prefix_is_never_replayed_or_cleaned(backend, sent):
    backend.responses[:] = [sent]
    with pytest.raises(keyboard.UnicodeTextDispatchError) as caught:
        keyboard.send_unicode_text("abc", lambda: None)
    state = caught.value.unicode_dispatch
    assert state["input_attempted"] is True and state["events_sent"] == sent
    assert state["automatic_retry_allowed"] is False and state["cleanup_attempted"] is False
    assert state["completed_batches"] == 0
    assert len([c for c in backend.calls if c[0] == "send"]) == 1


def test_partial_odd_prefix_releases_only_its_last_pending_unicode_unit_once(backend):
    backend.responses[:] = [3, 1]
    with pytest.raises(keyboard.UnicodeTextDispatchError) as caught:
        keyboard.send_unicode_text("abc", lambda: None)
    sends = [c[1] for c in backend.calls if c[0] == "send"]
    assert sends[1] == [(ord("b"), 6)]
    assert caught.value.unicode_dispatch["cleanup_verified"] is True
    assert caught.value.unicode_dispatch["events_sent"] == 3
    assert len([c for c in backend.calls if c[0] == "authority"]) == 1


@pytest.mark.parametrize("release", [0, RuntimeError("native release failed")])
def test_release_failure_does_not_mask_partial_error_and_retains_unknown_state(backend, release):
    backend.responses[:] = [1, release]
    with pytest.raises(keyboard.UnicodeTextDispatchError, match="partial_dispatch") as caught:
        keyboard.send_unicode_text("abc", lambda: None)
    assert caught.value.unicode_dispatch["cleanup_verified"] is False
    assert caught.value.unicode_dispatch["outcome_unknown"] is True
    assert len([c for c in backend.calls if c[0] == "send"]) == 2


@pytest.mark.parametrize("native", [RuntimeError("native unknown"), -1, 99, None, True])
def test_unknown_native_outcome_does_not_guess_pending_key_or_retry(backend, native):
    backend.responses[:] = [native]
    with pytest.raises(RuntimeError) as caught:
        keyboard.send_unicode_text("abc", lambda: None)
    assert caught.value.unicode_dispatch["outcome_unknown"] is True
    assert caught.value.unicode_dispatch["cleanup_attempted"] is False
    assert len([c for c in backend.calls if c[0] == "send"]) == 1


def test_native_backend_builds_zero_vk_unicode_events_without_dispatch(monkeypatch):
    import app.core.input_controller as existing
    native = keyboard._NativeBackend()
    inputs = native.build([(0xD83D, 4), (0xD83D, 6)])
    assert native.ensure.__self__ is existing.input_controller
    assert [(item.type, item.union.ki.wVk, item.union.ki.wScan, item.union.ki.dwFlags,
        item.union.ki.time, bool(item.union.ki.dwExtraInfo)) for item in inputs] == [
            (1, 0, 0xD83D, 4, 0, False), (1, 0, 0xD83D, 6, 0, False)]
