"""只读 UIA 文本字段快照；不执行聚焦、点击、键盘或剪贴板操作。"""
from __future__ import annotations

import ctypes
import math
import logging
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from time import perf_counter_ns
from hashlib import sha256
from collections.abc import Callable
from typing import Any

from .native_identity import WindowsNativeIdentityReader, validate_native_identity_fact
from .text_field_evidence import TextFieldIdentity, TextFieldSnapshot, TextFieldPatternEvidence

# UI Automation 文档定义的 TextPattern IsReadOnly 属性和端点值。
UIA_IS_READONLY_ATTRIBUTE_ID = 40015
TEXT_ENDPOINT_START = 0
TEXT_ENDPOINT_END = 1
_RESOLVE_CONTROL_TYPES = frozenset({"Edit", "Document", "ComboBox", "Window", "Pane", "Group", "Text",
    "Button", "Hyperlink", "Menu", "MenuBar", "MenuItem", "List", "ListItem", "DataGrid", "DataItem",
    "Custom", "ToolBar", "Tab", "TabItem", "Tree", "TreeItem", "CheckBox", "RadioButton", "other"})


class TextFieldReadError(ValueError):
    """不携带控件文本、COM 消息或其它本地原值的读取失败。"""

    def __init__(self, reason_code: str, *, diagnostic: dict[str, Any] | None = None) -> None:
        code = str(reason_code)
        if not code.replace("_", "").isalnum() or len(code) > 96:
            code = "text_field_unavailable"
        self.reason_code = code
        self.diagnostic = _safe_read_diagnostic(diagnostic)
        super().__init__(code)

    def to_reference(self) -> dict[str, Any]:
        diagnostic = _safe_read_diagnostic(self.diagnostic)
        return {"reason_code": self.reason_code, **({"diagnostic": diagnostic} if diagnostic else {})}


def _safe_read_diagnostic(value):
    """只投影有限枚举和状态，不允许异常原文、字段名称或 COM 对象进入回执。"""
    if not isinstance(value, dict):
        return {}
    enums = {
        "phase": {"resolve_field", "describe_target", "keyboard_focus", "read_text"},
        "check": {"control_type", "visible", "enabled", "element", "password", "value_readonly", "text_readonly",
                  "value_pattern_missing", "text_pattern_missing"},
        "control_type": {"Edit", "Document", "ComboBox", "Group", "Text", "Pane", "other"},
        "attribute_type": {"bool", "int", "other"},
        "attribute_class": {"writable", "readonly", "mixed", "not_supported", "unknown"},
        "deadline_stage": {"before_sample", "after_match", "before_wait", "attempt_limit", "exhausted"},
    }
    result = {key: value[key] for key, allowed in enums.items()
              if type(value.get(key)) is str and value[key] in allowed}
    if type(value.get("read_index")) is int and value["read_index"] in (1, 2):
        result["read_index"] = value["read_index"]
    if type(value.get("attribute_state")) in (bool, int) and value["attribute_state"] in (0, 1):
        result["attribute_state"] = value["attribute_state"]
    if type(value.get("attempt")) is int and 1 <= value["attempt"] <= 11:
        result["attempt"] = value["attempt"]
    if (type(value.get("elapsed_ms")) in (int, float) and math.isfinite(value["elapsed_ms"])
            and value["elapsed_ms"] >= 0):
        result["elapsed_ms"] = value["elapsed_ms"]
    if type(value.get("matched")) is bool:
        result["matched"] = value["matched"]
    for name, limit in (('resolve_visits', 5), ('focus_visits', 8)):
        visits = value.get(name)
        if (type(visits) is list and 1 <= len(visits) <= limit and all(
                type(item) is dict and type(item.get("control_type")) is str
                and item["control_type"] in _RESOLVE_CONTROL_TYPES
                and type(item.get("depth")) is int and item["depth"] == index
                and type(item.get("is_root")) is bool for index, item in enumerate(visits))):
            result[name] = [{key: item[key] for key in ("control_type", "depth", "is_root")} for item in visits]
    provenance = _safe_focus_hit_diagnostic(value.get("hit_provenance"))
    if provenance:
        result["hit_provenance"] = provenance
    focused = _safe_focused_field_diagnostic(value.get("focused_field_identity"))
    if focused:
        result["focused_field_identity"] = focused
    geometry = _safe_geometry_diagnostic(value.get("geometry"))
    if geometry:
        result["geometry"] = geometry
    return result


def _safe_geometry_diagnostic(value):
    """几何拒绝仅保留坐标与有限分支，不保留名称、值或提供者文本。"""
    if type(value) is not dict or value.get("contract_version") != "text_field_geometry_diagnostic.v1":
        return {}
    result = {"contract_version": "text_field_geometry_diagnostic.v1",
        "coordinate_space": "capture_image_pixels", "window_rect_coordinate_space": "screen_pixels",
        "window_rect_format": "xywh", "raw_screen_rect_format": "ltrb",
        "observation_scope": "failure_only_same_rectangle"}
    branch = value.get("failure_branch")
    if type(branch) is str and branch in {"invalid_rect", "outside_window", "point_outside",
            "target_not_contained", "focused_geometry_mismatch"}:
        result["failure_branch"] = branch
    for name, size in (("window_rect", 4), ("click_point", 2), ("target_bbox", 4),
            ("raw_screen_rect", 4), ("normalized_bbox", 4)):
        coordinates = value.get(name)
        if (type(coordinates) in (tuple, list) and len(coordinates) == size
                and all(type(part) is int and -(2 ** 31) <= part < 2 ** 31 for part in coordinates)):
            result[name] = list(coordinates)
    kind = value.get("control_type")
    result["control_type"] = kind if type(kind) is str and kind in _RESOLVE_CONTROL_TYPES else "other"
    return result


def _geometry_failure_diagnostic(raw, window, target, point, kind, focused_binding):
    normalized = None if raw is None else (raw[0] - window[0], raw[1] - window[1],
        raw[2] - raw[0], raw[3] - raw[1])
    branch = ("invalid_rect" if not _rect_valid(normalized) else
        "outside_window" if not _contains_rect((0, 0, window[2], window[3]), normalized) else
        "point_outside" if not _contains_point(normalized, point) else
        "focused_geometry_mismatch" if focused_binding is not None else "target_not_contained")
    return _safe_geometry_diagnostic({"contract_version": "text_field_geometry_diagnostic.v1",
        "failure_branch": branch, "window_rect": window, "click_point": point, "target_bbox": target,
        "raw_screen_rect": raw, "normalized_bbox": normalized, "control_type": kind})


def _safe_focused_field_diagnostic(value):
    """聚焦失败现场只保留有限身份和几何，不接受字段名称、值或异常原文。"""
    if type(value) is not dict or value.get("contract_version") != "text_focused_field_diagnostic.v1":
        return {}
    result = {"contract_version": "text_focused_field_diagnostic.v1",
        "source": "windows_uia.get_focused_element", "coordinate_space": "capture_image_pixels",
        "rect_format": "xywh", "observation_scope": "failure_only_same_wrapper"}
    branch = value.get("failure_branch")
    if type(branch) is str and branch in {"runtime_id", "control_type", "geometry", "point_outside",
            "bbox_unavailable", "window_or_process"}:
        result["failure_branch"] = branch
    point = value.get("point")
    if (type(point) in (tuple, list) and len(point) == 2
            and all(type(part) is int and -(2 ** 31) <= part < 2 ** 31 for part in point)):
        result["point"] = list(point)
    if type(value.get("allow_geometry_rebind")) is bool:
        result["allow_geometry_rebind"] = value["allow_geometry_rebind"]
    for name in ("expected", "actual"):
        item = value.get(name)
        if type(item) is not dict:
            continue
        safe = {}
        runtime_id = item.get("runtime_id")
        if (type(runtime_id) in (tuple, list) and 1 <= len(runtime_id) <= 64
                and all(type(part) is int and -(2 ** 31) <= part < 2 ** 31 for part in runtime_id)):
            safe["runtime_id"] = list(runtime_id)
        if "control_type" in item:
            kind = item["control_type"]
            safe["control_type"] = kind if type(kind) is str and kind in _RESOLVE_CONTROL_TYPES else "other"
        box = item.get("bbox")
        if (type(box) in (tuple, list) and len(box) == 4
                and all(type(part) is int and -(2 ** 31) <= part < 2 ** 31 for part in box)
                and box[2] > 0 and box[3] > 0):
            safe["bbox"] = list(box)
        for key in ("window_handle", "process_id", "native_window_handle", "native_root_handle", "native_root_process_id"):
            number = item.get(key)
            if type(number) is int and (0 if key == "native_window_handle" else 1) <= number < 2 ** 63:
                safe[key] = number
        for key in ("keyboard_focus", "point_inside"):
            if type(item.get(key)) is bool:
                safe[key] = item[key]
        result[name] = safe
    return result


def _safe_focus_hit_diagnostic(value):
    """命中诊断只保留有限身份和几何，不接受名称、值或对象原文。"""
    if type(value) is not dict or value.get("contract_version") != "text_focus_hit_diagnostic.v1":
        return {}
    result = {"contract_version": "text_focus_hit_diagnostic.v1",
        "coordinate_space": "capture_image_pixels", "rect_format": "xywh",
        "window_rect_coordinate_space": "screen_pixels",
        "capture_identity_status": "unavailable_at_focus_probe"}
    for name, size in (("window_rect", 4), ("capture_point", 2), ("screen_point", 2)):
        coordinates = value.get(name)
        if (type(coordinates) in (list, tuple) and len(coordinates) == size
                and all(type(item) is int and -(2 ** 31) <= item < 2 ** 31 for item in coordinates)):
            result[name] = list(coordinates)
    window = result.get("window_rect")
    if window is not None and window[2] > 0 and window[3] > 0:
        result["window_origin"] = {"x": window[0], "y": window[1]}
        result["viewport_size"] = {"width": window[2], "height": window[3]}
    identity = value.get("window_identity")
    if type(identity) is dict:
        safe_identity = {name: identity[name] for name in ("window_handle", "process_id")
            if type(identity.get(name)) is int and 0 < identity[name] < 2 ** 63}
        created = identity.get("process_create_time")
        if type(created) in (int, float) and 0 <= created < 10 ** 12 and math.isfinite(created):
            safe_identity["process_create_time"] = created
        if safe_identity:
            result["window_identity"] = safe_identity
    dpi = value.get("thread_dpi_awareness")
    result["thread_dpi_awareness"] = dpi if type(dpi) is int and dpi in (0, 1, 2) else "unavailable"
    for name, allowed in (("readonly_check", {"value_readonly", "text_readonly"}),
            ("readonly_attribute_class", {"writable", "readonly", "mixed", "not_supported", "unknown"})):
        if type(value.get(name)) is str and value[name] in allowed:
            result[name] = value[name]

    def element(item, depth):
        if type(item) is not dict:
            return None
        safe = {"depth": depth, "control_type": item.get("control_type")
            if type(item.get("control_type")) is str and item["control_type"] in _RESOLVE_CONTROL_TYPES else "other"}
        runtime_id = item.get("runtime_id")
        if (type(runtime_id) in (list, tuple) and 1 <= len(runtime_id) <= 64
                and all(type(part) is int and -(2 ** 31) <= part < 2 ** 31 for part in runtime_id)):
            safe["runtime_id"] = list(runtime_id)
        for name in ("screen_bbox", "capture_bbox"):
            box = item.get(name)
            if (type(box) in (list, tuple) and len(box) == 4
                    and all(type(part) is int and -(2 ** 31) <= part < 2 ** 31 for part in box)
                    and box[2] > 0 and box[3] > 0):
                safe[name] = list(box)
        return safe

    raw = element(value.get("raw_hit"), 0)
    if raw is not None:
        result["raw_hit"] = raw
    ancestors = value.get("ancestors")
    if type(ancestors) is list and len(ancestors) <= 7:
        result["ancestors"] = [safe for depth, item in enumerate(ancestors, 1)
            if (safe := element(item, depth)) is not None]
    return result


