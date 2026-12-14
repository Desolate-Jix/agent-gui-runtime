"""A clean Windows installation has no global MSVC redistributable."""
from contextlib import contextmanager
import os
import sys
from types import SimpleNamespace

import pytest

from app.core import ocr_native
from app.core.ocr_service import OCRService
from scripts import start_function_learning, start_learning_preview


@pytest.fixture
def local_runtime(monkeypatch, tmp_path):
    visits = []
    prefix = tmp_path / "venv with spaces"
    prefix.mkdir()
    (prefix / "msvcp140.dll").touch()

    @contextmanager
    def directory(path):
        assert path == str(prefix)
        visits.append("enter")
        try:
            yield
        finally:
            visits.append("exit")

    monkeypatch.setattr(ocr_native, "sys", SimpleNamespace(
        platform="win32", prefix=str(prefix), base_prefix=str(tmp_path)))
    monkeypatch.setattr(ocr_native, "os", SimpleNamespace(add_dll_directory=directory))
    return prefix, visits


@pytest.mark.parametrize("case", ["other_os", "base_python", "no_local_dll"])
def test_dll_search_ignores_unrelated_directories(local_runtime, case):
    prefix, visits = local_runtime
    if case == "other_os":
        ocr_native.sys.platform = "linux"
    elif case == "base_python":
        ocr_native.sys.base_prefix = str(prefix)
    else:
        (prefix / "msvcp140.dll").unlink()
    with ocr_native.ocr_dll_directory():
        pass
    assert not visits


@pytest.mark.parametrize("success", [True, False])
def test_installed_check_releases_dll_directory_on_all_paths(
        local_runtime, monkeypatch, capsys, success):
    prefix, visits = local_runtime
    original_path = os.environ.get("PATH")
    monkeypatch.setattr(start_learning_preview, "check_dependencies", lambda: None)

    def load(name):
        assert visits == ["enter"]
        if name == "onnxruntime" and not success:
            raise ImportError("missing C++ dependency")
        return SimpleNamespace(InferenceSession=object, RapidOCR=object)

    monkeypatch.setattr(start_learning_preview, "importlib", SimpleNamespace(import_module=load))
    args = ["--check", "--data-root", str(prefix / "data")]
    if success:
        start_function_learning.main(args)
    else:
        with pytest.raises(SystemExit) as exc:
            start_function_learning.main(args)
        assert exc.value.code == 3
        assert "missing C++ dependency" in capsys.readouterr().err
    assert visits == ["enter", "exit"]
    assert os.environ.get("PATH") == original_path


def test_ocr_worker_loads_inside_scope_once_and_reuses_engine(local_runtime, monkeypatch):
    _, visits = local_runtime

    class Backend:
        @property
        def RapidOCR(self):
            assert visits == ["enter"]
            return lambda **kwargs: object()

    monkeypatch.setitem(sys.modules, "rapidocr_onnxruntime", Backend())
    worker = OCRService()
    assert worker._get_rapidocr_engine() is worker._get_rapidocr_engine()
    assert visits == ["enter", "exit"]
