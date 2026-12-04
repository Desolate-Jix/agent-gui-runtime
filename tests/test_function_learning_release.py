"""Installed learning entrypoints preserve library locations and input gates."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from scripts import start_function_learning as launcher


ROOT = Path(__file__).resolve().parents[1]


def test_installed_entry_uses_current_data_without_creating_or_merging_libraries(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    current = tmp_path / "AgentGUIRuntime/data"
    preview = tmp_path / "AgentGuiRuntime/FunctionLearningPreview/data"
    assert launcher.default_data_root() == current.resolve()
    assert not current.exists()
    (preview / "memory-library").mkdir(parents=True)
    marker = preview / "memory-library/original.bin"
    marker.write_bytes(b"user's existing preview library")
    assert launcher.default_data_root() == preview.resolve()
    # An empty execution data root does not hide an existing preview library.
    current.mkdir(parents=True)
    assert launcher.default_data_root() == preview.resolve()
    (current / "memory-library").mkdir()
    assert launcher.default_data_root() == current.resolve()
    assert marker.read_bytes() == b"user's existing preview library"
    assert list((current / "memory-library").iterdir()) == []


@pytest.mark.parametrize("arguments", [[], ["--mode", "agent"], ["--data-root", "custom path"],
                                     ["--data-root=custom path"]])
def test_installed_entry_reuses_shared_service_and_does_not_authorize_input(tmp_path, monkeypatch, arguments):
    from scripts import start_learning_preview
    monkeypatch.setattr(launcher, "default_data_root", lambda: tmp_path / "persistent")
    calls = []
    monkeypatch.setattr(start_learning_preview, "main", lambda args: calls.append(args))
    launcher.main(arguments)
    expected = list(arguments)
    if not any(a.startswith("--data-root") for a in arguments):
        expected += ["--data-root", str(tmp_path / "persistent")]
    assert calls == [expected]
    assert "--allow-local-input" not in calls[0]


@pytest.mark.skipif(os.name != "nt", reason="Windows PowerShell launch contract")
def test_installed_powershell_entry_resolves_paths_from_another_directory(tmp_path):
    powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    environment = dict(os.environ, AGENT_GUI_PYTHON=sys.executable, LOCALAPPDATA=str(tmp_path / "Local data"))
    result = subprocess.run([str(powershell), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
        "-File", str(ROOT / "scripts/start_function_learning.ps1"), "-ShowPaths"],
        cwd=tmp_path, env=environment, capture_output=True, text=True, encoding="utf-8", timeout=25)
    assert result.returncode == 0, result.stdout + result.stderr
    paths = json.loads(result.stdout)
    assert Path(paths["runtime_root"]) == ROOT
    assert Path(paths["data_root"]) == tmp_path / "Local data/AgentGUIRuntime/data"
    assert paths["input_authorized"] is False
    assert not (tmp_path / "Local data").exists()


def test_formal_payload_closes_the_learning_launchers_without_preview_batch_files():
    from scripts.build_execution_component import collect_execution_sources
    _, resources, sources = collect_execution_sources(ROOT)
    relative = {path.relative_to(ROOT).as_posix() for path in sources}
    assert {"scripts/start_function_learning.py", "scripts/start_learning_preview.py"} <= relative
    assert {"scripts/setup_function_learning.ps1", "scripts/start_function_learning.ps1"} <= set(resources)
    assert not any(path.endswith(".cmd") for path in resources)
