"""An Agent can present an exact saved revision in the in-process shared Studio."""
from copy import deepcopy

from tests.test_function_memory_authoring import original
from tests.test_function_memory_image_editor import _save_original
from tests.test_function_studio_shared_http import call, initialize, shared, ui_headers, value


def test_present_exact_revision_from_mcp_survives_refresh_without_starting_excel(shared, original, tmp_path):
    _app, client, session, token = shared
    catalog, entry, _ = _save_original((original[0], tmp_path / "memory-library", *original[2:]))
    changed = deepcopy(entry["definition"])
    changed["title"] += " v2"
    later = catalog.save(changed, parent_revision_sha256=entry["revision_sha256"])
    owner = initialize(client, token)
    ui = ui_headers(client)

    def present(revision, previous):
        return call(client, token, owner, "instant_teaching", {"request": {"action": "open_saved",
            "memory_id": entry["memory_id"], "revision_sha256": revision, "previous_draft": previous}})

    opened = value(present(entry["revision_sha256"], None))
    assert opened["memory_id"] == entry["memory_id"] and opened["revision_sha256"] == entry["revision_sha256"]
    assert value(present(entry["revision_sha256"], None))["draft_id"] == opened["draft_id"]
    page = client.get("/api/state", headers=ui).json()
    assert page["revision_read_only"] and page["draft"]["revision_sha256"] == entry["revision_sha256"]
    assert page["draft"]["steps"][0]["after"]["url"]
    assert present(later["revision_sha256"], None).json()["result"]["isError"]
    binding = {key: opened[key] for key in ("draft_id", "revision_sha256", "draft_edit_token")}
    assert value(present(later["revision_sha256"], binding))["revision_sha256"] == later["revision_sha256"]
    assert session.start_calls == 0 and not session.submissions


def test_present_preserves_unsaved_studio_edits(shared, original, tmp_path):
    app, client, session, token = shared
    _, entry, _ = _save_original((original[0], tmp_path / "memory-library", *original[2:]))
    owner = initialize(client, token)
    draft = app.studio.action({"action": "new_draft", "title": "In progress", "goal": "Keep these edits"})["draft"]
    binding = {key: draft.get(key) for key in ("draft_id", "revision_sha256", "draft_edit_token")}
    response = call(client, token, owner, "instant_teaching", {"request": {"action": "open_saved",
        "memory_id": entry["memory_id"], "revision_sha256": entry["revision_sha256"], "previous_draft": binding}})
    result = response.json()["result"]
    assert result["isError"] and result["content"][0]["text"] == "studio_teaching_unsaved_edits"
    preserved = app.studio.state()["draft"]
    assert preserved["draft_id"] == draft["draft_id"] and preserved["dirty"] and preserved["title"] == "In progress"
    assert session.start_calls == 0 and not session.submissions
