from __future__ import annotations

import json
from pathlib import Path

from app.core.artifact_paths import artifact_io_path, resolved_artifact_path
from app.core.runtime_artifacts import runtime_output_directory
from app.trace.transition import TransitionRecord

TRANSITIONS_DIR = Path("logs/app-transitions")


class TransitionMemory:
    def __init__(self, base_dir: Path | None = None) -> None:
        self._base_dir = base_dir
        if base_dir is not None:
            artifact_io_path(base_dir).mkdir(parents=True, exist_ok=True)

    @property
    def base_dir(self) -> Path:
        return (self._base_dir if self._base_dir is not None else runtime_output_directory(
            "logs/app-transitions", legacy_path=TRANSITIONS_DIR))

    @base_dir.setter
    def base_dir(self, value: Path) -> None:
        self._base_dir = value

    def save(self, record: TransitionRecord) -> str:
        path = self.base_dir / f"{record.transition_id}.json"
        artifact_io_path(path.parent).mkdir(parents=True, exist_ok=True)
        artifact_io_path(path).write_text(json.dumps(record.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        return str(path.resolve() if str(path).startswith(("\\\\?\\", "\\\\.\\")) else resolved_artifact_path(path))


transition_memory = TransitionMemory()
