"""Offline physical-key callbacks retain only each action's own PNG evidence."""
from copy import deepcopy
import ctypes
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

from PIL import Image
import pytest

from app.core.json_snapshot import read_json_snapshot, write_json_snapshot
from app.function_memory.mixed_gestures import MixedGestures
from app.function_memory.mixed_hook import _KeyboardEvent, _MixedDriver
from app.function_memory.mixed_recording import MixedRecording


IDENTITY = {"handle": 12, "process_id": 34, "process_create_time": 56.0}
RECT = [0, 0, 80, 60]
TARGET = {"window_identity": IDENTITY, "window_rect": RECT, "receiver": 12}
POPUP = {"window_identity": {**IDENTITY, "handle": 14}, "window_rect": RECT, "receiver": 14}


class OfflineObservation:
    def __init__(self, directory):
        self.now, self.color = 0, "red"
        self.directory, self.events, self.frames, self.interruptions = directory, [], [], []
        (directory / "events").mkdir(parents=True)
        self.recording = MixedRecording(directory, {"window_identity": IDENTITY,
            "window_rect": RECT, "native_identity": {"executable_path": r"C:\Offline\test.exe"}},
            "offline modifier boundary", sample=self.capture, save=self.save,
            interrupt=lambda *args: self.interruptions.append(args), clock=lambda: self.now,
            budgets={"max_before_age_ms": 250, "max_after_capture_ms": 2000})

        def offer(event):
            self.events.append(deepcopy(event))
            return self.recording.offer(event)

        self.gestures = MixedGestures(IDENTITY, RECT, offer,
            lambda *args: self.interruptions.append(args), clock=lambda: self.now)
        self.gestures.start()
        # Exercise the actual native keyboard payload adapter, without installing a hook.
        self.driver = object.__new__(_MixedDriver)
        self.driver.identity, self.driver.machine = IDENTITY, self.gestures
        self.driver.clock = lambda: self.now
        self.driver._alive = lambda: True
        self.driver._associated = lambda *args: True
        self.driver._time = lambda stamp: stamp / 1000

    def capture(self):
        image = Image.new("RGB", (80, 60), self.color)
        output = BytesIO()
        image.save(output, format="PNG")
        png = output.getvalue()
        frame = {"capture_id": f"frame-{len(self.frames) + 1}", "sha256": sha256(png).hexdigest(),
                 "window_identity": IDENTITY, "window_rect": RECT,
                 "image_size": {"width": 80, "height": 60}}
        self.frames.append((self.now, self.color, frame["capture_id"]))
        return frame, png

    def save(self, row):
        write_json_snapshot(self.directory / "events" / (row["event_id"] + ".json"), row)

    def sample(self, at, color):
        self.now, self.color = at, color
        self.gestures.tick(at)
        self.recording.tick()

    def key(self, vk, at, *, held=(), pressed=True, context=TARGET):
        self.now = at
        self.driver._user = SimpleNamespace(GetForegroundWindow=lambda: context["receiver"])
        self.driver._context = lambda handle: context
        self.driver._modifiers = lambda: held
        self.driver._key_message(ctypes.byref(_KeyboardEvent(vk, 0, 0, round(at * 1000), 0)), pressed=pressed)

    def click(self, down=.05, up=.07):
        for kind, at in (("left_down", down), ("left_up", up)):
            self.now = at
            self.gestures.mouse(kind, TARGET, 10, 10, now=at, stamp=round(at * 1000))

    def finish(self, at=.9):
        self.now = at
        self.gestures.close()
        self.recording.tick(finish=True)
        assert not self.interruptions
        rows = list(self.recording.rows.values())
        for row in rows:
            assert row == read_json_snapshot(self.directory / "events" / (row["event_id"] + ".json"))
            assert not row["dispatch_attempted"] and row["action_executed"] is None
        return rows


@pytest.fixture
def observation(tmp_path):
    return OfflineObservation(tmp_path / "function-recordings" / "lesson")


def assert_pixel(reference, color):
    raw = Path(reference["image_path"]).read_bytes()
    assert sha256(raw).hexdigest() == reference["sha256"]
    assert Image.open(BytesIO(raw)).getpixel((0, 0)) == Image.new("RGB", (1, 1), color).getpixel((0, 0))


@pytest.mark.parametrize("eligible_earlier_frames", [False, True])
def test_alt_then_key_never_uses_shortcut_frames_as_the_previous_click_result(observation, eligible_earlier_frames):
    scene = observation
    scene.sample(0, "red")
    scene.click()
    if eligible_earlier_frames:
        scene.sample(.13, "cyan")
        scene.sample(.26, "cyan")
    scene.key(0xa4, .35)  # Alt changes the ribbon before the next key arrives.
    for at in (.36, .50, .64):
        scene.sample(at, "blue")
    scene.key(0x46, .8, held=("Alt",))
    scene.key(0xa4, .82, pressed=False, held=("Alt",))
    click, shortcut = scene.finish()
    assert click["before"]["status"] == "referenced"
    assert_pixel(click["before"], "red")
    assert shortcut["occurred_at"] == .35 and shortcut["finished_at"] == .8
    assert shortcut["action"] == {"kind": "unknown", "reason": "other_shortcut"}
    if eligible_earlier_frames:
        assert click["observation_settled"] is True
        assert click["after"]["capture_started_at"] == .26
        assert click["stability_witness"]["capture_started_at"] == .13
        assert_pixel(click["after"], "cyan")
    else:
        assert click["after"]["status"] == "missing"
        assert click["observation_settled"] is None


