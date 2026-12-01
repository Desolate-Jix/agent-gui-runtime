from copy import deepcopy

import pytest
from fastapi.testclient import TestClient

from app.function_memory.studio import FunctionStudio
from app.function_memory.studio_http import create_studio_app
from tests.test_function_memory_authoring import original
from tests.test_function_studio_review import studio_memory


@pytest.mark.parametrize("damage", ["missing", "bad_json", "bad_state", "missing_state", "digest"])
def test_one_broken_memory_does_not_disable_healthy_http_editor(studio_memory, damage):
    studio, catalog, healthy, _ = studio_memory
    other = deepcopy(healthy["definition"])
    other.update(memory_id="broken-memory", title="Other")
    broken = catalog.save(other)
    revision = broken["revision_sha256"]
    directory = catalog.root / broken["memory_id"]
    file = directory / "revisions" / (revision + ".json")
    if damage == "bad_state":
        (directory / "state.json").write_text("{}", encoding="utf-8")
    elif damage == "missing_state":
        (directory / "state.json").unlink()
    elif damage == "missing":
        file.unlink()
    elif damage == "digest":
        file.write_bytes(file.read_bytes().replace(b'"title":"Other"', b'"title":"Wrong"'))
    else:
        file.write_text("{", encoding="utf-8")
    with TestClient(create_studio_app(studio, origin="http://127.0.0.1:8123", token="test"),
                    base_url="http://127.0.0.1:8123", headers={"X-Studio-Token": "test"}) as client:
        response = client.get("/api/state")
        assert response.status_code == 200
        state = response.json()
        assert [item["memory_id"] for item in state["memories"]] == [healthy["memory_id"]]
        assert state["unavailable_memories"][0]["memory_id"] == broken["memory_id"]
        def open_entry(entry, selected):
            previous = {key: (selected or {}).get(key) for key in ("draft_id", "revision_sha256", "draft_edit_token")}
            return client.post("/api/actions", json={"action": "open_memory", "memory_id": entry["memory_id"],
                "revision_sha256": entry["revision_sha256"], "previous_draft": previous})
        opened = open_entry(healthy, state["draft"])
        assert opened.status_code == 200
        assert open_entry(broken, opened.json()["draft"]).status_code == 409
        assert client.get("/api/state").json()["draft"]["memory_id"] == healthy["memory_id"]


def test_corrupt_selected_revision_is_read_only_and_recovers_when_file_is_restored(studio_memory):
    studio, catalog, entry, _ = studio_memory
    newer = deepcopy(entry["definition"])
    newer["title"] += " extended"
    latest = catalog.save(newer, parent_revision_sha256=entry["revision_sha256"])
    studio.action({"action": "open_memory", "memory_id": latest["memory_id"],
                   "revision_sha256": latest["revision_sha256"]})
    file = catalog.root / latest["memory_id"] / "revisions" / (latest["revision_sha256"] + ".json")
    original_bytes = file.read_bytes()
    file.unlink()
    state = studio.state()
    assert state["draft"]["revision_sha256"] == latest["revision_sha256"]
    assert state["unavailable_memories"] == [{"memory_id": latest["memory_id"], "revision_sha256": latest["revision_sha256"]}]
    assert [r["revision_sha256"] for r in state["memories"][0]["revisions"]] == [entry["revision_sha256"]]
    assert state["revision_read_only"]
    assert not {"save_draft", "update_draft", "review_draft", "trial", "reuse", "enable"} & set(state["actions"])
    restarted = FunctionStudio(studio.root, studio.data_root)
    restored = restarted.state()
    assert restored["draft"]["draft_id"] == state["draft"]["draft_id"]
    assert restored["unavailable_memories"] == state["unavailable_memories"]
    assert restored["revision_read_only"] and "save_draft" not in restored["actions"]
    file.write_bytes(original_bytes)
    healthy = restarted.state()
    assert not healthy["unavailable_memories"]
    assert "review_draft" in healthy["actions"]
