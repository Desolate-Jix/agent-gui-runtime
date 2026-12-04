"""Read the real recovery overlay under ordinary Win32 path limits."""
import json

import pytest

from app.core.artifact_paths import artifact_io_path
from app.desktop_review.workflow_project import WorkflowProjectService
from app.desktop_review.workspace import DesktopReviewError
from app.learning_memory.workspace import MemoryWorkspace
from scripts.check_image_feature_closure import _fresh_learning
from scripts.payload_health_temp import payload_health_temporary_directory
from tests.test_screenshot_deep_paths import win32_long_paths_disabled


@pytest.mark.parametrize("damage", [None, "invalid_json", "changed_content"])
def test_recovery_project_snapshot_uses_extended_io_and_keeps_validation(win32_long_paths_disabled, damage):
    # The installed health check uses this ordinary process TEMP, not pytest's
    # deeper root. This reproduces the overlay actually reached on that route.
    with payload_health_temporary_directory(prefix="image-closure-") as root:
        directory = root / "recovery" / "learned"
        directory.mkdir(parents=True)
        _, library_root, draft, _ = _fresh_learning(directory)
        with MemoryWorkspace(library_root) as library:
            program = library.load_workflow_program(draft["workflow_id"])
            projects = WorkflowProjectService(library)
            snapshot_id = program["project_snapshot_id"]
            overlay = projects._directory(draft["workflow_id"]) / "revisions" / (snapshot_id[-64:] + ".json")
            assert len(str(overlay)) > 260 and not str(overlay).startswith("\\\\?\\")
            if damage is not None:
                raw = artifact_io_path(overlay).read_text(encoding="utf-8-sig")
                value = json.loads(raw)
                value["title"] += " changed outside the saved revision"
                artifact_io_path(overlay).write_text("[]" if damage == "invalid_json" else json.dumps(value), encoding="utf-8")
                with pytest.raises(DesktopReviewError, match="overlay"):
                    projects.load_snapshot(snapshot_id)
            else:
                loaded = projects.load_snapshot(snapshot_id)
                assert loaded["snapshot_id"] == snapshot_id and loaded["artifact_is_authorization"] is False