@pytest.mark.parametrize("mode", ["single", "shortcut", "multiple", "changed_window", "modifier_in_popup", "modifier_crosses_window"])
def test_modifier_sequences_keep_the_earliest_same_window_boundary(observation, mode):
    scene = observation
    scene.sample(0, "red")
    scene.click()
    scene.sample(.13, "cyan")
    scene.sample(.26, "cyan")
    first_context = POPUP if mode == "modifier_in_popup" else TARGET
    scene.key(0xa2, .35, context=first_context)
    multiple = mode in ("multiple", "modifier_crosses_window")
    if multiple:
        scene.key(0xa4, .4, held=("Ctrl",), context=POPUP if mode == "modifier_crosses_window" else TARGET)
    for at in (.42, .56, .70) if multiple else (.36, .50, .64):
        scene.sample(at, "blue")
    if mode == "single":
        scene.key(0xa2, .8, pressed=False, held=("Ctrl",))
    else:
        context = POPUP if mode in ("changed_window", "modifier_in_popup", "modifier_crosses_window") else TARGET
        held = ("Ctrl", "Alt") if multiple else ("Ctrl",)
        scene.key(0x46, .8, held=held, context=context)
    rows = scene.finish()
    click = rows[0]
    assert click["after"]["capture_started_at"] == .26
    assert click["observation_settled"] is True
    assert_pixel(click["after"], "cyan")
    key = rows[-1]
    assert key["occurred_at"] == (.8 if mode == "changed_window" else .4 if mode == "modifier_crosses_window" else .35)
    if mode == "single":
        assert key["action"] == {"kind": "press_key", "key": "Ctrl"}
    elif multiple:
        assert key["action"]["kind"] == "unknown"
    else:
        assert key["action"] == {"kind": "press_key", "key": "Ctrl+F"}
    if mode in ("changed_window", "modifier_in_popup", "modifier_crosses_window"):
        marker = rows[1]
        assert marker["action"]["kind"] == "window_change"
        assert marker["occurred_at"] == key["occurred_at"]
        assert key["window_identity"] == POPUP["window_identity"]
    else:
        assert len(rows) == 2  # Observation boundaries are never demonstration steps.
    if mode in ("single", "shortcut"):
        assert key["before"]["capture_started_at"] == .26
        assert_pixel(key["before"], "cyan")


@pytest.mark.parametrize("ending", ["released", "stopped_held", "recording_shortcut", "single_modifier"])
def test_abandoned_modifier_chord_still_closes_the_previous_click(observation, ending):
    scene = observation
    scene.sample(0, "red")
    scene.click()
    scene.key(0xa2, .35)
    if ending != "single_modifier":
        scene.key(0xa4, .4, held=("Ctrl",))
    scene.sample(.42, "blue")
    scene.sample(.56, "blue")
    scene.sample(.70, "blue")
    if ending == "recording_shortcut":
        scene.key(0x77, .75, held=("Ctrl", "Alt"))
    elif ending == "released":
        scene.key(0xa4, .75, held=("Ctrl", "Alt"), pressed=False)
        scene.key(0xa2, .8, held=("Ctrl",), pressed=False)
    click, = scene.finish()
    assert click["after"]["status"] == "missing" and click["observation_settled"] is None


def test_ordinary_next_key_keeps_valid_prior_click_result(observation):
    scene = observation
    scene.sample(0, "red")
    scene.click()
    for at in (.36, .50, .64):
        scene.sample(at, "cyan")
    scene.key(0x0d, .8)
    click, key = scene.finish()
    assert click["after"]["capture_started_at"] == .64 and click["observation_settled"] is True
    assert_pixel(click["after"], "cyan")
    assert key["occurred_at"] == .8


def test_shift_within_continuous_typing_keeps_one_parameter_slot_and_earlier_boundary(observation):
    scene = observation
    scene.sample(0, "red")
    scene.click()
    scene.key(0x41, .1)
    scene.sample(.13, "cyan")
    scene.sample(.26, "cyan")
    scene.key(0xa0, .35)
    for at in (.36, .50, .64):
        scene.sample(at, "blue")
    scene.key(0x42, .8, held=("Shift",))
    scene.key(0xa0, .82, held=("Shift",), pressed=False)
    click, text = scene.finish()
    assert click["after"]["status"] == "missing"
    assert text["action"]["kind"] == "text_input"
    assert text["occurred_at"] == .1 and text["finished_at"] == .8
