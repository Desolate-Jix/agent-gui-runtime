"""普通 form_fill 的自动分组，使用隔离的 UIA 边界和真实命令工作线程。"""
from types import SimpleNamespace as NS

import pytest

from app.agent import windows_text_field_reader as reader
from app.agent.text_field_evidence import TextFieldIdentity
from app.execution.form_fill import FormFillRequest, run_form_fill
from test_form_batch_readback import FIELDS, TARGET, first_handoff, simulated_text_form, env
from test_input_sequence import Coordinator
from test_named_text_focus import desktop
from test_windows_form_control_reader import IDENTITY, Node, rect


def edit(name, index):
    node = Node(name, "Edit", (2, index))
    node.CurrentHasKeyboardFocus = index == 1
    node.CurrentIsKeyboardFocusable = True
    node.CurrentFrameworkId = "Chrome"
    node.CurrentAriaRole, node.CurrentAriaProperties = "textbox", "multiline=false"
    node.iface_value = NS(CurrentIsReadOnly=False)
    node.element_info.rectangle = rect(120, 230 + 40 * (index - 1), 100, 25)
    return node


def probe(monkeypatch, desktop, *nodes, window_change=False):
    source = edit("First name", 1)
    desktop(source, *nodes)
    monkeypatch.setattr(reader, "_focused_field", lambda: source)
    monkeypatch.setattr(reader, "_no_pattern_exception", lambda: AttributeError)
    monkeypatch.setattr(reader, "WindowsNativeIdentityReader", lambda **kw: NS(read_identity=lambda _: IDENTITY))
    before = TextFieldIdentity("synthetic", 10, 20, 123.0, (2, 1), (100, 200, 600, 500), (20, 30, 100, 25))
    windows = iter([NS(handle=10, process_id=20, rect=rect()),
                    NS(handle=10, process_id=20, rect=rect(w=620 if window_change else 600))])
    return reader.preview_tab_target(NS(get_bound_window=lambda: next(windows)), 10, 20, before,
                                     "First name", "Last name")


def test_exact_visible_next_control_accepts_non_focusable_caption(monkeypatch, desktop):
    caption = Node("Last name", "Text", (2, 8))
    caption.CurrentIsKeyboardFocusable = False
    result = probe(monkeypatch, desktop, caption, edit("Last name", 2))
    assert result == {"runtime_id": [2, 2], "bbox": [20, 70, 100, 25]}


@pytest.mark.parametrize("kind,accepted", [("Group", True), ("Pane", True), ("Document", False),
                                            ("ComboBox", False), ("Window", False)])
def test_navigation_stays_within_one_container(monkeypatch, desktop, kind, accepted):
    from test_windows_form_control_reader import Walker
    src, dst = edit("First name", 1), edit("Last name", 2)
    rows = [Node("", kind, (3, i), children=[child]) for i, child in enumerate([src, dst])]
    for node in rows:
        node.CurrentIsKeyboardFocusable = False
    desktop(*rows)
    assert reader._same_tab_scope(src, dst, Walker(), lambda item: item) is accepted


def test_missing_uia_parent_cannot_be_wrapped_as_the_desktop():
    src, dst = edit("First name", 1), edit("Last name", 2)
    assert not reader._same_tab_scope(src, dst, NS(GetParentElement=lambda _: None),
                                      lambda raw: pytest.fail("missing parent became desktop"))


@pytest.mark.parametrize("forward,reverse,accepted", [(90, 80, True), (99, 80, False), (90, 88, False)])
def test_native_dialog_needs_matching_forward_and_reverse_order(monkeypatch, forward, reverse, accepted):
    import sys
    src, dst = edit("First name", 1), edit("Last name", 2)
    src.CurrentFrameworkId = dst.CurrentFrameworkId = "Win32"
    src.CurrentNativeWindowHandle, dst.CurrentNativeWindowHandle = 80, 90
    monkeypatch.setitem(sys.modules, "win32gui", NS(GetParent=lambda _: 10,
        GetNextDlgTabItem=lambda parent, handle, backward: reverse if backward else forward))
    assert reader._same_tab_scope(src, dst, None, None) is accepted


