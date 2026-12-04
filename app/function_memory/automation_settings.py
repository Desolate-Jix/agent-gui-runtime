"""Shared, explicit opt-in for learning and reusing completed UI functions."""
from pathlib import Path

from app.core.artifact_paths import resolved_artifact_path
from app.core.json_snapshot import read_json_snapshot, write_json_snapshot
from .catalog import _exclusive


def learning_enabled(library_root: Path) -> bool:
    """Missing or unreadable opt-in never enables learning or reuse."""
    path = resolved_artifact_path(library_root) / "function-memory" / "automation-settings.json"
    try:
        value = read_json_snapshot(path)
    except (OSError, ValueError):
        return False
    return (type(value) is dict and value.get("schema_version") == "function_memory_automation.v1"
            and value.get("learning_enabled") is True)


def set_learning_enabled(library_root: Path, enabled: bool) -> None:
    if type(enabled) is not bool:
        raise ValueError("function_memory_learning_enabled_invalid")
    root = resolved_artifact_path(library_root) / "function-memory"
    with _exclusive(root):
        write_json_snapshot(root / "automation-settings.json", {
            "schema_version": "function_memory_automation.v1", "learning_enabled": enabled})


__all__ = ["learning_enabled", "set_learning_enabled"]
