"""Count UIA-bound calls on a synthetic ControlView. No desktop or live COM."""
from collections import Counter
from types import SimpleNamespace as NS

import pytest

from app.agent import windows_form_control_reader as forms
from app.agent import windows_text_field_reader as text


class Info:
    # Match UIAElementInfo.parent's real ControlView contract, including a new
    # Info object per parent lookup, rather than using a pre-linked wrapper.
    __module__ = "pywinauto.uia_element_info"

    def __init__(self, raw):
        self.element = raw

    process_id = property(lambda self: self.element.CurrentProcessId)
    handle = property(lambda self: self.element.CurrentNativeWindowHandle)
    runtime_id = property(lambda self: self.element.GetRuntimeId())
    # pywinauto masks COM failures with these defaults.
    def _get(self, key, default):
        try:
            return getattr(self.element, key)
        except RuntimeError:
            return default

    control_type = property(lambda self: self._get("CurrentControlType", None))
    name = property(lambda self: self._get("CurrentName", "") or "")
    visible = property(lambda self: not self._get("CurrentIsOffscreen", True))
    rectangle = property(lambda self: NS(left=10, top=10, right=80, bottom=20))

    @property
    def parent(self):
        raw = Walker.GetParentElement(self.element)
        return Info(raw) if raw else None


class Walker:
    @staticmethod
    def GetParentElement(raw):
        raw.calls["parent"] += 1
        return raw.up


class Control:
    def __init__(self, calls, number, parent=None, *, hwnd=0, pid=20, kind="Group"):
        self.element_info = Info(self)
        self.calls = calls
        self.rid, self.hwnd, self.pid, self.kind = (3, number), hwnd, pid, kind
        self.name, self.up, self.children = "", parent, []
        if parent:
            parent.children.append(self)

    def _read(self, key, value):
        self.calls[key] += 1
        return value

    CurrentProcessId = property(lambda self: self._read("pid", self.pid))
    CurrentNativeWindowHandle = property(lambda self: self._read("hwnd", self.hwnd))
    CurrentControlType = property(lambda self: self._read("kind", self.kind))
    CurrentName = property(lambda self: self._read("name", self.name))
    CurrentIsOffscreen = property(lambda self: self._read("offscreen", False))
    CurrentFrameworkId = property(lambda self: self._read("framework", "Chrome"))

    def GetRuntimeId(self):
        return self._read("rid", self.rid)


@pytest.fixture
def tree(monkeypatch):
    calls = Counter()

    def children(node):
        calls["children"] += 1
        return node.children

    def compare(a, b):
        calls["compare"] += 1
        return a.element_info.element is b.element_info.element

    def native(hwnd):
        calls["native"] += 1
        return {10: 10, 11: 10, 90: 90}.get(hwnd)

    monkeypatch.setattr(forms, "_finite_children", children)
    monkeypatch.setattr(forms, "_same_raw_element", compare)
    monkeypatch.setattr(text, "_native_root_handle", native)
    monkeypatch.setattr(forms, "_native_owned_popups", lambda *a: [])
    return Control(calls, 0, hwnd=10, kind="Window")


def walk(root, limit=4000, diagnostics=None):
    return list(forms._descendants(root, Walker(), lambda raw: raw, limit=limit, diagnostics=diagnostics))


@pytest.mark.parametrize("virtual", [None, 0])
def test_branching_form_provider_calls(tree, virtual):
    for branch in range(3):
        parent = tree
        for depth in range(10):
            parent = Control(tree.calls, branch * 100 + depth + 1, parent, hwnd=virtual)
        for leaf in range(48):
            Control(tree.calls, branch * 100 + leaf + 11, parent, hwnd=virtual, kind="Edit")
    counts = {}
    assert len(walk(tree, diagnostics=counts)) == 174
    assert counts["graph_scan_complete"] and counts["edge_count"] == 174
    assert tree.calls["children"] == 175
    # Same fixture before path reuse: 1,924 ControlView parent calls, 9,454
    # calls including properties, child arrays and GA_ROOT. No timing claims.
    assert tree.calls["parent"] <= 220 and sum(tree.calls.values()) <= 3600
    assert tree.calls["compare"] >= 174
    print("UIA-shaped calls", dict(tree.calls), "total", sum(tree.calls.values()))


