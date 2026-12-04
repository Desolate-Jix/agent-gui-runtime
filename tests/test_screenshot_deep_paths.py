"""Exercise the maintained screenshot/copy/evidence path without desktop input."""
from hashlib import sha256
import io
import os
from pathlib import Path
from types import SimpleNamespace

from PIL import Image
import pytest

from app.core import screenshot
from app.core.artifact_paths import artifact_io_path, read_artifact_bytes, resolved_artifact_path
from app.core.verifier import _label_observation_frame
from app.execution.local_direct_step import _copy_before_capture
from app.function_memory.authoring import _image


@pytest.fixture
def scene(monkeypatch):
    bound = SimpleNamespace(handle=101, process_id=12, is_active=True,
        title="Sortable table example APG WAI W3C Profile 1 Microsoft Edge " * 4,
        process_name="msedge.exe", rect=SimpleNamespace(left=0, top=0, right=20, bottom=10))
    manager = SimpleNamespace(get_bound_window=lambda: bound,
        validate_bound_capture_visibility=lambda **_: {"allowed": True,
            "bound_window_handle": 101, "occluded_regions": []})

    class Backend:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def grab(self, monitor):
            return SimpleNamespace(size=(20, 10), bgra=b"\x30\x20\x10\0" * 200)

    monkeypatch.setattr(screenshot, "MSS_BACKEND_AVAILABLE", True)
    monkeypatch.setattr(screenshot, "mss", Backend)
    return manager


def _directory_at_least(root, length):
    path = root
    while len(str(path)) < length:
        path /= "ordinary-data-root-segment"
    return path


@pytest.mark.skipif(os.name != "nt", reason="Windows ordinary-path budget")
def test_custom_capture_and_before_copy_fit_the_real_directory_budget(scene, tmp_path, monkeypatch):
    from app.core import runtime_artifacts
    monkeypatch.setattr(runtime_artifacts, "timestamp_label", lambda: "20261204-182710-123456")
    # This parent reproduces the nested local-step directory, without shortening
    # the installer's user-selected data root or relying on its registry policy.
    directory = _directory_at_least(tmp_path, 200)
    assert 200 <= len(str(directory)) < 230
    service = screenshot.ScreenshotService(window_manager=scene, capture_dir=directory)
    captures = [service.capture_window(focus_window=False, purpose="local-direct-post-action",
        name_hint="an independent target label " * 10) for _ in range(2)]
    assert captures[0]["image_path"] != captures[1]["image_path"]
    for capture in captures:
        path = Path(capture["image_path"])
        assert not str(path).startswith("\\\\?\\") and len(str(path)) <= 259
        assert len(path.name) <= 255
        assert Image.open(path).size == (20, 10)
        assert path.read_bytes() == read_artifact_bytes(path)
    output = directory.parent / "step"
    copied = _copy_before_capture(captures[0], output, {}, {"target_window_handle": 101}, (0, 0, 20, 10))
    assert len(copied["image_path"]) <= 259
    assert Path(copied["image_path"]).name.startswith("before-input")
    assert Path(copied["image_path"]).read_bytes() == Path(captures[0]["image_path"]).read_bytes()


def test_directory_itself_beyond_max_path_is_reopenable_and_keeps_plain_references(scene, tmp_path):
    session = _directory_at_least(tmp_path, 300)
    capture = screenshot.ScreenshotService(window_manager=scene,
        capture_dir=session / "captures").capture_window(focus_window=False)
    assert len(capture["image_path"]) > 300
    assert not capture["image_path"].startswith("\\\\?\\")
    raw = read_artifact_bytes(capture["image_path"])
    copied = _copy_before_capture(capture, session / "step", {}, {"target_window_handle": 101}, (0, 0, 20, 10))
    assert copied["sha256"] == sha256(raw).hexdigest()
    assert read_artifact_bytes(copied["image_path"]) == raw
    assert _label_observation_frame(copied, "before")["sha256"] == copied["sha256"]
    frame = {"status": "referenced", **copied}
    assert _image(session, frame) == (raw, [20, 10])
    # An extended spelling must resolve to the same ordinary confinement root.
    frame["image_path"] = str(artifact_io_path(copied["image_path"]))
    assert _image(artifact_io_path(session), frame) == (raw, [20, 10])
    assert resolved_artifact_path(frame["image_path"]) == Path(copied["image_path"])


def test_deep_evidence_still_rejects_changed_bytes_and_outside_session(scene, tmp_path):
    session = _directory_at_least(tmp_path, 300)
    capture = screenshot.ScreenshotService(window_manager=scene,
        capture_dir=session / "captures").capture_window(focus_window=False)
    raw = read_artifact_bytes(capture["image_path"])
    frame = {"status": "referenced", **capture, "sha256": sha256(raw).hexdigest()}
    with pytest.raises(ValueError, match="outside_session"):
        _image(session / "other", frame)
    frame["sha256"] = "0" * 64
    with pytest.raises(ValueError, match="frame_changed"):
        _image(session, frame)
    with pytest.raises(ValueError, match="hash mismatch"):
        _copy_before_capture({**capture, "sha256": "0" * 64}, session / "step", {},
            {"target_window_handle": 101}, (0, 0, 20, 10))
    assert not artifact_io_path(session / "step").exists()