def _read_stage_call(phase, read_index, function, *args, **kwargs):
    try:
        return function(*args, **kwargs)
    except TextFieldReadError as error:
        error.diagnostic = _safe_read_diagnostic({**error.diagnostic, "phase": phase, "read_index": read_index})
        raise
    except Exception:
        raise TextFieldReadError("text_field_provider_unavailable",
            diagnostic={"phase": phase, "read_index": read_index}) from None


def _not_writable(check, control_type, attribute=None):
    return TextFieldReadError("text_field_target_not_writable", diagnostic={
        "check": check, "control_type": control_type if control_type in {"Edit", "Document", "ComboBox", "Group", "Text", "Pane"} else "other",
        "attribute_type": "bool" if type(attribute) is bool else "int" if type(attribute) is int else "other",
        "attribute_state": attribute, "attribute_class": _readonly_attribute_class(attribute)})


def _readonly_attribute_class(value: Any) -> str:
    if type(value) in (bool, int) and value in (0, 1):
        return "readonly" if value else "writable"
    try:
        from pywinauto.uia_defines import IUIA
        uia = IUIA().iuia
        if value == uia.ReservedMixedAttributeValue:
            return "mixed"
        if value == uia.ReservedNotSupportedValue:
            return "not_supported"
    except Exception:
        pass
    return "unknown"


def _hit_timeout(stage, attempt, elapsed, matched):
    return TextFieldReadError("text_field_hit_not_ready", diagnostic={"deadline_stage": stage,
        "attempt": attempt + 1, "elapsed_ms": round(elapsed * 1000, 3), "matched": matched})