def test_visibility_of_late_duplicates_and_aliases_is_unchanged(tree):
    branch = Control(tree.calls, 1, tree)
    first = Control(tree.calls, 2, branch, kind="Edit")
    branch.children.append(first)
    # A redundant ancestor edge with unchanged canonical parent is an alias.
    first.children.append(branch)
    other = Control(tree.calls, 3, branch, kind="Edit")
    first.name = other.name = "Amount"
    diagnostics = {}
    assert forms._scan_controls(tree, Walker(), lambda raw: raw, "Amount", "Edit",
                                diagnostics, (0, 0, 100, 90)) == [first, other]
    assert diagnostics["graph_scan_complete"] and not diagnostics["provider_tree_valid"]
    assert diagnostics["alias_count"] == 2 and diagnostics["cycle_count"] == 1
    assert diagnostics["match_count"] == 2
    with pytest.raises(forms.FormControlReadError, match="form_control_scan_limit"):
        walk(tree, limit=4)


@pytest.mark.parametrize("fault", ["name", "kind", "offscreen", "caption_name", "caption_visible"])
def test_masked_com_failure_does_not_publish_unique_label(tree, fault):
    class Failing(Control):
        def _read(self, key, value):
            if key == {"caption_name": "name", "caption_visible": "offscreen"}.get(fault, fault):
                raise RuntimeError("private provider message")
            return super()._read(key, value)

    first = Control(tree.calls, 1, tree, kind="Edit")
    other = Failing(tree.calls, 2, tree, kind="Text" if fault.startswith("caption") else "Edit")
    first.name = other.name = "Amount"
    diag = {}
    with pytest.raises(forms.FormControlReadError, match="form_control_provider_unavailable") as error:
        forms._scan_controls(tree, Walker(), lambda raw: raw, "Amount", "Edit", diag,
                             (0, 0, 100, 90), include_aliases=True)
    assert not diag["scan_complete"] and "private" not in str(error.value.to_reference())


@pytest.mark.parametrize("offscreen", [False, True, 0, 1])
def test_confirmed_null_name_and_known_visibility_remain_valid(tree, offscreen):
    class Unnamed(Control):
        CurrentIsOffscreen = offscreen
        CurrentName = None

    first = Control(tree.calls, 1, tree, kind="Edit")
    first.name = "Amount"
    other = Unnamed(tree.calls, 2, tree, kind="Edit")
    diag = {}
    assert forms._scan_controls(tree, Walker(), lambda raw: raw, "Amount", "Edit", diag,
                                (0, 0, 100, 90), include_aliases=True) == [first]
    assert diag["scan_complete"]
    assert forms._FormNode(other.element_info, None).is_visible() is (not offscreen)


@pytest.mark.parametrize("offscreen", [None, "false", 2])
def test_unknown_offscreen_flag_cannot_be_used_to_exclude_a_candidate(tree, offscreen):
    class Unknown(Control):
        CurrentIsOffscreen = offscreen

    node = Unknown(tree.calls, 1, tree, kind="Edit")
    with pytest.raises(forms.FormControlReadError, match="form_control_provider_unavailable"):
        forms._control_visible(node)


