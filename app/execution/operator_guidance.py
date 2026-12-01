"""Controlled explanations only; never evidence, authority, or replay advice."""


HINTS = {
    "review_before_action": (("Click awaits main review", "Review bound image to continue"),
                             ("当前点击等待主 Agent 审核", "查看绑定截图后决定是否继续")),
    "review_result": (("Result needs main review", "Review evidence to continue"),
                      ("执行结果等待主 Agent 审核", "查看原结果，避免重复操作")),
    "input_not_sent": (("Input was not dispatched", "Inspect the rejection details"),
                       ("尚未派发输入", "先查看拒绝原因")),
    "input_sent": (("Input has been dispatched", "Follow the result receipt"),
                   ("输入已派发", "以结果核验回执为准")),
    "outcome_unknown": (("Input/result not confirmed", "Inspect evidence; do not repeat"),
                        ("输入或结果尚未确认", "查看原回执，不要重复操作")),
    "cleanup_pending": (("Cleanup not yet confirmed", "Wait for cleanup confirmation"),
                        ("清理尚未确认", "等待清理结算，暂不重开任务")),
}


def guidance_code(state):
    if not isinstance(state, dict):
        return None
    status, runner, phase = state.get("status"), state.get("runner_state"), state.get("phase")
    status = status if type(status) is str else None
    runner = runner if type(runner) is str else None
    phase = phase if type(phase) is str else None
    wait_reason = state.get("wait_reason")
    wait_reason = wait_reason if type(wait_reason) is str else None
    if phase == "cleanup_pending" or status == "cleanup_pending":
        return "cleanup_pending"
    if (status in {"result_unknown", "uncertain"} or runner == "uncertain"
            or runner == "waiting" and wait_reason in {"result_unknown", "uncertain"}
            or state.get("original_input_status") == "result_unknown"):
        return "outcome_unknown"
    if status == "awaiting_pre_action_review":
        return "review_before_action"
    if status == "awaiting_field_review":
        return "review_result"
    if runner == "waiting" and wait_reason == "verification_required":
        packet = state.get("review_packet")
        if isinstance(packet, dict) and packet.get("schema") == "pre_action_review_packet.v1":
            return "review_before_action"
        return None if state.get("observation_pending") is True else "review_result"
    if state.get("action_executed") is False and status in {"failed", "cancelled", "rejected", "rejected_before_dispatch", "interrupted"}:
        return "input_not_sent"
    if status in {"failed", "cancelled", "blocked", "recovery_paused", "interrupted"}:
        # Cancellation or a failed transport does not prove that input stopped.
        return "outcome_unknown"
    if (state.get("action_executed") is True and status == "completed" and runner != "completed"
            and state.get("task_effect_verified") is not True):
        return "input_sent"
    return None


def operator_guidance(state, language="en"):
    code = guidance_code(state)
    if code is None:
        return None
    title, next_step = HINTS[code][int(language == "zh-CN")]
    return {"code": code, "message": title, "next_step": next_step,
        "informational_only": True, "authorizes_action": False, "automatic_retry_allowed": False}