def test_role_change_on_tab_rejected_before_typing(monkeypatch, desktop):
    target = edit("Last name", 2)
    target.CurrentHasKeyboardFocus = True
    target.CurrentAriaRole = "combobox"
    desktop(target)
    monkeypatch.setattr(reader, "_focused_field", lambda: target)
    monkeypatch.setattr(reader, "WindowsNativeIdentityReader", lambda **kw: NS(read_identity=lambda _: IDENTITY))
    manager = NS(get_bound_window=lambda: NS(handle=10, process_id=20, rect=rect()))
    source = TextFieldIdentity("synthetic", 10, 20, 123.0, (2, 1), (100, 200, 600, 500), (20, 30, 100, 25))
    with pytest.raises(reader.TextFieldReadError, match="text_group_target_changed"):
        reader.probe_tab_focus_target(manager, 10, 20, "Last name", source, require_plain=True)


@pytest.mark.parametrize("failure", ["password", "readonly", "disabled", "hidden", "offscreen",
    "reversed", "multiline", "combo", "tabindex", "unknown", "autocomplete", "wrong_name", "not_focusable"])
def test_missing_navigation_evidence_never_guesses(monkeypatch, desktop, failure):
    target = edit("Last name", 2)
    if failure == "password":
        target.CurrentIsPassword = True
    elif failure == "readonly":
        target.iface_value.CurrentIsReadOnly = True
    elif failure == "disabled":
        target.enabled = False
    elif failure == "hidden":
        target.visible = False
    elif failure in {"offscreen", "reversed"}:
        target.element_info.rectangle = rect(120, 900 if failure == "offscreen" else 201, 100, 25)
    elif failure == "combo":
        target.CurrentAriaRole = "combobox"
    elif failure == "wrong_name":
        target.CurrentName = "First name"
    elif failure == "not_focusable":
        target.CurrentIsKeyboardFocusable = False
    elif failure == "unknown":
        del target.CurrentAriaProperties
    else:
        target.CurrentAriaProperties = failure + "=true"
    assert probe(monkeypatch, desktop, target) is None


@pytest.mark.parametrize("intermediate", ["Button", "CheckBox", "Text", "Edit", "Group"])
def test_no_skipping_intermediate_focusable_controls(monkeypatch, desktop, intermediate):
    middle = Node("Other", intermediate, (2, 8))
    middle.CurrentIsKeyboardFocusable = True
    assert probe(monkeypatch, desktop, middle, edit("Last name", 2)) is None


def test_late_duplicate_and_window_change_interrupt(monkeypatch, desktop):
    with pytest.raises(reader.TextFieldReadError, match="text_group_label_ambiguous"):
        probe(monkeypatch, desktop, edit("Last name", 2), edit(" LAST  NAME ", 3))
    with pytest.raises(reader.TextFieldReadError, match="text_group_window_changed"):
        probe(monkeypatch, desktop, edit("Last name", 2), window_change=True)


def prediction(manager, handle, pid, previous, prior, label, *, diagnostics=None):
    index = previous.runtime_id[0]
    assert (prior, label) == (FIELDS[index - 1]["label"], FIELDS[index]["label"])
    return {"runtime_id": [index + 1], "bbox": [1, 1, 80, 40]}


def test_default_survives_request_roundtrip_and_mcp_validation():
    from app.instant_mcp import InstantCommand
    for mode in (None, "auto", "recognize_each"):
        payload = {"fields": FIELDS, **({"text_navigation": mode} if mode else {})}
        command = InstantCommand.model_validate({"kind": "form_fill", "request": payload}).command()
        assert command["request"] == payload
        request = FormFillRequest.model_validate(command["request"])
        assert request.model_dump()["text_navigation"] == (mode or "auto")


def test_ordinary_request_needs_only_one_handoff_and_checks_every_field(monkeypatch, env):
    jobs, coordinator, _ = env
    monkeypatch.setattr(reader, "preview_tab_target", prediction)
    reads = first_handoff(env, monkeypatch, {"fields": FIELDS})
    jobs._jobs["form"].thread.join(5)
    state = jobs.get("form")
    assert state["status"] == "completed" and len(state["recognition_handoffs"]) == 1
    result = state["result"]
    assert result["text_navigation"] == "auto" and result["completed_fields"] == [0, 1, 2]
    assert all(row["navigation_probe_ms"] >= 0 for row in result["fields"][1:])
    assert [row["navigation_route"] for row in result["fields"]] == ["recognize_each", "tab_candidate", "tab_candidate"]
    assert reads == [0, 0, 1, 1, 2, 2]
    assert [call["operation"] for call in coordinator.calls] == [
        "execute_recognition_plan", "type_text", "press_key", "type_text", "press_key", "type_text"]


