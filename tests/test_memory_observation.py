"""截图、窗口身份与 UIA 快照必须来自同一次当前观察。"""
from hashlib import sha256
from types import SimpleNamespace
from threading import Event

from PIL import Image
import pytest

from app.learning_memory.memory_observation import capture_memory_observation


class Manager:
    def __init__(self):
        self.bound = SimpleNamespace(handle=12, process_id=34, process_name="fixture.exe",
            rect=SimpleNamespace(left=10, top=20, right=110, bottom=90))

    def get_bound_window(self):
        return self.bound


class Coordinator:
    def __init__(self, root):
        self._runtime_output_root = root
        self.manager = Manager()
        self._cancel_wait = Event()

    def _windows(self):
        return self.manager


def _setup(monkeypatch, tmp_path, *, changed=False):
    from app.learning_memory import memory_observation as module
    image = tmp_path / "current.png"
    Image.new("RGB", (100, 70), "white").save(image)
    values = [123.0, 124.0] if changed else [123.0, 123.0]

    class IdentityReader:
        def __init__(self, **kwargs):
            pass

        def read_identity(self, handle):
            return {"status": "observed", "target_window_handle": handle, "process_id": 34,
                    "process_create_time": values.pop(0), "executable_path": "C:\\Fixture\\fixture.exe"}

    class Screenshot:
        def __init__(self, **kwargs):
            pass

        def capture_window(self, **kwargs):
            return {"capture_id": "fixture-native-capture", "image_path": str(image),
                    "window_size": {"width": 100, "height": 70}}

    calls = []
    class UIA:
        def snapshot_window(self, bound):
            calls.append(bound.handle)
            return {"status": "ok", "scan_complete": True, "truncated": False,
                    "window": {"handle": 12, "process_id": 34}, "controls": []}

    monkeypatch.setattr(module, "WindowsNativeIdentityReader", IdentityReader)
    monkeypatch.setattr(module, "ScreenshotService", Screenshot)
    monkeypatch.setattr(module, "WindowsUIAProvider", UIA)
    monkeypatch.setattr(module, "_window_class", lambda handle: "Fixture")
    return Coordinator(tmp_path), image, calls


def test_current_capture_and_uia_bind_to_same_identity(monkeypatch, tmp_path):
    coordinator, image, calls = _setup(monkeypatch, tmp_path)
    recipe = {"scope": {"anchors": [{"kind": "uia", "name": "页面", "control_type": "Pane"}]},
              "strategies": [{"kind": "uia", "name": "打开", "control_type": "Button"}]}
    output = {}
    frame, observations = capture_memory_observation(coordinator, 12, 34, recipe=recipe, capture_out=output)
    assert frame["sha256"] == sha256(image.read_bytes()).hexdigest()
    assert frame["image_size"] == {"width": 100, "height": 70}
    assert frame["window_identity"] == {"handle": 12, "process_id": 34, "process_create_time": 123.0}
    assert frame["application"] == {"executable_name": "fixture.exe", "window_class": "Fixture"}
    assert observations["uia"]["capture_id"] == frame["capture_id"]
    assert observations["uia"]["snapshot"]["capture_id"] == frame["capture_id"]
    assert output["capture"]["capture_id"] == frame["capture_id"] == "fixture-native-capture"
    assert calls == [12]


def test_no_uia_rule_does_not_scan_and_existing_capture_is_rehashed(monkeypatch, tmp_path):
    from app.learning_memory import memory_observation as module
    coordinator, image, calls = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(module, "ScreenshotService", lambda **kwargs: pytest.fail("supplied image is not a new capture"))
    frame, observations = capture_memory_observation(coordinator, 12, 34, image_path=image,
        recipe={"scope": {"anchors": [{"kind": "template", "template_id": "template-" + "a" * 64}]},
                "strategies": [{"kind": "template", "template_id": "template-" + "b" * 64}]})
    assert observations["uia"]["status"] == "not_required"
    assert frame["sha256"] == sha256(image.read_bytes()).hexdigest()
    assert calls == []


def test_identity_drift_rejected_after_capture(monkeypatch, tmp_path):
    coordinator, _, _ = _setup(monkeypatch, tmp_path, changed=True)
    with pytest.raises(ValueError, match="identity_changed"):
        capture_memory_observation(coordinator, 12, 34)


@pytest.mark.parametrize("supplied", [False, True])
def test_only_new_host_capture_can_be_offered_for_same_step_reuse(monkeypatch, tmp_path, supplied):
    coordinator, image, _ = _setup(monkeypatch, tmp_path)
    output = {}
    frame, _ = capture_memory_observation(coordinator, 12, 34,
        image_path=image if supplied else None, capture_out=output)
    if supplied:
        assert output == {}
        assert frame["capture_id"].startswith("memory-capture-")  # Existing observation handle, not a new grab.
    else:
        assert output["capture"]["image_path"] == str(image)
        assert output["completed_at"] > 0
        assert output["capture"]["capture_id"] == frame["capture_id"] == "fixture-native-capture"


def test_failed_capture_never_publishes_a_reusable_capture(monkeypatch, tmp_path):
    coordinator, _, _ = _setup(monkeypatch, tmp_path, changed=True)
    output = {}
    with pytest.raises(ValueError, match="identity_changed"):
        capture_memory_observation(coordinator, 12, 34, capture_out=output)
    assert output == {}


