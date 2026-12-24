"""Real single-click routes with synthetic desktop, input and accessibility boundaries."""
from dataclasses import replace
import sys
from types import SimpleNamespace
from threading import Event

from PIL import ImageDraw
import pytest

from app.execution import toggle_observation as auto
from tests.test_agent_click_observation_mode import menu, _execute
from tests.test_grounding_execution_observation import dropdown
from tests.test_local_before_capture_sharing import sharing_route
from tests.test_local_step_timings import timed_scene
from tests.test_settled_observation_scope import observation_route


def _toggle(scene, monkeypatch, *, role="CheckBox", conflict=None):
    dispatch = scene.action.input_controller.click_point
    render = scene.state.render
    point = None
    reads = []

    def hit(self):
        reads.append(self.point)
        x, y = self.point
        before = auto.ToggleHit(role, (1, 42), (x - 9, y - 9, x + 9, y + 9), False)
        if conflict == "missing":
            return None
        if not scene.state.dispatched or conflict == "hover":
            return before
        return replace(before, checked=True, runtime_id=(2, 42) if conflict == "replaced" else before.runtime_id)

    def click(x, y, **kwargs):
        nonlocal point
        point = x, y
        result = dispatch(x, y, **kwargs)
        result.update(click_count=1, button="left", foreground_after=321,
                      screen_point={"x": x, "y": y}, cursor_after={"x": x, "y": y},
                      point_visibility={"allowed": True})
        if conflict == "wrong_point":
            result["window_point"]["x"] += 1
        return result

    # Preserve the source image of the grounding request, but render a small
    # changed glyph instead of the original fixture's whole menu.
    original = render()

    def frame():
        image = original.copy()
        if point:
            x, y = point
            draw = ImageDraw.Draw(image)
            if conflict != "no_pixels":
                draw.rectangle((x - 5, y - 5, x + 5, y + 5), fill="blue")
            if conflict == "loading":
                draw.rectangle((50, 10, 280, 67), fill="red")
        return image

    scene.state.render = frame
    monkeypatch.setattr(auto.ToggleProbe, "_hit", hit)
    monkeypatch.setattr(scene.action.input_controller, "click_point", click)
    return reads


def _assert_automatic(result, reads, role):
    assert result["phase"] == "returned", result.get("response")
    observation = result["observation"]
    assert len(reads) == 2 and reads[0] == reads[1]
    wait = observation["adaptive_wait"]
    assert wait["source"] == "automatic_uia_toggle" and wait["control_type"] == role
    assert wait["early"] and 400 <= wait["elapsed_ms"] < wait["budget_ms"] == 2000
    assert wait["samples"][-1]["stable_samples"] >= 3
    assert wait["samples"][-1]["sha256"] == observation["capture"]["sha256"]
    assert wait["authorizes_action"] is wait["effect_verified"] is wait["automatic_retry_allowed"] is False
    assert observation["readiness"] == "unassessed" and observation["authorizes_action"] is False
    assert result["effect_verified"] is result["automatic_retry_allowed"] is False


@pytest.mark.parametrize("route", ["api", "local"])
def test_implicit_click_on_verified_checkbox(sharing_route, monkeypatch, route):
    reads = _toggle(sharing_route, monkeypatch)
    run = sharing_route.run if route == "api" else sharing_route.run_without_target
    _assert_automatic(run(), reads, "CheckBox")
    assert sharing_route.state.events.count("dispatch") == 1


def test_implicit_agent_click_on_radio(menu, monkeypatch):
    reads = _toggle(menu, monkeypatch, role="RadioButton")
    _assert_automatic(_execute(menu, None), reads, "RadioButton")


def test_implicit_standalone_on_checkbox(dropdown, monkeypatch):
    reads = _toggle(dropdown, monkeypatch)
    _assert_automatic(dropdown.execute(), reads, "CheckBox")


@pytest.mark.parametrize("mode", ["loading", "local_transition"])
def test_explicit_mode_overrides_point_probe(dropdown, monkeypatch, mode):
    reads = _toggle(dropdown, monkeypatch)
    dropdown.command["observation_mode"] = mode
    observation = dropdown.execute()["observation"]
    assert not reads
    if mode == "loading":
        assert "adaptive_wait" not in observation and observation["render_grace_ms"] == 2000
    else:
        assert "source" not in observation["adaptive_wait"]


def test_agent_explicit_loading_does_not_probe(menu, monkeypatch):
    reads = _toggle(menu, monkeypatch)
    observation = _execute(menu, "loading")["observation"]
    assert not reads and menu.waits == [2.0] and "adaptive_wait" not in observation


