"""Let the original Agent interpret settled teaching evidence in its shared Studio."""
import base64
import json

from mcp.types import CallToolResult, ImageContent, TextContent

from app.learning_memory.receipt_adapter import content_hash


_BINDING = ("draft_id", "revision_sha256", "draft_edit_token")


def _summary(state):
    draft = state.get("draft")
    if not draft:
        return {"draft": None}
    return {
        **{key: draft.get(key) for key in _BINDING},
        "memory_id": draft.get("memory_id"), "dirty": draft["dirty"],
        "title": draft["title"], "goal": draft["goal"],
        "agent_prepares": draft["agent_prepares"], "business_checklist": draft["business_checklist"],
        "steps": [{**{key: row.get(key) for key in ("step_id", "label", "kind", "boxes", "teaching", "result_instruction")},
                   **{key: row[key] for key in ("observed_action", "replay_status", "gaps") if key in row}}
                  for row in draft["steps"]],
        "can_prepare": "prepare_recording" in state["actions"],
        "can_decide": "apply_teaching_decision" in state["actions"],
    }


def _handle(studio, request):
    action = request.get("action")
    with studio.lock, studio._storage():
        state = studio.state()
        if action == "get" and set(request) == {"action"}:
            return _summary(state), []
        if action == "open_saved":
            if set(request) != {"action", "memory_id", "revision_sha256", "previous_draft"}:
                raise ValueError("studio_teaching_request_invalid")
            previous = request["previous_draft"]
            if previous is None:
                previous = dict.fromkeys(_BINDING)
            if type(previous) is not dict or set(previous) != set(_BINDING):
                raise ValueError("studio_teaching_request_invalid")
            current = state["draft"]
            if current and current["dirty"]:
                raise ValueError("studio_teaching_unsaved_edits")
            if (current and current.get("memory_id") == request["memory_id"]
                    and current.get("revision_sha256") == request["revision_sha256"]
                    and request["revision_sha256"]):
                return _summary(state), []
            opened = studio.action({"action": "open_memory", "memory_id": request["memory_id"],
                "revision_sha256": request["revision_sha256"], "previous_draft": previous},
                require_switch_binding=True)
            return _summary(opened), []
        if action not in ("prepare", "inspect", "decide", "context"):
            raise ValueError("studio_teaching_request_invalid")
        draft = state["draft"]
        if not draft or any(key not in request or request[key] != draft.get(key) for key in _BINDING):
            raise ValueError("studio_teaching_draft_changed")
        fields = {"action", *_BINDING}
        binding = {key: draft.get(key) for key in _BINDING}
        if action == "context":
            if set(request) != fields | {"preparation_instruction", "result_instruction"}:
                raise ValueError("studio_teaching_request_invalid")
            updates = {}
            for field, key in (("agent_prepares", "preparation_instruction"), ("business_checklist", "result_instruction")):
                text = request[key]
                if not isinstance(text, str) or not text.strip():
                    raise ValueError("studio_teaching_instruction_missing")
                updates[field] = list(draft[field])
                if text.strip() not in updates[field]:
                    updates[field].append(text.strip())
            edit = {key: draft[key] for key in ("title", "goal", "steps")}
            return _summary(studio.action({"action": "update_draft", **binding, **edit, **updates})), []
        if action == "prepare":
            if set(request) != fields:
                raise ValueError("studio_teaching_request_invalid")
            return _summary(studio.action({"action": "prepare_recording", **binding})), []

        step_id = request.get("step_id")
        row = next((row for row in draft["steps"] if row["step_id"] == step_id), None)
        if row is None:
            raise ValueError("studio_teaching_step_missing")
        _, receipt, physical = studio._teaching_source(row)
        digest = content_hash(receipt)
        if action == "inspect":
            if set(request) != fields | {"step_id"}:
                raise ValueError("studio_teaching_request_invalid")
            images, views = [], []
            for role in ("before", "after"):
                if not row.get(role):
                    views.append({"role": role, "status": "missing", "reason": (receipt.get(role) or {}).get("reason")})
                    continue
                raw = studio.image_bytes(row[role]["url"].removeprefix("/api/images/"))
                images.append(ImageContent(type="image", mimeType="image/png", data=base64.b64encode(raw).decode("ascii")))
                views.append({"role": role, **receipt[role]["image_size"]})
            return {**binding, "step_id": step_id, "goal": draft["goal"], "label": row["label"],
                    "receipt_sha256": digest, "action": physical, "boxes": row.get("boxes"),
                    **({"click": physical} if physical.get("kind") == "click" else {}),
                    "teaching": row.get("teaching"), "gaps": receipt.get("gaps", []), "views": views}, images
        kind = request.get("kind")
        if kind == "fixed_control":
            decision_fields = ("label", "boxes")
            if "result_instruction" in request:
                decision_fields += ("result_instruction",)
        elif kind == "task_input":
            decision_fields = ("preparation_instruction",)
        else:
            raise ValueError("studio_teaching_decision_kind_invalid")
        if (set(request) != fields | {"step_id", "receipt_sha256", "kind", *decision_fields}
                or request["receipt_sha256"] != digest):
            raise ValueError("studio_teaching_decision_evidence_mismatch")
        return _summary(studio.action({"action": "apply_teaching_decision", **binding,
            "step_id": step_id, "kind": kind, **{key: request[key] for key in decision_fields}})), []


def register_teaching_tool(server, studio):
    def instant_teaching(request: dict) -> CallToolResult:
        try:
            value, images = _handle(studio, request)
        except (KeyError, TypeError, ValueError, OSError) as error:
            message = str(error) if isinstance(error, ValueError) else "studio_teaching_evidence_unavailable"
            return CallToolResult(isError=True, content=[TextContent(type="text", text=message)])
        return CallToolResult(content=[TextContent(type="text", text=json.dumps(value, ensure_ascii=False)), *images])

    server.add_tool(instant_teaching, name="instant_teaching", description=(
        "Interpret the user's manual demonstration after Studio stops recording. get returns the active draft, steps, "
        "goal, agent_prepares and three binding fields draft_id/revision_sha256/draft_edit_token. "
        "To show a saved revision in the shared workbench, call open_saved(memory_id,revision_sha256,previous_draft). "
        "Use the three binding fields from get as previous_draft, or null when get reports no draft. "
        "Opening a saved revision preserves unsaved work and sends no desktop input. Supply all three "
        "on later calls. context(preparation_instruction,result_instruction) appends how to select this task's data "
        "and what business effect to verify, including data already selected before recording. prepare generates "
        "suggestions for a previous recording. inspect(step_id) returns the "
        "available original before/after PNGs in that order, missing view reasons, observed action and receipt_sha256. "
        "Compare the click with the user's goal. Decide whether it chooses this task's data/selection, or invokes a "
        "reusable software feature. For a leading variable step use decide(step_id,receipt_sha256,kind='task_input',"
        "preparation_instruction). For a stable control use decide(step_id,receipt_sha256,kind='fixed_control',label,"
        "boxes={target_bbox,anchor_bbox,after_bbox}) with [left,top,width,height] in original pixels. When the effect "
        "moves with task data, include result_instruction specifying what Main must judge on the current screenshot; "
        "the demonstrated after box remains teaching evidence. Check that the "
        "result is attributable to the control. Leave a step unresolved if evidence is ambiguous. Use the returned "
        "binding after each edit. Draft edits only; save, trial and reuse remain separate Studio actions."))
