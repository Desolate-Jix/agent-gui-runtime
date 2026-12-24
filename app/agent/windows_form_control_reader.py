"""串行所有者上的只读表单状态观察；不执行 UIA 或原生输入动作。"""
from __future__ import annotations

import unicodedata
import math
import time
from dataclasses import dataclass
from pathlib import PureWindowsPath
from app.operation.screen_reading.uia_graph import CanonicalUIAGraph, UIAGraphError
from app.operation.screen_reading.uia_provider import HARD_UIA_MAX_CONTROLS
from app.operation.recognition.form_label_binding import bind_form_label

from .native_identity import WindowsNativeIdentityReader, validate_native_identity_fact
from .windows_text_field_reader import (
    _bound_rect, _explicit_true_call, _rect_valid, _relative_rect, _top_window_handle,
)


_CONTROL_TYPES = frozenset({
    "Button", "Calendar", "CheckBox", "ComboBox", "Edit", "Hyperlink", "Image", "ListItem",
    "List", "Menu", "MenuBar", "MenuItem", "ProgressBar", "RadioButton", "ScrollBar", "Slider",
    "Spinner", "StatusBar", "Tab", "TabItem", "Text", "ToolBar", "ToolTip", "Tree", "TreeItem",
    "Custom", "Group", "Thumb", "DataGrid", "DataItem", "Document", "SplitButton", "Window",
    "Pane", "Header", "HeaderItem", "Table", "TitleBar", "Separator", "SemanticZoom", "AppBar", "Other",
})
_readiness_clock = time.monotonic
_readiness_wait = time.sleep
# 名称消歧与正式页面采集使用同一有限预算，仍必须遍历完整树才允许输入。
MAX_FORM_SCAN_EDGES = HARD_UIA_MAX_CONTROLS


def _safe_diagnostics(value, *, include_option=True, include_readiness=True):
    """只保留树结构计数与目标整数身份，绝不传播供应方名称、值或异常。"""
    if not isinstance(value, dict):
        return {}
    result = {}
    if value.get("scope") in {"window_control_view", "window_finite_children"}:
        result["scope"] = value["scope"]
    for key in ("window_handle", "process_id"):
        if type(value.get(key)) is int and value[key] > 0:
            result[key] = value[key]
    for key in ("node_count", "document_count", "match_count", "edge_count", "alias_count", "cycle_count",
                "viewport_excluded_count"):
        if type(value.get(key)) is int and 0 <= value[key] <= MAX_FORM_SCAN_EDGES:
            result[key] = value[key]
    if type(value.get("duplicate_count")) is int and 0 <= value["duplicate_count"] <= 2 * MAX_FORM_SCAN_EDGES:
        result["duplicate_count"] = value["duplicate_count"]
    counts = value.get("control_type_counts")
    if isinstance(counts, dict):
        result["control_type_counts"] = {key: count for key, count in counts.items()
            if key in _CONTROL_TYPES and type(count) is int and 0 <= count <= MAX_FORM_SCAN_EDGES}
    for key in ("scan_started", "scan_complete", "graph_scan_complete", "provider_tree_valid"):
        if type(value.get(key)) is bool:
            result[key] = value[key]
    if value.get("viewport_source") in {"native_owned_popup", "bound_window"}:
        result["viewport_source"] = value["viewport_source"]
    if include_option and isinstance(value.get("option_scan"), dict):
        result["option_scan"] = _safe_diagnostics(value["option_scan"], include_option=False, include_readiness=False)
    for key in ("elapsed_ms", "initial_scan_ms", "budget_elapsed_ms"):
        elapsed = value.get(key)
        if type(elapsed) in (int, float) and math.isfinite(elapsed) and elapsed >= 0:
            result[key] = elapsed
    ready = value.get("readiness")
    if include_readiness and isinstance(ready, dict):
        clean = _safe_diagnostics(ready, include_option=False, include_readiness=False)
        if ready.get("termination") in {"sampling", "ready", "target_missing", "ambiguous",
                "budget_exhausted", "identity_changed", "provider_failure"}:
            clean["termination"] = ready["termination"]
        if type(ready.get("samples")) is list:
            clean["samples"] = [_safe_diagnostics(sample, include_option=False, include_readiness=False)
                                for sample in ready["samples"][:16] if isinstance(sample, dict)]
        result["readiness"] = clean
    return result


class FormControlReadError(ValueError):
    """只暴露稳定原因码，避免供应方异常泄漏本地内容。"""

    def __init__(self, reason_code, *, diagnostics=None):
        if (not isinstance(reason_code, str) or len(reason_code) > 96
                or not reason_code.replace("_", "").isalnum()):
            reason_code = "form_control_unavailable"
        self.reason_code = reason_code
        self.diagnostics = _safe_diagnostics(diagnostics)
        super().__init__(reason_code)

    def to_reference(self):
        result = {"reason_code": self.reason_code}
        if self.diagnostics:
            result["diagnostics"] = _safe_diagnostics(self.diagnostics)
        return result