@pytest.mark.parametrize("mode", ["loading", "local_transition"])
def test_local_model_command_explicit_mode_keeps_full_wait(observation_route, monkeypatch, mode):
    from scripts.run_local_step_session import run_step_command
    from tests.test_agent_click_observation_mode import _click
    from app.instant_mcp import InstantCommand

    reads = _toggle(observation_route, monkeypatch)
    command = InstantCommand.model_validate(_click(mode)).command()
    result = run_step_command(observation_route.co, {"handle": 321, "process_id": 12}, command)
    assert result["phase"] == "returned" and observation_route.state.events.count("dispatch") == 1
    assert not reads and result["observation"]["render_grace_ms"] == 2000
    assert "adaptive_wait" not in result["observation"]


@pytest.mark.parametrize("mode", [None, "loading", "local_transition"])
def test_external_api_preserves_explicit_mode_without_enabling_agent_only_policy(menu, monkeypatch, mode):
    from copy import deepcopy
    from app.instant_mcp import InstantCommand
    from app.vision.agent_command_jobs import AgentCommandJobs
    from app.vision.recognition_source import RecognitionSourceConfig
    from tests.test_agent_click_observation_mode import _click
    from tests.test_agent_command_jobs import _wait

    reads = _toggle(menu, monkeypatch)
    class Provider:
        def ground(self, *, request_id, capture, goal):
            found = deepcopy(menu.target_state["result"])
            found.update(request_id=request_id, capture_id=capture["capture_id"])
            return {"provider": "fixture-api", "result": found}

    jobs = AgentCommandJobs(menu.co, menu.store, menu.jobs.capture_current,
        RecognitionSourceConfig(source="external_api", api_profile="fixture"), api_grounder=Provider())
    try:
        command = InstantCommand.model_validate(_click(mode)).command()
        jobs.start("api", command, menu.target_state["capture"]["window_identity"], command["vision_capabilities"])
        result = _wait(jobs, "api", "completed")["result"]
        if mode is None:
            _assert_automatic(result, reads, "CheckBox")
        else:
            assert not reads and menu.waits == [2.0] and "adaptive_wait" not in result["observation"]
    finally:
        jobs.close()


@pytest.mark.parametrize("operation", ["drag", "scroll", "type_text", "press_key"])
def test_nonclick_is_never_a_candidate(operation):
    from app.core.observation_policy import automatic_click_candidate
    from app.execution.local_action_contract import _validated_request
    request = _validated_request("execute_recognition_plan", {"goal": "test"})
    assert automatic_click_candidate("execute_recognition_plan", request)
    assert not automatic_click_candidate(operation, request)


@pytest.mark.parametrize("conflict", ["missing", "hover", "replaced", "loading", "wrong_point", "no_pixels"])
def test_unrelated_or_unproved_transition_waits_full_grace(menu, monkeypatch, conflict):
    _toggle(menu, monkeypatch, conflict=conflict)
    observation = _execute(menu, None)["observation"]
    if "adaptive_wait" in observation:
        wait = observation["adaptive_wait"]
        # Each capture checks identity twice, included in the deadline.
        assert wait["elapsed_ms"] >= 2000 and not wait["early"]
        assert wait["reason"] == "budget_exhausted"
    else:
        assert menu.waits == [2.0]
    assert observation["capture"]["render_completion_verified"] is False
    assert observation["readiness"] == "unassessed"


def test_slow_point_probe_does_not_queue_more_work(monkeypatch):
    blocker, entered = Event(), Event()
    def slow(*args):
        entered.set()
        blocker.wait(2)
        return "late"

    monkeypatch.setattr(auto, "_read_hit", slow)
    monkeypatch.setitem(sys.modules, "pythoncom", SimpleNamespace(COINIT_MULTITHREADED=0,
        CoInitializeEx=lambda *_: None, CoUninitialize=lambda: None))
    monkeypatch.setattr(auto, "_PROBE_SECONDS", .03)
    first, second = {}, {}
    try:
        assert auto._bounded_hit(1, 2, (1, 2, 3, 4), (1, 1), first) is None
        assert entered.wait(1)
        assert auto._bounded_hit(1, 2, (1, 2, 3, 4), (1, 1), second) is None
        assert first["reason"] == "timeout" and second["reason"] == "busy"
    finally:
        blocker.set()
        assert auto._PROBE_SLOT.acquire(timeout=2)
        auto._PROBE_SLOT.release()


@pytest.mark.parametrize("case", ["checkbox", "radio", "button", "password", "dialog", "busy",
    "wrong_process", "outside", "popup", "disabled", "role_conflict", "state_conflict", "mixed",
    "native_checkbox", "native_radio", "wrong_style", "occluded", "unknown", "cycle", "missing_id",
    "foreign_parent", "text", "no_state", "pushlike", "missing_style", "switch_window"])
