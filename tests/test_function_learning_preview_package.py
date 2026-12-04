"""Offline preview dispatch, candidate isolation and Windows command launchers."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import zipfile

import pytest

from scripts import start_learning_preview as launcher

ROOT = Path(__file__).resolve().parents[1]


def test_component_preflight_rejects_network_calls_and_restores_socket_functions():
    from scripts.check_execution_component import offline_socket_guard
    original = socket.socket.bind
    with offline_socket_guard():
        for call in (lambda: socket.socket.bind(None, ("127.0.0.1", 0)),
                     lambda: socket.socket.listen(None, 1),
                     lambda: socket.socket.connect(None, ("127.0.0.1", 9)),
                     lambda: socket.socket.connect_ex(None, ("127.0.0.1", 9)),
                     lambda: socket.create_connection(("127.0.0.1", 9)),
                     lambda: socket.getaddrinfo("example.invalid", 443)):
            with pytest.raises(RuntimeError, match="forbids socket/network"):
                call()
    assert socket.socket.bind is original


def test_real_studio_payload_preflight_uses_isolated_interpreter_under_network_guard(tmp_path, monkeypatch):
    # A full pytest run can already have imported the retired Qt workbench.
    # Release preflight must test its own imports in the same clean interpreter
    # boundary as the real component builder, preserving the strict Qt guard.
    marker = "PySide6.parent_preload_fixture"
    monkeypatch.setitem(sys.modules, marker, object())
    script = (
        "import json,sys; from pathlib import Path; sys.path.insert(0,sys.argv[1]); "
        "from scripts.check_execution_component import check_function_studio,offline_socket_guard; "
        "\nwith offline_socket_guard():\n result=check_function_studio(Path(sys.argv[1]))"
        "\nprint(json.dumps(result))\n")
    environment = dict(os.environ)
    environment.pop("PYTHONPATH", None)
    environment.pop("PYTHONHOME", None)
    completed = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", script, str(ROOT)],
        cwd=tmp_path, env=environment, capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert completed.returncode == 0, completed.stdout + completed.stderr
    result = json.loads(completed.stdout)
    assert marker in sys.modules
    assert result["passed"] and result["offline_edit_completed"]
    assert result["desktop_factory_calls"] == 0
    assert result["network_used"] is result["host_started"] is result["input_executed"] is False
    if sys.platform == "win32":
        assert result["asyncio_wakeup"] == "windows_pipe"


def test_default_paths_survive_candidate_relocation_and_checks_start_no_service(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local-data"))
    expected = tmp_path / "local-data/AgentGuiRuntime/FunctionLearningPreview/data"
    for root in (tmp_path / "candidate-one/runtime", tmp_path / "moved-candidate/runtime"):
        monkeypatch.setattr(launcher, "ROOT", root)
        launcher.main(["--show-paths"])
        paths = json.loads(capsys.readouterr().out)
        assert Path(paths["data_root"]) == expected
        assert Path(paths["memory_library"]) == expected / "memory-library"
        assert paths["input_authorized"] is False
        assert paths["automatic_update_check"] is False
    assert not expected.exists()


@pytest.mark.parametrize("authorized", [False, True])
@pytest.mark.parametrize("explicit_decision", [False, True])
def test_agent_launch_shares_exact_data_root_and_requires_explicit_input(tmp_path, monkeypatch, authorized, explicit_decision):
    from scripts import start_instant_mcp_http
    from app import instant_mcp_http, runtime_lifecycle, runtime_update_schedule
    calls = []
    leases = []
    monkeypatch.setattr(launcher, "check_dependencies", lambda: None)
    monkeypatch.setattr(instant_mcp_http, "load_token_digest", lambda name: calls.append(("token", name)))
    monkeypatch.setenv("AGENT_GUI_DECISION_PROFILE", "unrelated-profile.json")

    @contextmanager
    def lease(root):
        leases.append(("acquire", root))
        yield
        leases.append(("release", root))

    def start(arguments):
        assert os.environ["AGENT_GUI_DECISION_PROFILE"] == ""
        calls.append(("start", arguments))

    def no_update(*args):
        pytest.fail("preview must not schedule the stable update check")

    monkeypatch.setattr(runtime_lifecycle, "InstallationLease", lease)
    monkeypatch.setattr(start_instant_mcp_http, "main", start)
    monkeypatch.setattr(runtime_update_schedule, "schedule_check", no_update)
    arguments = ["--mode", "agent", "--data-root", str(tmp_path / "existing-data")]
    if authorized:
        arguments.append("--allow-local-input")
    profile_args = ["--decision-profile", str(ROOT / "configs/decision-profile.example.json")] if explicit_decision else []
    arguments.extend(profile_args)
    launcher.main(arguments)
    expected = ["--data-dir", str((tmp_path / "existing-data").resolve()), "--port", "17675",
                "--token-env", "AGENT_GUI_MCP_TOKEN", "--recognition-source", "agent_current", "--learning-studio"]
    assert calls == [("token", "AGENT_GUI_MCP_TOKEN"),
                     ("start", expected + (["--allow-local-input"] if authorized else []) + profile_args)]
    assert leases == [("acquire", launcher.ROOT), ("release", launcher.ROOT)]
    assert os.environ["AGENT_GUI_DECISION_PROFILE"] == "unrelated-profile.json"


@pytest.mark.parametrize("mode,profile", [("studio", "valid"), ("agent", "invalid"), ("agent", "missing")])
def test_explicit_decision_profile_rejected_before_any_service_starts(tmp_path, mode, profile):
    path = tmp_path / "profile.json"
    if profile == "valid":
        path = ROOT / "configs/decision-profile.example.json"
    elif profile == "invalid":
        path.write_text('{"mode":"unsupported"}', encoding="utf-8")
    with pytest.raises(SystemExit):
        launcher.main(["--mode", mode, "--decision-profile", str(path), "--show-paths"])


def test_editor_uses_same_explicit_data_directory_without_connecting(tmp_path, monkeypatch):
    from scripts import function_learning_studio
    calls = []
    monkeypatch.setattr(launcher, "check_dependencies", lambda: None)
    monkeypatch.setattr(function_learning_studio, "main", lambda args: calls.append(args))
    launcher.main(["--data-root", str(tmp_path / "old-data")])
    assert calls == [["--data-root", str((tmp_path / "old-data").resolve()), "--port", "0"]]
    assert not (tmp_path / "old-data").exists()
    with pytest.raises(SystemExit):
        launcher.main(["--allow-local-input"])


def test_existing_draft_and_image_remain_available_after_runtime_moves(tmp_path):
    from app.function_memory.studio import FunctionStudio
    data = tmp_path / "persistent-data"
    first = FunctionStudio(tmp_path / "old-candidate/runtime", data)
    first.action({"action": "new_draft", "title": "Existing draft", "goal": "Keep this user's work"})
    draft = first.state()["draft"]
    image = data / "memory-library" / "user-original.png"
    image.parent.mkdir(parents=True, exist_ok=True)
    image.write_bytes(b"existing-user-image")
    first.close()
    second = FunctionStudio(tmp_path / "new-candidate/runtime", data)
    try:
        assert second.state()["draft"] == draft
        assert second.library_root == data / "memory-library"
        assert image.read_bytes() == b"existing-user-image"
        assert second.session is None
    finally:
        second.close()


def test_preview_archive_contains_only_explicit_payload_and_keeps_candidate_identity(tmp_path, monkeypatch):
    from scripts import build_function_learning_preview as builder
    source = tmp_path / "source"
    (source / "app").mkdir(parents=True)
    (source / "app/instant_mcp.py").write_text('INSTANT_VERSION = "0.1.11"\n')
    for relative in builder.PREVIEW_DOCS:
        path = source / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("Quick start\n")
    for name in builder.LAUNCHERS:
        path = source / "packaging/learning-preview" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / "packaging/learning-preview" / name, path)
    private = source / "runtime-output/private-user-data.txt"
    private.parent.mkdir()
    private.write_text("must never enter bundle")
    calls = []

    def payload(root, output, **kwargs):
        calls.append(kwargs)
        output.mkdir()
        (output / "explicit-code.py").write_text("# maintained component\n")
        return {"directory": str(output), "version": "0.1.11", "input_executed": False}

    monkeypatch.setattr(builder, "build_execution", payload)
    output = tmp_path / "candidate.with-dot"
    result = builder.build(source, output, candidate="20261202-local-candidate", python=sys.executable)
    archive = Path(result["archive"])
    assert archive.name == "candidate.with-dot.zip"
    assert result["archive_sha256"] == hashlib.sha256(archive.read_bytes()).hexdigest()
    assert calls == [{"version": "0.1.11", "python": sys.executable,
        "extra_entries": ("scripts/start_learning_preview.py",),
        "extra_resources": ("scripts/start_learning_preview.cmd",)}]
    with zipfile.ZipFile(archive) as bundle:
        files = {Path(name).relative_to(output.name).as_posix() for name in bundle.namelist()}
        assert files == {"learning-preview.json", "runtime/explicit-code.py", *builder.LAUNCHERS, *builder.PREVIEW_DOCS}
    metadata = json.loads((output / "learning-preview.json").read_text())
    assert metadata["candidate"] == "20261202-local-candidate"
    assert metadata["channel"] == "local-learning-preview"
    assert metadata["includes_user_data"] is metadata["includes_dependencies"] is False
    assert not (output / ".component-install.json").exists()
    with pytest.raises(FileExistsError):
        builder.build(source, output, candidate="another-candidate")


@pytest.mark.skipif(os.name != "nt", reason="Windows command launcher integration")
@pytest.mark.parametrize("name,mode", [("Start-Learning-Preview.cmd", "studio"),
                                      ("Start-Agent-Connection.cmd", "agent")])
def test_windows_cmd_resolves_bundle_with_spaces_from_unrelated_working_directory(tmp_path, name, mode):
    # --show-paths uses the real launcher and shell, but starts no socket/host.
    bundle = tmp_path / "Preview with spaces"
    scripts = bundle / "runtime/scripts"
    scripts.mkdir(parents=True)
    for script in ("start_learning_preview.py", "start_learning_preview.cmd"):
        shutil.copy2(ROOT / "scripts" / script, scripts / script)
    shutil.copy2(ROOT / "packaging/learning-preview" / name, bundle / name)
    unrelated = tmp_path / "unrelated"
    unrelated.mkdir()
    environment = dict(os.environ, AGENT_GUI_PREVIEW_PYTHON=sys.executable)
    result = subprocess.run(["cmd.exe", "/d", "/c", str(bundle / name), "--show-paths"],
        cwd=unrelated, env=environment, capture_output=True, text=True, encoding="utf-8", timeout=20)
    assert result.returncode == 0, result.stdout + result.stderr
    paths = json.loads(result.stdout)
    assert paths["mode"] == mode
    assert Path(paths["runtime_root"]) == bundle / "runtime"
    assert paths["input_authorized"] is False
