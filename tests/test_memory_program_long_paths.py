"""Real graph/program storage under Windows' default ordinary-path limit."""
from base64 import b64encode
from contextlib import closing
from copy import deepcopy
from io import BytesIO
import json
import os
from pathlib import Path

from PIL import Image
import pytest

from app.core.artifact_paths import artifact_io_path, read_artifact_bytes
from app.desktop_review.graph_revision import GraphRevisionService, _resolved_path
from app.desktop_review.workspace import DesktopReviewError, NativeReviewFacade
from app.learning_memory.workflow_program import WorkflowProgramService
from tests.test_workflow_program import Library, WORKFLOW, program_service


def _root(tmp_path, spelling):
    root = tmp_path / "memory-library"
    if spelling != "standard":
        while len(str(root)) < 285:
            root /= "nested-library-location"
    if spelling == "explicit_namespace" and os.name == "nt":
        root = Path("\\\\?\\" + str(root))
    return root


class Inbox:
    def __init__(self):
        stream = BytesIO()
        Image.new("RGB", (32, 20), "white").save(stream, "PNG")
        self.png = stream.getvalue()
        self.batch = {"contract_version": "agent_link_v1", "idempotency_key": "fixture-batch",
                      "batch_id": "fixture-batch", "title": "Saved graph", "learning_outcome": "completed",
                      "screenshots": [{"screenshot_id": "screen", "png_base64": b64encode(self.png).decode()}],
                      "interfaces": [{"interface_id": "home", "screenshot_id": "screen",
                                      "meaning": "Home", "regions": []}],
                      "relationships": [], "steps": [], "issues": []}

    def reviewer_call(self, token, operation, arguments):
        assert token == "fixture-only" and operation == "get_batch"
        assert arguments == {"task_id": "fixture-task", "batch_id": "fixture-batch"}
        return {"staging_only": True, "source": "untrusted_external", "batch": deepcopy(self.batch)}


@pytest.mark.parametrize("spelling", ["standard", "deep"])
def test_graph_create_edit_reopen_and_original_evidence_at_long_paths(tmp_path, spelling, windows_default_max_path):
    root, inbox = _root(tmp_path, spelling), Inbox()
    with closing(NativeReviewFacade(inbox, "fixture-only", root)) as facade:
        first = facade.create_graph_revision("fixture-task", "fixture-batch", 0)
        logical = first["logical_workflow_id"]
        graphs = GraphRevisionService(facade)
        version = graphs._revision_path(logical, first["content_sha256"])
        assert len(str(version)) > 260
        assert not str(version).startswith("\\\\?\\")
        original_bytes = read_artifact_bytes(version)
        graphs._write_committed(first)
        assert read_artifact_bytes(version) == original_bytes
        operation = {"type": "update_node_meaning", "node_id": first["graph"]["nodes"][0]["node_id"],
                     "meaning": "Human edited home"}
        second = graphs.apply(logical, 1, first["content_sha256"], operation, "edit-home")
        assert graphs.apply(logical, 1, first["content_sha256"], operation, "edit-home") == second
        with pytest.raises(DesktopReviewError, match="idempotency_key"):
            graphs.apply(logical, 1, first["content_sha256"], {**operation, "meaning": "Other"}, "edit-home")
        assert graphs.load(logical, 1) == first
        evidence = graphs.node_evidence(logical, second["revision"], second["content_sha256"], operation["node_id"])
        assert evidence["screenshot"]["png_bytes"] == inbox.png
        assert evidence["artifact_is_authorization"] is False
        assert evidence["execute_binding_enabled"] is False
    with closing(NativeReviewFacade(inbox, "fixture-only", root)) as reopened:
        assert reopened.load_graph_revision(logical) == second
        assert reopened.load_graph_revision(logical, 1) == first