def test_capture_name_collision_never_overwrites_previous_pixels(scene, tmp_path, monkeypatch):
    from app.core import artifact_paths, runtime_artifacts
    monkeypatch.setattr(runtime_artifacts, "timestamp_label", lambda: "fixed-time")
    monkeypatch.setattr(artifact_paths, "uuid4", lambda: SimpleNamespace(hex="a" * 32))
    service = screenshot.ScreenshotService(window_manager=scene, capture_dir=tmp_path)
    capture = service.capture_window(focus_window=False)
    original = read_artifact_bytes(capture["image_path"])
    with pytest.raises(FileExistsError):
        service.capture_window(focus_window=False)
    assert read_artifact_bytes(capture["image_path"]) == original


def test_verifier_diagnostics_round_trip_deep_images_and_keep_unreadable_failure(scene, tmp_path):
    from app.core.runtime_artifacts import pinned_runtime_output_root
    from app.core.verifier import Verifier
    session = _directory_at_least(tmp_path, 300)
    service = screenshot.ScreenshotService(window_manager=scene, capture_dir=session / "captures")
    before, after = [service.capture_window(focus_window=False)["image_path"] for _ in range(2)]
    with artifact_io_path(after).open("wb") as stream:
        Image.new("RGB", (20, 10), "white").save(stream, format="PNG")
    with pinned_runtime_output_root(session):
        result = Verifier()._compare_images(before, after, "deep-path-action")
    assert result["available"] is True and result["changed"] is True
    assert read_artifact_bytes(result["diff_image_path"]).startswith(b"\x89PNG\r\n\x1a\n")
    artifact_io_path(after).write_bytes(b"")
    assert Verifier()._compare_images(before, after, "invalid")["reason"] == "failed_to_read_images"


def test_normalizing_deep_namespace_still_resolves_link_escapes(scene, tmp_path):
    outside = tmp_path / "outside"
    capture = screenshot.ScreenshotService(window_manager=scene,
        capture_dir=outside).capture_window(focus_window=False)
    session = _directory_at_least(tmp_path / "session", 300)
    artifact_io_path(session).mkdir(parents=True)
    link = session / "escape"
    try:
        artifact_io_path(link).symlink_to(outside, target_is_directory=True)
    except OSError as error:
        if os.name != "nt" or getattr(error, "winerror", None) != 1314:
            raise
        # Windows permits directory junctions for standard users even when
        # symbolic links require a privilege. Exercise the same escape.
        import _winapi
        _winapi.CreateJunction(str(outside), str(artifact_io_path(link)))
    frame = {"status": "referenced", **capture, "image_path": str(link / Path(capture["image_path"]).name),
        "sha256": sha256(read_artifact_bytes(capture["image_path"])).hexdigest()}
    with pytest.raises(ValueError, match="outside_session"):
        _image(session, frame)


@pytest.fixture
def win32_long_paths_disabled(monkeypatch):
    """Model a non-opted-in process: plain MAX_PATH I/O fails, prefixes work.

    The host's registry/manifest may already allow long paths. Intercept the
    actual Python filesystem calls instead of letting that host setting hide a
    missing conversion on a child returned by glob.
    """
    if os.name != "nt":
        pytest.skip("Windows namespace policy")
    calls = []

    def guard(original, *, maximum=260):
        def call(path, *args, **kwargs):
            if isinstance(path, (str, bytes, os.PathLike)):
                text = os.fsdecode(path)
                if len(text.encode("utf-16-le")) // 2 >= maximum:
                    calls.append(text)
                    if not text.startswith("\\\\?\\"):
                        raise FileNotFoundError(3, "simulated Win32 MAX_PATH policy", text)
            return original(path, *args, **kwargs)
        return call

    for name in ("stat", "unlink", "scandir"):
        monkeypatch.setattr(os, name, guard(getattr(os, name)))
    monkeypatch.setattr(os, "mkdir", guard(os.mkdir, maximum=248))
    monkeypatch.setattr(io, "open", guard(io.open))
    return calls