def read_form_control(coordinator, target, label, kind, *, expected_runtime_id=None, observe_disabled=False):
    """普通调用者入口；COM 创建、读取及身份复验均在同一所有者线程。"""
    diagnostics = None
    try:
        if (not isinstance(target, dict)
                or any(type(target.get(key)) is not int or target[key] <= 0
                       for key in ("handle", "process_id"))
                or not isinstance(label, str) or not _name(label) or len(label) > 1024
                or kind not in ("dropdown", "checkbox", "radio")):
            raise FormControlReadError("form_control_request_invalid")
        expected = None if expected_runtime_id is None else _runtime_id(expected_runtime_id)
        handle, pid, normalized = target["handle"], target["process_id"], _name(label)
        diagnostics = {"scope": "window_finite_children", "window_handle": handle, "process_id": pid,
            "node_count": 0, "control_type_counts": {}, "document_count": 0, "match_count": 0,
            "scan_started": False, "scan_complete": False}
        return coordinator._owner.call(
            lambda: _read_on_owner(coordinator, handle, pid, normalized, kind, expected, diagnostics,
                                   observe_disabled=observe_disabled is True))
    except FormControlReadError as error:
        if diagnostics is not None:
            reason = error.reason_code
            if "readiness" in diagnostics:
                terminal = ("identity_changed" if any(token in reason for token in ("identity", "window", "runtime_id"))
                    else "ambiguous" if reason == "form_control_ambiguous"
                    else "target_missing" if reason == "form_control_not_found"
                    else "budget_exhausted" if reason == "form_control_not_ready" else "provider_failure")
                _finish_readiness(diagnostics, terminal)
            error.diagnostics = _safe_diagnostics(diagnostics)
        raise
    except Exception:
        if diagnostics is not None:
            _finish_readiness(diagnostics, "provider_failure")
        raise FormControlReadError("form_control_provider_unavailable", diagnostics=diagnostics) from None


def _uia_factory():
    from pywinauto import Desktop
    from pywinauto.uia_defines import IUIA
    from pywinauto.uia_element_info import UIAElementInfo
    from pywinauto.controls.uiawrapper import UIAWrapper

    return Desktop(backend="uia"), IUIA().iuia.ControlViewWalker, lambda raw: UIAWrapper(UIAElementInfo(raw))


def _name(value):
    return " ".join(unicodedata.normalize("NFC", value).split())


def _runtime_id(value):
    if (type(value) not in (list, tuple) or not 1 <= len(value) <= 64
            or any(type(item) is not int for item in value)):
        raise FormControlReadError("form_control_runtime_id_unavailable")
    return tuple(value)


def _window_snapshot(windows, native, handle, pid):
    bound = windows.get_bound_window()
    if (bound is None or getattr(bound, "handle", None) != handle
            or getattr(bound, "process_id", None) != pid):
        raise FormControlReadError("form_control_window_mismatch")
    rect = _bound_rect(getattr(bound, "rect", None))
    identity = validate_native_identity_fact(native.read_identity(handle),
        target_window_handle=handle, expected_process_id=pid)
    if not _rect_valid(rect) or identity is None:
        raise FormControlReadError("form_control_window_unavailable")
    return identity, rect


def _control_name(info):
    # UIAElementInfo.name converts a failed CurrentName read to "". A missing
    # duplicate may otherwise turn an ambiguous label into a unique match.
    if type(info).__module__ != "pywinauto.uia_element_info":
        return info.name
    try:
        name = info.element.CurrentName
    except Exception:
        raise FormControlReadError("form_control_provider_unavailable") from None
    if name is None:
        return ""
    if not isinstance(name, str):
        raise FormControlReadError("form_control_label_unavailable")
    return name


def _control_type(info):
    # Keep pywinauto's numeric ID mapping. It returns None on a COM failure.
    kind = info.control_type
    if type(info).__module__ == "pywinauto.uia_element_info" and not kind:
        raise FormControlReadError("form_control_provider_unavailable")
    return kind


def _uia_visible(info):
    try:
        offscreen = info.element.CurrentIsOffscreen
    except Exception:
        raise FormControlReadError("form_control_provider_unavailable") from None
    if type(offscreen) not in (bool, int) or offscreen not in (0, 1):
        raise FormControlReadError("form_control_provider_unavailable")
    return not offscreen


def _control_visible(node):
    # Neither UIAElementInfo.visible nor _explicit_true_call distinguishes a
    # failed read from an offscreen control. An incomplete scan must stop.
    if type(node.element_info).__module__ == "pywinauto.uia_element_info":
        return _uia_visible(node.element_info)
    return _explicit_true_call(node, "is_visible")


