"""Same-step capture reuse, with fake windows and files only."""
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

from PIL import Image
import pytest

from app.core import memory_grounding_target as module
from tests.test_memory_grounding_execution import memory_scene


def _prepared(scene, monkeypatch, *, selection=False):
    reference, resolution, identity = scene
    frame = resolution["frame"]
    frame["window_rect"] = [0, 0, 180, 100]
    capture = {"capture_id": frame["capture_id"], "image_path": frame["image_path"], "image_size": frame["image_size"],
        "window_rect": frame["window_rect"], "roi": None,
        "capture_visibility": {"allowed": True, "masked": False}}
    clock = SimpleNamespace(now=10.0)
    monkeypatch.setattr(module, "monotonic", lambda: clock.now)
    reads = []
    def read(path):
        reads.append(path)
        return deepcopy(resolution)
    target = module.MemoryGroundingTarget(reference, resolution, read_current=read,
        prepared_capture={"capture": capture, "completed_at": 10.0},
        selection_request={} if selection else None)
    bound = SimpleNamespace(handle=10, process_id=20, is_active=True,
        rect=SimpleNamespace(left=0, top=0, right=180, bottom=100))
    manager = SimpleNamespace(get_bound_window=lambda: bound)
    kwargs = {"manager": manager, "identity": identity, "goal": "Search"}
    return target, capture, clock, bound, kwargs, reads


def test_same_step_capture_is_one_shot_and_does_not_skip_recipe_revalidation(memory_scene, monkeypatch):
    target, capture, clock, bound, kwargs, reads = _prepared(memory_scene, monkeypatch)
    # Mutating the caller's object cannot alter the frozen source capture.
    capture["image_path"] = "foreign.png"
    reused = target.take_prepared_capture(**kwargs)
    assert reused["image_path"] == memory_scene[1]["frame"]["image_path"]
    assert reused["capture_visibility"] == {"allowed": True, "masked": False}
    assert reused["capture_id"] == memory_scene[1]["frame"]["capture_id"]
    assert target.take_prepared_capture(**kwargs) is None
    target.plan(image_path=reused["image_path"], goal="Search", identity=kwargs["identity"])
    assert reads == [reused["image_path"]]
    assert not target.input_claimed


@pytest.mark.parametrize("change", ["expired", "future", "moved", "resized", "window", "process", "selection", "planned"])
def test_ineligible_capture_falls_back_to_live_capture(memory_scene, monkeypatch, change):
    target, capture, clock, bound, kwargs, reads = _prepared(memory_scene, monkeypatch,
        selection=change == "selection")
    if change == "expired":
        clock.now = 11.001
    elif change == "future":
        clock.now = 9.9
    elif change == "moved":
        bound.rect.left += 1
    elif change == "resized":
        bound.rect.right += 1
    elif change == "window":
        bound.handle += 1
    elif change == "process":
        bound.process_id += 1
    elif change == "planned":
        target.plan(image_path=capture["image_path"], goal="Search", identity=kwargs["identity"])
    assert target.take_prepared_capture(**kwargs) is None
    assert not target.input_claimed


@pytest.mark.parametrize("change", ["content", "identity", "goal", "thread"])
def test_tampered_or_foreign_preparation_is_rejected(memory_scene, monkeypatch, change):
    target, capture, clock, bound, kwargs, reads = _prepared(memory_scene, monkeypatch)
    if change == "content":
        Image.new("RGB", (180, 100), "black").save(capture["image_path"])
    elif change == "identity":
        kwargs["identity"]["process_create_time"] += 1
    elif change == "goal":
        kwargs["goal"] = "Cancel"
    with pytest.raises(ValueError, match="memory_grounding"):
        if change == "thread":
            with ThreadPoolExecutor(1) as pool:
                pool.submit(target.take_prepared_capture, **kwargs).result()
        else:
            target.take_prepared_capture(**kwargs)
    assert not target.input_claimed


@pytest.mark.parametrize("popup", [None, 200])
def test_foreground_drift_requires_focus_capture_unless_owned_popup(memory_scene, monkeypatch, popup):
    target, capture, clock, bound, kwargs, reads = _prepared(memory_scene, monkeypatch)
    bound.is_active = False
    queries = []
    kwargs["manager"].get_owned_foreground_popup_handle = lambda current: queries.append(current) or popup
    reused = target.take_prepared_capture(**kwargs)
    assert (reused is not None) is (popup == 200)
    assert queries == [bound]
    assert not target.input_claimed


def test_missing_foreground_facts_use_normal_capture(memory_scene, monkeypatch):
    target, capture, clock, bound, kwargs, reads = _prepared(memory_scene, monkeypatch)
    del bound.is_active
    assert target.take_prepared_capture(**kwargs) is None


def test_unknown_popup_ownership_is_not_a_reuse_permission(memory_scene, monkeypatch):
    target, capture, clock, bound, kwargs, reads = _prepared(memory_scene, monkeypatch)
    bound.is_active = False
    def unknown(current):
        raise RuntimeError("foreground_popup_ownership_unavailable")
    kwargs["manager"].get_owned_foreground_popup_handle = unknown
    with pytest.raises(RuntimeError, match="foreground_popup_ownership_unavailable"):
        target.take_prepared_capture(**kwargs)
    assert not target.input_claimed


@pytest.mark.parametrize("value", [None, "", "other-capture"])
def test_prepared_capture_without_matching_original_id_uses_normal_capture(memory_scene, monkeypatch, value):
    target, _, _, _, kwargs, _ = _prepared(memory_scene, monkeypatch)
    target._prepared_capture["capture"]["capture_id"] = value
    assert target.take_prepared_capture(**kwargs) is None
    assert not target.input_claimed
