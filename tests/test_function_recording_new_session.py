from pathlib import Path
from types import SimpleNamespace

import pytest

from app.instant_mcp import InstantSession, InstantStartError
from tests.test_function_memory_recording_terminal import scene
from tests.test_recorded_click import setup_adapter, intent


@pytest.mark.parametrize("unknown", [False, True])
def test_new_session_checks_original_manual_input_even_after_hook_cleanup(scene, monkeypatch, unknown):
    engine, hooks, clock, capture, controller, control, publish, inspect = scene
    if unknown:
        controller.error = RuntimeError("native dispatch outcome unknown")
        assert engine.offer_intent(intent(clock))
        engine.tick()
    control("stop")
    root = Path(__file__).resolve().parents[1]
    s = InstantSession(root, engine.session.parent, allow_local_input=True, recognition_source="agent_current",
                       inherit_decision_profile=False)
    s.session = engine.session
    original = s.session
    launches = []
    monkeypatch.setattr(s, "_startup_configuration", lambda: SimpleNamespace(source="agent_current", delegate_profile=None, api_profile=None))
    monkeypatch.setattr(s, "_lock", lambda: None)
    monkeypatch.setattr(s, "status", lambda: {"cleanup_verified": True, "pending_ids": [], "host_alive": False})
    monkeypatch.setattr(s, "_check_peer_hosts", lambda: None)
    monkeypatch.setattr(s, "_launch_session", lambda config: launches.append(config) or {"started": True})
    try:
        if unknown:
            with pytest.raises(InstantStartError) as rejected:
                s.start(new_session=True)
            assert rejected.value.code == "previous_recording_not_resolved"
            assert not launches and s.session == original
        else:
            assert s.start(new_session=True) == {"started": True}
            assert len(launches) == 1
    finally:
        s.close()