def test_bounded_point_reader_checks_live_role_and_window_without_labels(monkeypatch, case):
    from app.core.window_manager import WindowManager

    native = case in ("native_checkbox", "native_radio", "wrong_style", "occluded", "pushlike", "missing_style")
    gui = SimpleNamespace(GetForegroundWindow=lambda: 32,
        GetAncestor=lambda hwnd, _: 31 if case == "popup" else 32,
        GetClassName=lambda hwnd: "Button" if hwnd == 33 else "#32770" if case == "dialog" else "Example",
        WindowFromPoint=lambda xy: 34 if case == "occluded" else 33,
        GetWindowLong=lambda *_: 0x40000000 | {"wrong_style": 4, "native_radio": 9, "pushlike": 4099,
                                              "missing_style": 0}.get(case, 3))
    monkeypatch.setitem(sys.modules, "win32gui", gui)
    monkeypatch.setitem(sys.modules, "win32con", SimpleNamespace(GWL_STYLE=-16, BS_CHECKBOX=2,
        BS_AUTOCHECKBOX=3, BS_RADIOBUTTON=4, BS_AUTORADIOBUTTON=9, WS_CHILD=0x40000000, BS_PUSHLIKE=4096))
    monkeypatch.setattr(WindowManager, "_capture_surface_rect", staticmethod(lambda _: (10, 40, 400, 440)))
    roles = {1: "CheckBox", 2: "RadioButton", 3: "Button", 4: "Text"}
    def value(prop, strict):
        assert strict
        return {"RuntimeId": None if case == "missing_id" else [1, 42],
                "SelectionItemIsSelected": True,
                "ToggleToggleState": {"no_state": None, "mixed": 2}.get(case, 1)}[prop]
    node = SimpleNamespace(CachedProcessId=80 if case == "wrong_process" else 77,
        CachedIsPassword=case == "password", CachedIsEnabled=case != "disabled", CachedIsOffscreen=False,
        CachedAriaRole="link" if case == "role_conflict" else "",
        CachedAriaProperties={"busy": "busy=true", "state_conflict": "checked=false"}.get(case, ""),
        CachedNativeWindowHandle=33 if native else 0,
        CachedControlType={"radio": 2, "native_radio": 2, "button": 3, "text": 4, "unknown": 5}.get(case, 1),
        CachedBoundingRectangle=SimpleNamespace(left=49 if case == "outside" else 25, top=70, right=50, bottom=90),
        GetCachedPropertyValueEx=value)
    def request():
        props = []
        return SimpleNamespace(props=props, AddProperty=props.append)
    def from_point(point, req):
        if case == "switch_window":
            gui.GetForegroundWindow = lambda: 999
        assert (point.x, point.y) == (40, 80)
        assert req.TreeScope == req.AutomationElementMode == 1
        assert tuple(req.props) == auto._CONTROL and "Name" not in req.props
        return node
    def parent(elem, req):
        assert elem is node and tuple(req.props) == auto._IDENTITY
        if case == "cycle":
            return node
        return SimpleNamespace(CachedProcessId=78 if case == "foreign_parent" else 77, CachedNativeWindowHandle=32)
    api = SimpleNamespace(known_control_type_ids=roles, tree_scope={"element": 1},
        UIA_dll=SimpleNamespace(**{"UIA_" + k + "PropertyId": k for k in auto._CONTROL}),
        iuia=SimpleNamespace(CreateCacheRequest=request, ElementFromPointBuildCache=from_point,
                             ControlViewWalker=SimpleNamespace(GetParentElementBuildCache=parent)))
    monkeypatch.setattr(auto, "_uia", lambda: api)
    trace = {}
    hit = auto._read_hit(32, 77, (10, 40, 400, 440), (30, 40), trace)
    assert set(trace) == {"reason", "source"}
    if case in ("checkbox", "radio", "native_checkbox", "native_radio"):
        assert hit == auto.ToggleHit(roles[node.CachedControlType], (1, 42), (15, 30, 40, 50), True, 33 if native else 0)
        assert trace == {"reason": "matched", "source": "uia_win32_button" if native else "uia_point"}
    else:
        assert hit is None and trace["reason"] != "matched"


def test_diagnostics_hide_provider_errors_and_do_not_reuse_wrong_native_handle(monkeypatch):
    from app.core.window_manager import WindowManager
    probe = auto.ToggleProbe(object.__new__(WindowManager), 32, 77, (10, 40, 400, 440))
    monkeypatch.setitem(sys.modules, "pythoncom", SimpleNamespace(COINIT_MULTITHREADED=0,
        CoInitializeEx=lambda *_: None, CoUninitialize=lambda: None))
    def error(*args):
        raise ValueError("private text")
    monkeypatch.setattr(auto, "_read_hit", error)
    probe.sample_before({"x": 30, "y": 40})
    assert probe.before is None and probe.diagnostics["before"]["reason"] == "unavailable"
    assert "private" not in repr(probe.diagnostics)
    probe.before = auto.ToggleHit("CheckBox", (4, 5), (10, 20, 40, 50), False, 33)
    def changed(handle, pid, rect, point, trace):
        trace.update(reason="matched", source="uia_win32_button")
        return replace(probe.before, checked=True, native_handle=34)
    monkeypatch.setattr(auto, "_read_hit", changed)
    assert not probe.confirms_toggle()
    assert probe.diagnostics["after"]["reason"] == "matched"