class WindowsTextFieldReader:
    """将一次屏幕门控的字段读取绑定到当前 Windows UIA 身份。"""

    def __init__(
        self,
        *,
        window_manager: Any,
        native_identity_reader: Any,
        desktop_factory: Callable[..., Any] | None = None,
        clock_ns: Callable[[], int] | None = None,
        read_id_factory: Callable[[], str] | None = None,
        readiness_clock: Callable[[], float] | None = None,
        readiness_wait: Callable[[float], None] | None = None,
    ) -> None:
        self._window_manager = window_manager
        self._native_identity_reader = native_identity_reader
        self._desktop_factory = desktop_factory or _desktop_factory
        self._clock_ns = clock_ns or time.perf_counter_ns
        self._read_id_factory = read_id_factory or (lambda: uuid.uuid4().hex)
        self._readiness_clock = readiness_clock or time.monotonic
        self._readiness_wait = readiness_wait or time.sleep

    def observe_field_hit(
        self, *, target_field_id: str, capture_id: str, target_window_handle: int,
        target_process_id: int, process_create_time: float,
        window_rect: tuple[int, int, int, int], target_bbox: tuple[int, int, int, int],
        click_point: tuple[int, int], expected_runtime_id: tuple[int, ...],
        expected_control_type: str,
    ) -> dict[str, Any]:
        """两次现场命中证明精确字段身份；不读取内容，不证明截图新鲜或授予操作。"""
        try:
            _validate_request(target_field_id, capture_id, target_window_handle, target_process_id,
                              process_create_time, window_rect, target_bbox, click_point)
            expected = _expected_field_identity(expected_runtime_id, expected_control_type)
            if expected is None:
                raise TextFieldReadError("text_field_expected_identity_invalid")
            self._verify_binding(target_window_handle, target_process_id, process_create_time, window_rect)
            desktop = self._desktop_factory(backend="uia")
            x, y = window_rect[0] + click_point[0], window_rect[1] + click_point[1]
            descriptions = []
            for initial in (True, False):
                wrapper = self._bound_field_hit(desktop, x, y, target_window_handle,
                    target_process_id, process_create_time, window_rect, target_bbox,
                    expected, allow_readiness=initial, require_direct_hit=True)
                description = self._describe_target(wrapper, target_window_handle,
                    target_process_id, window_rect, target_bbox, click_point)
                _require_writable_hit_patterns(wrapper, description["control_type"])
                descriptions.append(description)
                self._verify_binding(target_window_handle, target_process_id, process_create_time, window_rect)
            if descriptions[0] != descriptions[1]:
                raise TextFieldReadError("text_field_expected_identity_changed")
            return {
                "contract_version": "windows_field_hit_observation_v1",
                "provider": "windows_uia.from_point", "capture_id": capture_id,
                "target_field_id": target_field_id,
                "target": {"window_handle": target_window_handle, "process_id": target_process_id,
                    "process_create_time": process_create_time, "window_rect": list(window_rect)},
                "runtime_id": list(expected[0]), "control_type": expected[1],
                "bbox": dict(zip(("x", "y", "w", "h"), target_bbox)),
                "point": dict(zip(("x", "y"), click_point)),
                "observed_at_ns": self._clock_ns(), "sample_count": 2,
                "artifact_is_authorization": False, "action_executed": False,
            }
        except TextFieldReadError:
            raise
        except Exception:
            raise TextFieldReadError("text_field_hit_provider_unavailable") from None

    def read_field(
        self,
        *,
        target_field_id: str,
        capture_id: str,
        target_window_handle: int,
        target_process_id: int,
        process_create_time: float,
        window_rect: tuple[int, int, int, int],
        target_bbox: tuple[int, int, int, int],
        click_point: tuple[int, int],
        require_keyboard_focus: bool = False,
        expected_runtime_id: tuple[int, ...] | None = None,
        expected_control_type: str | None = None,
        allow_post_input_geometry_rebind: bool = False,
    ) -> TextFieldSnapshot:
        """公开边界：供应方异常绝不携带本地值或 COM 错误离开读取器。"""
        try:
            return self._read_field_impl(
                target_field_id=target_field_id,
                capture_id=capture_id,
                target_window_handle=target_window_handle,
                target_process_id=target_process_id,
                process_create_time=process_create_time,
                window_rect=window_rect,
                target_bbox=target_bbox,
                click_point=click_point,
                require_keyboard_focus=require_keyboard_focus,
                expected_runtime_id=expected_runtime_id,
                expected_control_type=expected_control_type,
                allow_post_input_geometry_rebind=allow_post_input_geometry_rebind,
            )
        except TextFieldReadError:
            raise
        except Exception:
            raise TextFieldReadError("text_field_provider_unavailable") from None

    def read_focused_at_point(self, *, target_field_id, capture_id, target_window_handle,
                              target_process_id, process_create_time, window_rect, click_point):
        """点击后只读当前焦点字段；原点约束实际控件，不重做点定位或树扫描。"""
        try:
            if type(click_point) is not tuple or len(click_point) != 2:
                raise TextFieldReadError("text_field_read_request_invalid")
            footprint = (*click_point, 1, 1)
            _validate_request(target_field_id, capture_id, target_window_handle, target_process_id,
                process_create_time, window_rect, footprint, click_point)
            observations = []
            for index in (1, 2):
                started = self._readiness_clock()
                for attempt in range(11 if index == 1 else 1):
                    self._verify_binding(target_window_handle, target_process_id, process_create_time, window_rect)
                    wrapper = _read_stage_call("resolve_field", index, _focused_field)
                    try:
                        described = _read_stage_call("describe_target", index, self._describe_target, wrapper,
                            target_window_handle, target_process_id, window_rect, footprint, click_point)
                    except TextFieldReadError as error:
                        # 首次焦点可暂留同窗容器；只重采焦点，不查树、不输入、不豁免可写检查。
                        info = getattr(wrapper, "element_info", None)
                        box = _relative_rect(getattr(info, "rectangle", None), window_rect)
                        transient = (index == 1 and error.diagnostic.get("check") == "control_type"
                            and error.diagnostic.get("control_type") in {"Pane", "Text"}
                            and _top_window_handle(wrapper) == target_window_handle
                            and _process_id(info, getattr(info, "element", None)) == target_process_id
                            and box is not None and _contains_point(box, click_point)
                            and _explicit_true_call(wrapper, "is_visible") and _explicit_true_call(wrapper, "is_enabled"))
                        if not transient:
                            raise
                        elapsed = self._readiness_clock() - started
                        error.diagnostic = _safe_read_diagnostic({**error.diagnostic,
                            "attempt": attempt + 1, "elapsed_ms": round(elapsed * 1000, 3)})
                        if attempt == 10 or elapsed >= .25:
                            raise
                        self._verify_binding(target_window_handle, target_process_id, process_create_time, window_rect)
                        self._readiness_wait(min(.025, .25 - elapsed))
                    else:
                        if attempt and self._readiness_clock() - started > .25:
                            raise _hit_timeout("after_match", attempt, self._readiness_clock() - started, True)
                        break
                if not _has_keyboard_focus(wrapper):
                    raise TextFieldReadError("text_field_keyboard_focus_unavailable",
                        diagnostic={"phase": "keyboard_focus", "read_index": index})
                if observations and described != observations[0][0]:
                    raise TextFieldReadError("text_field_changed_during_read")
                value, source, selection, patterns = _read_stage_call("read_text", index,
                    self._read_text_with_evidence, wrapper, described["control_type"])
                self._verify_binding(target_window_handle, target_process_id, process_create_time, window_rect)
                observations.append((described, value, source, selection, patterns))
            if observations[0] != observations[1]:
                raise TextFieldReadError("text_field_changed_during_read")
            described, value, source, selection, patterns = observations[0]
            identity = TextFieldIdentity(target_field_id, target_window_handle, target_process_id,
                float(process_create_time), described["runtime_id"], tuple(window_rect), described["control_bbox"])
            return TextFieldSnapshot(identity, capture_id, self._read_id_factory(), self._clock_ns(),
                source, value, selection, patterns)
        except TextFieldReadError:
            raise
        except Exception:
            raise TextFieldReadError("text_field_provider_unavailable") from None

    def read_bound_focus(self, *, target_field_id, capture_id, target_window_handle,
                         target_process_id, process_create_time, window_rect,
                         expected_runtime_id, expected_control_type):
        """仅以点击前绑定的 RID 读取当前焦点；布局变化不改变字段身份。"""
        expected = _expected_field_identity(expected_runtime_id, expected_control_type)
        if expected is None or expected[1] not in {"Edit", "ComboBox", "Document", "Group"}:
            raise TextFieldReadError("text_field_expected_identity_invalid")
        observations = []
        for index in (1, 2):
            self._verify_binding(target_window_handle, target_process_id, process_create_time, window_rect)
            wrapper = _read_stage_call("resolve_field", index, _focused_field)
            info = getattr(wrapper, "element_info", None)
            if (tuple(getattr(info, "runtime_id", ()) or ()) != expected[0]
                    or getattr(info, "control_type", None) != expected[1]):
                raise TextFieldReadError("text_field_expected_identity_changed")
            box = _relative_rect(getattr(info, "rectangle", None), window_rect)
            if box is None:
                raise TextFieldReadError("text_field_geometry_changed")
            point = (box[0] + box[2] // 2, box[1] + box[3] // 2)
            described = _read_stage_call("describe_target", index, self._describe_target, wrapper,
                target_window_handle, target_process_id, window_rect, box, point)
            if not _has_keyboard_focus(wrapper):
                raise TextFieldReadError("text_field_keyboard_focus_unavailable",
                    diagnostic={"phase": "keyboard_focus", "read_index": index})
            value, source, selection, patterns = _read_stage_call("read_text", index, self._read_text_with_evidence,
                wrapper, expected[1])
            observations.append((described, value, source, selection, patterns))
        self._verify_binding(target_window_handle, target_process_id, process_create_time, window_rect)
        if observations[0] != observations[1]:
            raise TextFieldReadError("text_field_changed_during_read")
        described, value, source, selection, patterns = observations[0]
        identity = TextFieldIdentity(target_field_id, target_window_handle, target_process_id,
            float(process_create_time), described["runtime_id"], tuple(window_rect), described["control_bbox"])
        return TextFieldSnapshot(identity, capture_id, self._read_id_factory(), self._clock_ns(),
            source, value, selection, patterns)

    def _read_field_impl(
        self,
        *,
        target_field_id: str,
        capture_id: str,
        target_window_handle: int,
        target_process_id: int,
        process_create_time: float,
        window_rect: tuple[int, int, int, int],
        target_bbox: tuple[int, int, int, int],
        click_point: tuple[int, int],
        require_keyboard_focus: bool = False,
        expected_runtime_id: tuple[int, ...] | None = None,
        expected_control_type: str | None = None,
        allow_post_input_geometry_rebind: bool = False,
    ) -> TextFieldSnapshot:
        if type(require_keyboard_focus) is not bool:
            raise TextFieldReadError("text_field_focus_requirement_invalid")
        _validate_request(target_field_id, capture_id, target_window_handle, target_process_id,
                          process_create_time, window_rect, target_bbox, click_point)
        expected = _expected_field_identity(expected_runtime_id, expected_control_type)
        if (type(allow_post_input_geometry_rebind) is not bool
                or allow_post_input_geometry_rebind and (expected is None or not require_keyboard_focus)):
            raise TextFieldReadError("text_field_post_input_binding_invalid")
        # 执行后仅从原点读值；新框不能用作输入前定位或授权任何新点击。
        read_target_bbox = (*click_point, 1, 1) if allow_post_input_geometry_rebind else target_bbox
        self._verify_binding(target_window_handle, target_process_id, process_create_time, window_rect)
        bound_focused = expected is not None and require_keyboard_focus
        # 仅原身份的当前焦点读值容纳物理边一像素舍入；定位和执行证明仍使用原框。
        focused_description = ({"focused_binding": expected}
            if bound_focused and not allow_post_input_geometry_rebind else {})
        desktop = None
        if not bound_focused:
            try:
                desktop = self._desktop_factory(backend="uia")
            except Exception:
                raise TextFieldReadError("text_field_uia_unavailable") from None
        screen_x, screen_y = window_rect[0] + click_point[0], window_rect[1] + click_point[1]
        if bound_focused:
            wrapper = _read_stage_call("resolve_field", 1, self._bound_focused_field,
                target_window_handle, target_process_id, process_create_time, window_rect,
                target_bbox, click_point, expected, allow_geometry_rebind=allow_post_input_geometry_rebind)
        elif expected is None:
            wrapper = _read_stage_call("resolve_field", 1, lambda: self._resolve_field(
                self._from_point(desktop, screen_x, screen_y), target_window_handle))
        else:
            wrapper = _read_stage_call("resolve_field", 1, self._bound_field_hit, desktop, screen_x, screen_y,
                target_window_handle, target_process_id, process_create_time,
                window_rect, target_bbox, expected, allow_readiness=True,
                allow_geometry_rebind=allow_post_input_geometry_rebind)
        before = _read_stage_call("describe_target", 1, self._describe_target, wrapper, target_window_handle, target_process_id, window_rect,
                                       read_target_bbox, click_point, **focused_description)
        if require_keyboard_focus and not _has_keyboard_focus(wrapper):
            raise TextFieldReadError("text_field_keyboard_focus_unavailable", diagnostic={"phase": "keyboard_focus", "read_index": 1})
        try:
            value, source, selection, patterns = _read_stage_call("read_text", 1, self._read_text_with_evidence, wrapper, before["control_type"])
        except TextFieldReadError as error:
            if error.reason_code == "text_field_target_not_writable":
                _log_hit_geometry(wrapper, before, window_rect, target_bbox, click_point)
            raise
        self._verify_binding(target_window_handle, target_process_id, process_create_time, window_rect)
        # 焦点绑定读值重新取当前焦点；其它路径重新取屏幕命中，均不复用旧代理。
        if bound_focused:
            after_wrapper = _read_stage_call("resolve_field", 2, self._bound_focused_field,
                target_window_handle, target_process_id, process_create_time, window_rect,
                target_bbox, click_point, expected, allow_geometry_rebind=allow_post_input_geometry_rebind)
        elif expected is None:
            after_wrapper = _read_stage_call("resolve_field", 2, lambda: self._resolve_field(
                self._from_point(desktop, screen_x, screen_y), target_window_handle))
        else:
            after_wrapper = _read_stage_call("resolve_field", 2, self._bound_field_hit, desktop, screen_x, screen_y,
                target_window_handle, target_process_id, process_create_time,
                window_rect, target_bbox, expected, allow_readiness=False,
                allow_geometry_rebind=allow_post_input_geometry_rebind)
        after = _read_stage_call("describe_target", 2, self._describe_target, after_wrapper, target_window_handle, target_process_id, window_rect,
                                      read_target_bbox, click_point, **focused_description)
        if require_keyboard_focus and not _has_keyboard_focus(after_wrapper):
            raise TextFieldReadError("text_field_keyboard_focus_unavailable", diagnostic={"phase": "keyboard_focus", "read_index": 2})
        after_value, after_source, after_selection, after_patterns = _read_stage_call("read_text", 2, self._read_text_with_evidence, after_wrapper, after["control_type"])
        self._verify_binding(target_window_handle, target_process_id, process_create_time, window_rect)
        if (before != after or value != after_value or source != after_source
                or selection != after_selection or patterns != after_patterns):
            raise TextFieldReadError("text_field_changed_during_read")
        try:
            observed_at_ns = self._clock_ns()
            read_id = self._read_id_factory()
        except Exception:
            raise TextFieldReadError("text_field_read_metadata_unavailable") from None
        if type(observed_at_ns) is not int or observed_at_ns <= 0 or not isinstance(read_id, str) or not read_id:
            raise TextFieldReadError("text_field_read_metadata_unavailable")
        try:
            identity = TextFieldIdentity(
                target_field_id=target_field_id,
                window_handle=target_window_handle,
                process_id=target_process_id,
                process_create_time=float(process_create_time),
                runtime_id=before["runtime_id"],
                window_rect=window_rect,
                control_bbox=before["control_bbox"],
            )
            return TextFieldSnapshot(identity, capture_id, read_id, observed_at_ns, source, value, selection, patterns)
        except Exception:
            raise TextFieldReadError("text_field_snapshot_unavailable") from None

    def _verify_binding(self, handle: int, process_id: int, created: float, rect: tuple[int, int, int, int]) -> None:
        try:
            bound = self._window_manager.get_bound_window()
            fact = self._native_identity_reader.read_identity(handle)
        except Exception:
            raise TextFieldReadError("text_field_identity_unavailable") from None
        if not _bound_matches(bound, handle, process_id, rect):
            raise TextFieldReadError("text_field_window_binding_changed")
        fact = validate_native_identity_fact(
            fact,
            target_window_handle=handle,
            expected_process_id=process_id,
        )
        if fact is None or float(fact["process_create_time"]) != float(created):
            raise TextFieldReadError("text_field_process_identity_changed")

    @staticmethod
    def _from_point(desktop: Any, x: int, y: int) -> Any:
        try:
            return desktop.from_point(x, y)
        except Exception:
            raise TextFieldReadError("text_field_target_unavailable") from None

    def _bound_focused_field(self, handle, process_id, created, window_rect, target_bbox,
                             click_point, expected, *, allow_geometry_rebind):
        """点击后浮层可覆盖原点；读值只能取当前焦点的原字段，不能据此授权点击。"""
        self._verify_binding(handle, process_id, created, window_rect)
        field = _focused_field()
        info = getattr(field, "element_info", None)
        runtime_id = getattr(info, "runtime_id", None)
        actual_type = _DIAGNOSTIC_UNSET
        if (type(runtime_id) not in (tuple, list) or tuple(runtime_id) != expected[0]
                or (actual_type := str(getattr(info, "control_type", ""))) != expected[1]):
            branch = ("runtime_id" if type(runtime_id) not in (tuple, list) or tuple(runtime_id) != expected[0]
                else "control_type")
            raise TextFieldReadError("text_field_expected_identity_changed", diagnostic={
                "focused_field_identity": _focused_field_failure_diagnostic(field, expected, target_bbox,
                    click_point, window_rect, handle, process_id, allow_geometry_rebind, branch,
                    info=info, runtime_id=runtime_id, control_type=actual_type)})
        actual_pid = _DIAGNOSTIC_UNSET
        if ((root := _top_window_handle(field)) != handle
                or (actual_pid := _process_id(info, getattr(info, "element", None))) != process_id):
            raise TextFieldReadError("text_field_window_or_process_changed", diagnostic={
                "focused_field_identity": _focused_field_failure_diagnostic(field, expected, target_bbox,
                    click_point, window_rect, handle, process_id, allow_geometry_rebind, "window_or_process",
                    info=info, runtime_id=runtime_id, control_type=actual_type, root=root, process_id=actual_pid)})
        current_bbox = _relative_rect(getattr(info, "rectangle", None), window_rect)
        if (current_bbox is None or not _contains_point(current_bbox, click_point)
                or not allow_geometry_rebind and not _within_focus_edge_rounding(current_bbox, target_bbox)):
            branch = ("bbox_unavailable" if current_bbox is None else "point_outside"
                if not _contains_point(current_bbox, click_point) else "geometry")
            raise TextFieldReadError("text_field_expected_identity_changed", diagnostic={
                "focused_field_identity": _focused_field_failure_diagnostic(field, expected, target_bbox,
                    click_point, window_rect, handle, process_id, allow_geometry_rebind, branch,
                    info=info, runtime_id=runtime_id, control_type=actual_type, root=root, process_id=actual_pid,
                    bbox=current_bbox)})
        self._verify_binding(handle, process_id, created, window_rect)
        return field

    def _bound_field_hit(self, desktop, x, y, handle, process_id, created,
                         window_rect, target_bbox, expected, *, allow_readiness, require_direct_hit=False,
                         allow_geometry_rebind=False):
        """只在读前等待粗命中收敛；原点、字段身份固定，不重试输入。"""
        started = self._readiness_clock()
        for attempt in range(11):
            self._verify_binding(handle, process_id, created, window_rect)
            elapsed = self._readiness_clock() - started
            # 首次必要采样不被同步身份读取耗时吞掉；预算只限制后续采样启动。
            if attempt and elapsed >= .25:
                raise _hit_timeout("before_sample", attempt, elapsed, False)
            raw = self._from_point(desktop, x, y)
            if _top_window_handle(raw) != handle:
                raise TextFieldReadError("text_field_window_or_process_changed")
            raw_info = getattr(raw, "element_info", None)
            if _process_id(raw_info, getattr(raw_info, "element", None)) != process_id:
                raise TextFieldReadError("text_field_window_or_process_changed")
            try:
                # 命中证明不把字段内按钮提升为父字段；普通字段读取保留原子元素解析。
                field = (raw if str(getattr(raw_info, "control_type", "")) == expected[1] else None
                    ) if require_direct_hit else self._resolve_field(raw, handle)
            except TextFieldReadError as error:
                if error.reason_code != "text_field_control_unavailable":
                    raise
                field = None
            if field is not None:
                info = getattr(field, "element_info", None)
                runtime_id = getattr(info, "runtime_id", None)
                identity_matches = (type(runtime_id) in (tuple, list) and tuple(runtime_id) == expected[0]
                    and str(getattr(info, "control_type", "")) == expected[1])
                geometry_matches = False
                if identity_matches:
                    current_bbox = _relative_rect(getattr(info, "rectangle", None), window_rect)
                    geometry_matches = (current_bbox is not None
                        and _contains_point(current_bbox, (x-window_rect[0], y-window_rect[1]))
                        if allow_geometry_rebind else current_bbox == target_bbox)
                if identity_matches and geometry_matches:
                    self._verify_binding(handle, process_id, created, window_rect)
                    elapsed = self._readiness_clock() - started
                    # 同步调用不能被墙钟中断；已经完成且身份、几何与窗口复验通过的样本有效。
                    if attempt:
                        logging.getLogger(__name__).info("text_field_hit_ready attempts=%d elapsed_ms=%.3f",
                            attempt + 1, elapsed * 1000)
                    return field
                if str(getattr(info, "control_type", "")) in {"Edit", "ComboBox"}:
                    raise TextFieldReadError("text_field_expected_identity_changed")
            # 几何包围仅允许再做只读采样，绝不作为目标匹配证据。
            raw_bbox = _relative_rect(getattr(raw_info, "rectangle", None), window_rect)
            coarse = (str(getattr(raw_info, "control_type", "")) in {"Document", "Group", "Pane"}
                and raw_bbox is not None and raw_bbox != target_bbox and _contains_rect(raw_bbox, target_bbox)
                and _explicit_true_call(raw, "is_visible") and _explicit_true_call(raw, "is_enabled"))
            # 首次命中可能只是框内占位文字；只准继续只读采样，绝不把文字当成字段。
            placeholder = (str(getattr(raw_info, "control_type", "")) == "Text"
                and raw_bbox is not None and _contains_rect(target_bbox, raw_bbox)
                and _contains_point(raw_bbox, (x - window_rect[0], y - window_rect[1]))
                and _explicit_true_call(raw, "is_visible") and _explicit_true_call(raw, "is_enabled"))
            if not allow_readiness or not (coarse or placeholder):
                raise TextFieldReadError("text_field_expected_identity_changed")
            self._verify_binding(handle, process_id, created, window_rect)
            elapsed = self._readiness_clock() - started
            remaining = .25 - elapsed
            if attempt == 10 or remaining <= 0:
                raise _hit_timeout("attempt_limit" if attempt == 10 else "before_wait", attempt, elapsed, False)
            self._readiness_wait(min(.025, remaining))
        raise _hit_timeout("exhausted", attempt, elapsed, False)

    def _describe_target(self, wrapper: Any, handle: int, process_id: int,
                         window_rect: tuple[int, int, int, int], target_bbox: tuple[int, int, int, int],
                         click_point: tuple[int, int], *, focused_binding=None) -> dict[str, Any]:
        info = getattr(wrapper, "element_info", None)
        control_type = str(getattr(info, "control_type", ""))
        if control_type not in {"Edit", "Document", "ComboBox", "Group"}:
            raise _not_writable("control_type", control_type)
        state_reader = _explicit_true_call if control_type == "ComboBox" else _bool_call
        if not state_reader(wrapper, "is_visible"):
            raise _not_writable("visible", control_type)
        if not state_reader(wrapper, "is_enabled"):
            raise _not_writable("enabled", control_type)
        element = getattr(info, "element", None)
        if element is None:
            raise _not_writable("element", control_type)
        password = getattr(element, "CurrentIsPassword", None)
        if ((control_type == "ComboBox" and not _explicit_uia_false(password))
                or (control_type != "ComboBox" and bool(password))):
            raise _not_writable("password", control_type, password)
        runtime_id = getattr(info, "runtime_id", None)
        if type(runtime_id) not in (tuple, list) or not runtime_id or any(type(item) is not int for item in runtime_id):
            raise TextFieldReadError("text_field_runtime_id_unavailable")
        if (focused_binding is not None
                and (tuple(runtime_id) != focused_binding[0] or control_type != focused_binding[1])):
            raise TextFieldReadError("text_field_expected_identity_changed")
        raw_screen_rect = _read_screen_rect(getattr(info, "rectangle", None))
        control_bbox = _relative_rect_from_screen(raw_screen_rect, window_rect)
        geometry_matches = (control_bbox is not None and (_within_focus_edge_rounding(control_bbox, target_bbox)
            if focused_binding is not None else _contains_rect(control_bbox, target_bbox)))
        if not geometry_matches or not _contains_point(control_bbox, click_point):
            try:
                diagnostic = {"geometry": _geometry_failure_diagnostic(raw_screen_rect, window_rect,
                    target_bbox, click_point, control_type, focused_binding)}
            except Exception:
                # 诊断失败不得覆盖原拒绝，也不得重读另一个瞬间的控件框。
                diagnostic = None
            raise TextFieldReadError("text_field_geometry_changed", diagnostic=diagnostic)
        if _top_window_handle(wrapper) != handle or _process_id(info, element) != process_id:
            raise TextFieldReadError("text_field_window_or_process_changed")
        description = {"runtime_id": tuple(runtime_id), "control_bbox": control_bbox, "control_type": control_type}
        if control_type == "ComboBox":
            description["provider_identity"] = tuple(getattr(element, key, None) for key in
                ("CurrentFrameworkId", "CurrentAriaRole", "CurrentName"))
        return description

    @staticmethod
    def _resolve_field(wrapper: Any, expected_handle: int) -> Any:
        """从命中子元素向上最多四级，只在该顶层窗口内解析字段。"""
        try:
            root = wrapper.top_level_parent()
        except Exception:
            root = None
        if _top_window_handle(wrapper) != expected_handle:
            raise TextFieldReadError("text_field_window_or_process_changed")
        current = wrapper
        visits = []
        for depth in range(5):
            control_type = str(getattr(getattr(current, "element_info", None), "control_type", ""))
            current_info = getattr(current, "element_info", None)
            current_handle = getattr(current_info, "handle", getattr(current, "handle", 0))
            is_root = (control_type == "Window" and type(current_handle) is int
                       and current_handle == expected_handle)
            if not is_root and _native_root_handle(current_handle) is None:
                is_root = current is root
            # 只记录既有路径已取出的类型与对象比较，不额外读取 UIA 或继续遍历。
            visits.append({"control_type": control_type if control_type in _RESOLVE_CONTROL_TYPES else "other",
                           "depth": depth, "is_root": is_root})
            if control_type in {"Edit", "Document", "ComboBox"}:
                return current
            if is_root or depth == 4:
                break
            try:
                parent = current.parent()
            except Exception:
                break
            if parent is None or parent is current:
                break
            current = parent
        raise TextFieldReadError("text_field_control_unavailable", diagnostic={"resolve_visits": visits})

    def _read_text(self, wrapper: Any, control_type: str) -> tuple[str, str, tuple[int, int] | None]:
        return self._read_text_with_evidence(wrapper, control_type)[:3]

    def _read_text_with_evidence(self, wrapper: Any, control_type: str):
        no_pattern = _no_pattern_exception()
        value: str | None = None
        text: str | None = None
        text_pattern: Any | None = None
        value_readonly: Any = None
        text_readonly: Any = None
        require_value_and_text = control_type == "ComboBox"
        if control_type in {"Edit", "ComboBox"}:
            try:
                value_pattern = wrapper.iface_value
                value_readonly = value_pattern.CurrentIsReadOnly
                if ((require_value_and_text and not _explicit_uia_false(value_readonly))
                        or (not require_value_and_text and bool(value_readonly))):
                    _log_readonly_rejection(control_type, "value", value_readonly)
                    raise _not_writable("value_readonly", control_type, value_readonly)
                value = _require_text(value_pattern.CurrentValue)
            except no_pattern:
                if require_value_and_text:
                    raise _not_writable("value_pattern_missing", control_type) from None
            except TextFieldReadError:
                raise
            except Exception:
                raise TextFieldReadError("text_field_value_unavailable") from None
        try:
            text_pattern = wrapper.iface_text
            text_readonly = text_pattern.DocumentRange.GetAttributeValue(UIA_IS_READONLY_ATTRIBUTE_ID)
            if ((control_type in {"Group", "Document", "ComboBox"} and not _explicit_uia_false(text_readonly))
                    or (control_type == "Edit" and bool(text_readonly))):
                _log_readonly_rejection(control_type, "text", text_readonly)
                raise _not_writable("text_readonly", control_type, text_readonly)
            text = _require_text(text_pattern.DocumentRange.GetText(-1))
        except no_pattern:
            if require_value_and_text:
                raise _not_writable("text_pattern_missing", control_type) from None
            text_pattern = None
        except TextFieldReadError:
            raise
        except Exception:
            raise TextFieldReadError("text_field_text_unavailable") from None
        if value is None and text is None:
            raise TextFieldReadError("text_field_value_pattern_unavailable")
        # 值与名称偶然相等，也不能把名称流或单对象范围当作内容选区。
        object_range = (control_type in {"Edit", "ComboBox"} and text_pattern is not None
            and text == '\ufffc' and _chromium_object_text_range(wrapper, text_pattern, text))
        if object_range and (value is None or not _explicit_uia_false(value_readonly)
                or not _explicit_uia_false(text_readonly)):
            raise TextFieldReadError("text_field_value_pattern_unavailable")
        non_content_range = object_range or (control_type == "ComboBox" and text_pattern is not None
            and text is not None and _chromium_name_text_range(wrapper, text_pattern, text))
        disagrees = value is not None and text is not None and value != text
        if disagrees:
            if (control_type not in {"Edit", "ComboBox"} or not _explicit_uia_false(value_readonly)
                    or not _explicit_uia_false(text_readonly)
                    or not _explicit_uia_false(_read_password(wrapper))):
                raise TextFieldReadError("text_field_target_not_writable")
            # 新许可只用于同控件的当前模式；范围提供方异常或跨实例仍拒绝。
            _same_text_range_owner(wrapper, text_pattern)
        if value is not None:
            source = "uia_value"
            result = value
        else:
            source = "uia_text"
            result = text  # type: ignore[assignment]
        # 非内容范围不能推断插入位置或追加后的值。
        selection = (_selection(text_pattern) if text_pattern is not None
            and not non_content_range and not disagrees else None)
        consistency = ("disagrees" if disagrees else "matched") if value is not None and text is not None else (
            "value_only" if value is not None else "text_only")
        basis = ("disabled_disagreement" if disagrees else "non_content_range" if non_content_range
            else "aligned_text" if selection is not None else "unavailable")
        patterns = TextFieldPatternEvidence(source, consistency,
            sha256(value.encode("utf-8")).hexdigest() if value is not None else None,
            len(value) if value is not None else None,
            sha256(text.encode("utf-8")).hexdigest() if text is not None else None,
            len(text) if text is not None else None, basis)
        return result, source, selection, patterns


def _require_writable_hit_patterns(wrapper, control_type):
    """只读模式属性，不调用 CurrentValue、GetText 或选区接口。"""
    element = getattr(getattr(wrapper, "element_info", None), "element", None)
    if not _explicit_uia_false(getattr(element, "CurrentIsPassword", None)):
        raise _not_writable('password', control_type, getattr(element, 'CurrentIsPassword', None))
    no_pattern = _no_pattern_exception()
    available = set()
    for kind in (("value", "text") if control_type != "Document" else ("text",)):
        try:
            if kind == "value":
                readonly = wrapper.iface_value.CurrentIsReadOnly
            else:
                readonly = wrapper.iface_text.DocumentRange.GetAttributeValue(UIA_IS_READONLY_ATTRIBUTE_ID)
            if not _explicit_uia_false(readonly):
                raise _not_writable(kind + '_readonly', control_type, readonly)
            available.add(kind)
        except no_pattern:
            continue
    if not available or (control_type == "ComboBox" and available != {"value", "text"}):
        raise _not_writable('value_pattern_missing' if 'value' not in available else 'text_pattern_missing',
                            control_type)


def _expected_field_identity(runtime_id, control_type):
    if runtime_id is None and control_type is None:
        return None
    if (type(runtime_id) not in (tuple, list) or not 1 <= len(runtime_id) <= 64
            or any(type(item) is not int for item in runtime_id) or not isinstance(control_type, str)):
        raise TextFieldReadError("text_field_expected_identity_invalid")
    normalized = {"edit":"Edit", "document":"Document", "combobox":"ComboBox", "combo box":"ComboBox",
        "group":"Group"}.get(control_type.casefold())
    if normalized is None:
        raise TextFieldReadError("text_field_expected_identity_invalid")
    return tuple(runtime_id), normalized


def _log_readonly_rejection(control_type: str, pattern: str, attribute: Any) -> None:
    # 只记录白名单状态，禁止属性原文、对象 repr 或字段内容进入日志。
    kind = type(attribute)
    metadata = {
        "control_type": control_type if control_type in {"Edit", "Document", "ComboBox"} else "unknown",
        "pattern": pattern if pattern in {"value", "text"} else "unknown",
        "attribute_type": "bool" if kind is bool else "int" if kind is int else "other",
        "readonly": attribute if kind in (bool, int) and attribute in (0, 1) else None,
    }
    logging.getLogger(__name__).warning("text_field_readonly_rejection %s", metadata)


def _log_hit_geometry(wrapper, target, window_rect, target_bbox, point):
    # 不记录名称、原文或 COM 对象；几何取自已通过校验的本次读取。
    metadata = {"window_rect": window_rect, "expected_bbox": target_bbox,
        "hit_bbox": target["control_bbox"], "point": point, "parents": []}
    try:
        current = wrapper
        for _ in range(2):
            current = current.parent()
            if current is None:
                break
            kind = current.element_info.control_type
            metadata["parents"].append(kind if kind in {
                "Edit", "Document", "ComboBox", "Pane", "Window", "Group", "Custom"
            } else "other")
    except Exception:
        metadata["parent_state"] = "unavailable"
    try:
        import ctypes
        user32 = ctypes.windll.user32
        user32.GetThreadDpiAwarenessContext.restype = ctypes.c_void_p
        user32.GetAwarenessFromDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        metadata["thread_dpi_awareness"] = user32.GetAwarenessFromDpiAwarenessContext(
            user32.GetThreadDpiAwarenessContext())
    except (AttributeError, OSError):
        metadata["thread_dpi_awareness"] = "unavailable"
    logging.getLogger(__name__).warning("text_field_hit_geometry %s", metadata)


def _read_password(wrapper):
    try:
        return wrapper.element_info.element.CurrentIsPassword
    except Exception:
        raise TextFieldReadError("text_field_password_unavailable") from None


def _same_text_range_owner(wrapper, pattern):
    """仅新分歧和既有非内容范围核对所有者，不扩 Text-only 控件的读取。"""
    try:
        info = wrapper.element_info
        element = info.element
        enclosing = pattern.DocumentRange.GetEnclosingElement()
        runtime_id = tuple(enclosing.GetRuntimeId()) if enclosing is not None else ()
        process_id = enclosing.CurrentProcessId if enclosing is not None else None
        expected_pid = element.CurrentProcessId
        if (not runtime_id or runtime_id != tuple(info.runtime_id)
                or type(process_id) is not int or process_id <= 0
                or type(expected_pid) is not int or process_id != expected_pid):
            raise TextFieldReadError("text_field_text_range_identity_changed")
        return enclosing
    except TextFieldReadError:
        raise
    except Exception:
        raise TextFieldReadError("text_field_text_unavailable") from None


def _chromium_name_text_range(wrapper, pattern, text):
    """仅识别同一 Chromium ComboBox 的名称型范围，不使用名称作输入内容。"""
    try:
        info = wrapper.element_info
        element = info.element
        if (element.CurrentFrameworkId != "Chrome" or element.CurrentAriaRole != "combobox"
                or not text or element.CurrentName != text):
            return False
        enclosing = _same_text_range_owner(wrapper, pattern)
        return (enclosing.CurrentFrameworkId == "Chrome" and enclosing.CurrentAriaRole == "combobox"
                and enclosing.CurrentName == text)
    except TextFieldReadError:
        raise
    except Exception:
        raise TextFieldReadError("text_field_text_unavailable") from None


def _chromium_object_text_range(wrapper, pattern, text):
    """同字段的单个对象标记不是值文本或选区；真实值仍必须由可写 ValuePattern 双读确认。"""
    if text != '\ufffc':
        return False
    try:
        info = wrapper.element_info
        element = info.element
        expected_role = {"Edit": "textbox", "ComboBox": "combobox"}.get(info.control_type)
        if (expected_role is None or element.CurrentFrameworkId != 'Chrome'
                or element.CurrentAriaRole != expected_role):
            return False
        enclosing = _same_text_range_owner(wrapper, pattern)
        children = pattern.DocumentRange.GetChildren()
        if children is None or type(children.Length) is not int or children.Length < 0:
            raise TextFieldReadError("text_field_text_unavailable")
        return (children.Length == 0
                and enclosing.CurrentFrameworkId == 'Chrome' and enclosing.CurrentAriaRole == expected_role
                and enclosing.CurrentName == element.CurrentName)
    except TextFieldReadError:
        raise
    except Exception:
        raise TextFieldReadError("text_field_text_unavailable") from None


def _desktop_factory(*, backend: str) -> Any:
    from pywinauto import Desktop
    return Desktop(backend=backend)


def _focused_field() -> Any:
    from pywinauto.uia_defines import IUIA
    from pywinauto.uia_element_info import UIAElementInfo
    from pywinauto.controls.uiawrapper import UIAWrapper
    element = IUIA().iuia.GetFocusedElement()
    if not element:
        raise TextFieldReadError("text_field_keyboard_focus_unavailable")
    return UIAWrapper(UIAElementInfo(element))


_DIAGNOSTIC_UNSET = object()


def _focused_field_failure_diagnostic(field, expected, target_bbox, point, window, handle, pid,
        allow_geometry_rebind, branch, *, info, runtime_id, control_type=_DIAGNOSTIC_UNSET,
        root=_DIAGNOSTIC_UNSET, process_id=_DIAGNOSTIC_UNSET, bbox=_DIAGNOSTIC_UNSET):
    """原拒绝后读取同一焦点代理的有限元数据；不重新取焦点或读取内容。"""
    actual = {"runtime_id": runtime_id}
    def observe(name, function):
        try:
            actual[name] = function()
        except Exception:
            # 诊断缺项不能覆盖原拒绝；不保留提供者异常原文。
            pass
    observe("control_type", lambda: getattr(info, "control_type", None)
        if control_type is _DIAGNOSTIC_UNSET else control_type)
    observe("bbox", lambda: _relative_rect(getattr(info, "rectangle", None), window)
        if bbox is _DIAGNOSTIC_UNSET else bbox)
    observe("process_id", lambda: _process_id(info, getattr(info, "element", None))
        if process_id is _DIAGNOSTIC_UNSET else process_id)
    observe("native_window_handle", lambda: getattr(info.element, "CurrentNativeWindowHandle", None))
    observe("native_root_handle", lambda: _top_window_handle(field) if root is _DIAGNOSTIC_UNSET else root)
    observe("native_root_process_id", lambda: _native_window_process_id(actual.get("native_root_handle")))
    observe("keyboard_focus", lambda: getattr(info.element, "CurrentHasKeyboardFocus", None))
    focus = actual.get("keyboard_focus")
    if type(focus) in (bool, int) and focus in (0, 1):
        actual["keyboard_focus"] = bool(focus)
    else:
        actual.pop("keyboard_focus", None)
    if actual.get("bbox") is not None:
        observe("point_inside", lambda: _contains_point(actual["bbox"], point))
    return _safe_focused_field_diagnostic({"contract_version": "text_focused_field_diagnostic.v1",
        "failure_branch": branch, "point": point, "allow_geometry_rebind": allow_geometry_rebind,
        "expected": {"runtime_id": expected[0], "control_type": expected[1], "bbox": target_bbox,
            "window_handle": handle, "process_id": pid}, "actual": actual})


def _native_window_process_id(handle):
    """失败诊断取原生根 PID；无效句柄或系统查询失败只记缺项。"""
    if type(handle) is not int or handle <= 0:
        return None
    try:
        query = ctypes.windll.user32.GetWindowThreadProcessId
        query.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
        query.restype = ctypes.c_ulong
        pid = ctypes.c_ulong()
        thread = query(handle, ctypes.byref(pid))
        return int(pid.value) if thread and pid.value > 0 else None
    except Exception:
        return None


def _focus_name(value):
    import unicodedata
    return " ".join(unicodedata.normalize("NFC", value).split()).casefold().rstrip(":：").strip() if isinstance(value, str) else ""


_FOCUS_TIMINGS = ContextVar("focus_query_timings", default=None)


@contextmanager
def measure_focus_queries(stats):
    """Collect only elapsed time and counts in the current owner action, never UIA objects."""
    token = _FOCUS_TIMINGS.set(stats)
    try:
        yield
    finally:
        _FOCUS_TIMINGS.reset(token)


@contextmanager
def _focus_phase(phase):
    stats = _FOCUS_TIMINGS.get()
    if stats is None:
        yield
        return
    started = perf_counter_ns()
    try:
        yield
    finally:
        stats[phase + "_ms"] = round(stats.get(phase + "_ms", 0) + (perf_counter_ns() - started) / 1e6, 3)
        stats[phase + "_count"] = stats.get(phase + "_count", 0) + 1


def _verify_named_focus_hit(hit, handle, pid, window, label):
    """点击前完整扫描并核对标签与命中 RID；操作员模式也不能绕过。"""
    from app.agent import windows_form_control_reader as forms

    expected = _focus_name(label)
    if not expected:
        raise TextFieldReadError("text_field_label_invalid")
    try:
        with _focus_phase("label_root"):
            desktop, walker, wrap = forms._uia_factory()
            root = desktop.window(handle=handle).wrapper_object()
            if _top_window_handle(root) != handle or root.element_info.process_id != pid:
                raise TextFieldReadError("text_field_window_or_process_changed")
        scan = {}
        with _focus_phase("label_scan"):
            matches = forms._scan_controls(root, walker, wrap, expected,
                hit.element_info.control_type, scan, window, normalize_name=_focus_name, include_aliases=True)
        stats = _FOCUS_TIMINGS.get()
        if stats is not None:
            stats["nodes"] = stats.get("nodes", 0) + scan.get("node_count", 0)
        if not matches:
            raise TextFieldReadError("text_field_label_not_found")
        if len(matches) != 1:
            raise TextFieldReadError("text_field_label_ambiguous")
        if (tuple(matches[0].element_info.runtime_id) != tuple(hit.element_info.runtime_id)
                or not forms._same_element(matches[0], hit)):
            raise TextFieldReadError("text_field_label_mismatch")
    except TextFieldReadError:
        raise
    except forms.FormControlReadError as error:
        # 明确预算耗尽，避免与供应方故障混淆；不暴露字段值或 COM 原始消息。
        code = "text_field_label_scan_limit" if error.reason_code == "form_control_scan_limit" else "text_field_label_unavailable"
        raise TextFieldReadError(code) from None
    except Exception:
        raise TextFieldReadError("text_field_label_unavailable") from None


def _focus_probe_failure_diagnostic(raw, visited_infos, window, point, handle, pid, fact, diagnostic):
    """仅失败时补原命中和已访问节点，不再遍历祖先或读取字段内容。"""
    def describe(info):
        result = {}
        try:
            kind = info.control_type
            result["control_type"] = kind if kind in _RESOLVE_CONTROL_TYPES else "other"
        except Exception:
            result["control_type"] = "other"
        try:
            result["runtime_id"] = info.runtime_id
        except Exception:
            pass
        try:
            rect = info.rectangle
            box = (int(rect.left), int(rect.top), int(rect.right) - int(rect.left), int(rect.bottom) - int(rect.top))
            result["screen_bbox"] = box
            result["capture_bbox"] = (box[0] - window[0], box[1] - window[1], box[2], box[3])
        except Exception:
            pass
        return result

    try:
        raw_info = visited_infos[0] if visited_infos else raw.element_info
        raw_hit = describe(raw_info)
    except Exception:
        raw_hit = {"control_type": "other"}
    try:
        user32 = ctypes.windll.user32
        user32.GetThreadDpiAwarenessContext.restype = ctypes.c_void_p
        user32.GetAwarenessFromDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        dpi = user32.GetAwarenessFromDpiAwarenessContext(user32.GetThreadDpiAwarenessContext())
    except Exception:
        dpi = "unavailable"
    return _safe_focus_hit_diagnostic({"contract_version": "text_focus_hit_diagnostic.v1",
        "window_rect": window, "capture_point": point,
        "screen_point": (window[0] + point[0], window[1] + point[1]),
        "window_identity": {"window_handle": handle, "process_id": pid,
            "process_create_time": fact["process_create_time"]},
        "thread_dpi_awareness": dpi, "raw_hit": raw_hit,
        "ancestors": [describe(info) for info in visited_infos[1:8]],
        "readonly_check": diagnostic.get("check"),
        "readonly_attribute_class": diagnostic.get("attribute_class")})


def _coarse_focus_failure(error, window, point):
    """仅未就绪粗容器允许重采；几何从原拒绝诊断取，不增加提供者查询。"""
    diagnostic = error.diagnostic
    if error.reason_code != "text_field_target_not_writable":
        return False
    provenance = diagnostic.get("hit_provenance", {})
    raw = provenance.get("raw_hit", {})
    if raw.get("control_type") not in {"Pane", "Group", "Document"}:
        return False
    def coarse(box, *, raw_group=False):
        return (isinstance(box, list) and len(box) == 4 and all(type(n) is int for n in box)
            and 0 <= box[0] < box[0] + box[2] <= window[2]
            # raw Group 可向下延伸；可见交集须有效，其他方向与真正目标仍完整在窗内。
            and 0 <= box[1] < min(box[1] + box[3], window[3])
            and (raw_group or box[1] + box[3] <= window[3])
            and box[2] * 2 >= window[2] and (raw_group or box[3] * 2 >= window[3])
            and _contains_point((0, 0, window[2], window[3]), point)
            and _contains_point(tuple(box), point))
    visits = diagnostic.get("focus_visits", [])
    if (diagnostic.get("phase") == "resolve_field" and len(visits) == 8
            and all(node.get("control_type") == "Pane" and not node.get("is_root") for node in visits)
            and not any(key in diagnostic for key in ("check", "attribute_class", "attribute_state"))):
        return raw.get("control_type") == "Pane" and coarse(raw.get("capture_bbox"))
    if (diagnostic.get("check") not in {"text_readonly", "value_readonly"}
            or diagnostic.get("attribute_class") not in {"mixed", "not_supported"}
            or diagnostic.get("control_type") not in {"Document", "Group"}):
        return False
    target = next((node for node in [raw, *provenance.get("ancestors", [])]
                   if node.get("control_type") == diagnostic["control_type"]), {})
    return (coarse(raw.get("capture_bbox"), raw_group=raw.get("control_type") == "Group")
        and coarse(target.get("capture_bbox")))


def probe_local_focus_target(manager, handle, pid, point, *, expected_label=None, expected_ancestor=None):
    """原动作点击前固定点只读收敛；混合容器从不授予输入或替代字段。"""
    if (type(point) is not tuple or len(point) != 2 or any(type(v) is not int for v in point)):
        raise TextFieldReadError("text_field_expected_identity_invalid")
    bound = manager.get_bound_window()
    if bound is None or bound.handle != handle or bound.process_id != pid:
        raise TextFieldReadError("text_field_window_binding_changed")
    window = _bound_rect(bound.rect)
    native = WindowsNativeIdentityReader(window_manager=manager)
    fact = validate_native_identity_fact(native.read_identity(handle),
        target_window_handle=handle, expected_process_id=pid)
    if window is None or fact is None or not (0 <= point[0] < window[2] and 0 <= point[1] < window[3]):
        raise TextFieldReadError("text_field_window_binding_changed")
    reader = WindowsTextFieldReader(window_manager=manager, native_identity_reader=native)
    with _focus_phase("desktop"):
        desktop = reader._desktop_factory(backend="uia")
    started = reader._readiness_clock()
    hits = 0
    first_failure = None
    last_failure = None
    for attempt in range(11):
        if attempt and reader._readiness_clock() - started >= .25:
            last_failure.diagnostic = _safe_read_diagnostic({**last_failure.diagnostic,
                "attempt": hits, "elapsed_ms": round((reader._readiness_clock() - started) * 1000, 3),
                "deadline_stage": "before_sample"})
            raise last_failure
        try:
            reader._verify_binding(handle, pid, fact["process_create_time"], window)
            hits += 1
            result = _probe_local_focus_hit(reader, desktop, handle, pid, point, window, fact, expected_label,
                expected_ancestor=expected_ancestor)
        except TextFieldReadError as error:
            elapsed = reader._readiness_clock() - started
            error.diagnostic = _safe_read_diagnostic({**error.diagnostic, "attempt": max(1, hits),
                "elapsed_ms": round(elapsed * 1000, 3)})
            if not _coarse_focus_failure(error, window, point):
                raise
            first_failure = first_failure or error
            last_failure = error
            try:
                reader._verify_binding(handle, pid, fact["process_create_time"], window)
            except TextFieldReadError as binding_error:
                binding_error.diagnostic = _safe_read_diagnostic({**binding_error.diagnostic,
                    "attempt": hits, "elapsed_ms": round((reader._readiness_clock() - started) * 1000, 3)})
                raise
            remaining = .25 - (reader._readiness_clock() - started)
            if attempt == 10 or remaining <= 0:
                raise
            reader._readiness_wait(min(.025, remaining))
        else:
            if first_failure is not None:
                if result["control_type"] not in {"Edit", "ComboBox"}:
                    # 重采只能得到新精确字段，不能把后来可写的整块容器当作替代输入目标。
                    last_failure.diagnostic = _safe_read_diagnostic({**last_failure.diagnostic,
                        "attempt": hits, "elapsed_ms": round((reader._readiness_clock() - started) * 1000, 3),
                        "deadline_stage": "after_match"})
                    raise last_failure
                logging.getLogger(__name__).info(
                    "text_focus_hit_ready attempts=%d elapsed_ms=%.3f initial_reason=%s initial_attribute_class=%s",
                    hits, (reader._readiness_clock() - started) * 1000, first_failure.reason_code,
                    first_failure.diagnostic.get("attribute_class"))
            return result


def _probe_local_focus_hit(reader, desktop, handle, pid, point, window, fact, expected_label, *, expected_ancestor=None):
    """单次完整原守卫；精确字段失败不得转向祖先或作为重采资格。"""
    with _focus_phase("from_point"):
        raw = reader._from_point(desktop, window[0] + point[0], window[1] + point[1])
    visits = []
    visited_infos = []
    try:
        if _top_window_handle(raw) != handle or _process_id(raw.element_info, raw.element_info.element) != pid:
            raise TextFieldReadError("text_field_window_or_process_changed")
        current = raw
        for depth in range(8):
            info = current.element_info
            kind = info.control_type
            visited_infos.append(info)
            visits.append({'depth': depth, 'control_type': kind if kind in _RESOLVE_CONTROL_TYPES else 'other',
                'is_root': kind == 'Window' and getattr(info, 'handle', None) == handle})
            if kind in {"Edit", "ComboBox", "Document", "Group"}:
                box = _relative_rect(info.rectangle, window)
                if box is not None and _contains_point(box, point):
                    if kind in {"Group", "Document"}:
                        try:
                            current.iface_text
                        except _no_pattern_exception():
                            pass
                        else:
                            # 混合或不支持的整段属性不允许全量替换，也不回退到更宽泛祖先。
                            break
                    else:
                        break
            parent = current.parent()
            if parent is None or parent is current or _top_window_handle(parent) != handle:
                raise TextFieldReadError("text_field_target_not_writable", diagnostic={'focus_visits': visits})
            current = parent
        else:
            diagnostic = {'focus_visits': visits}
            # 只标记已穷尽的纯 Pane 路径；未知状态、密码和提供者异常均无重采资格。
            if (all(info.control_type == "Pane" for info in visited_infos)
                    and _explicit_true_call(raw, "is_visible") and _explicit_true_call(raw, "is_enabled")
                    and all(_explicit_uia_false(getattr(getattr(info, "element", None), "CurrentIsPassword", None))
                        for info in visited_infos)):
                diagnostic["phase"] = "resolve_field"
            raise TextFieldReadError("text_field_target_not_writable", diagnostic=diagnostic)
        description = reader._describe_target(current, handle, pid, window, box, point)
        _require_writable_hit_patterns(current, kind)
        if expected_ancestor is not None:
            _require_composite_focus_ancestor(current, expected_ancestor, handle, pid, window)
        if expected_label is not None:
            _verify_named_focus_hit(current, handle, pid, window, expected_label)
        # Bracket the potentially slow label lookup with independent live reads.
        if description != reader._describe_target(current, handle, pid, window, box, point):
            raise TextFieldReadError("text_field_expected_identity_changed")
        _require_writable_hit_patterns(current, kind)
        reader._verify_binding(handle, pid, fact["process_create_time"], window)
        if expected_ancestor is not None:
            _require_composite_focus_ancestor(current, expected_ancestor, handle, pid, window)
        return {"runtime_id": list(description["runtime_id"]), "control_type": kind,
            "bbox": list(description["control_bbox"]), "window_handle": handle, "process_id": pid,
            "process_create_time": fact["process_create_time"], "window_rect": list(window)}
    except TextFieldReadError as error:
        try:
            provenance = _focus_probe_failure_diagnostic(raw, visited_infos, window, point, handle, pid, fact, error.diagnostic)
            error.diagnostic = _safe_read_diagnostic({**error.diagnostic,
                "focus_visits": visits, "hit_provenance": provenance})
        except Exception:
            # 诊断自身失败不能替换原拒绝，也不能改变任何门禁结果。
            pass
        raise


def _require_composite_focus_ancestor(field, expected, handle, pid, window):
    """只认当前命中 Edit 的最近 ComboBox 祖先；不读取父字段值或绕到其他容器。"""
    if (not isinstance(expected, dict) or expected.get("control_type") != "ComboBox"
            or not isinstance(expected.get("runtime_id"), list) or not expected["runtime_id"]
            or any(type(value) is not int for value in expected["runtime_id"])
            or not isinstance(expected.get("bbox"), dict)):
        raise TextFieldReadError("text_field_expected_identity_invalid")
    if getattr(field.element_info, "control_type", None) != "Edit":
        raise TextFieldReadError("text_field_expected_identity_changed")
    if not _explicit_true_call(field, "is_visible") or not _explicit_true_call(field, "is_enabled"):
        raise TextFieldReadError("text_field_target_not_writable")
    current, seen = field, set()
    try:
        for _ in range(8):
            info = current.element_info
            rid = getattr(info, "runtime_id", None)
            if not isinstance(rid, (list, tuple)) or not rid or any(type(value) is not int for value in rid):
                raise TextFieldReadError("text_field_runtime_id_unavailable")
            key = tuple(rid)
            if key in seen:
                raise TextFieldReadError("text_field_expected_identity_changed")
            seen.add(key)
            if _top_window_handle(current) != handle or _process_id(info, getattr(info, "element", None)) != pid:
                raise TextFieldReadError("text_field_window_or_process_changed")
            if current is not field and info.control_type == "ComboBox":
                bbox = _relative_rect(info.rectangle, window)
                expected_box = tuple(expected["bbox"].get(key) for key in ("x", "y", "w", "h"))
                if (key != tuple(expected["runtime_id"]) or bbox != expected_box
                        or not _explicit_true_call(current, "is_visible") or not _explicit_true_call(current, "is_enabled")
                        or not _explicit_uia_false(getattr(getattr(info, "element", None), "CurrentIsPassword", None))):
                    raise TextFieldReadError("text_field_expected_identity_changed")
                return
            current = current.parent()
            if current is None:
                break
    except TextFieldReadError:
        raise
    except Exception:
        raise TextFieldReadError("text_field_identity_unavailable") from None
    raise TextFieldReadError("text_field_expected_identity_changed")


def _plain_tab_edit(node, label):
    """只承认有确切名称、可聚焦且无已知复合键盘行为的普通 Edit。"""
    element = node.element_info.element
    name = element.CurrentName
    if (node.element_info.control_type != "Edit"
            or not isinstance(name, str)
            or " ".join(name.split()).casefold() != " ".join(label.split()).casefold()
            or not _explicit_uia_false(node.iface_value.CurrentIsReadOnly)
            or element.CurrentAriaRole not in ("", "textbox")):
        return False
    focusable = element.CurrentIsKeyboardFocusable
    if type(focusable) not in (int, bool) or focusable != 1:
        return False
    props = element.CurrentAriaProperties
    if not isinstance(props, str) or len(props) > 8192 or "\\" in props:
        return False
    for token in props.casefold().split(";"):
        key, _, value = token.partition("=")
        if key.strip() in {"multiline", "autocomplete", "haspopup", "expanded", "readonly",
                           "controls", "activedescendant", "tabindex", "owns"} and value.strip() not in {"false", "none"}:
            return False
    if element.CurrentFrameworkId == "Win32":
        import win32con as flags
        import win32gui
        style = win32gui.GetWindowLong(element.CurrentNativeWindowHandle, flags.GWL_STYLE)
        if not style & flags.WS_TABSTOP or style & (flags.ES_MULTILINE | flags.ES_PASSWORD |
                flags.ES_READONLY | flags.ES_WANTRETURN | flags.ES_NUMBER):
            return False
    _require_writable_hit_patterns(node, "Edit")
    return True


def _same_tab_scope(source, target, walker, wrap):
    """只在同一容器或同一容器下相邻的非交互行中尝试，不跨文档和组合控件。"""
    from app.agent import windows_form_control_reader as forms

    src, dst = source.element_info.element, target.element_info.element
    if not src.CurrentFrameworkId or src.CurrentFrameworkId != dst.CurrentFrameworkId:
        return False
    if src.CurrentFrameworkId == "Win32":
        import win32gui
        first, second = src.CurrentNativeWindowHandle, dst.CurrentNativeWindowHandle
        parent = win32gui.GetParent(first)
        return bool(parent and parent == win32gui.GetParent(second)
                    and win32gui.GetNextDlgTabItem(parent, first, False) == second
                    and win32gui.GetNextDlgTabItem(parent, second, True) == first)
    raw = [walker.GetParentElement(element) for element in (src, dst)]
    if not all(raw):
        return False
    parents = [wrap(item) for item in raw]
    if any(node.element_info.control_type not in {"Group", "Pane", "Document", "Window"}
           for node in parents):
        return False
    if forms._same_element(*parents):
        return True
    if any(node.element_info.control_type not in {"Group", "Pane"}
           or not _explicit_uia_false(node.element_info.element.CurrentIsKeyboardFocusable)
           for node in parents):
        return False
    container = forms._tree_parent(parents[0], walker, wrap)
    return container is not None and container == forms._tree_parent(parents[1], walker, wrap)


def preview_tab_target(manager, handle, pid, previous, prior_label, label, *, diagnostics=None):
    """只读预检。UIA 顺序只允许尝试一次 Tab，绝不授权向预测目标写入。"""
    from app.agent import windows_form_control_reader as forms
    from app.core.vision_admission_contract import AgentCommandCancelled

    # 只发布固定的退回阶段，不记录字段文本、UIA 名称或供应方消息。
    trace = diagnostics if diagnostics is not None else {}
    trace["stage"] = "window"
    if not callable(getattr(manager, "get_bound_window", None)):
        return None
    native = WindowsNativeIdentityReader(window_manager=manager)
    identity, window = forms._window_snapshot(manager, native, handle, pid)
    if (previous.window_handle != handle or previous.process_id != pid
            or previous.process_create_time != identity["process_create_time"] or previous.window_rect != window):
        raise TextFieldReadError("text_group_window_changed")
    focused = _focused_field()
    if (not _has_keyboard_focus(focused) or tuple(focused.element_info.runtime_id) != previous.runtime_id
            or _top_window_handle(focused) != handle or focused.element_info.process_id != pid):
        raise TextFieldReadError("text_group_previous_focus_changed")
    try:
        return _preview_adjacent_edit(handle, pid, window, previous, focused, prior_label, label, trace)
    except AgentCommandCancelled:
        raise
    except forms.FormControlReadError as error:
        if error.reason_code in {"form_control_window_mismatch", "form_control_tree_scope_changed",
                                  "form_control_tree_identity_changed", "form_control_tree_runtime_id_conflict"}:
            raise TextFieldReadError("text_group_window_changed") from None
        return None
    except TextFieldReadError as error:
        if error.reason_code == "text_group_label_ambiguous":
            raise
        return None
    except Exception:
        # 非必选供应方属性不可用时，退回带完整点击前检查的逐字段识别。
        return None
    finally:
        if forms._window_snapshot(manager, native, handle, pid) != (identity, window):
            raise TextFieldReadError("text_group_window_changed")
        if not _has_keyboard_focus(focused):
            raise TextFieldReadError("text_group_previous_focus_changed")


def _preview_adjacent_edit(handle, pid, window, previous, focused, prior_label, label, trace):
    from app.agent import windows_form_control_reader as forms

    trace["stage"] = "source_edit"
    if _focus_name(prior_label) == _focus_name(label) or not _plain_tab_edit(focused, prior_label):
        return None
    trace["stage"] = "scan"
    desktop, walker, wrap = forms._uia_factory()
    root = desktop.window(handle=handle).wrapper_object()
    if _top_window_handle(root) != handle or root.element_info.process_id != pid:
        raise forms.FormControlReadError("form_control_window_mismatch")
    nodes, scan = [], {}
    matches = forms._scan_controls(root, walker, wrap, _focus_name(label), "Edit", scan, window,
        normalize_name=_focus_name, include_aliases=True, scan_nodes=nodes)
    if len(matches) > 1:
        raise TextFieldReadError("text_group_label_ambiguous")
    if not scan.get("scan_complete") or not scan.get("provider_tree_valid"):
        return None
    trace["stage"] = "target_edit"
    if not matches or not _plain_tab_edit(matches[0], label):
        return None
    trace["stage"] = "source_order"
    target = matches[0]
    last = next(i for i, node in enumerate(nodes) if node is target)
    sources = [i for i, node in enumerate(nodes) if forms._control_type(node.element_info) == "Edit"
               and _focus_name(forms._control_name(node.element_info)) == _focus_name(prior_label)]
    if len(sources) != 1 or sources[0] >= last or not forms._same_element(nodes[sources[0]], focused):
        return None
    trace["stage"] = "scope"
    if not _same_tab_scope(focused, target, walker, wrap):
        return None
    trace["stage"] = "intervening_control"
    for node in nodes[sources[0] + 1:last]:
        if (forms._control_type(node.element_info) not in {"Text", "Image", "Group", "Pane", "Separator"}
                or not _explicit_uia_false(node.element_info.element.CurrentIsKeyboardFocusable)):
            return None
    trace["stage"] = "geometry"
    src = forms._describe(focused, handle, pid, window)
    dst = forms._describe(target, handle, pid, window)
    x, y, w, h = previous.control_bbox
    tx, ty, tw, th = (dst["bbox"][k] for k in ("x", "y", "w", "h"))
    if (tuple(src["runtime_id"]) != previous.runtime_id
            or tuple(src["bbox"][k] for k in ("x", "y", "w", "h")) != previous.control_bbox
            or not ((ty >= y + h and max(x, tx) < min(x + w, tx + tw))
                    or (tx >= x + w and max(y, ty) < min(y + h, ty + th)))):
        return None
    return {"runtime_id": dst["runtime_id"], "bbox": [tx, ty, tw, th]}


def probe_tab_focus_target(manager, handle, pid, label, previous, *, require_plain=False):
    """连续文本组合只接受当前焦点的确切标签，不猜 Tab 顺序、不扫描后自动点击。"""
    bound = manager.get_bound_window()
    if bound is None or bound.handle != handle or bound.process_id != pid:
        raise TextFieldReadError("text_field_window_binding_changed")
    window = _bound_rect(bound.rect)
    native = WindowsNativeIdentityReader(window_manager=manager)
    fact = validate_native_identity_fact(native.read_identity(handle),
        target_window_handle=handle, expected_process_id=pid)
    if window is None or fact is None:
        raise TextFieldReadError("text_field_window_binding_changed")
    if previous is not None and (previous.window_handle != handle or previous.process_id != pid
            or previous.process_create_time != fact["process_create_time"]
            or tuple(window) != previous.window_rect):
        raise TextFieldReadError("text_group_window_changed")
    wrapper = _focused_field()
    info = wrapper.element_info
    if info.control_type != "Edit" or not _has_keyboard_focus(wrapper):
        raise TextFieldReadError("text_group_focus_not_edit")
    normalize = lambda text: " ".join(text.split()).casefold() if isinstance(text, str) else ""
    if not normalize(label) or normalize(getattr(info.element, "CurrentName", None)) != normalize(label):
        raise TextFieldReadError("text_group_focus_label_mismatch")
    box = _relative_rect(info.rectangle, window)
    if box is None:
        raise TextFieldReadError("text_field_geometry_changed")
    reader = WindowsTextFieldReader(window_manager=manager, native_identity_reader=native)
    point = (box[0] + box[2] // 2, box[1] + box[3] // 2)
    description = reader._describe_target(wrapper, handle, pid, window, box, point)
    if require_plain:
        if not _plain_tab_edit(wrapper, label):
            raise TextFieldReadError("text_group_target_changed")
    else:
        _require_writable_hit_patterns(wrapper, "Edit")
    if previous is not None and description["runtime_id"] == previous.runtime_id:
        raise TextFieldReadError("text_group_focus_did_not_advance")
    reader._verify_binding(handle, pid, fact["process_create_time"], window)
    return {"runtime_id": list(description["runtime_id"]), "control_type": "Edit",
        "bbox": list(box), "window_handle": handle, "process_id": pid,
        "process_create_time": fact["process_create_time"], "window_rect": list(window)}


def _has_keyboard_focus(wrapper: Any) -> bool:
    # COM BOOL 可能返回整数 0/1；未知值不能按普通 truthiness 放行。
    value = getattr(wrapper.element_info.element, "CurrentHasKeyboardFocus", None)
    return type(value) in (bool, int) and value == 1


def _no_pattern_exception() -> type[Exception]:
    from pywinauto.uia_defines import NoPatternInterfaceError
    return NoPatternInterfaceError


def _selection(text_pattern: Any) -> tuple[int, int] | None:
    no_pattern = _no_pattern_exception()
    try:
        ranges = text_pattern.GetSelection()
        if ranges is None:
            raise TextFieldReadError("text_field_selection_unavailable")
        length = int(ranges.Length)
    except no_pattern:
        return None
    except TextFieldReadError:
        raise
    except Exception:
        raise TextFieldReadError("text_field_selection_unavailable") from None
    if length != 1:
        raise TextFieldReadError("text_field_selection_ambiguous")
    try:
        selected = ranges.GetElement(0)
        document = text_pattern.DocumentRange
        start_range = document.Clone()
        start_range.MoveEndpointByRange(TEXT_ENDPOINT_END, selected, TEXT_ENDPOINT_START)
        end_range = document.Clone()
        end_range.MoveEndpointByRange(TEXT_ENDPOINT_END, selected, TEXT_ENDPOINT_END)
        start, end = len(_require_text(start_range.GetText(-1))), len(_require_text(end_range.GetText(-1)))
    except Exception:
        raise TextFieldReadError("text_field_selection_unavailable") from None
    if start > end:
        raise TextFieldReadError("text_field_selection_invalid")
    return start, end


def _validate_request(field_id: str, capture_id: str, handle: int, pid: int, created: float,
                      window: tuple[int, int, int, int], bbox: tuple[int, int, int, int], point: tuple[int, int]) -> None:
    if (not isinstance(field_id, str) or not field_id or len(field_id) > 256
            or not isinstance(capture_id, str) or not capture_id or len(capture_id) > 256
            or type(handle) is not int or handle <= 0 or type(pid) is not int or pid <= 0
            or not isinstance(created, (float, int)) or isinstance(created, bool) or not math.isfinite(float(created)) or created <= 0
            or not _rect_valid(window) or not _rect_valid(bbox) or type(point) is not tuple or len(point) != 2
            or any(type(value) is not int for value in point) or not _contains_rect((0, 0, window[2], window[3]), bbox)
            or not _contains_point((0, 0, window[2], window[3]), point) or not _contains_point(bbox, point)):
        raise TextFieldReadError("text_field_read_request_invalid")


def _rect_valid(rect: object) -> bool:
    return type(rect) is tuple and len(rect) == 4 and all(type(item) is int for item in rect) and rect[2] > 0 and rect[3] > 0


def _within_focus_edge_rounding(current, original):
    """仅已绑定焦点读值使用；四条物理边各至多一像素，不调整点击坐标。"""
    if not _rect_valid(current) or not _rect_valid(original):
        return False
    left, top, width, height = current
    old_left, old_top, old_width, old_height = original
    return all(abs(new - old) <= 1 for new, old in zip(
        (left, top, left+width, top+height),
        (old_left, old_top, old_left+old_width, old_top+old_height)))


def _bound_matches(bound: Any, handle: int, process_id: int, expected: tuple[int, int, int, int]) -> bool:
    if bound is None or int(getattr(bound, "handle", 0)) != handle or getattr(bound, "process_id", None) != process_id:
        return False
    actual = _bound_rect(getattr(bound, "rect", None))
    return actual == expected


def _bound_rect(rect: Any) -> tuple[int, int, int, int] | None:
    try:
        return int(rect.left), int(rect.top), int(rect.right) - int(rect.left), int(rect.bottom) - int(rect.top)
    except Exception:
        return None


def _read_screen_rect(rect):
    try:
        return int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)
    except Exception:
        return None


def _relative_rect_from_screen(raw, window):
    if raw is None:
        return None
    left, top, right, bottom = raw
    result = (left - window[0], top - window[1], right - left, bottom - top)
    return result if _rect_valid(result) and _contains_rect((0, 0, window[2], window[3]), result) else None


def _relative_rect(rect: Any, window: tuple[int, int, int, int]) -> tuple[int, int, int, int] | None:
    return _relative_rect_from_screen(_read_screen_rect(rect), window)


def _contains_rect(outer: tuple[int, int, int, int], inner: tuple[int, int, int, int]) -> bool:
    return outer[0] <= inner[0] and outer[1] <= inner[1] and inner[0] + inner[2] <= outer[0] + outer[2] and inner[1] + inner[3] <= outer[1] + outer[3]


def _contains_point(rect: tuple[int, int, int, int], point: tuple[int, int]) -> bool:
    return rect[0] <= point[0] < rect[0] + rect[2] and rect[1] <= point[1] < rect[1] + rect[3]


def _bool_call(wrapper: Any, name: str) -> bool:
    try:
        return bool(getattr(wrapper, name)())
    except Exception:
        return False


def _explicit_true_call(wrapper: Any, name: str) -> bool:
    try:
        value = getattr(wrapper, name)()
    except Exception:
        return False
    return type(value) in (bool, int) and value == 1


def _explicit_uia_false(value: Any) -> bool:
    return type(value) in (bool, int) and value == 0


def _process_id(info: Any, element: Any) -> int | None:
    for source in (info, element):
        value = getattr(source, "process_id", None)
        if value is None:
            value = getattr(source, "CurrentProcessId", None)
        if type(value) is int and value > 0:
            return value
    return None


def _native_root_handle(hwnd: Any) -> int | None:
    """返回 Win32 GA_ROOT（不沿 owned-window 链返回 owner）。"""
    if type(hwnd) is not int or hwnd <= 0:
        return None
    try:
        value = int(ctypes.windll.user32.GetAncestor(hwnd, 2) or 0)
        return value if value > 0 else None
    except Exception:
        return None


def _top_window_handle(wrapper: Any) -> int | None:
    try:
        initial = wrapper.element_info
        pid = _process_id(initial, getattr(initial, "element", None))
        current = wrapper
        info = initial
        seen = set()
        # 虚拟控件只认最近可验证原生根，不能越过模态窗口找 owner。
        for _ in range(32):
            if info is None:
                return None
            current_pid = _process_id(info, getattr(info, "element", None))
            if pid is not None and current_pid != pid:
                return None
            # UIAElementInfo.handle also returns None on COM failure. A failed read
            # must not be mistaken for a virtual node and crossed to an owner.
            if type(info).__module__ == "pywinauto.uia_element_info":
                value = info.element.CurrentNativeWindowHandle
            else:
                value = getattr(info, "handle", _DIAGNOSTIC_UNSET)
                if value is _DIAGNOSTIC_UNSET:
                    value = getattr(current, "handle", 0)
            if value not in (None, 0):
                return _native_root_handle(value)
            if pid is None:
                return None
            runtime_id = getattr(info, "runtime_id", None)
            key = tuple(runtime_id) if isinstance(runtime_id, (tuple, list)) and runtime_id else id(current)
            if key in seen:
                return None
            seen.add(key)
            if type(info).__module__ == "pywinauto.uia_element_info":
                # 与 UIAWrapper.parent 同一 ControlView 父边。避免只为取 PID/RID/句柄
                # 反复构造父控件包装器（每级会再查询控件类型和 pattern）。
                info = info.parent
            else:
                current = current.parent()
                info = current.element_info if current is not None else None
        return None
    except Exception:
        return None


def _require_text(value: Any) -> str:
    if not isinstance(value, str):
        raise TextFieldReadError("text_field_value_unavailable")
    return value


__all__ = ["TextFieldReadError", "WindowsTextFieldReader"]
