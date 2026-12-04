"""Persist and reopen real memory evidence below an ordinary deep data root."""
from pathlib import Path
from types import SimpleNamespace
import os

import pytest

from app.core.artifact_paths import artifact_io_path, read_artifact_bytes
from app.desktop_review.workspace import DesktopReviewError, _atomic_write_bytes, _write_immutable
from app.function_memory.authoring import propose_step
from app.learning_memory.image_verification import load_reference_image
from app.learning_memory.target_resolution import resolve_target_recipe
from app.learning_memory.templates import list_templates
from app.learning_memory.workspace import MemoryWorkspace
from tests.test_function_resize_original_pixels import original_browser_pair


def deep_root(tmp_path):
    directory = tmp_path / "ordinary-memory-library"
    while len(str(directory)) < 300:
        directory /= "nested-library-directory"
    return directory


@pytest.mark.parametrize("ordinary_path_limit", [False, True])
def test_propose_save_reopen_and_resolve_deep_memory_evidence(
        original_browser_pair, tmp_path, monkeypatch, ordinary_path_limit):
    _, original, before, after, current = original_browser_pair
    root = deep_root(tmp_path)
    if ordinary_path_limit:
        if os.name != "nt":
            pytest.skip("Windows namespace and MAX_PATH boundary")
        # Do not let this developer machine's opt-in long-path support conceal
        # the failure seen in the clean guest. Exercise real I/O after denying
        # the ordinary namespace at the same Windows path-length boundary.
        def limited(method):
            def call(path, *args, **kwargs):
                text = str(path)
                if path.is_absolute() and len(text) >= 260 and not text.startswith("\\\\?\\"):
                    raise FileNotFoundError(3, "ordinary Win32 path exceeds MAX_PATH", text)
                return method(path, *args, **kwargs)
            return call
        for name in ("open", "stat", "mkdir"):
            monkeypatch.setattr(Path, name, limited(getattr(Path, name)))
    session = Path(before["image_path"]).parent.parent
    request = {"execution_request_id": "original-click", "target_bbox": [47, 268, 252, 49],
        "anchor_bbox": [299, 267, 254, 50], "after_bbox": [47, 268, 252, 49]}
    saved = propose_step(session, root, request)
    assert saved == original
    assert propose_step(session, root, request) == saved  # Immutable retries keep the same pins.
    action = saved["step"]["action"]
    monkeypatch.setattr("app.learning_memory.button_text._read_rows",
        lambda *_: (("Region", .7388431515012469, (5.66, 21., 67., 23.67)),))
    with MemoryWorkspace(artifact_io_path(root)) as library:
        assert library._artifact_root == root
        assert not str(library._artifact_root).startswith("\\\\?\\")
        content = library.load_interface_content(saved["before"]["interface_id"], saved["before"]["version_id"])
        assert content == saved["before"]
        assert len(list_templates(library, {"interface_id": content["interface_id"],
            "version_id": content["version_id"]})["templates"]) == 2
        check = saved["step"]["verification"]["image_check"]
        assert load_reference_image(library, check) == read_artifact_bytes(after["image_path"])
        result = resolve_target_recipe(library, action["target_memory"], frame=current,
            observations={}, bindings={"action": action})
        assert result["status"] == "matched" and result["evidence"]["exact_pixel_pair_verified"] is True


def test_deep_atomic_publication_and_immutable_conflicts_preserve_original(tmp_path, monkeypatch):
    path = deep_root(tmp_path) / "revisions" / (("a" * 64) + ".json")
    _write_immutable(path, b"original")
    _write_immutable(path, b"original")
    with pytest.raises(DesktopReviewError, match="冲突"):
        _write_immutable(path, b"conflicting")
    assert read_artifact_bytes(path) == b"original"

    def fail_publication(*_):
        raise OSError("publication interrupted")
    with monkeypatch.context() as patch:
        patch.setattr("app.desktop_review.workspace.os.replace", fail_publication)
        with pytest.raises(OSError, match="interrupted"):
            _atomic_write_bytes(path, b"new")
    assert read_artifact_bytes(path) == b"original"
    assert list(artifact_io_path(path.parent).glob("*.tmp")) == []


def test_deep_temporary_collision_never_deletes_an_existing_file(tmp_path, monkeypatch):
    path = deep_root(tmp_path) / "current.json"
    artifact_io_path(path.parent).mkdir(parents=True)
    collision = path.with_name("." + "a" * 32 + ".tmp")
    artifact_io_path(collision).write_bytes(b"another writer")
    monkeypatch.setattr("app.desktop_review.workspace.uuid4", lambda: SimpleNamespace(hex="a" * 32))
    with pytest.raises(FileExistsError):
        _atomic_write_bytes(path, b"new")
    assert read_artifact_bytes(collision) == b"another writer"
    assert not artifact_io_path(path).exists()
