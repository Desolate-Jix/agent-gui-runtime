"""Build an isolated local candidate ZIP using the maintained execution payload.

No installation, release upload, stable update metadata or desktop input occurs.
Preflight uses the selected installed interpreter and in-process/offline checks.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.build_execution_component import build as build_execution

LAUNCHERS = ("Start-Learning-Preview.cmd", "Start-Agent-Connection.cmd")
PREVIEW_DOCS = ("docs/FUNCTION_LEARNING_PREVIEW.md", "docs/FUNCTION_LEARNING_PREVIEW.zh-CN.md",
                "docs/verification/FUNCTION_LEARNING_PREVIEW_EXCEL_20261203.zh-CN.md")


def runtime_version(root):
    # Read the literal identity; importing the MCP server is unnecessary here.
    source = (Path(root) / "app/instant_mcp.py").read_text(encoding="utf-8-sig")
    match = re.search(r'^INSTANT_VERSION = "([^"]+)"$', source, re.MULTILINE)
    if not match:
        raise ValueError("maintained MCP runtime version is missing")
    return match.group(1)


def build(root, output, *, candidate, python=None):
    root, output = Path(root).resolve(), Path(output).resolve()
    if not isinstance(candidate, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,100}", candidate):
        raise ValueError("candidate must be a short filename-safe identifier")
    archive = output.with_name(output.name + ".zip")
    archive_hash = archive.with_suffix(".zip.sha256")
    for path in (output, archive, archive_hash):
        if path.exists():
            raise FileExistsError(str(path))
    for relative in PREVIEW_DOCS + tuple("packaging/learning-preview/" + name for name in LAUNCHERS):
        if not (root / relative).is_file():
            raise FileNotFoundError(relative)
    output.mkdir(parents=True)
    runtime = build_execution(root, output / "runtime", version=runtime_version(root),
        python=python or sys.executable,
        extra_entries=("scripts/start_learning_preview.py",),
        extra_resources=("scripts/start_learning_preview.cmd",))
    for name in LAUNCHERS:
        shutil.copy2(root / "packaging/learning-preview" / name, output / name)
    for relative in PREVIEW_DOCS:
        target = output / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / relative, target)
    metadata = {"schema": "function_learning_preview.v1", "candidate": candidate,
        "status": "local_candidate", "runtime_version": runtime["version"],
        "channel": "local-learning-preview", "stable_installer_modified": False,
        "automatic_update_check": False, "includes_python": False, "includes_dependencies": False,
        "includes_models": False, "includes_user_data": False,
        "default_data_root": "%LOCALAPPDATA%/AgentGuiRuntime/FunctionLearningPreview/data",
        "default_agent_port": 17675,
        "acceptance": "Build preflight covers offline checks. See the included Excel test report for the exact ZIP that was tested."}
    (output / "learning-preview.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with zipfile.ZipFile(archive, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as bundle:
        for path in sorted(output.rglob("*")):
            if path.is_file():
                bundle.write(path, (Path(output.name) / path.relative_to(output)).as_posix())
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    archive_hash.write_text(digest + "  " + archive.name + "\n", encoding="ascii")
    return {"candidate": candidate, "status": "local_candidate", "directory": str(output),
        "archive": str(archive), "archive_sha256": digest, "archive_bytes": archive.stat().st_size,
        "runtime": runtime, "input_executed": False, "network_used": False,
        "clean_windows_acceptance": False, "real_excel_acceptance": False}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="New candidate directory, never overwritten")
    parser.add_argument("--candidate", required=True)
    parser.add_argument("--python", type=Path, default=Path(sys.executable))
    args = parser.parse_args()
    print(json.dumps(build(ROOT, args.output, candidate=args.candidate, python=args.python), ensure_ascii=False))
