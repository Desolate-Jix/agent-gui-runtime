"""Real frozen-ownership transaction through the standalone deep-path probe."""
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from scripts.build_component_installer import CSC
from scripts.probe_function_learning_updater_deep_path import prepare_fixtures


ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(os.name != "nt" or not CSC.is_file(), reason="Windows .NET compiler required")


def test_deep_path_probe_uses_exact_source_and_restores_all_owned_bytes(tmp_path):
    fixture = prepare_fixtures(tmp_path / "DeepPathProbeFixtures.zip")
    assert fixture["bytes"] < 1024 * 1024
    # Offline source execution verifies the probe. Formal VM execution supplies
    # the separately installed root and its approved full release manifest.
    version = __import__("app.instant_mcp", fromlist=["INSTANT_VERSION"]).INSTANT_VERSION
    (tmp_path / "runtime-update.json").write_text(json.dumps({"version": version,
        "files": [{"path": "app/runtime_update.py", "sha256": sha256((ROOT / "app/runtime_update.py").read_bytes()).hexdigest()}]}), encoding="utf-8")
    report = tmp_path / "report.json"
    process = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8",
        str(ROOT / "scripts/probe_function_learning_updater_deep_path.py"), "--installed-root", str(ROOT),
        "--assets", str(tmp_path), "--work", str(tmp_path / "work"), "--report", str(report)],
        capture_output=True, text=True, encoding="utf-8", timeout=90)
    result = json.loads(report.read_text(encoding="utf-8"))
    assert process.returncode == 0, result
    assert result["passed"] is True
    assert result["updater_source"]["path"] == str(ROOT / "app/runtime_update.py")
    assert result["max_path_chars"] > 310
    assert result["applied"]["target_digest"] == result["staged"]["target_digest"]
    assert result["rolled_back"]["target_digest"] == result["applied"]["rollback_target"]["target_digest"]
    assert result["owned_files_restored"] and result["user_data_preserved"] and result["environment_preserved"]
    assert result["recovery_required"] is False
    assert result["input_executed"] is False