@pytest.mark.parametrize("failure", ["wrong", "wrong_rid", "moved", "switch", "ambiguous"])
def test_no_replay_or_later_input_on_mismatch(monkeypatch, failure):
    co = Coordinator()
    simulated_text_form(monkeypatch, co, second=failure)

    def candidate(*args, **kwargs):
        if failure in {"switch", "ambiguous"}:
            raise reader.TextFieldReadError("text_group_window_changed" if failure == "switch" else "text_group_label_ambiguous")
        choice = prediction(*args)
        if failure == "wrong_rid":
            choice["runtime_id"] = [91]
        if failure == "moved":
            choice["bbox"][1] += 11
        return choice
    monkeypatch.setattr(reader, "preview_tab_target", candidate)
    result = run_form_fill(co, TARGET, {"fields": FIELDS})
    assert result["status"] == "interrupted" and result["completed_fields"] == [0]
    assert result["unattempted_fields"] == [2] and result["automatic_retry_allowed"] is False
    actions = [call["operation"] for call in co.calls]
    assert actions[:2] == ["execute_recognition_plan", "type_text"]
    assert actions[2:] == (["press_key", "type_text"] if failure == "wrong"
                           else [] if failure in {"switch", "ambiguous"} else ["press_key"])


@pytest.mark.parametrize("navigation", ["recognize_each", "tab_sequence", "tab_groups"])
def test_explicit_policy_does_not_invoke_automatic_probe(monkeypatch, navigation):
    co = Coordinator()
    simulated_text_form(monkeypatch, co)
    monkeypatch.setattr(reader, "preview_tab_target", lambda *a: pytest.fail("explicit navigation"))
    fields = FIELDS if navigation != "tab_groups" else [{**f, "tab_group": "section"} for f in FIELDS]
    if navigation == "recognize_each":
        co.missing_image = 3
    result = run_form_fill(co, TARGET, {"fields": fields, "text_navigation": navigation})
    assert result["text_navigation"] == navigation
    assert co.calls[2]["operation"] == ("execute_recognition_plan" if navigation == "recognize_each" else "press_key")


@pytest.mark.parametrize("boundary", [
    {"kind": "date", "field_goal": "Date", "value": "2026-10-01", "format": "YYYY-MM-DD"},
    {"kind": "text", "field_goal": "Notes", "text": "a"},
    {"kind": "text", "field_goal": "Notes", "label": "Notes", "text": "a\nb"},
    {"kind": "checkbox", "label": "Remember", "checked": True},
])
def test_automatic_navigation_resets_at_a_non_group_field(monkeypatch, boundary):
    from test_form_fill import Coordinator as FormCoordinator, TARGET as SAMPLE, control, reader as mock_control, text_reader
    co = FormCoordinator()
    co._owner = NS(call=lambda fn: fn())
    co._windows = lambda: object()
    monkeypatch.setattr(reader, "preview_tab_target", lambda *a: pytest.fail("crossed boundary"))
    values = ["", FIELDS[0]["text"]]
    if boundary["kind"] == "checkbox":
        mock_control(monkeypatch, control(checked=True))
    else:
        values.extend(["", boundary.get("text", boundary.get("value"))])
    text_reader(monkeypatch, *values, "", FIELDS[1]["text"])
    result = run_form_fill(co, SAMPLE, {"fields": [FIELDS[0], boundary, FIELDS[1]]})
    assert result["completed_fields"] == [0, 1, 2], result["error"]
    assert all(call["operation"] != "press_key" for call in co.calls)


@pytest.mark.parametrize("issue", ["none", "changed_pid", "cycle", "modal"])
def test_native_ancestor_walk_preserves_pid_cycle_and_nearest_window_checks(monkeypatch, issue):
    class Info:
        __module__ = "pywinauto.uia_element_info"

        def __init__(self, rid, hwnd, parent=None):
            self.runtime_id, self.process_id, self.handle, self.parent = [rid], 20, hwnd, parent
            self.element = NS(CurrentNativeWindowHandle=hwnd)

    top = Info(3, 10)
    middle = Info(2, 11 if issue == "modal" else 0, top)
    if issue == "changed_pid":
        middle.process_id = 21
    if issue == "cycle":
        middle.parent = middle
    wrapper = NS(element_info=Info(1, 0, middle), parent=lambda: pytest.fail("wrapped a native parent"))
    monkeypatch.setattr(reader, "_native_root_handle", lambda hwnd: hwnd)
    assert reader._top_window_handle(wrapper) == {"none": 10, "modal": 11}.get(issue)
