"""跨应用的动作后渲染宽限；等待不是加载完成或动作成功的证明。"""

DEFAULT_NAVIGATION_RENDER_GRACE_MS = 2000
MAX_RENDER_GRACE_MS = 2000

_NAVIGATION_ACTIONS = frozenset({
    "open_detail", "open_apply_flow", "back", "close_modal",
    "execute_recognition_plan", "press_enter",
})


def grounding_observation_mode(mode, condition) -> str:
    """Only the runtime can infer an automatic transition. Explicit loading always waits."""
    if mode not in (None, "loading", "local_transition"):
        raise ValueError("grounding_observation_mode_invalid")
    if condition is not None:
        if mode is not None:
            raise ValueError("grounding_observation_mode_conflict")
        return "condition"
    return mode or "automatic"


def automatic_click_candidate(operation, request):
    """Only unmodified one-shot recognition clicks may opt into an internal point probe."""
    return (operation == "execute_recognition_plan" and request.get("click_kind") == "single"
        and request.get("task") == "click_target" and request.get("agent_mode") == "execute"
        and request.get("capture_live") is True and request.get("dry_run") is False
        and request.get("max_execution_attempts") == 1 and request.get("enable_post_click_verification") is True
        and not request.get("metadata") and all(request.get(key) is None for key in
            ("capture_roi", "target_memory", "selection_intent", "learning_mode", "image_path", "observe_trace_path")))


def resolve_render_grace_ms(action: str, override: int | None = None) -> int:
    if override is not None:
        if type(override) is not int or not 0 <= override <= MAX_RENDER_GRACE_MS:
            raise ValueError("observation_wait_ms must be an integer between 0 and 2000")
        return override
    return DEFAULT_NAVIGATION_RENDER_GRACE_MS if action in _NAVIGATION_ACTIONS else 0


def local_action_observation_kind(operation: str, request: dict) -> str:
    # 只选择观察时机，不校验动作或赋予按键权限。
    return "press_enter" if operation == "press_key" and request.get("key") == "Enter" else operation
