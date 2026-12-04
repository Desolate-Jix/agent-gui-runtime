"""Real maintained stdio/host lifecycle; no capture, model or desktop input."""
import asyncio
import gc
import json
import os
from pathlib import Path

import pytest

from app.runtime_lifecycle import InstallationLease, InstallationMaintenance, RuntimeBusyError
from app.runtime_task_ledger import _entry, assert_settled
from scripts.learning_benchmark_client import LearningBenchmarkClient

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(os.name != "nt", reason="Windows Runtime host required")
def test_real_stdio_host_blocks_update_until_verified_cleanup(tmp_path, monkeypatch):
    monkeypatch.delenv("AGENT_GUI_DECISION_PROFILE", raising=False)
    from scripts.build_component_sources import copy_component_sources
    from scripts.build_execution_component import collect_execution_sources
    installed = tmp_path / "isolated runtime"
    entries, resources, _ = collect_execution_sources(ROOT)
    copy_component_sources(ROOT, installed, entries, resources=resources)
    async def run():
        client = LearningBenchmarkClient(root=installed, data_root=tmp_path / "data", evidence_dir=tmp_path / "evidence",
            recognition_source="agent_current", ready_timeout=40, cleanup_timeout=40, poll_interval=.05)
        async with client:
            status = await client._invoke("instant_status", {})
            assert status["phase"] == "ready" and status["host_alive"] is True
            session = Path(status["session_directory"])
            assert _entry(installed, session).is_file()
            with pytest.raises(RuntimeBusyError):
                with InstallationMaintenance(installed):
                    pass
            for _ in range(2):
                await client._stop_and_wait()
                original = {path.relative_to(session): path.read_bytes() for path in session.rglob("*") if path.is_file()}
                resources = json.loads((session / "session-resources.json").read_text(encoding="utf-8"))
                assert resources["host_identity"]["pid"] > 0 and resources["runner_identity"]["pid"] > 0
                await client._invoke("instant_start", {"new_session": True})
                assert not _entry(installed, session).exists()
                assert {path.relative_to(session): path.read_bytes() for path in session.rglob("*") if path.is_file()} == original
                for _ in range(800):
                    status = await client._invoke("instant_status", {})
                    if status["phase"] == "ready":
                        break
                    await asyncio.sleep(.05)
                assert status["phase"] == "ready" and status["host_alive"] is True
                session = Path(status["session_directory"])
                assert _entry(installed, session).is_file()
        assert client.status["cleanup_verified"] is True
        assert not _entry(installed, session).exists()
    asyncio.run(run())
    gc.collect()
    with InstallationMaintenance(installed):
        assert assert_settled(installed)["settled"] is True
        with pytest.raises(RuntimeBusyError):
            with InstallationLease(installed):
                pytest.fail("new host acquired a lease during maintenance")