@pytest.mark.parametrize("value", [None, "", "   ", 123, True])
def test_new_capture_missing_original_id_is_rejected_without_minting_a_replacement(monkeypatch, tmp_path, value):
    from app.learning_memory import memory_observation as module
    coordinator, _, _ = _setup(monkeypatch, tmp_path)
    capture = module.ScreenshotService.capture_window
    def missing(self, **kwargs):
        return {**capture(self, **kwargs), "capture_id": value}
    monkeypatch.setattr(module.ScreenshotService, "capture_window", missing)
    output = {}
    with pytest.raises(ValueError, match="capture_id_missing"):
        capture_memory_observation(coordinator, 12, 34, capture_out=output)
    assert output == {}


@pytest.mark.parametrize("when", ["before", "capture", "uia", "final_identity"])
def test_cancelled_observation_never_publishes_reusable_capture(monkeypatch, tmp_path, when):
    from app.learning_memory import memory_observation as module
    coordinator, _, calls = _setup(monkeypatch, tmp_path)
    if when == "before":
        coordinator._cancel_wait.set()
        monkeypatch.setattr(module.ScreenshotService, "capture_window", lambda *a, **k: pytest.fail("cancelled before capture"))
    elif when == "capture":
        capture = module.ScreenshotService.capture_window
        def cancelled(self, **kwargs):
            result = capture(self, **kwargs)
            coordinator._cancel_wait.set()
            return result
        monkeypatch.setattr(module.ScreenshotService, "capture_window", cancelled)
    elif when == "uia":
        read = module.WindowsUIAProvider.snapshot_window
        def cancelled(self, bound):
            result = read(self, bound)
            coordinator._cancel_wait.set()
            return result
        monkeypatch.setattr(module.WindowsUIAProvider, "snapshot_window", cancelled)
    else:
        read = module.WindowsNativeIdentityReader.read_identity
        def cancelled(self, handle):
            result = read(self, handle)
            if len(calls): coordinator._cancel_wait.set()
            return result
        monkeypatch.setattr(module.WindowsNativeIdentityReader, "read_identity", cancelled)
    output = {}
    with pytest.raises(ValueError, match="cancelled"):
        capture_memory_observation(coordinator, 12, 34,
            recipe={"scope": {"anchors": []}, "strategies": [{"kind": "uia"}]}, capture_out=output)
    assert output == {}


def test_geometry_change_after_capture_prevents_capture_publication(monkeypatch, tmp_path):
    from app.learning_memory import memory_observation as module
    coordinator, _, _ = _setup(monkeypatch, tmp_path)
    capture = module.ScreenshotService.capture_window
    def moved(self, **kwargs):
        result = capture(self, **kwargs)
        coordinator.manager.bound.rect.left += 1
        coordinator.manager.bound.rect.right += 1
        return result
    monkeypatch.setattr(module.ScreenshotService, "capture_window", moved)
    output = {}
    with pytest.raises(ValueError, match="identity_changed"):
        capture_memory_observation(coordinator, 12, 34, capture_out=output)
    assert output == {}


@pytest.mark.parametrize("error_type", [OSError, KeyboardInterrupt, SystemExit])
def test_capture_failure_or_cancellation_propagates_without_success_output(monkeypatch, tmp_path, error_type):
    from app.learning_memory import memory_observation as module
    coordinator, _, _ = _setup(monkeypatch, tmp_path)
    def failed(*args, **kwargs):
        raise error_type("capture interrupted")
    monkeypatch.setattr(module.ScreenshotService, "capture_window", failed)
    output = {}
    with pytest.raises(error_type, match="capture interrupted"):
        capture_memory_observation(coordinator, 12, 34, capture_out=output)
    assert output == {}


def test_actual_screenshot_id_reaches_memory_frame_uia_and_reusable_capture(monkeypatch, tmp_path):
    from app.core import screenshot
    from app.learning_memory import memory_observation as module
    coordinator, _, _ = _setup(monkeypatch, tmp_path)
    coordinator.manager.bound.title = "Capture fixture"
    coordinator.manager.validate_bound_capture_visibility = lambda **kwargs: {
        "contract_version": "bound_capture_visibility_v2", "allowed": True,
        "bound_window_handle": 12, "occluded_regions": []}
    captures = []
    class Backend:
        def __enter__(self): return self
        def __exit__(self, *_): return False
        def grab(self, monitor):
            captures.append(monitor)
            return SimpleNamespace(size=(100, 70), bgra=b"\xff\xff\xff\x00" * 7000)
    monkeypatch.setattr(screenshot, "mss", Backend)
    monkeypatch.setattr(screenshot, "MSS_BACKEND_AVAILABLE", True)
    monkeypatch.setattr(module, "ScreenshotService", screenshot.ScreenshotService)
    output = {}
    frame, observations = capture_memory_observation(coordinator, 12, 34,
        recipe={"scope": {"anchors": []}, "strategies": [{"kind": "uia"}]}, capture_out=output)
    capture = output["capture"]
    assert len(captures) == 1
    assert frame["capture_id"] == capture["capture_id"] == observations["uia"]["capture_id"]
    assert observations["uia"]["snapshot"]["capture_id"] == capture["capture_id"]
    assert capture["capture_id"].startswith("capture-") and len(capture["capture_id"]) == 40
    assert capture["image_path"] == frame["image_path"]