@pytest.mark.parametrize("directory_chars", [212, 213, 219, 220, 221, 222, 223, 224, 228, 229, 247, 270])
def test_capture_budget_boundary_with_plain_win32_long_paths_disabled(
        scene, tmp_path, win32_long_paths_disabled, directory_chars):
    # Exact lengths cover the branch where the directory leaves less room than
    # the UUID suffix; a 255-character fallback previously produced 400+ paths.
    directory = tmp_path / ("d" * (directory_chars - len(str(tmp_path)) - 1))
    assert len(str(directory)) == directory_chars
    capture = screenshot.ScreenshotService(window_manager=scene,
        capture_dir=directory).capture_window(focus_window=False,
            purpose="local-direct-post-action", name_hint="target-label" * 20)
    path = Path(capture["image_path"])
    assert len(path.name) <= 62
    assert not capture["image_path"].startswith("\\\\?\\")
    assert read_artifact_bytes(path).startswith(b"\x89PNG\r\n\x1a\n")
    if directory_chars <= 228:
        assert len(str(path)) <= 259
        assert path.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    else:
        assert len(str(path)) >= 260
        with pytest.raises(FileNotFoundError, match="MAX_PATH"):
            path.read_bytes()
    assert _label_observation_frame(capture, "after")["image_hash_status"] == "recorded"


@pytest.mark.parametrize("directory_chars,encoding", [(220, "hex"), (224, "base32"), (228, "base32")])
def test_tight_names_preserve_the_complete_uuid_and_never_collide(
        tmp_path, win32_long_paths_disabled, monkeypatch, directory_chars, encoding):
    from base64 import b32decode
    from app.core import artifact_paths
    identities = iter(["0123456789abcdef0123456789abcdef", "1123456789abcdef0123456789abcdef"])
    monkeypatch.setattr(artifact_paths, "uuid4", lambda: SimpleNamespace(hex=next(identities)))
    directory = tmp_path / ("d" * (directory_chars - len(str(tmp_path)) - 1))
    paths = [artifact_paths.unique_image_artifact_path(directory, ["readable-title"]) for _ in range(2)]
    assert paths[0] != paths[1] and all(len(str(path)) <= 259 for path in paths)
    if encoding == "hex":
        restored = paths[0].stem
        assert len(paths[0].name) == 36
    else:
        restored = b32decode(paths[0].stem.upper() + "======").hex()
        assert len(paths[0].name) == 30
    assert restored == "0123456789abcdef0123456789abcdef"


def test_retention_converts_long_legacy_children_and_manifest_and_keeps_protected(
        scene, tmp_path, win32_long_paths_disabled):
    import json
    directory = tmp_path / ("d" * (220 - len(str(tmp_path)) - 1))
    artifact_io_path(directory).mkdir(parents=True)
    old = directory / ("legacy-unprotected-" + "a" * 100 + ".png")
    protected = directory / ("legacy-protected-" + "b" * 100 + ".png")
    for path in (old, protected):
        with artifact_io_path(path).open("xb") as output:
            Image.new("RGB", (20, 10), "white").save(output, format="PNG")
        os.utime(artifact_io_path(path), (1, 1))
    benchmarks = directory.parent / "benchmarks"
    artifact_io_path(benchmarks).mkdir(parents=True, exist_ok=True)
    manifest = benchmarks / ("long-benchmark-manifest-" + "c" * 170 + ".json")
    artifact_io_path(manifest).write_text(json.dumps({"screenshot_path": str(protected)}), encoding="utf-8")
    service = screenshot.ScreenshotService(window_manager=scene, capture_dir=directory)
    service._capture_keep_limit = 1
    capture = service.capture_window(focus_window=False)
    assert not artifact_io_path(old).exists()
    assert artifact_io_path(protected).exists()
    assert read_artifact_bytes(capture["image_path"]).startswith(b"\x89PNG\r\n\x1a\n")
    assert any("legacy-unprotected" in call and call.startswith("\\\\?\\")
               for call in win32_long_paths_disabled)


@pytest.mark.parametrize("failure", ["stat", "unlink"])
def test_retention_failure_does_not_revoke_persisted_capture(scene, tmp_path, monkeypatch, failure):
    directory = tmp_path / "captures"
    directory.mkdir()
    stale = directory / "stale.png"
    stale.write_bytes(b"previous diagnostic")
    original = getattr(Path, failure)

    def fail(path, *args, **kwargs):
        if path.name == stale.name:
            raise PermissionError("synthetic stale capture access denied")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, failure, fail)
    service = screenshot.ScreenshotService(window_manager=scene, capture_dir=directory)
    service._capture_keep_limit = 0
    # Keep the current frame protected in this focused failure test, so only the
    # unrelated stale item's access failure determines cleanup behavior.
    monkeypatch.setattr(screenshot, "_benchmark_protected_screenshot_paths", lambda _: {
        resolved_artifact_path(path) for path in directory.glob("*.png") if path.name != stale.name})
    capture = service.capture_window(focus_window=False)
    assert read_artifact_bytes(capture["image_path"]).startswith(b"\x89PNG\r\n\x1a\n")
    assert stale.exists() if failure == "unlink" else True