@pytest.mark.parametrize("fault", ["name", "kind"])
def test_source_order_recheck_does_not_hide_an_unreadable_edit(tree, monkeypatch, fault):
    class Stale(Control):
        def _read(self, key, value):
            if key == fault:
                raise RuntimeError("private provider message")
            return super()._read(key, value)

    source = Control(tree.calls, 1, tree, kind="Edit")
    target = Control(tree.calls, 2, tree, kind="Edit")
    stale = Stale(tree.calls, 3, tree, kind="Edit")
    stale.name = source.name = "First"
    target.name = "Last"

    def scan(root, walker, wrap, label, kind, status, win, *, scan_nodes, **kwargs):
        scan_nodes.extend([source, target, stale])
        status.update(scan_complete=True, provider_tree_valid=True)
        return [target]

    monkeypatch.setattr(forms, "_scan_controls", scan)
    monkeypatch.setattr(forms, "_uia_factory", lambda: (
        NS(window=lambda **kw: NS(wrapper_object=lambda: tree)), Walker(), lambda item: item))
    monkeypatch.setattr(text, "_plain_tab_edit", lambda *_: True)
    trace = {}
    with pytest.raises(forms.FormControlReadError, match="form_control_provider_unavailable"):
        text._preview_adjacent_edit(10, 20, (0, 0, 100, 90), None, source, "First", "Last", trace)
    assert trace == {"stage": "source_order"}


def test_same_runtime_id_cannot_prove_a_control_or_a_parent(tree):
    branch = Control(tree.calls, 1, tree)
    leaf = Control(tree.calls, 2, branch)
    leaf.up = Control(tree.calls, 1)
    with pytest.raises(forms.FormControlReadError, match="form_control_tree_runtime_id_conflict"):
        walk(tree)
    leaf.up = branch
    Control(tree.calls, 2, branch)
    with pytest.raises(forms.FormControlReadError, match="form_control_tree_runtime_id_conflict"):
        walk(tree)


@pytest.mark.parametrize("outcome", [None, 0, 2, "yes"])
def test_unknown_parent_comparison_cannot_authorize_reuse(tree, monkeypatch, outcome):
    Control(tree.calls, 1, tree)
    monkeypatch.setattr(forms, "_same_raw_element", lambda *_: outcome)
    with pytest.raises(forms.FormControlReadError, match="form_control_tree_runtime_id_conflict"):
        walk(tree)


@pytest.mark.parametrize("fault", ["pid", "hwnd", "parent", "parent_pid", "parent_hwnd", "root"])
def test_parent_lookup_race_invalidates_the_branch(tree, monkeypatch, fault):
    branch = Control(tree.calls, 1, tree)
    leaf = Control(tree.calls, 2, branch)
    get_parent = Walker.GetParentElement

    def during_read(node):
        raw = get_parent(node)
        if node is leaf:
            if fault == "pid":
                leaf.pid = 44
            elif fault == "hwnd":
                leaf.hwnd = 90
            elif fault == "parent":
                return tree
            elif fault == "parent_pid":
                branch.pid = 44
            elif fault == "parent_hwnd":
                branch.hwnd = 90
            else:
                monkeypatch.setattr(text, "_native_root_handle", lambda hwnd: 90)
        return raw

    monkeypatch.setattr(Walker, "GetParentElement", staticmethod(during_read))
    diag = {}
    with pytest.raises(forms.FormControlReadError, match="form_control_tree_"):
        walk(tree, diagnostics=diag)
    assert not diag["graph_scan_complete"]


@pytest.mark.parametrize("fault", ["pid", "hwnd", "rid", "type", "cycle", "redirect", "expired"])
def test_grandparent_rechecked_when_branch_closes(tree, monkeypatch, fault):
    ancestor = Control(tree.calls, 1, tree)
    branch = Control(tree.calls, 2, ancestor)
    leaf = Control(tree.calls, 3, branch)
    iterator = forms._descendants(tree, Walker(), lambda item: item, limit=20, diagnostics=(diag := {}))
    assert [next(iterator) for _ in range(3)] == [ancestor, branch, leaf]
    if fault == "pid":
        ancestor.pid = 77
    elif fault == "hwnd":
        ancestor.hwnd = 90
    elif fault == "rid":
        ancestor.rid = (3, 60)
    elif fault == "type":
        ancestor.kind = "ComboBox"
    elif fault == "cycle":
        ancestor.up = branch
    elif fault == "redirect":
        ancestor.up = Control(tree.calls, 0, hwnd=10)
    else:
        ancestor.GetRuntimeId = lambda: None
    with pytest.raises(forms.FormControlReadError):
        list(iterator)
    assert not diag["graph_scan_complete"]


