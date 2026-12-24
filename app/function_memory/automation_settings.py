"""Shared, explicit opt-in for learning and reusing completed UI functions."""
from pathlib import Path

from app.core.artifact_paths import resolved_artifact_path
from app.core.json_snapshot import read_json_snapshot, write_json_snapshot
from .catalog import _exclusive


def learning_preferences(library_root: Path) -> tuple[bool, bool]:
    """Read both choices from one snapshot. Existing opt-ins remain local only."""
    path = resolved_artifact_path(library_root) / "function-memory" / "automation-settings.json"
    try:
        value = read_json_snapshot(path)
    except (OSError, ValueError):
        return False, False
    if (type(value) is not dict or value.get("schema_version") != "function_memory_automation.v1"
            or value.get("learning_enabled") is not True):
        return False, False
    return True, value.get("live_assistance_enabled") is True


def learning_enabled(library_root: Path) -> bool:
    return learning_preferences(library_root)[0]


def live_assistance_enabled(library_root: Path) -> bool:
    return learning_preferences(library_root)[1]


def _write(root: Path, learning: bool, live: bool) -> None:
    write_json_snapshot(root / "automation-settings.json", {
        "schema_version": "function_memory_automation.v1", "learning_enabled": learning,
        "live_assistance_enabled": learning and live})


def set_learning_enabled(library_root: Path, enabled: bool) -> None:
    if type(enabled) is not bool:
        raise ValueError("function_memory_learning_enabled_invalid")
    root = resolved_artifact_path(library_root) / "function-memory"
    with _exclusive(root):
        _write(root, enabled, enabled and live_assistance_enabled(library_root))


def set_live_assistance_enabled(library_root: Path, enabled: bool) -> None:
    if type(enabled) is not bool:
        raise ValueError("function_memory_live_assistance_enabled_invalid")
    root = resolved_artifact_path(library_root) / "function-memory"
    with _exclusive(root):
        learning = learning_enabled(library_root)
        if enabled and not learning:
            raise ValueError("function_memory_learning_required")
        _write(root, learning, enabled)


__all__ = ["learning_preferences", "learning_enabled", "set_learning_enabled",
           "live_assistance_enabled", "set_live_assistance_enabled"]
