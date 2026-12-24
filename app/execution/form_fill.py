"""有界表单编排：复用受控单步，逐字段验证；禁止自动提交和重放。"""
import json
import re
import unicodedata
from datetime import date
from time import perf_counter, sleep
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

from app.core.observation_policy import DEFAULT_NAVIGATION_RENDER_GRACE_MS
from app.core.vision_admission_contract import AgentCommandCancelled
from app.runtime_activity import feedback
from .input_sequence import _action_data, run_input_sequence


def _nonblank(value):
    if not value.strip():
        raise ValueError("form field strings must not be blank")
    return value


Label = Annotated[str, Field(min_length=1, max_length=500), AfterValidator(_nonblank)]
Text = Annotated[str, Field(min_length=1, max_length=20000), AfterValidator(_nonblank)]
Goal = Annotated[str, Field(min_length=1, max_length=2000), AfterValidator(_nonblank)]


def _iso_date(value):
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value) is None:
        raise ValueError("date value must be ISO YYYY-MM-DD")
    try:
        date.fromisoformat(value)
    except ValueError as error:
        raise ValueError("date value must be a real calendar date") from error
    return value


ISODate = Annotated[str, AfterValidator(_iso_date)]


class _StrictField(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class TextField(_StrictField):
    kind: Literal["text"]
    field_goal: Goal
    text: Text
    clear_existing: bool = True
    label: Label | None = None
    tab_group: Label | None = None


class DateField(_StrictField):
    kind: Literal["date"]
    field_goal: Goal
    value: ISODate
    format: Literal["YYYY-MM-DD", "DD/MM/YYYY", "MM/DD/YYYY"]


class DropdownField(_StrictField):
    kind: Literal["dropdown"]
    label: Label
    option: Label


class CheckboxField(_StrictField):
    kind: Literal["checkbox"]
    label: Label
    checked: bool


class RadioField(_StrictField):
    kind: Literal["radio"]
    label: Label


FormField = Annotated[TextField | DateField | DropdownField | CheckboxField | RadioField,
    Field(discriminator="kind")]


class FormFillRequest(_StrictField):
    fields: list[FormField] = Field(min_length=1, max_length=32)
    text_navigation: Literal["auto", "recognize_each", "tab_sequence", "tab_groups"] = "auto"

    @model_validator(mode="after")
    def check_tab_group(self):
        if self.text_navigation != "tab_groups" and any(
                isinstance(item, TextField) and item.tab_group is not None for item in self.fields):
            raise ValueError("tab_group requires text_navigation=tab_groups")
        if self.text_navigation == "tab_sequence":
            if any(not isinstance(item, TextField) or not item.label for item in self.fields):
                raise ValueError("tab_sequence requires only text fields with exact accessible labels")
            labels = [" ".join(item.label.split()).casefold() for item in self.fields]
            if len(labels) != len(set(labels)):
                raise ValueError("tab_sequence requires distinct field labels")
        elif self.text_navigation == "tab_groups":
            previous_group, labels = None, set()
            for item in self.fields:
                group = item.tab_group if isinstance(item, TextField) else None
                if group is None or group != previous_group:
                    labels = set()
                if group is not None:
                    if not item.label:
                        raise ValueError("tab_groups requires exact labels for grouped text fields")
                    key = " ".join(item.label.split()).casefold()
                    if key in labels:
                        raise ValueError("each consecutive tab group requires distinct field labels")
                    labels.add(key)
                previous_group = group
        return self


class FormFillInterrupted(ValueError):
    pass


def _option_matches(options, requested):
    """精确项优先；仅允许唯一大小写/空白等价项，不做子串或近似语义匹配。"""
    exact = [item for item in options if item.get("label") == requested]
    if exact:
        return exact, "exact"
    def normalized(value):
        return " ".join(unicodedata.normalize("NFC", value).split()).casefold() if isinstance(value, str) else None
    key = normalized(requested)
    return [item for item in options if normalized(item.get("label")) == key], "case_whitespace"


def _automatic_text(field):
    return (isinstance(field, TextField) and bool(field.label) and field.clear_existing
            and not any(ch in field.text + field.label for ch in "\r\n\t"))


def run_form_fill(coordinator, target, request, *, persist=None):
    """串行执行已声明字段；状态未知即中断，保留最后尝试的原始回执。"""
    spec = FormFillRequest.model_validate(request)
    if target is None:
        raise ValueError("select a target window before form_fill")
    started = perf_counter()
    automatic = spec.text_navigation == "auto"
    previous_text = None
    previous_group = None
    result = {"contract_version": "form_fill_v1", "status": "running", "phase": "starting",
        "fields": [], "completed_fields": [], "interrupted_at": None,
        "action_executed": False, "capture": None, "observation": {"status": "not_requested"},
        "task_effect_verified": None, "automatic_retry_allowed": False, "error": None}
    result.update(requested_fields=len(spec.fields), text_navigation=spec.text_navigation,
                  text_only=all(isinstance(item, TextField) for item in spec.fields))

    def checkpoint():
        result["remaining_fields"] = [i for i in range(len(spec.fields)) if i not in result["completed_fields"]]
        # remaining_fields 包含可能已写入的中断项。单列尚未进入的后缀，不授权自动重试。
        result["unattempted_fields"] = list(range(len(result["fields"]), len(spec.fields)))
        if result["fields"]:
            row = result["fields"][-1]
            states = [step.get("action_executed") for step in row["steps"]]
            row["action_executed"] = True if True in states else None if None in states else False
        result["total_ms"] = round((perf_counter() - started) * 1000, 3)
        if persist is not None:
            persist(result)

    def merge_action(value):
        if value is True:
            result["action_executed"] = True
        elif value is None and result["action_executed"] is not True:
            result["action_executed"] = None

    def frames(receipt):
        if result["capture"] is None:
            result["capture"] = receipt.get("capture")
        result["observation"] = receipt.get("observation") or {"status": "unavailable"}

    def enabled(snapshot):
        # The original reader returned enabled controls only. Never treat
        # an explicit unknown value as evidence of readiness.
        state = snapshot.get("enabled", True)
        if type(state) is not bool:
            raise FormFillInterrupted("form_control_unavailable")
        return state

    def action(row, name, goal, field, before, option=None):
        from app.agent.windows_form_control_reader import read_form_control
        from app.core.local_control_target import LocalControlTarget, LocalControlTargetError
        def current_control():
            at = perf_counter()
            try:
                current = read_form_control(coordinator, target, field.label, field.kind,
                    expected_runtime_id=before["runtime_id"], observe_disabled=True)
                if not enabled(current):
                    raise LocalControlTargetError("form_control_disabled")
                if option is not None:
                    matches, _ = _option_matches(current.get("options", []), field.option)
                    if len(matches) != 1 or not enabled(matches[0]):
                        raise LocalControlTargetError("form_option_not_ready")
                return current
            finally:
                # 属于 action 耗时的子项，不再重复计入字段 read_ms。
                row.setdefault("action_read_timings", []).append({"name": name,
                    "elapsed_ms": round((perf_counter() - at) * 1000, 3)})
        binding = LocalControlTarget(current_control, before, expected_option=option)
        result["phase"] = name
        result["observation"] = {"status": "unavailable", "reason": "action_in_progress"}
        step = {"name": name, "operation": "execute_recognition_plan",
            "status": "dispatching", "action_executed": None}
        row["steps"].append(step)
        checkpoint()
        at = perf_counter()
        try:
            receipt = coordinator.execute_local_step(target_window_handle=target["handle"],
                target_process_id=target["process_id"], operation="execute_recognition_plan",
                request={"goal": goal, "click_kind": "single"},
                include_observation=True, observation_wait_ms=0, control_target=binding)
        except AgentCommandCancelled:
            raise
        except Exception:
            step["status"] = "result_unknown"
            merge_action(None)
            raise
        finally:
            step["elapsed_ms"] = round((perf_counter() - at) * 1000, 3)
        step.update(status=receipt.get("phase"), receipt=receipt)
        frames(receipt)
        data = _action_data(receipt)
        dispatched = (data.get("execution_path") or {}).get("action_executed", data.get("action_executed"))
        step["action_executed"] = dispatched if type(dispatched) is bool else None
        merge_action(step["action_executed"])
        checkpoint()
        if (receipt.get("response") or {}).get("success") is not True or dispatched is not True:
            reason = ((data.get("control_target_check") or {}).get("error_code")
                or ((receipt.get("response") or {}).get("error") or {}).get("code"))
            raise FormFillInterrupted(reason or "form_input_not_confirmed")
        binding.verify_receipt(data.get("selected_click_point"), data.get("selected_click_point_coordinate_space"))
        if not (result["observation"].get("capture") or {}).get("sha256"):
            raise FormFillInterrupted("form_observation_unavailable")
        return receipt

    def current_state_unavailable(row, reason):
        row["check"] = {"status": "unavailable", "reason": reason}
        # 读取异常和未知状态都不能用旧后图代表当前窗口；历史图留在原单步回执。
        result["observation"] = {"status": "unavailable", "error_code": reason,
            "reason": "current_form_state_unavailable",
            "next_action": "capture_current_state_without_replaying_input",
            "automatic_retry_allowed": False}

    def read(row, field, before=None, receipt=None, *, resample=False):
        from app.agent.windows_form_control_reader import read_form_control
        result["phase"] = "read_control" if before is None else "check_control"
        if not resample:
            checkpoint()
        at = perf_counter()
        try:
            snapshot = read_form_control(coordinator, target, field.label, field.kind,
                expected_runtime_id=None if before is None else before["runtime_id"], observe_disabled=True)
            row.setdefault("reads", []).append(snapshot)
            if not snapshot.get("runtime_id"):
                raise FormFillInterrupted("form_control_runtime_id_unavailable")
            if before is not None:
                for key in ("runtime_id", "window_identity", "window_rect", "source", "kind", "label"):
                    if snapshot.get(key) != before.get(key):
                        raise FormFillInterrupted("form_control_" + key + "_changed")
                if receipt is not None and receipt.get("target_identity") != before.get("window_identity"):
                    raise FormFillInterrupted("form_control_window_identity_changed")
            return snapshot
        except AgentCommandCancelled:
            raise
        except Exception as error:
            current_state_unavailable(row, reason_code(error))
            from app.agent.windows_form_control_reader import FormControlReadError
            if isinstance(error, FormControlReadError) and getattr(error, "diagnostics", None):
                # 仅透传读取器白名单结构，不接受其他供应方异常自带的内容。
                row["check"]["diagnostics"] = error.to_reference()["diagnostics"]
                result["observation"]["diagnostics"] = error.to_reference()["diagnostics"]
            raise
        finally:
            row.setdefault("check_timings", []).append({"name": "read_control" if before is None else "check_control",
                "elapsed_ms": round((perf_counter() - at) * 1000, 3)})
            if not resample:
                checkpoint()

    def reason_code(error):
        return str(error) if isinstance(error, FormFillInterrupted) else getattr(error,
            "reason_code", "form_fill_failed")

    def matched(row, snapshot, *, already=False):
        row["check"] = {"status": "matched", "source": snapshot["source"],
            "runtime_id": snapshot["runtime_id"], "already_satisfied": already}

    def checked(snapshot):
        if snapshot.get("state_available") is not True or type(snapshot.get("checked")) is not bool:
            raise FormFillInterrupted("form_control_state_unavailable")
        return snapshot["checked"]

    def dropdown_value(row, snapshot):
        # 原生值与明确选中项必须相容；不能挑其中一条证明填写成功。
        selected = [item["label"] for item in snapshot.get("options", []) if item.get("selected") is True]
        value = snapshot.get("value")
        if selected and (len(selected) != 1 or value not in (None, selected[0])):
            row["check"] = {"status": "mismatch", "source": snapshot["source"]}
            raise FormFillInterrupted("form_control_selection_conflict")
        return selected[0] if selected else value

    @feedback("waiting_ui")
    def check_result(row, field, before, receipt=None, expected=None, *, pending_option=None):
        """Read only. A disabled target may become ready, but never dispatch on a stale sample."""
        name = "wait_option" if pending_option is not None else "wait_control"
        confirmed = True
        # Never let a second read legitimize an uncertain dispatch. Older
        # receipts without closed-scope evidence retain one immediate check.
        if receipt is not None:
            name = row["steps"][-1]["name"]
            confirmed = receipt.get("local_input_scope_closed")
            if receipt.get("phase") != "returned" or confirmed is False:
                raise FormFillInterrupted("form_input_not_confirmed")
        budget = DEFAULT_NAVIGATION_RENDER_GRACE_MS if confirmed is True else 0
        check = {"action": name, "samples": 0, "budget_ms": budget, "status": "rejected"}
        row.setdefault("result_checks", []).append(check)
        start = perf_counter()
        deadline = start + budget / 1000
        cancelled = getattr(coordinator, "form_wait_cancelled", None)
        stop = getattr(coordinator, "_cancel_wait", None)

        def guard():
            if (callable(cancelled) and cancelled()) or (stop is not None and stop.is_set()):
                check["status"] = "cancelled"
                raise FormFillInterrupted("agent_command_cancelled")

        def mismatch(reason):
            row["check"] = {"status": "mismatch", "source": before["source"], "reason": reason}
            raise FormFillInterrupted(reason)

        first_match = None
        hits = 0
        try:
            for attempt in range(16):
                guard()
                if attempt and perf_counter() >= deadline:
                    break
                check["samples"] += 1
                current = before if receipt is None and not attempt else read(
                    row, field, before, receipt, resample=attempt > 0)
                guard()
                if not enabled(current):
                    ready, reason = False, "form_control_disabled"
                elif name == "wait_control":
                    ready = True
                    reason = "form_control_disabled"
                elif name == "set_state":
                    ready = checked(current) is expected
                    reason = "form_control_state_mismatch"
                else:
                    expanded = current.get("expanded")
                    if type(expanded) is not bool:
                        raise FormFillInterrupted("form_control_expansion_unavailable")
                    value = dropdown_value(row, current)
                    origin = dropdown_value(row, before)
                    if name in ("open_dropdown", "wait_option"):
                        if value != origin:
                            mismatch("form_control_value_changed")
                        options = current.get("options", [])
                        ready = expanded and bool(options)
                        reason = "form_option_not_visible" if expanded else "form_control_not_expanded"
                        if pending_option is not None and not ready:
                            mismatch(reason)
                        if ready:
                            matches, _ = _option_matches(options, expected)
                            if len(matches) != 1:
                                row["available_options"] = [item.get("label") for item in options][:64]
                                mismatch("form_option_ambiguous" if matches else "form_option_not_visible")
                            if pending_option is not None and any(matches[0].get(key) != pending_option.get(key)
                                    for key in ("label", "runtime_id", "bbox", "native_popup")):
                                mismatch("form_option_identity_changed")
                            if not enabled(matches[0]):
                                pending_option = matches[0]
                                ready, reason = False, "form_option_disabled"
                    else:
                        if value not in (origin, expected):
                            mismatch("form_control_value_mismatch")
                        ready = value == expected and not expanded
                        reason = "form_control_not_collapsed" if value == expected else "form_control_value_mismatch"

                if budget and perf_counter() >= deadline:
                    break
                if ready:
                    # The option is checked again by LocalControlTarget at dispatch.
                    # Wait across three distinct observations for a final value.
                    if first_match is not None and current.get("bbox") != first_match.get("bbox"):
                        mismatch("form_control_bbox_changed")
                    hits += 1
                    if hits >= 3 or receipt is None or name == "open_dropdown" or not budget:
                        check["status"] = "confirmed"
                        return current
                    first_match = current
                elif first_match is not None:
                    mismatch("form_control_result_reverted")
                elif not budget:
                    mismatch(reason)
                delay = .1 if ready else min(.05 * (attempt + 1), .2)
                if perf_counter() + delay >= deadline:
                    break
                sleep(delay)
            check["status"] = "timed_out"
            mismatch("form_control_confirmation_timeout" if first_match is not None else reason)
        finally:
            check["elapsed_ms"] = round((perf_counter() - start) * 1000, 3)
            if (check["status"] != "confirmed" and check["samples"] > 1
                    and result["observation"].get("status") == "captured"):
                # A late failure can invalidate the immediate frame. Keep the
                # actual check reason and the original evidence in the step.
                result["observation"] = {"status": "unavailable", "reason": "form_control_result_unconfirmed",
                    "automatic_retry_allowed": False, "next_action": "capture_current_state_without_replaying_input"}

    def fill_control(row, field):
        before = read(row, field)
        if not enabled(before):
            before = check_result(row, field, before)
        quoted_label = json.dumps(field.label, ensure_ascii=False)
        if field.kind in ("checkbox", "radio"):
            desired = field.checked if field.kind == "checkbox" else True
            if checked(before) is desired:
                matched(row, before, already=True)
                return
            noun = "checkbox" if field.kind == "checkbox" else "radio button"
            receipt = action(row, "set_state", f"Click the {noun} labelled {quoted_label}", field, before)
            after = check_result(row, field, before, receipt, desired)
        else:
            if dropdown_value(row, before) == field.option:
                matched(row, before, already=True)
                return
            if type(before.get("expanded")) is not bool:
                raise FormFillInterrupted("form_control_expansion_unavailable")
            opened = before
            if before["expanded"] is False:
                receipt = action(row, "open_dropdown", f"Click the dropdown labelled {quoted_label}", field, before)
                opened = check_result(row, field, before, receipt, field.option)
            options, match_kind = _option_matches(opened.get("options", []), field.option)
            if len(options) != 1:
                row["available_options"] = [item.get("label") for item in opened.get("options", [])][:64]
                raise FormFillInterrupted("form_option_not_visible" if not options else "form_option_ambiguous")
            if not enabled(options[0]):
                opened = check_result(row, field, opened, expected=field.option, pending_option=options[0])
                options, match_kind = _option_matches(opened["options"], field.option)
            resolved_option = options[0]["label"]
            row["option_match"] = {"requested": field.option, "resolved": resolved_option, "method": match_kind}
            quoted_option = json.dumps(resolved_option, ensure_ascii=False)
            receipt = action(row, "select_option",
                f"Click the option {quoted_option} in the open dropdown labelled {quoted_label}",
                field, opened, options[0])
            after = check_result(row, field, before, receipt, resolved_option)
        matched(row, after)

    def fill_text(row, field, text):
        nonlocal previous_text
        result["observation"] = {"status": "unavailable", "reason": "action_in_progress"}
        result["phase"] = "text"

        def progress(child):
            row["steps"] = child["steps"]
            row["check"] = child["input_check"]
            # 子序列终态先保留在原件中，字段核验与 completed_fields 一次发布。
            row["status"] = "interrupted" if child["status"] == "interrupted" else "running"
            row["error"] = child.get("error")
            row["input_sequence"] = child
            row["check_timings"] = child.get("check_timings", [])
            result["phase"] = child["phase"]
            frames(child)
            merge_action(child["action_executed"])
            # 成功时由外层立即写入含 completed_fields 和计时的完整字段。
            if child["status"] != "completed":
                checkpoint()

        def completed(snapshot, kind):
            nonlocal previous_text
            previous_text = (snapshot, kind)

        grouped = (spec.text_navigation == "tab_sequence" or spec.text_navigation == "tab_groups"
                   and isinstance(field, TextField) and field.tab_group is not None)
        options = {}
        if grouped:
            options = {"_tab_from": previous_text, "_expected_label": field.label, "_on_field_complete": completed}
        elif automatic and _automatic_text(field):
            options["_on_field_complete"] = completed
            row["navigation_route"] = "recognize_each"
            owner_call = getattr(getattr(coordinator, "_owner", None), "call", None)
            if (previous_text is not None and previous_text[1] == "Edit" and callable(owner_call)
                    and callable(getattr(coordinator, "_windows", None))):
                from app.agent.windows_text_field_reader import preview_tab_target
                start = perf_counter()
                trace = {}
                try:
                    candidate = owner_call(lambda: preview_tab_target(
                        coordinator._windows(), target["handle"], target["process_id"],
                        previous_text[0].identity, spec.fields[row["index"] - 1].label, field.label,
                        diagnostics=trace))
                finally:
                    row["navigation_probe_ms"] = round((perf_counter() - start) * 1000, 3)
                    row["navigation_route"] = "probe_" + trace.get("stage", "unavailable")
                if candidate is not None:
                    row["navigation_route"] = "tab_candidate"
                    options.update(_tab_from=previous_text, _expected_label=field.label, _tab_preview=candidate)
                else:
                    row["navigation_route"] = "recognize_each_" + trace.get("stage", "unavailable")
        # 显式标签优先，避免名称里的 input/field 被误当成语法而截断。
        goal = (f"Click the input labelled {json.dumps(field.label, ensure_ascii=False)}"
                if isinstance(field, TextField) and field.label else field.field_goal)
        child = run_input_sequence(coordinator, target, {"field_goal": goal,
            "text": text, "clear_existing": True if field.kind == "date" else field.clear_existing,
            "submit_search": False},
                    persist=progress, _prefer_current_uia=isinstance(field, TextField) and bool(field.label),
                    _declared_label=field.label if isinstance(field, TextField) else None,
            **options)
        if row.get("input_sequence") is not child:
            progress(child)
        if child["status"] != "completed":
            raise FormFillInterrupted((child.get("error") or {}).get("code", "form_text_interrupted"))
        if row["check"].get("status") != "matched":
            raise FormFillInterrupted("form_date_readback_unmatched" if field.kind == "date"
                                      else "form_text_readback_unmatched")

    field_started = None

    def field_timing(row):
        total = (perf_counter() - field_started) * 1000
        action_ms = sum(step.get("elapsed_ms", 0) for step in row["steps"])
        read_ms = sum(check.get("elapsed_ms", 0) for check in row.get("check_timings", []))
        navigation_ms = row.get("navigation_probe_ms", 0)
        row["timings"] = {"field_total_ms": round(total, 3), "action_ms": round(action_ms, 3),
            "read_ms": round(read_ms, 3),
            **({"navigation_probe_ms": navigation_ms} if "navigation_probe_ms" in row else {}),
            "other_ms": round(max(0, total - action_ms - read_ms - navigation_ms), 3)}

    try:
        for index, field in enumerate(spec.fields):
            field_started = perf_counter()
            group = field.tab_group if isinstance(field, TextField) else None
            if automatic and not _automatic_text(field):
                previous_text = None
            if spec.text_navigation == "tab_groups":
                # 仅同一连续显式组内传递焦点；控件、未分组字段和新组均重新识别。
                if group is None or group != previous_group:
                    previous_text = None
                previous_group = group
            row = {"index": index, "kind": field.kind, "status": "running", "steps": [],
                "check": {"status": "not_checked"}, "error": None}
            result["fields"].append(row)
            if field.kind == "text":
                fill_text(row, field, field.text)
            elif field.kind == "date":
                year, month, day = field.value.split("-")
                display_text = {"YYYY-MM-DD": f"{year}-{month}-{day}",
                    "DD/MM/YYYY": f"{day}/{month}/{year}",
                    "MM/DD/YYYY": f"{month}/{day}/{year}"}[field.format]
                fill_text(row, field, display_text)
                row["check"].update(value=field.value, display_format=field.format,
                    display_text=display_text)
            else:
                fill_control(row, field)
            row["status"] = "completed"
            result["completed_fields"].append(index)
            field_timing(row)
            checkpoint()
        result.update(status="completed", phase="returned",
            next_action="inspect_returned_image_and_judge_task_effect")
    except AgentCommandCancelled as error:
        # 仅取消发生在下一次派发前、且前缀回执齐全时，才能把等待中的占位项
        # 与已派发的原件分列。未知派发仍由 worker 以未决事实保留。
        confirm = getattr(coordinator, "form_cancellation_before_dispatch", None)
        if (not callable(confirm) or not row["steps"] or row["steps"][-1]["status"] != "dispatching"
                or "receipt" in row["steps"][-1]):
            raise
        steps = [step for entry in result["fields"] for step in entry["steps"]]
        reason = confirm(error, steps[:-1])
        if not reason:
            raise
        pending = row["steps"].pop()
        row["cancelled_before_dispatch"] = {**pending, "status": "cancelled", "action_executed": False}
        failure = {"code": reason, "type": type(error).__name__}
        row.update(status="interrupted", error=failure)
        if "input_sequence" in row:
            row["input_sequence"].update(status="interrupted", interrupted_at=result["phase"], error=failure)
        field_timing(row)
        result.update(status="interrupted", interrupted_at=row["index"], error=failure,
            observation={"status": "unavailable", "reason": reason},
            next_action="inspect_partial_fields_and_current_state_before_a_new_command")
    except Exception as error:
        failure = {"code": reason_code(error), "type": type(error).__name__}
        if failure["code"] in {"form_control_state_unavailable", "form_control_expansion_unavailable"}:
            current_state_unavailable(row, failure["code"])
        row.update(status="interrupted", error=row.get("error") or failure)
        field_timing(row)
        result.update(status="interrupted", interrupted_at=row["index"], error=row["error"],
            next_action="inspect_partial_fields_and_current_state_before_a_new_command")
        last = (row["steps"][-1].get("receipt") or {}) if row["steps"] else {}
        rejection = ((last.get("response") or {}).get("error") or {}).get("code")
        if rejection == "target_point_occluded" or failure["code"] in {
                "form_control_window_mismatch", "form_control_window_changed", "form_control_window_identity_changed",
                "input_sequence_target_changed", "text_group_window_changed", "target_point_occluded"}:
            # 遮挡不证明弹出了文件框。交回调用方核对当前窗口，不切窗、不重放。
            result["next_action"] = "discover_and_verify_current_window_before_explicit_selection"
    finally:
        checkpoint()
    return result
