"""No-input probe of the installed updater over a tiny, frozen ownership fixture.

The synthetic fixture is not a future public release or a long-path C# installer
test. Only the updater's normal stage/apply/rollback transaction is exercised.
"""
from __future__ import annotations

import argparse
import ast
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import traceback
from zipfile import ZipFile, ZIP_DEFLATED


SCHEMA = "runtime_updater_deep_path_probe.v1"
FIXTURE = "DeepPathProbeFixtures.zip"


def digest(raw):
    return sha256(raw).hexdigest()


def io_path(path):
    """Independent observation/setup I/O; updater I/O is never patched."""
    text = os.path.abspath(path)
    return Path("\\\\?\\" + text) if os.name == "nt" and not text.startswith("\\\\") else Path(text)


def write(path, raw):
    io_path(path.parent).mkdir(parents=True, exist_ok=True)
    io_path(path).write_bytes(raw)


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode()


def prepare_fixtures(destination):
    """Host-only: reproducibly describe/build two tiny real installer fixtures."""
    from scripts.build_component_installer import build
    from app.runtime_update import PYTHON_CONTRACT, _asset_url, validate_target
    destination = Path(destination).resolve()
    if destination.exists():
        raise FileExistsError(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="updater-fixture-") as temporary:
        base = Path(temporary).resolve()
        assets = {}
        for name, version in (("old", "0.1.0"), ("next", "0.1.1")):
            sources = {"LICENSE": b"synthetic updater path fixture\n",
                "pyproject.toml": b'requires-python = ">=3.11,<3.13"\n', "uv.lock": b"version = 1\n",
                "requirements/agent-runtime-api-win.lock.txt": b"fixture==1\n",
                "scripts/setup_instant.ps1": b"# fixture; never executed\n",
                "scripts/run_local_step_session.py": b"# fixture; never executed\n",
                "scripts/update_runtime.py": b"# fixture; installed formal updater is used instead\n",
                "app/runtime_update.py": b"# fixture; never imported\n",
                "app/runtime_lifecycle.py": b"# fixture; never imported\n",
                "app/runtime_task_ledger.py": b"# fixture; never imported\n",
                "docs/owned-probe.txt": ("owned fixture " + version + "\n").encode()}
            descriptor = {"schema": "execution_installation.v1", "component": "execution", "version": version,
                "protocol": "workflow_queue.v1", "capabilities": ["learning_workflow.v1"],
                "runner_entry": "scripts/run_local_step_session.py",
                "files": [{"path": key, "sha256": digest(raw)} for key, raw in sorted(sources.items())]}
            sources["execution-installation.json"] = json_bytes(descriptor)
            payload = base / name / "payload"
            for key, raw in sources.items():
                write(payload / key, raw)
            rows = [{"path": key, "size": len(raw), "sha256": digest(raw)} for key, raw in sorted(sources.items())]
            manifest = base / name / "files.json"
            manifest.write_bytes(json_bytes({"files": rows}))
            built = build(component="execution", version=version, payload_dir=payload,
                          manifest=manifest, output_dir=base / name / "installer")
            assets[name + "-setup.exe"] = Path(built["setup_path"]).read_bytes()
            if name == "next":
                archive = (base / name / "installer/payload.zip").read_bytes()
                assets["next-payload.zip"] = archive
                def asset(raw, filename):
                    return {"url": _asset_url(version, filename), "size": len(raw), "sha256": digest(raw)}
                assets["next-target.json"] = json_bytes(validate_target({"schema": "runtime_update.v1",
                    "component": "execution", "version": version, "python_contract": PYTHON_CONTRACT,
                    "files": rows, "payload": asset(archive, "AgentGUIRuntimeExecution-update.zip"),
                    "installer": asset(assets["next-setup.exe"], "AgentGUIRuntimeExecution-Setup.exe")}))
        index = {"schema": "frozen_updater_path_fixture.v1",
                 "files": {key: digest(raw) for key, raw in assets.items()}}
        assets["fixture-index.json"] = json_bytes(index)
        with ZipFile(destination, "x", ZIP_DEFLATED) as archive:
            for name, raw in sorted(assets.items()):
                archive.writestr(name, raw)
    return {"path": str(destination), "sha256": digest(destination.read_bytes()), "bytes": destination.stat().st_size}