class _FormNode:
    """One live element in a bounded scan. Defer expensive control-specific pattern setup."""

    __slots__ = ("element_info", "backend", "_wrapper")

    def __init__(self, info, backend):
        self.element_info = info
        self.backend = backend
        self._wrapper = None

    def is_visible(self):
        if type(self.element_info).__module__ == "pywinauto.uia_element_info":
            return _uia_visible(self.element_info)
        return self.element_info.visible

    def __getattr__(self, name):
        if self._wrapper is None:
            self._wrapper = self.backend.generic_wrapper_class(self.element_info)
        return getattr(self._wrapper, name)


def _finite_children(root):
    # 复用主识别的有限数组入口，不通过兄弟游标补采或回退。
    from app.operation.screen_reading.uia_provider import _finite_uia_children
    if type(root.element_info).__module__ != "pywinauto.uia_element_info":
        return _finite_uia_children(root)
    return _finite_uia_children(root, wrap_info=lambda info: _FormNode(info, root.backend))


def _same_element(left, right):
    return _same_raw_element(left.element_info.element, right.element_info.element)


def _same_raw_element(left, right):
    from pywinauto.uia_defines import IUIA
    return IUIA().iuia.CompareElements(left, right)


def _tree_properties(node):
    info = node.element_info
    element = info.element
    pid = info.process_id
    if type(pid) is not int or pid <= 0 or element.CurrentProcessId != pid:
        raise FormControlReadError("form_control_tree_identity_unavailable")
    # UIAutomationClient defines HWND as c_void_p. A confirmed NULL is None;
    # do not confuse an unavailable property or failed COM call with that value.
    hwnd = (element.CurrentNativeWindowHandle if type(info).__module__ == "pywinauto.uia_element_info"
            else getattr(element, "CurrentNativeWindowHandle", None))
    return (_runtime_id(info.runtime_id), pid, _control_type(info),
            getattr(element, "CurrentFrameworkId", None), hwnd)


def _tree_identity(node):
    return (*_tree_properties(node), _top_window_handle(node))


def _tree_parent(node, walker, wrap):
    return _parent_id(walker.GetParentElement(node.element_info.element), wrap)


def _parent_id(parent, wrap):
    if not parent:
        return None
    # UIAElementInfo.runtime_id 直接读此 API。无需构造与父边核验无关的控件类。
    read = getattr(parent, "GetRuntimeId", None)
    return _runtime_id(read() if callable(read) else wrap(parent).element_info.runtime_id)


@dataclass
class _ScanNode:
    """本轮有限遍历中的父边证据，不能代替最终命中和派发前的实时复核。"""
    node: object
    identity: tuple
    parent_id: tuple | None
    native_hwnd: int | None
    distance: int = 0
    used_by_child: bool = False


def _check_virtual_parent(raw, parent_id, parent, pid):
    from .windows_text_field_reader import _native_root_handle

    if not raw or parent_id != parent.identity[0]:
        raise FormControlReadError("form_control_tree_scope_changed")
    same = _same_raw_element(raw, parent.node.element_info.element)
    if type(same) not in (bool, int) or same != 1:
        raise FormControlReadError("form_control_tree_runtime_id_conflict")
    if (parent.identity[1] != pid or raw.CurrentProcessId != pid
            or raw.CurrentNativeWindowHandle != parent.identity[4]
            or _native_root_handle(parent.native_hwnd) != parent.identity[-1]):
        raise FormControlReadError("form_control_tree_identity_changed")


def _scan_node(node, walker, wrap, observed, parent=None):
    props = _tree_properties(node)
    rid, pid, _, _, hwnd = props
    # 只对与 _top_window_handle 相同的 ControlView 父链复用本帧祖先。
    # 重复 RID、原生节点、虚拟子树起点和未知适配器均独立查找原生根。
    uia = type(node.element_info).__module__ == "pywinauto.uia_element_info"
    if (uia and (hwnd is None or type(hwnd) is int and hwnd == 0) and rid not in observed
            and parent is not None and parent.native_hwnd is not None):
        if parent.distance >= 31:  # 与逐节点遍历一致，含原生祖先至多 32 层。
            raise FormControlReadError("form_control_tree_scope_changed")
        raw = walker.GetParentElement(node.element_info.element)
        parent_id = _parent_id(raw, wrap)
        _check_virtual_parent(raw, parent_id, parent, pid)
        if node.element_info.element.CurrentNativeWindowHandle != hwnd or node.element_info.process_id != pid:
            raise FormControlReadError("form_control_tree_identity_changed")
        parent.used_by_child = True
        return _ScanNode(node, (*props, parent.identity[-1]), parent_id,
                         parent.native_hwnd, parent.distance + 1)
    native = hwnd if uia and type(hwnd) is int and hwnd > 0 else None
    return _ScanNode(node, (*props, _top_window_handle(node)), _tree_parent(node, walker, wrap), native)


