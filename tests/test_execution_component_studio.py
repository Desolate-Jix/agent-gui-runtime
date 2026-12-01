"""Studio assets must load from a tree-external payload without desktop input."""
import json
from pathlib import Path
import re
from urllib.parse import unquote, urlsplit
import shutil
import subprocess
import sys

import pytest


@pytest.fixture(scope="module")
def studio_payload(tmp_path_factory):
    from scripts.build_component_sources import copy_component_sources
    from scripts.build_execution_component import collect_execution_sources
    source = Path(__file__).resolve().parents[1]
    entries, resources, _ = collect_execution_sources(source)
    payload = tmp_path_factory.mktemp("studio-component") / "payload"
    manifest = copy_component_sources(source, payload, entries, resources=resources)
    return source, payload, {row["path"] for row in manifest["files"]}


def isolated_studio_probe(payload, working):
    script = "\n".join([
        "import json, sys",
        "from pathlib import Path",
        "root = Path(" + repr(str(payload)) + ").resolve()",
        "sys.path.insert(0, str(root))",
        "from scripts.check_execution_component import check_function_studio",
        "print(json.dumps(check_function_studio(root)))",
    ])
    return subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", script],
        cwd=working, capture_output=True, text=True, encoding="utf-8", timeout=60)


def test_experimental_studio_payload_loads_real_pages_and_default_offline_editor(studio_payload, tmp_path):
    source, payload, paths = studio_payload
    required = {"scripts/function_learning_studio.py", "app/function_memory/web/index.html",
        "app/function_memory/web/studio.js", "app/function_memory/web/studio.css",
        "docs/development/FUNCTION_LEARNING_STUDIO.md", "docs/development/FUNCTION_MEMORY_API.md",
        "docs/development/GENERAL_FUNCTION_LEARNING_PLAN_20261116.md"}
    assert required <= paths
    for name in ("FUNCTION_LEARNING_STUDIO.md", "FUNCTION_MEMORY_API.md", "GENERAL_FUNCTION_LEARNING_PLAN_20261116.md"):
        document = payload / "docs/development" / name
        for reference in re.findall(r"\]\(([^)]+)\)", document.read_text(encoding="utf-8")):
            target = urlsplit(reference)
            if not target.scheme and target.path:
                linked = (document.parent / unquote(target.path)).resolve().relative_to(payload.resolve()).as_posix()
                assert linked in paths, "packaged learning document link missing: " + reference
    assert not payload.is_relative_to(source) and not tmp_path.is_relative_to(source)
    result = isolated_studio_probe(payload, tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    evidence = json.loads(result.stdout)
    assert evidence["passed"] and evidence["default_read_only"] and evidence["offline_edit_completed"]
    assert evidence["static_paths"] == ["/", "/studio.js", "/studio.css"]
    assert evidence["host_started"] is False and evidence["input_executed"] is False
    assert evidence["network_used"] is False and evidence["desktop_factory_calls"] == 0
    assert evidence["qt_imported"] is False
    launcher = subprocess.run([sys.executable, "-I", "-B", str(payload / "scripts/function_learning_studio.py"), "--help"],
        cwd=tmp_path, capture_output=True, text=True, encoding="utf-8", timeout=20)
    assert launcher.returncode == 0, launcher.stdout + launcher.stderr
    assert "--data-root" in launcher.stdout and "--port" in launcher.stdout


@pytest.mark.parametrize("asset", ["index.html", "studio.js", "studio.css"])
def test_isolated_studio_preflight_refuses_missing_static_asset_without_worktree_fallback(studio_payload, tmp_path, asset):
    _, payload, _ = studio_payload
    broken = tmp_path / "broken-payload"
    shutil.copytree(payload, broken)
    target = broken / "app/function_memory/web" / asset
    assert target.resolve().is_relative_to(broken.resolve())
    target.unlink()
    result = isolated_studio_probe(broken, tmp_path)
    assert result.returncode != 0
    assert asset in result.stderr
