"""Value-free progress for the caller. Never grants permission to retry input."""
import re


def _object(value):
    return value if isinstance(value, dict) else {}


def summarize_text_batch(receipt):
    """Project only opaque IDs and progress from a full or compact receipt.

    read_back means all text checks matched. The caller still verifies the
    page. Interrupted indices may already have received input.
    """
    outer = _object(receipt)
    worker = _object(outer.get("agent_command", outer.get("result")))
    if worker.get("contract_version") != "agent_command.v1":
        worker = {}
    summary = {"status": "unverified", "completed_fields": [], "automatic_retry_allowed": False,
               "task_effect_verified": None}
    for name in ("request_id", "original_request_id", "current_status_request_id", "command_id"):
        value = outer.get(name, worker.get("command_id") if name == "command_id" else None)
        if isinstance(value, str) and re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,79}", value):
            summary[name] = value
    if outer.get("status") != "returned":
        if outer.get("status") in ("pending", "result_unknown", "not_found", "failed", "not_submitted"):
            summary["status"] = outer["status"]
        return summary
    if outer.get("command_id", worker.get("command_id")) != worker.get("command_id"):
        return summary
    state = worker.get("status")
    if state in ("running", "awaiting_grounding", "awaiting_field_review", "awaiting_pre_action_review",
                 "failed", "cancelled"):
        summary["status"] = state
    result = _object(worker.get("result"))
    source = result or _object(worker.get("progress"))
    form = source if source.get("contract_version") == "form_fill_v1" else _object(source.get("form"))
    count, rows = form.get("requested_fields"), form.get("fields")
    if (form.get("text_navigation") not in ("tab_groups", "auto") or type(count) is not int or not 1 <= count <= 32
            or type(rows) is not list or len(rows) > count):
        return summary
    if (form.get("text_only") is False or not rows
            or (form.get("text_navigation") == "auto" and len(rows) < count and form.get("text_only") is not True)
            or any(not isinstance(row, dict) or row.get("kind") != "text" for row in rows)):
        return summary
    summary["requested_fields"] = count
    done = []
    for i, row in enumerate(rows):
        if (type(row.get("index")) is not int or row["index"] != i
                or row.get("status") != "completed" or _object(row.get("check")).get("status") != "matched"):
            break
        done.append(i)
    if done != form.get("completed_fields"):
        return summary
    summary["completed_fields"] = done
    if result and form.get("unattempted_fields") == list(range(len(rows), count)):
        summary["unattempted_fields"] = list(range(len(rows), count))
    stopped = form.get("interrupted_at")
    if type(stopped) is int and len(done) == stopped < len(rows):
        summary["interrupted_at"] = stopped
    if (state == "completed" and result and form.get("status") == "completed"
            and not worker.get("cancel_requested") and not worker.get("dispatch_in_progress")
            and not form.get("error") and stopped is None and len(done) == count):
        summary["status"] = "read_back"
    return summary