def _close_scan_node(entry, parent, walker, wrap):
    # 在使用过此父链的子树结束时再次核对现场。期间发生改挂、进程切换、
    # 原生根变化或供应方失效，均不能发布完整扫描。
    if not entry.used_by_child:
        return
    if _tree_properties(entry.node) != entry.identity[:-1]:
        raise FormControlReadError("form_control_tree_identity_changed")
    raw = walker.GetParentElement(entry.node.element_info.element)
    parent_id = _parent_id(raw, wrap)
    if parent_id != entry.parent_id:
        raise FormControlReadError("form_control_tree_identity_changed")
    if entry.distance:
        _check_virtual_parent(raw, parent_id, parent, entry.identity[1])
    elif _top_window_handle(entry.node) != entry.identity[-1]:
        raise FormControlReadError("form_control_tree_identity_changed")


def _descendants(root, walker, wrap, *, limit, diagnostics=None):
    # FindAll 的子数组按索引推进；Chromium 归一化子树的父边用 ControlView 校验。
    diagnostic = {} if diagnostics is None else diagnostics
    diagnostic.update(graph_scan_complete=False, provider_tree_valid=True, edge_count=0,
                      alias_count=0, cycle_count=0)
    root_identity = _tree_identity(root)
    scope_handle, scope_pid = root_identity[-1], root_identity[1]
    owned_scopes = {}
    observed_facts = {}

    def scoped_identity(entry):
        fact = entry.identity
        if observed_facts.setdefault(fact[0], fact) != fact:
            raise FormControlReadError("form_control_tree_identity_changed")
        if fact[-1] != scope_handle:
            # 原生菜单仍有独立 GA_ROOT；仅凭稳定的同进程 owner 链纳入当前读取范围。
            matches = [item for item in _native_owned_popups(scope_handle, scope_pid)
                if item.get("handle") == fact[-1] and item.get("process_id") == scope_pid
                and item.get("root_owner_handle") == scope_handle
                and type(item.get("owner_handle")) is int and item["owner_handle"] > 0]
            if len(matches) != 1:
                raise FormControlReadError("form_control_tree_scope_changed")
            previous = owned_scopes.setdefault(fact[-1], matches[0])
            if previous != matches[0]:
                raise FormControlReadError("form_control_popup_changed")
        # 原始顶层身份保留在元组内，不能用 owner 覆盖原生窗口事实。
        return (*fact, scope_handle)

    first = _scan_node(root, walker, wrap, observed_facts)
    if first.identity != root_identity:
        raise FormControlReadError("form_control_tree_identity_changed")
    try:
        graph = CanonicalUIAGraph(first, identity=scoped_identity,
            parent=lambda entry: entry.parent_id, compare=lambda a, b: _same_element(a.node, b.node))
    except UIAGraphError as error:
        raise FormControlReadError("form_control_" + error.reason) from None
    frames = [(iter(_finite_children(root)), 1, first)]
    while frames:
        children, depth, expected_parent = frames[-1]
        try:
            node = next(children)
        except StopIteration:
            frames.pop()
            _close_scan_node(expected_parent, frames[-1][2] if frames else None, walker, wrap)
            continue
        if diagnostic["edge_count"] >= limit:
            raise FormControlReadError("form_control_scan_limit")
        diagnostic["edge_count"] += 1
        try:
            entry = _scan_node(node, walker, wrap, observed_facts, expected_parent)
            alias = graph.visit(entry, expected_parent=expected_parent.identity[0],
                                path={frame[2].identity[0] for frame in frames})
        except UIAGraphError as error:
            raise FormControlReadError("form_control_" + error.reason) from None
        finally:
            diagnostic.update(provider_tree_valid=graph.provider_tree_valid,
                alias_count=graph.alias_count, cycle_count=graph.cycle_count)
        if alias:
            # 已证明为同一节点；其邻接数组只读一次，当前有限数组余项仍须全部访问。
            continue
        if depth > 64:
            raise FormControlReadError("form_control_scan_limit")
        if _runtime_id(node.element_info.runtime_id) != entry.identity[0]:
            raise FormControlReadError("form_control_tree_identity_changed")
        yield node
        frames.append((iter(_finite_children(node)), depth + 1, entry))
    if owned_scopes:
        current = _native_owned_popups(scope_handle, scope_pid)
        if any(sum(item == expected for item in current) != 1 for expected in owned_scopes.values()):
            raise FormControlReadError("form_control_popup_changed")
    diagnostic["graph_scan_complete"] = True


def _describe(node, handle, pid, window, *, allow_outside_window=False, observe_disabled=False):
    info = node.element_info
    element = info.element
    if (_top_window_handle(node) != handle or info.process_id != pid
            or getattr(element, "CurrentProcessId", None) != pid):
        raise FormControlReadError("form_control_window_mismatch")
    if not _control_visible(node):
        raise FormControlReadError("form_control_unavailable")
    enabled = node.is_enabled()
    if type(enabled) not in (bool, int) or enabled not in (0, 1) or (not enabled and not observe_disabled):
        raise FormControlReadError("form_control_unavailable")
    password = getattr(element, "CurrentIsPassword", None)
    if type(password) not in (bool, int) or password != 0:
        raise FormControlReadError("form_control_password_protected")
    bbox = _relative_rect(info.rectangle, window)
    if bbox is None and allow_outside_window:
        # 展开选项先验证原始几何，完整扫描后再按已证明的弹窗视口筛选；不裁剪猜点。
        screen = _bound_rect(info.rectangle)
        if _rect_valid(screen):
            bbox = (screen[0] - window[0], screen[1] - window[1], screen[2], screen[3])
    if bbox is None:
        raise FormControlReadError("form_control_geometry_unavailable")
    name = _control_name(info)
    if name is not None and not isinstance(name, str):
        raise FormControlReadError("form_control_label_unavailable")
    return {"runtime_id": list(_runtime_id(info.runtime_id)), "enabled": bool(enabled),
            "bbox": dict(zip(("x", "y", "w", "h"), bbox)),
            "label": _name(name or ""), "control_type": _control_type(info)}