def probe(installed_root, assets, work):
    result = {"schema": SCHEMA, "passed": False, "input_executed": False,
              "fixture_scope": "synthetic frozen ownership fixture; installed updater; no C# long-path installation"}
    updater = None
    try:
        if os.name != "nt":
            raise ValueError("windows_probe_required")
        installed_root, assets, work = map(lambda value: Path(value).resolve(), (installed_root, assets, work))
        if any(name == "app" or name.startswith("app.") for name in sys.modules):
            raise ValueError("fresh_python_process_required")
        target = json.loads((assets / "runtime-update.json").read_text(encoding="utf-8-sig"))
        source = installed_root / "app/runtime_update.py"
        expected = next(row["sha256"] for row in target["files"] if row["path"] == "app/runtime_update.py")
        if digest(source.read_bytes()) != expected:
            raise ValueError("installed_updater_differs_from_approved_release")
        tree = ast.parse((installed_root / "app/instant_mcp.py").read_text(encoding="utf-8-sig"))
        version = next(node.value.value for node in tree.body if isinstance(node, ast.Assign)
                       and any(isinstance(item, ast.Name) and item.id == "INSTANT_VERSION" for item in node.targets))
        if version != target["version"]:
            raise ValueError("installed_version_differs_from_release")
        sys.path.insert(0, str(installed_root))
        from app import runtime_update as module
        if Path(module.__file__).resolve() != source:
            raise ValueError("updater_import_escaped_installed_root")
        result["updater_source"] = {"path": str(source), "sha256": expected, "version": version}
        with ZipFile(assets / FIXTURE) as archive:
            expected_names = {"fixture-index.json", "old-setup.exe", "next-setup.exe", "next-payload.zip", "next-target.json"}
            if set(archive.namelist()) != expected_names or len(archive.infolist()) != len(expected_names):
                raise ValueError("unexpected_fixture_members")
            raw = {name: archive.read(name) for name in expected_names}
        index = json.loads(raw["fixture-index.json"])
        if index["schema"] != "frozen_updater_path_fixture.v1" or index["files"] != {name: digest(data) for name, data in raw.items() if name != "fixture-index.json"}:
            raise ValueError("fixture_bytes_changed")
        work.mkdir(parents=True, exist_ok=False)
        root = work / "deep-target"
        while len(str(root / "AgentGUIRuntimeExecutionPreview/docs/owned-probe.txt")) <= 310:
            root /= "actual-long-path-segment-0123456789"
        root /= "AgentGUIRuntimeExecutionPreview"
        resources = module.installer_resources(raw["old-setup.exe"])
        old = json.loads(resources["payload-manifest.json"])
        with ZipFile(io.BytesIO(resources["payload.zip"])) as archive:
            for row in old["files"]:
                write(root / row["path"], archive.read(row["path"]))
        write(root / "Uninstall.exe", raw["old-setup.exe"])
        marker = {"format": "component-install-v1", "component": "execution", "product_id": module.PRODUCT_ID,
            "version": old["version"], "root": str(root), "user_sid": module._current_sid(), "mode": "check", "state": "installed",
            "files": old["files"] + [{"path": "Uninstall.exe", "size": len(raw["old-setup.exe"]), "sha256": digest(raw["old-setup.exe"])}]}
        write(root / ".component-install.json", json_bytes(marker))
        private = {"user-data/preserve.txt": b"keep test user data\n", ".venv-agent/preserve.txt": b"keep test environment\n"}
        for name, data in private.items():
            write(root / name, data)
        owned = {row["path"]: io_path(root / row["path"]).read_bytes() for row in marker["files"]}
        owned[".component-install.json"] = io_path(root / ".component-install.json").read_bytes()
        def unchanged(facts):
            return all(io_path(root / name).read_bytes() == data for name, data in facts.items())
        next_target = module.validate_target(json.loads(raw["next-target.json"]))
        blobs = {next_target["payload"]["url"]: raw["next-payload.zip"], next_target["installer"]["url"]: raw["next-setup.exe"]}
        class PinnedTransport:
            def fetch(self, url, max_bytes):
                data = blobs[url]
                if len(data) > max_bytes:
                    raise ValueError("fixture_transport_size_limit")
                return data
        updater = module.RuntimeUpdater(root, transport=PinnedTransport())
        result.update(owned_root=str(root), max_path_chars=len(str(root / "docs/owned-probe.txt")))
        result["staged"] = updater.stage(next_target)
        result["stage_left_owned_files_unchanged"] = unchanged(owned)
        def health(directory):
            passed = directory == root and all(digest(io_path(root / row["path"]).read_bytes()) == row["sha256"] for row in next_target["files"]) and unchanged(private)
            result["independent_health_check_passed"] = passed
            return passed
        result["applied"] = updater.apply(result["staged"]["target_digest"], health_check=health)
        result["owned_file_updated"] = io_path(root / "docs/owned-probe.txt").read_bytes() == b"owned fixture 0.1.1\n"
        result["user_data_preserved_after_apply"] = unchanged(private)
        result["rolled_back"] = updater.rollback(result["applied"]["rollback_target"]["target_digest"])
        result.update(owned_files_restored=unchanged(owned),
            user_data_preserved=unchanged({"user-data/preserve.txt": private["user-data/preserve.txt"]}),
            environment_preserved=unchanged({".venv-agent/preserve.txt": private[".venv-agent/preserve.txt"]}),
            recovery_required=updater.status()["recovery_required"])
        app_paths = {name: str(Path(value.__file__).resolve()) for name, value in sys.modules.items()
                     if (name == "app" or name.startswith("app.")) and getattr(value, "__file__", None)}
        if any(not Path(path).is_relative_to(installed_root) for path in app_paths.values()):
            raise ValueError("updater_dependency_import_escaped_installed_root")
        result["imported_app_files"] = app_paths
        result["passed"] = (result["max_path_chars"] > 260 and result["staged"]["status"] == "staged"
            and result["applied"]["status"] == "applied" and result["rolled_back"]["status"] == "rolled_back"
            and all(result[field] is True for field in ("stage_left_owned_files_unchanged", "independent_health_check_passed",
                "owned_file_updated", "user_data_preserved_after_apply", "owned_files_restored", "user_data_preserved", "environment_preserved"))
            and result["recovery_required"] is False)
    except Exception as error:
        result.update(error_type=type(error).__name__, error=str(error), traceback=traceback.format_exc()[-6000:])
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("installed-root", "assets", "work", "report"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args(argv)
    result = probe(args.installed_root, args.assets, args.work)
    write(args.report, json_bytes(result))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