def test_virtual_parent_chain_keeps_32_hop_limit_and_native_boundaries(tree):
    parent = tree
    for number in range(1, 32):
        parent = Control(tree.calls, number, parent)
    assert len(walk(tree)) == 31
    child = Control(tree.calls, 32, parent)
    with pytest.raises(forms.FormControlReadError, match="form_control_tree_scope_changed"):
        walk(tree)
    # A real child HWND starts a fresh native path. Overall depth stays bounded.
    child.hwnd = 11
    for number in range(33, 65):
        child = Control(tree.calls, number, child, hwnd=11 if number == 64 else 0)
    assert len(walk(tree)) == 64
    Control(tree.calls, 65, child)
    with pytest.raises(forms.FormControlReadError, match="form_control_scan_limit"):
        walk(tree)


@pytest.mark.parametrize("fault", ["none", "foreign", "owner_changed", "root_changed"])
def test_virtual_child_stays_with_nearest_native_popup(tree, monkeypatch, fault):
    popup = Control(tree.calls, 1, tree, hwnd=90)
    leaf = Control(tree.calls, 2, popup, pid=77 if fault == "foreign" else 20)
    checks = []

    def owned(hwnd, pid):
        checks.append((hwnd, pid))
        if fault == "root_changed":
            monkeypatch.setattr(text, "_native_root_handle", lambda handle: 10)
        return [{"handle": 90, "process_id": 20, "root_owner_handle": 10,
                 "owner_handle": 12 if fault == "owner_changed" and len(checks) == 3 else 10}]

    monkeypatch.setattr(forms, "_native_owned_popups", owned)
    if fault == "none":
        assert walk(tree) == [popup, leaf]
        assert checks == [(10, 20)] * 3
    else:
        with pytest.raises(forms.FormControlReadError):
            walk(tree)


def test_new_scan_never_uses_previous_parent_evidence(tree):
    branch = Control(tree.calls, 1, tree)
    leaf = Control(tree.calls, 2, branch)
    assert walk(tree) == [branch, leaf]
    leaf.up = tree
    with pytest.raises(forms.FormControlReadError, match="form_control_tree_scope_changed"):
        walk(tree)
    leaf.up = branch
    assert walk(tree) == [branch, leaf]


def test_unavailable_handle_is_not_treated_as_a_verified_null(tree, monkeypatch):
    from test_windows_form_control_reader import IDENTITY, TARGET, rect

    class Expired(Control):
        reads = 0

        @property
        def CurrentNativeWindowHandle(self):
            self.reads += 1
            if self.reads > 1:
                raise RuntimeError("private COM failure")
            return None

    expired = Expired(tree.calls, 1, tree, kind="RadioButton")
    expired.name = "Region"
    manager = NS(get_bound_window=lambda: NS(handle=10, process_id=20, rect=rect()))
    coordinator = NS(_owner=NS(call=lambda fn: fn()), _windows=lambda: manager)
    monkeypatch.setattr(forms, "WindowsNativeIdentityReader", lambda **kw: NS(read_identity=lambda _: IDENTITY))
    monkeypatch.setattr(forms, "_uia_factory", lambda: (
        NS(window=lambda **kw: NS(wrapper_object=lambda: tree)), Walker(), lambda item: item))
    with pytest.raises(forms.FormControlReadError, match="form_control_provider_unavailable") as exc:
        forms.read_form_control(coordinator, TARGET, "Region", "radio")
    assert expired.reads == 2
    assert not exc.value.diagnostics["graph_scan_complete"]
    assert "private" not in str(exc.value.to_reference())