def _pattern_property(node, pattern, property_name):
    try:
        return getattr(getattr(node, pattern), property_name)
    except Exception:
        # 不支持或失效的只读模式表示未知，不据此推断空值或未选中。
        return None


def _checked(node, kind):
    value = (_pattern_property(node, "iface_toggle", "CurrentToggleState") if kind == "checkbox"
             else _pattern_property(node, "iface_selection_item", "CurrentIsSelected"))
    return bool(value) if type(value) in (bool, int) and value in (0, 1) else None


def _aria_expanded(node):
    # Chromium 自定义组合框可能仅以 ARIA 暴露展开状态，不能把 LeafNode 猜成收起。
    try:
        element = node.element_info.element
        role, properties = element.CurrentAriaRole, element.CurrentAriaProperties
    except Exception:
        return None
    if (_control_type(node.element_info) != "ComboBox" or role != "combobox"
            or not isinstance(properties, str) or len(properties) > 8192 or "\\" in properties):
        return None
    values = []
    for token in properties.split(";"):
        key, separator, value = token.partition("=")
        if key.strip() == "expanded":
            if not separator:
                return None
            values.append(value.strip())
    return values[0] == "true" if len(values) == 1 and values[0] in {"true", "false"} else None


def _expansion_state(node):
    # 原生模式优先；两种明确状态矛盾时拒绝，保留部分展开等原生状态的未知语义。
    value = _pattern_property(node, "iface_expand_collapse", "CurrentExpandCollapseState")
    aria = _aria_expanded(node)
    if type(value) is int and value in (0, 1):
        native = bool(value)
        if aria is not None and aria is not native:
            raise FormControlReadError("form_control_expansion_conflict")
        return native, "uia_expand_collapse"
    if (value is None or type(value) is int and value == 3) and aria is not None:
        return aria, "uia_aria_expanded"
    return None, "unavailable"


def _native_owned_popups(handle, pid):
    """一次枚举当前 owned 顶层窗；只读身份和几何，不读取标题或按点击命中授权。"""
    try:
        import win32gui
        import win32process
        results = []

        def snapshot(hwnd):
            return {"handle": hwnd, "process_id": win32process.GetWindowThreadProcessId(hwnd)[1],
                "owner_handle": int(win32gui.GetWindow(hwnd, 4) or 0),
                "root_owner_handle": int(win32gui.GetAncestor(hwnd, 3) or 0),
                "class_name": win32gui.GetClassName(hwnd), "rect": list(win32gui.GetWindowRect(hwnd))}

        def collect(hwnd, _):
            if (hwnd == handle or not win32gui.IsWindowVisible(hwnd)
                    or win32gui.GetAncestor(hwnd, 3) != handle
                    or win32process.GetWindowThreadProcessId(hwnd)[1] != pid):
                return
            if len(results) >= 64:
                raise FormControlReadError("form_control_popup_scan_limit")
            before = snapshot(hwnd)
            if not win32gui.IsWindow(hwnd) or not win32gui.IsWindowVisible(hwnd) or before != snapshot(hwnd):
                raise FormControlReadError("form_control_popup_changed")
            results.append(before)

        win32gui.EnumWindows(collect, None)
        return results
    except FormControlReadError:
        raise
    except Exception:
        raise FormControlReadError("form_control_popup_unavailable") from None


