"""Keep offline health checks and cleanup real under the Windows path limit."""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import json
from textwrap import dedent

import pytest

from scripts import payload_health_temp as temporary
from tests.test_screenshot_deep_paths import win32_long_paths_disabled


def test_owned_temp_removes_deep_children_and_preserves_sibling(tmp_path, win32_long_paths_disabled):
    sibling = tmp_path / "keep.txt"
    sibling.write_bytes(b"unrelated user file")
    with temporary.payload_health_temporary_directory(prefix="health-", dir=tmp_path) as root:
        assert not str(root).startswith("\\\\?\\")
        deep = root
        while len(str(deep)) < 320:
            deep /= "actual-nested-probe-directory"
        path = temporary._recursive_io_root(deep / "proof.json")
        path.parent.mkdir(parents=True)
        path.write_bytes(b"must be removed")
        assert path.read_bytes() == b"must be removed"
    assert not root.exists()
    assert sibling.read_bytes() == b"unrelated user file"


def test_cleanup_failure_keeps_original_health_exception(tmp_path, monkeypatch):
    def fail_cleanup(*_):
        raise OSError("cleanup unavailable")
    with monkeypatch.context() as patched:
        patched.setattr(shutil, "rmtree", fail_cleanup)
        with pytest.raises(ValueError, match="original health failure") as caught:
            with temporary.payload_health_temporary_directory(prefix="health-", dir=tmp_path) as root:
                raise ValueError("original health failure")
    assert "cleanup unavailable" in " ".join(caught.value.__notes__)
    shutil.rmtree(root)


def test_replaced_root_is_preserved_and_rejected(tmp_path):
    with pytest.raises(RuntimeError, match="temporary_root_changed"):
        with temporary.payload_health_temporary_directory(prefix="health-", dir=tmp_path) as root:
            moved = root.with_name(root.name + "-original")
            root.rename(moved)
            root.mkdir()
            (root / "keep.txt").write_bytes(b"replacement is not ours")
    assert (root / "keep.txt").read_bytes() == b"replacement is not ours"
    assert moved.is_dir()


def _isolated_health_check(root, work, report=""):
    # Studio checks all loaded modules for Qt. The separate application fixture
    # imports PySide at collection time, so always start with a clean interpreter.
    code = dedent('''
        import io, json, os, runpy, sys
        from contextlib import ExitStack
        from pathlib import Path
        from unittest.mock import patch
        root, report = sys.argv[1:]
        sys.path.insert(0, root)
        def guard(original, maximum=260):
            def call(path, *args, **kwargs):
                if isinstance(path, (str, bytes, os.PathLike)):
                    text = os.fsdecode(path)
                    if len(text.encode('utf-16-le')) // 2 >= maximum and not text.startswith(chr(92)*2+'?'+chr(92)):
                        raise FileNotFoundError(3, 'Win32 MAX_PATH shadow', text)
                return original(path, *args, **kwargs)
            return call
        with ExitStack() as stack:
            for name in ('stat', 'unlink', 'scandir', 'rmdir'):
                stack.enter_context(patch.object(os, name, guard(getattr(os, name))))
            stack.enter_context(patch.object(os, 'mkdir', guard(os.mkdir, 248)))
            stack.enter_context(patch.object(io, 'open', guard(io.open)))
            if report:
                entry = Path(root) / 'scripts/check_execution_component.py'
                sys.argv = [str(entry), '--root', root, '--report', report]
                runpy.run_path(str(entry), run_name='__main__')
            else:
                from scripts.check_execution_component import check_function_studio, offline_socket_guard
                with offline_socket_guard():
                    print(json.dumps(check_function_studio(Path(root))))
    ''')
    return subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", code, str(root), str(report)],
        cwd=work, capture_output=True, text=True, encoding="utf-8", timeout=120)


@pytest.mark.skipif(os.name != "nt", reason="Windows plain TEMP and MAX_PATH shadow")
def test_real_health_probes_run_from_ordinary_temp_under_max_path_policy(win32_long_paths_disabled):
    from scripts.check_image_feature_closure import check as image_check
    from scripts.check_execution_component import check_decision_dependencies, offline_socket_guard
    # Keep the real ordinary TEMP selected by the process. The shadow fixture
    # rejects plain long paths but performs real I/O for extended paths.
    with offline_socket_guard():
        images = image_check()
        decision = check_decision_dependencies()
    with temporary.payload_health_temporary_directory(prefix="studio-probe-") as work:
        result = _isolated_health_check(Path(__file__).resolve().parents[1], work)
    assert result.returncode == 0, result.stdout + result.stderr
    studio = json.loads(result.stdout)
    assert studio["desktop_factory_calls"] == 0
    assert studio["network_used"] is studio["host_started"] is studio["input_executed"] is False
    assert images["passed"] and images["png_match"]["matched"]
    assert [row["strategy"] for row in images["recovery_consumption"]] == ["learned", "steps_only"]
    assert all(row["verified"] for row in images["recovery_consumption"])
    assert decision["passed"] and decision["dpapi_authenticated"]
    assert studio["passed"] and studio["offline_edit_completed"]


@pytest.mark.skipif(os.name != "nt", reason="Windows isolated payload and MAX_PATH shadow")
def test_full_isolated_health_entrypoint_under_max_path_policy():
    from scripts.build_execution_component import build
    from app.instant_mcp import INSTANT_VERSION
    # A real ordinary TEMP root keeps this test representative of the guest,
    # independently of pytest's much deeper workspace-selected temp root.
    with temporary.payload_health_temporary_directory(prefix="health-package-") as work:
        payload, report = work / "runtime", work / "health.json"
        build(Path(__file__).resolve().parents[1], payload, version=INSTANT_VERSION, python=sys.executable)
        result = _isolated_health_check(payload, work, report)
        evidence = json.loads(report.read_text(encoding="utf-8"))
        assert result.returncode == 0, evidence
        assert evidence["passed"] and evidence["network_used"] is False
        assert evidence["input_executed"] is False and evidence["host_started"] is False
        assert all(evidence[key]["passed"] for key in
                   ("image_feature_closure", "decision_feature_closure", "function_studio", "isolated_real_input_entrypoints"))