@pytest.mark.parametrize("damage, message", [
    ("head_missing", "头指针缺失"), ("head_corrupt", "头指针损坏"),
    ("revision_missing", "修订文件缺失"), ("revision_corrupt", "内容摘要不匹配"),
    ("source_corrupt", "原始批次证据缺失或被篡改"), ("image_corrupt", "截图证据缺失或被篡改"),
])
def test_long_graph_damage_never_rebuilds_or_overwrites_history(tmp_path, damage, message, windows_default_max_path):
    with closing(NativeReviewFacade(Inbox(), "fixture-only", _root(tmp_path, "deep"))) as facade:
        graph = facade.create_graph_revision("fixture-task", "fixture-batch", 0)
        graphs, logical = GraphRevisionService(facade), graph["logical_workflow_id"]
        path = {"head_missing": graphs._head_path(logical), "head_corrupt": graphs._head_path(logical),
                "revision_missing": graphs._revision_path(logical, graph["content_sha256"]),
                "revision_corrupt": graphs._revision_path(logical, graph["content_sha256"]),
                "source_corrupt": facade._artifact_root / graph["source_refs"]["original_batch_path"],
                "image_corrupt": facade._artifact_root / graph["source_refs"]["screenshots"][0]["path"]}[damage]
        if damage.endswith("missing"):
            artifact_io_path(path).unlink()
        elif damage == "revision_corrupt":
            changed = deepcopy(graph)
            changed["graph"]["workflow"]["goal"] = "Changed without digest"
            artifact_io_path(path).write_text(json.dumps(changed), encoding="utf-8")
        else:
            artifact_io_path(path).write_bytes(b"corrupt")
        damaged = None if damage.endswith("missing") else read_artifact_bytes(path)
        with pytest.raises(DesktopReviewError, match=message):
            graphs._load_head(logical, required=False)
        if damaged is None:
            assert not artifact_io_path(path).exists()
        else:
            assert read_artifact_bytes(path) == damaged
        if damage == "revision_corrupt":
            with pytest.raises(DesktopReviewError, match="拒绝覆盖"):
                graphs._write_committed(graph)
            assert read_artifact_bytes(path) == damaged


@pytest.mark.parametrize("spelling", ["standard", "deep", "explicit_namespace"])
def test_long_program_save_reopen_idempotency_and_history(program_service, tmp_path, spelling, windows_default_max_path):
    root = _root(tmp_path, spelling)
    programs = WorkflowProgramService(Library(root / "desktop-review"))
    first = programs.load(WORKFLOW)
    definition = deepcopy(first["definition"])
    definition["steps"][1]["action"]["goal"] = "Return home"
    saved = programs.save(WORKFLOW, first["content_sha256"], definition, "save-one")
    version = programs._dir(WORKFLOW) / "versions" / (saved["program_id"] + ".json")
    assert len(str(version)) > 260
    raw = read_artifact_bytes(version)
    assert programs.root == root / "desktop-review" / "workflow-projects"
    reopened = WorkflowProgramService(Library(root / "desktop-review"))
    assert reopened.load(WORKFLOW) == saved
    assert reopened.save(WORKFLOW, first["content_sha256"], definition, "save-one") == saved
    with pytest.raises(ValueError, match="idempotency_conflict"):
        reopened.save(WORKFLOW, first["content_sha256"], first["definition"], "save-one")
    with pytest.raises(ValueError, match="stale_revision"):
        reopened.save(WORKFLOW, first["content_sha256"], definition, "save-stale")
    edited = deepcopy(definition)
    edited["title"] = "Next revision"
    newer = reopened.save(WORKFLOW, saved["content_sha256"], edited, "save-two")
    assert newer["revision"] == 2
    assert reopened.load(WORKFLOW, saved["program_id"]) == saved
    assert reopened.load(WORKFLOW) == newer
    assert read_artifact_bytes(version) == raw
    if spelling == "explicit_namespace" and os.name == "nt":
        assert _resolved_path(version) == version.resolve()
        assert str(_resolved_path(version)).startswith("\\\\?\\")


@pytest.mark.parametrize("damage, message", [
    ("head", "task_program_file_invalid"), ("missing_version", "task_program_file_invalid"),
    ("version", "task_program_integrity_invalid"),
])
def test_long_program_corruption_is_rejected_without_silent_draft(program_service, tmp_path, damage, message, windows_default_max_path):
    programs = WorkflowProgramService(Library(_root(tmp_path, "deep") / "desktop-review"))
    draft = programs.load(WORKFLOW)
    definition = deepcopy(draft["definition"])
    definition["steps"][1]["action"]["goal"] = "Return home"
    saved = programs.save(WORKFLOW, draft["content_sha256"], definition, "save-one")
    directory = programs._dir(WORKFLOW)
    path = directory / "head.json" if damage == "head" else directory / "versions" / (saved["program_id"] + ".json")
    if damage == "missing_version":
        artifact_io_path(path).unlink()
        damaged = None
    else:
        changed = deepcopy(saved)
        changed["definition"]["title"] = "Corrupted program"
        damaged = b"corrupt" if damage == "head" else json.dumps(changed).encode()
        artifact_io_path(path).write_bytes(damaged)
    with pytest.raises(ValueError, match=message):
        programs.load(WORKFLOW)
    assert (read_artifact_bytes(path) if artifact_io_path(path).exists() else None) == damaged