def _associate_option_popups(options, *, handle, pid, window, identity, diagnostics=None):
    popups = _native_owned_popups(handle, pid)
    for popup in popups:
        rect = popup.get("rect")
        if (any(type(popup.get(key)) is not int or popup[key] <= 0
                for key in ("handle", "process_id", "owner_handle", "root_owner_handle"))
                or popup["handle"] == handle or popup["process_id"] != pid or popup["root_owner_handle"] != handle
                or not isinstance(popup.get("class_name"), str) or not popup["class_name"]
                or type(rect) is not list or len(rect) != 4 or any(type(value) is not int for value in rect)
                or rect[2] <= rect[0] or rect[3] <= rect[1]):
            raise FormControlReadError("form_control_popup_unavailable")
    def contains(outer, inner):
        return (outer[0] <= inner[0] and outer[1] <= inner[1]
                and inner[2] <= outer[2] and inner[3] <= outer[3])

    screens = []
    for option in options:
        box = option["bbox"]
        left, top = window[0] + box["x"], window[1] + box["y"]
        screens.append((left, top, left + box["w"], top + box["h"]))
    # 只有包含本组合框已验证选项的唯一 owned 窗才是视口，不借用无关兄弟弹窗。
    matches = [popup for popup in popups if any(contains(popup["rect"], screen) for screen in screens)]
    if len(matches) > 1:
        raise FormControlReadError("form_control_popup_ambiguous")
    popup = matches[0] if matches else None
    viewport = (window[0], window[1], window[0] + window[2], window[1] + window[3])
    if diagnostics is not None:
        diagnostics.update(viewport_source="native_owned_popup" if popup else "bound_window",
                           viewport_excluded_count=0)
    associated = []
    for option, screen in zip(options, screens):
        if popup and (not contains(popup["rect"], screen) or not contains(viewport, screen)):
            if diagnostics is not None:
                diagnostics["viewport_excluded_count"] += 1
            continue
        if not contains(viewport, screen):
            raise FormControlReadError("form_control_geometry_unavailable")
        item = dict(option)
        if popup:
            created = identity.get("process_create_time")
            if type(created) not in (int, float) or not math.isfinite(created) or created <= 0:
                raise FormControlReadError("form_control_popup_unavailable")
            # 这是当前原生 owner 与选项几何的关联，不声称 popup 有该选项的 UIA 子树。
            item["native_popup"] = {**popup, "contract_version": "form_option_native_popup_v1",
                "association": "native_owner_and_geometry", "bound_process_create_time": created,
                "coordinate_space": "screen_pixels", "rect_format": "ltrb"}
        associated.append(item)
    return associated


def _external_controller_list(node, root, walker, wrap, handle, pid):
    # 只接受控制器明确指向、且位于同一完整窗口树中的唯一 List。
    relation = getattr(node.element_info.element, "CurrentControllerFor", None)
    if relation is None or relation.Length == 0:
        return None
    if type(relation.Length) is not int or relation.Length != 1:
        raise FormControlReadError("form_control_external_list_ambiguous")
    declared = wrap(relation.GetElement(0))
    info = declared.element_info
    if (_control_type(info) != "List" or info.process_id != pid
            or getattr(info.element, "CurrentProcessId", None) != pid
            or _top_window_handle(declared) != handle):
        raise FormControlReadError("form_control_external_list_unavailable")
    rid = _runtime_id(info.runtime_id)
    matches = [item for item in _descendants(root, walker, wrap, limit=MAX_FORM_SCAN_EDGES)
        if _runtime_id(item.element_info.runtime_id) == rid]
    if len(matches) != 1 or not _same_element(matches[0], declared):
        raise FormControlReadError("form_control_external_list_unavailable")
    return matches[0]


def _dropdown(node, walker, wrap, handle, pid, window, diagnostics=None, *, expanded=None, root=None,
              observe_disabled=False):
    options = []
    option_diagnostics = {}
    if diagnostics is not None:
        diagnostics["option_scan"] = option_diagnostics
    internal = list(_descendants(node, walker, wrap, limit=128, diagnostics=option_diagnostics))
    external = False
    if expanded is True and not any(_control_type(item.element_info) == "ListItem" for item in internal) and root is not None:
        listbox = _external_controller_list(node, root, walker, wrap, handle, pid)
        if listbox is not None:
            internal = list(_descendants(listbox, walker, wrap, limit=128, diagnostics=option_diagnostics))
            external = True
    for item in internal:
        if _control_type(item.element_info) != "ListItem":
            continue
        if not _control_visible(item):
            continue
        if not observe_disabled and not _explicit_true_call(item, "is_enabled"):
            continue
        before = _describe(item, handle, pid, window, allow_outside_window=expanded is True,
                           observe_disabled=observe_disabled)
        selected = _checked(item, "radio")
        if before != _describe(item, handle, pid, window, allow_outside_window=expanded is True,
                               observe_disabled=observe_disabled):
            raise FormControlReadError("form_control_identity_changed")
        if external:
            box = before["bbox"]
            if (box["x"] < 0 or box["y"] < 0 or box["x"] + box["w"] > window[2]
                    or box["y"] + box["h"] > window[3]):
                option_diagnostics["viewport_excluded_count"] = option_diagnostics.get("viewport_excluded_count", 0) + 1
                continue
        option = {key: before[key] for key in ("label", "bbox", "runtime_id")}
        if observe_disabled:
            option["enabled"] = before["enabled"]
        options.append({**option, "selected": selected})
    value = _pattern_property(node, "iface_value", "CurrentValue")
    if not isinstance(value, str):
        value = None
        try:
            selection = node.iface_selection.GetCurrentSelection()
            if selection.Length == 1:
                selected = wrap(selection.GetElement(0))
                # 只使用已在本组合框子树验证过的项，绝不读取外部选择项内容。
                rid = list(_runtime_id(selected.element_info.runtime_id))
                owned = [option for option in options if option["runtime_id"] == rid]
                if len(owned) == 1:
                    value = owned[0]["label"]
        except Exception:
            value = None
    return value, options


def _outside_bound_window(node, window):
    # 仅排除已证明完全在窗口外的候选；部分相交或未知几何仍参与重名拒绝。
    if (type(window) not in (tuple, list) or len(window) != 4
            or any(type(value) is not int for value in window) or window[2] <= 0 or window[3] <= 0):
        return False
    try:
        rect = node.element_info.rectangle
        edges = (rect.left, rect.top, rect.right, rect.bottom)
    except Exception:
        # 供应方几何读取失败不构成排除证据，保留候选及后续门禁。
        return False
    if any(type(value) is not int for value in edges):
        return False
    left, top, right, bottom = edges
    if right <= left or bottom <= top:
        return False
    x, y, width, height = window
    return right <= x or bottom <= y or left >= x + width or top >= y + height


def _scan_controls(root, walker, wrap, label, control_type, diagnostics, window, *, normalize_name=_name,
                   include_aliases=False, scan_nodes=None):
    matches = []
    # 只在本次所有者回调内复用已核验的遍历顺序。COM 对象不得跨帧或线程缓存。
    nodes = [] if scan_nodes is None else scan_nodes
    diagnostics.update(scan_started=True, scan_complete=False, node_count=0,
                       document_count=0, match_count=0, control_type_counts={})
    for node in _descendants(root, walker, wrap, limit=MAX_FORM_SCAN_EDGES, diagnostics=diagnostics):
        nodes.append(node)
        info = node.element_info
        actual_type = _control_type(info)
        diagnostic_type = actual_type if actual_type in _CONTROL_TYPES else "Other"
        diagnostics["node_count"] += 1
        counts = diagnostics["control_type_counts"]
        counts[diagnostic_type] = counts.get(diagnostic_type, 0) + 1
        diagnostics["document_count"] += int(diagnostic_type == "Document")
        name = _control_name(info) if actual_type == control_type else None
        if isinstance(name, str) and normalize_name(name) == label:
            if _outside_bound_window(node, window):
                continue
            matches.append(node)
            diagnostics["match_count"] += 1
    # 完整遍历仍检查迟到重名和树身份；只有无直接名称时才构建几何标签索引。
    if matches and not include_aliases:
        diagnostics["scan_complete"] = True
        return matches
    candidates, snapshot = [], []
    for node in nodes:
        info = node.element_info
        actual_type = _control_type(info)
        if actual_type in {"Text", "Edit", "ComboBox", "CheckBox", "RadioButton"}:
            visible = _control_visible(node)
            box = _relative_rect(info.rectangle, window) if visible else None
            if box is not None:
                labeled_by = None
                if actual_type != "Text":
                    try:
                        raw = getattr(info.element, "CurrentLabeledBy", None)
                        if raw is not None:
                            labeled_by = _runtime_id(wrap(raw).element_info.runtime_id)
                    except Exception:
                        labeled_by = None
                rid = _runtime_id(info.runtime_id)
                snapshot.append({"runtime_id": rid, "name": normalize_name(_control_name(info)), "control_type": actual_type,
                    "bbox": box, "parent_id": _tree_parent(node, walker, wrap),
                    "labeled_by": labeled_by, "visible": True})
                if actual_type == control_type:
                    candidates.append(node)
    if not matches or include_aliases:
        rid = bind_form_label(label, control_type, snapshot)
        existing = {_runtime_id(node.element_info.runtime_id) for node in matches}
        matches.extend(node for node in candidates if _runtime_id(node.element_info.runtime_id) == rid
                       and rid not in existing)
        diagnostics["match_count"] = len(matches)
    diagnostics["scan_complete"] = True
    return matches


def _finish_readiness(diagnostics, termination):
    if "readiness" in diagnostics:
        now = _readiness_clock()
        diagnostics["readiness"].update(termination=termination,
            elapsed_ms=round(max(0, now - diagnostics["_readiness_started"]) * 1000, 3),
            budget_elapsed_ms=round(max(0, now - diagnostics["_readiness_budget_started"]) * 1000, 3))


def _record_readiness_sample(diagnostics, started):
    sample = _safe_diagnostics(diagnostics, include_option=False, include_readiness=False)
    sample["elapsed_ms"] = round(max(0, _readiness_clock() - started) * 1000, 3)
    diagnostics["readiness"]["samples"].append(sample)


def _find_control(windows, native, handle, pid, label, kind, identity, window, diagnostics, *, allow_readiness):
    started = _readiness_clock()
    budget_started = None
    root_signature = None
    chromium = False
    control_type = {"dropdown": "ComboBox", "checkbox": "CheckBox", "radio": "RadioButton"}[kind]
    for attempt in range(16):
        if attempt:
            if _readiness_clock() - budget_started >= 1.5:
                raise FormControlReadError("form_control_not_ready")
            if (identity, window) != _window_snapshot(windows, native, handle, pid):
                raise FormControlReadError("form_control_window_changed")
        desktop, walker, wrap = _uia_factory()
        root = desktop.window(handle=handle).wrapper_object()
        if _top_window_handle(root) != handle or root.element_info.process_id != pid:
            raise FormControlReadError("form_control_window_mismatch")
        element = root.element_info.element
        signature = (_tree_identity(root), getattr(element, "CurrentClassName", None))
        if root_signature is None:
            root_signature = signature
            chromium = (allow_readiness and PureWindowsPath(identity["executable_path"]).name in {"msedge.exe", "chrome.exe", "chromium.exe"}
                and signature[1] == "Chrome_WidgetWin_1"
                and getattr(element, "CurrentFrameworkId", None) in {"Chrome", "Win32"})
        elif signature != root_signature:
            raise FormControlReadError("form_control_identity_changed")
        try:
            matches = _scan_controls(root, walker, wrap, label, control_type, diagnostics, window)
        except Exception:
            if "readiness" in diagnostics:
                _record_readiness_sample(diagnostics, started)
            raise
        initial_empty_chromium = (chromium and not matches and diagnostics["document_count"] == 0)
        if initial_empty_chromium or "readiness" in diagnostics:
            if "readiness" not in diagnostics:
                # 首次完整空内容观察后才启动就绪预算；初始化与首扫描仍计入总耗时。
                budget_started = _readiness_clock()
                diagnostics["_readiness_started"] = started
                diagnostics["_readiness_budget_started"] = budget_started
                diagnostics["readiness"] = {"samples": [], "termination": "sampling",
                    "initial_scan_ms": round(max(0, budget_started - started) * 1000, 3)}
            _record_readiness_sample(diagnostics, started)
        if len(matches) == 1:
            _finish_readiness(diagnostics, "ready")
            return matches[0], root, walker, wrap
        if (identity, window) != _window_snapshot(windows, native, handle, pid):
            raise FormControlReadError("form_control_window_changed")
        if matches:
            raise FormControlReadError("form_control_ambiguous")
        if not initial_empty_chromium:
            raise FormControlReadError("form_control_not_found")
        remaining = 1.5 - (_readiness_clock() - budget_started)
        if remaining <= 0 or attempt == 15:
            raise FormControlReadError("form_control_not_ready")
        # 仅限制后续采样的启动，不抢占已进行的同步 COM；总次数含首次观察最多 16 次。
        _readiness_wait(min(.1, remaining))
    raise FormControlReadError("form_control_not_ready")


def _read_on_owner(coordinator, handle, pid, label, kind, expected, diagnostics, *, observe_disabled=False):
    windows = coordinator._windows()
    native = WindowsNativeIdentityReader(window_manager=windows)
    identity, window = _window_snapshot(windows, native, handle, pid)
    node, root, walker, wrap = _find_control(windows, native, handle, pid, label, kind, identity, window, diagnostics,
                                     allow_readiness=expected is None)
    before = _describe(node, handle, pid, window, observe_disabled=observe_disabled)
    if expected is not None and tuple(before["runtime_id"]) != expected:
        raise FormControlReadError("form_control_identity_changed")
    value, checked, options = None, None, []
    if kind == "dropdown":
        expanded, expansion_source = _expansion_state(node)
        value, options = _dropdown(node, walker, wrap, handle, pid, window, diagnostics, expanded=expanded, root=root,
                                   observe_disabled=observe_disabled)
        if expanded is True and options:
            options = _associate_option_popups(options, handle=handle, pid=pid, window=window, identity=identity,
                diagnostics=diagnostics["option_scan"])
    else:
        checked = _checked(node, kind)
    if before != _describe(node, handle, pid, window, observe_disabled=observe_disabled):
        raise FormControlReadError("form_control_identity_changed")
    if (identity, window) != _window_snapshot(windows, native, handle, pid):
        raise FormControlReadError("form_control_window_changed")
    if kind == "dropdown" and _expansion_state(node) != (expanded, expansion_source):
        raise FormControlReadError("form_control_expansion_changed")
    result = {"source": "windows_uia", "runtime_id": before["runtime_id"], "bbox": before["bbox"],
            "window_identity": identity, "window_rect": list(window), "kind": kind,
            "label": label if not before["label"] else before["label"],
            "value": value, "checked": checked, "options": options,
            "state_available": value is not None if kind == "dropdown" else checked is not None}
    if observe_disabled:
        result["enabled"] = before["enabled"]
    if kind == "dropdown":
        result["expanded"] = expanded
        result["expansion_source"] = expansion_source
    if ("readiness" in diagnostics or diagnostics.get("alias_count")
            or diagnostics.get("option_scan", {}).get("alias_count")
            or "viewport_source" in diagnostics.get("option_scan", {})):
        result["diagnostics"] = _safe_diagnostics(diagnostics)
    return result


__all__ = ["FormControlReadError", "read_form_control"]
