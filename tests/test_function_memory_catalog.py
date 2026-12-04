"""Offline immutable revisions and review/trial/activation admission."""
from copy import deepcopy
from hashlib import sha256
import json
import multiprocessing
from threading import Timer

import pytest

from app.function_memory import FunctionMemoryCatalog
from app.core.artifact_paths import artifact_io_path


def test_long_windows_root_shares_revisions_and_preserves_immutable_content(tmp_path):
    root = tmp_path
    while len(str(root)) < 280:
        root /= "ordinary-directory-segment"
    catalog = FunctionMemoryCatalog(root)
    shared = FunctionMemoryCatalog(artifact_io_path(root))
    entry = catalog.save(definition())
    revision = entry["revision_sha256"]
    assert shared.root == catalog.root
    assert shared.list_revisions(entry["memory_id"]) == [entry]
    assert shared.browse_revisions() == ([[entry]], [])
    assert shared.list() == [entry]
    reviewed = shared.review(entry["memory_id"], revision, reviewer_kind="agent",
                             reviewer_id="test", reason="Checked the source evidence.")
    assert catalog.get(entry["memory_id"], revision) == reviewed
    with pytest.raises(ValueError, match="activation_required"):
        catalog.compile(entry["memory_id"], revision, {"query": "new"}, mode="reuse")


def definition():
    verification = {"kind": "agent_judgment", "decision_condition": "The requested record is visible."}
    return {"schema_version": "function_memory.v1", "memory_id": "record-search", "title": "Find a record",
        "application": {"executable_name": "Records.exe", "window_class": "RecordsWindow"},
        "parameters": {"query": {"type": "string", "required": True},
                       "confirm": {"type": "boolean", "required": False, "default": False},
                       "count": {"type": "integer", "required": False}},
        "plan": {"schema_version": "task_plan.v3", "title": "Search", "goal": "The requested record is visible.",
            "steps": [{"step_id": "search", "action": {"kind": "input_sequence", "field_goal": "Search field",
                "text": {"source": "input", "name": "query"}, "clear_existing": True, "submit_search": True},
                "verification": deepcopy(verification)}],
            "completion": {"step_id": "search", "verification": verification}}}


def reviewed(catalog, value=None):
    entry = catalog.save(definition() if value is None else value)
    return catalog.review(entry["memory_id"], entry["revision_sha256"], reviewer_kind="user",
                          reviewer_id="owner", reason="Reviewed each action and final condition.")


def test_automatic_save_publishes_one_reviewed_revision_and_respects_ownership(tmp_path):
    from app.function_memory.automation_settings import set_learning_enabled
    catalog = FunctionMemoryCatalog(tmp_path / "function-memory")
    review = {"reviewer_kind": "runtime", "reviewer_id": "verified-plan-learning",
              "reason": "Verified the original screenshot-backed task."}
    original = definition()
    with pytest.raises(ValueError, match="automatic_learning_disabled"):
        catalog.save(original, automatic_review=review)
    assert catalog.list() == []
    set_learning_enabled(tmp_path, True)
    entry = catalog.save(original, automatic_review=review)
    assert entry["status"] == "reviewed" and entry["review"] == review
    assert catalog.save(original, automatic_review=review) == entry
    edited = deepcopy(original)
    edited["title"] = "Edited by the operator"
    draft = catalog.save(edited, parent_revision_sha256=entry["revision_sha256"])
    for value in (original, edited):
        with pytest.raises(ValueError, match="automatic_revision_changed"):
            catalog.save(value, automatic_review=review)
    assert catalog.get(original["memory_id"]) == draft


def activate(catalog, entry):
    plan = catalog.compile(entry["memory_id"], entry["revision_sha256"], {"query": "REC-007"})
    enabled = catalog.enable(entry["memory_id"], entry["revision_sha256"], validation_run_id="trial-1",
                             validate_run=lambda run_id: plan)
    return enabled, plan


def test_explicit_review_trial_activation_and_safe_reopen(tmp_path):
    catalog = FunctionMemoryCatalog(tmp_path)
    original = definition()
    draft = catalog.save(original)
    revision = sha256(json.dumps(original, ensure_ascii=False, sort_keys=True,
                                separators=(",", ":"), allow_nan=False).encode()).hexdigest()
    assert draft["revision_sha256"] == revision
    assert draft["status"] == "draft" and draft["review"] is None
    original["plan"]["title"] = "mutated outside"
    with pytest.raises(ValueError, match="review_required"):
        catalog.compile("record-search", revision, {"query": "REC-007"})
    entry = reviewed(catalog)
    with pytest.raises(ValueError, match="activation_required"):
        catalog.compile("record-search", revision, {"query": "REC-007"}, mode="reuse")
    enabled, trial = activate(catalog, entry)
    assert enabled["status"] == "enabled" and enabled["validation_run_id"] == "trial-1"
    assert trial["inputs"] == {"query": "REC-007", "confirm": False}
    assert trial["function_memory"] == {"schema_version": "function_memory_binding.v1",
        "memory_id": "record-search", "revision_sha256": revision, "mode": "trial"}
    reused = catalog.compile("record-search", revision, {"query": "REC-008", "count": 2}, mode="reuse")
    assert reused["inputs"]["count"] == 2 and reused["function_memory"]["mode"] == "reuse"
    reused["steps"][0]["action"]["text"]["name"] = "external-mutation"
    enabled["definition"]["plan"]["title"] = "another mutation"
    assert FunctionMemoryCatalog(tmp_path).get("record-search")["definition"] == definition()
    assert catalog.compile("record-search", revision, {"query": "REC-007"}) == trial


def test_new_revision_is_draft_and_preserves_enabled_revision(tmp_path):
    catalog = FunctionMemoryCatalog(tmp_path)
    first, _ = activate(catalog, reviewed(catalog))
    edited = definition()
    edited["title"] = "Find a record, revised"
    with pytest.raises(ValueError, match="parent_revision_conflict"):
        catalog.save(edited)
    second = catalog.save(edited, parent_revision_sha256=first["revision_sha256"])
    assert second["status"] == "draft" and second["review"] is None
    assert second["enabled_revision_sha256"] == first["revision_sha256"]
    assert second["parent_revision_sha256"] == first["revision_sha256"]
    assert catalog.get("record-search")["revision_sha256"] == second["revision_sha256"]
    assert catalog.get("record-search", first["revision_sha256"])["definition"] == definition()
    assert catalog.compile("record-search", first["revision_sha256"], {"query": "X"}, mode="reuse")
    second = catalog.review("record-search", second["revision_sha256"], reviewer_kind="agent",
                            reviewer_id="reviewer", reason="Checked revised title and existing flow.")
    activate(catalog, second)
    assert catalog.get("record-search", first["revision_sha256"])["status"] == "reviewed"
    with pytest.raises(ValueError, match="activation_required"):
        catalog.compile("record-search", first["revision_sha256"], {"query": "X"}, mode="reuse")


def test_duplicate_save_is_idempotent_and_does_not_repoint_latest(tmp_path):
    catalog = FunctionMemoryCatalog(tmp_path)
    first = reviewed(catalog)
    second_definition = definition()
    second_definition["title"] = "Changed"
    second = catalog.save(second_definition, parent_revision_sha256=first["revision_sha256"])
    assert catalog.save(definition())["revision_sha256"] == first["revision_sha256"]
    assert catalog.get("record-search")["revision_sha256"] == second["revision_sha256"]


@pytest.mark.parametrize("inputs,error", [({}, "required_input_missing"),
    ({"query": "X", "unknown": "Y"}, "inputs_unknown"),
    ({"query": True}, "input_type_invalid"), ({"query": "X", "count": True}, "input_type_invalid"),
    ({"query": "X", "confirm": 1}, "input_type_invalid"),
    ({"query": "X", "count": 1.0}, "input_type_invalid")])
def test_strict_parameters_reject_before_plan_compile(tmp_path, inputs, error):
    catalog = FunctionMemoryCatalog(tmp_path)
    entry = reviewed(catalog)
    with pytest.raises(ValueError, match=error):
        catalog.compile("record-search", entry["revision_sha256"], inputs)


@pytest.mark.parametrize("change", ["unknown_reference", "reference_extra", "wrong_reference_type", "bad_default",
    "nonfinite", "nonjson", "nonstring_key", "template_inputs", "template_binding", "unknown_field", "bad_action"])
def test_definition_rejects_bad_schema_references_and_json(tmp_path, change):
    value = definition()
    if change == "unknown_reference":
        value["plan"]["steps"][0]["action"]["text"]["name"] = "unknown"
    elif change == "reference_extra":
        value["plan"]["steps"][0]["action"]["text"]["fallback"] = "X"
    elif change == "wrong_reference_type":
        value["parameters"]["query"]["type"] = "integer"
    elif change == "bad_default":
        value["parameters"]["confirm"]["default"] = 0
    elif change == "nonfinite":
        value["parameters"]["count"]["default"] = float("nan")
    elif change == "nonjson":
        value["parameters"]["count"]["default"] = (1, 2)
    elif change == "nonstring_key":
        value["parameters"][7] = {"type": "string", "required": False}
    elif change == "template_inputs":
        value["plan"]["inputs"] = {}
    elif change == "template_binding":
        value["plan"]["function_memory"] = {}
    elif change == "unknown_field":
        value["success"] = True
    else:
        value["plan"]["steps"][0]["action"]["kind"] = "type_arbitrary_keys"
    with pytest.raises(ValueError):
        FunctionMemoryCatalog(tmp_path).save(value)
    assert not list(tmp_path.rglob("state.json"))


@pytest.mark.parametrize("memory_id", ["../outside", "a/b", "a\\b", ".", "", "x" * 161])
def test_identifiers_cannot_escape_catalog_root(tmp_path, memory_id):
    value = definition()
    value["memory_id"] = memory_id
    with pytest.raises(ValueError):
        FunctionMemoryCatalog(tmp_path).save(value)
    with pytest.raises(ValueError):
        FunctionMemoryCatalog(tmp_path).get(memory_id)


@pytest.mark.parametrize("mutation", ["binding", "mode", "plan", "success_flag", "no_plan"])
def test_enable_reconstructs_authoritative_trial_plan(tmp_path, mutation):
    catalog = FunctionMemoryCatalog(tmp_path)
    entry = reviewed(catalog)
    trial = catalog.compile("record-search", entry["revision_sha256"], {"query": "X"})
    if mutation == "binding":
        trial["function_memory"]["revision_sha256"] = "0" * 64
    elif mutation == "mode":
        trial["function_memory"]["mode"] = "reuse"
    elif mutation == "plan":
        trial["steps"][0]["action"]["field_goal"] = "Other field"
    elif mutation == "success_flag":
        trial["success"] = True
    else:
        trial = {"success": True}
    with pytest.raises(ValueError, match="validation_plan"):
        catalog.enable("record-search", entry["revision_sha256"], validation_run_id="trial-1",
                       validate_run=lambda run_id: trial)
    assert catalog.get("record-search")["status"] == "reviewed"


def test_failed_authoritative_validator_does_not_activate(tmp_path):
    catalog = FunctionMemoryCatalog(tmp_path)
    entry = reviewed(catalog)
    def reject(run_id):
        assert run_id == "trial-1"
        raise ValueError("run_not_completed")
    with pytest.raises(ValueError, match="run_not_completed"):
        catalog.enable("record-search", entry["revision_sha256"], validation_run_id="trial-1", validate_run=reject)
    assert catalog.get("record-search")["enabled_revision_sha256"] is None


def test_disable_is_terminal_and_does_not_fall_back_to_older_revision(tmp_path):
    catalog = FunctionMemoryCatalog(tmp_path)
    entry, trial = activate(catalog, reviewed(catalog))
    disabled = catalog.disable("record-search", entry["revision_sha256"])
    assert disabled["status"] == "disabled" and disabled["enabled_revision_sha256"] is None
    for mode in ("trial", "reuse"):
        with pytest.raises(ValueError, match="disabled"):
            catalog.compile("record-search", entry["revision_sha256"], {"query": "X"}, mode=mode)
    with pytest.raises(ValueError, match="disabled"):
        catalog.review("record-search", entry["revision_sha256"], reviewer_kind="user", reviewer_id="owner", reason="Retry")
    with pytest.raises(ValueError, match="disabled"):
        catalog.enable("record-search", entry["revision_sha256"], validation_run_id="trial-1", validate_run=lambda _: trial)


def test_list_filters_application_and_returns_full_independent_snapshots(tmp_path):
    catalog = FunctionMemoryCatalog(tmp_path)
    entry = reviewed(catalog)
    found = catalog.list(application="records.EXE")
    assert found == [entry]
    assert catalog.list(application={"window_class": "RecordsWindow"}) == [entry]
    assert catalog.list(application="other.exe") == []
    found[0]["definition"]["title"] = "external"
    assert catalog.list()[0]["definition"]["title"] == "Find a record"


def _disk_snapshot(root):
    return {path.relative_to(root).as_posix(): (path.read_bytes(), path.stat().st_mtime_ns)
            for path in root.rglob("*") if path.is_file()}


def test_revision_list_finds_still_enabled_old_version_without_changing_latest_defaults(tmp_path):
    catalog = FunctionMemoryCatalog(tmp_path)
    first, _ = activate(catalog, reviewed(catalog))
    edited = definition()
    edited["title"] = "Revision B draft"
    second = catalog.save(edited, parent_revision_sha256=first["revision_sha256"])
    before = _disk_snapshot(tmp_path)
    rows = catalog.list_revisions("record-search")
    assert rows == [second, catalog.get("record-search", first["revision_sha256"])]
    assert [row["status"] for row in rows] == ["draft", "enabled"]
    assert rows[1]["review"] == first["review"] and rows[1]["validation_run_id"] == "trial-1"
    assert all(row["latest_revision_sha256"] == second["revision_sha256"]
               and row["enabled_revision_sha256"] == first["revision_sha256"] for row in rows)
    assert catalog.list() == [second] and catalog.get("record-search") == second
    assert catalog.list(application="records.EXE") == [second]
    assert catalog.compile("record-search", first["revision_sha256"], {"query": "REC-008"}, mode="reuse")
    assert _disk_snapshot(tmp_path) == before
    rows[0]["definition"]["title"] = "Changed outside catalog"
    rows[1]["review"]["reason"] = "External edit"
    assert catalog.list_revisions("record-search")[0] == second
    assert catalog.get("record-search", first["revision_sha256"])["review"] == first["review"]


def test_revision_list_uses_saved_parent_order_after_reopen_and_idempotent_old_save(tmp_path):
    catalog = FunctionMemoryCatalog(tmp_path)
    originals, entries = [], []
    parent = None
    for index in range(4):
        value = definition()
        value["title"] = "Saved version " + str(index)
        entry = catalog.save(value, parent_revision_sha256=parent)
        originals.append(value)
        entries.append(entry)
        parent = entry["revision_sha256"]
    # Saving identical old bytes neither creates a revision nor advances latest.
    catalog.save(originals[0])
    before = _disk_snapshot(tmp_path)
    reopened = FunctionMemoryCatalog(tmp_path)
    rows = reopened.list_revisions("record-search")
    assert [row["revision_sha256"] for row in rows] == [row["revision_sha256"] for row in reversed(entries)]
    assert [row["definition"] for row in rows] == list(reversed(originals))
    assert reopened.list() == [entries[-1]]
    assert _disk_snapshot(tmp_path) == before


def test_unknown_revision_list_does_not_create_catalog_or_modify_existing_one(tmp_path):
    missing = tmp_path / "missing-catalog"
    with pytest.raises(ValueError, match="function_memory_not_found"):
        FunctionMemoryCatalog(missing).list_revisions("unknown")
    assert not missing.exists()
    catalog = FunctionMemoryCatalog(tmp_path)
    catalog.save(definition())
    before = _disk_snapshot(tmp_path)
    with pytest.raises(ValueError, match="function_memory_not_found"):
        catalog.list_revisions("unknown")
    assert _disk_snapshot(tmp_path) == before


@pytest.mark.parametrize("memory_id", ["../outside", "a/b", "a\\b", ".", "", "x" * 161])
def test_revision_list_invalid_identifiers_do_not_create_catalog(tmp_path, memory_id):
    root = tmp_path / "not-created"
    with pytest.raises(ValueError, match="function_memory_id_invalid"):
        FunctionMemoryCatalog(root).list_revisions(memory_id)
    assert not root.exists()


def test_revision_list_checks_old_immutable_definition_as_well_as_latest(tmp_path):
    catalog = FunctionMemoryCatalog(tmp_path)
    first = catalog.save(definition())
    edited = definition()
    edited["title"] = "Second version"
    second = catalog.save(edited, parent_revision_sha256=first["revision_sha256"])
    path = tmp_path / "record-search" / "revisions" / (first["revision_sha256"] + ".json")
    changed = definition()
    changed["title"] = "Corrupt old bytes"
    path.write_text(json.dumps(changed), encoding="utf-8")
    before = _disk_snapshot(tmp_path)
    with pytest.raises(ValueError, match="revision_digest_invalid"):
        catalog.list_revisions("record-search")
    assert catalog.get("record-search") == second
    assert _disk_snapshot(tmp_path) == before


def test_revision_list_rejects_cycle_in_persisted_parent_chain(tmp_path):
    catalog = FunctionMemoryCatalog(tmp_path)
    entry = catalog.save(definition())
    path = tmp_path / "record-search" / "state.json"
    state = json.loads(path.read_bytes())
    state["revisions"][entry["revision_sha256"]]["parent_revision_sha256"] = entry["revision_sha256"]
    path.write_text(json.dumps(state), encoding="utf-8")
    before = _disk_snapshot(tmp_path)
    with pytest.raises(ValueError, match="catalog_state_invalid"):
        catalog.list_revisions("record-search")
    assert _disk_snapshot(tmp_path) == before


def test_condition_references_validate_without_inventing_runtime_values(tmp_path):
    from app.judgment.condition_templates import make_record_id_template
    value = definition()
    binding = {"schema": "condition_binding.v1", "template": make_record_id_template(min_length=5, max_length=12),
               "typed_parameters": {"record_id": {"source": "input", "name": "query"}}}
    rule = {"kind": "agent_judgment", "condition_binding": binding}
    value["plan"]["steps"][0]["verification"] = deepcopy(rule)
    value["plan"]["completion"]["verification"] = rule
    catalog = FunctionMemoryCatalog(tmp_path)
    entry = reviewed(catalog, value)
    trial = catalog.compile("record-search", entry["revision_sha256"], {"query": "REC-007"})
    assert trial["inputs"]["query"] == "REC-007"
    assert trial["steps"][0]["verification"]["condition_binding"] == binding
    with pytest.raises(ValueError, match="condition_parameter_value_invalid"):
        catalog.compile("record-search", entry["revision_sha256"], {"query": "X"})


def test_definition_drift_cannot_keep_its_revision_identity(tmp_path):
    catalog = FunctionMemoryCatalog(tmp_path)
    entry = reviewed(catalog)
    path = tmp_path / "record-search" / "revisions" / (entry["revision_sha256"] + ".json")
    changed = definition()
    changed["title"] = "unexpected disk change"
    path.write_text(json.dumps(changed), encoding="utf-8")
    with pytest.raises(ValueError, match="revision_digest_invalid"):
        catalog.get("record-search")


def _competing_save(root, parent, title, start, results):
    start.wait(5)
    value = definition()
    value["title"] = title
    try:
        entry = FunctionMemoryCatalog(root).save(value, parent_revision_sha256=parent)
        results.put(("saved", entry["revision_sha256"]))
    except ValueError as error:
        results.put(("rejected", str(error)))


def _enable_while_locked(root, revision, trial, entered, release, results):
    def completed_plan(run_id):
        entered.set()
        if not release.wait(5):
            raise RuntimeError("test_callback_timeout")
        return trial
    entry = FunctionMemoryCatalog(root).enable("record-search", revision, validation_run_id="trial-1",
                                               validate_run=completed_plan)
    results.put(entry["status"])


def _join(process):
    process.join(10)
    if process.is_alive():
        process.terminate()
        process.join(5)
        pytest.fail("catalog worker did not finish")
    assert process.exitcode == 0


def test_concurrent_process_edits_cannot_both_replace_one_parent(tmp_path):
    catalog = FunctionMemoryCatalog(tmp_path)
    parent = catalog.save(definition())["revision_sha256"]
    context = multiprocessing.get_context("spawn")
    start, results = context.Event(), context.Queue()
    processes = [context.Process(target=_competing_save, args=(tmp_path, parent, title, start, results))
                 for title in ("Revision A", "Revision B")]
    for process in processes:
        process.start()
    start.set()
    for process in processes:
        _join(process)
    outcomes = [results.get(timeout=2) for _ in processes]
    assert sorted(item[0] for item in outcomes) == ["rejected", "saved"]
    assert next(item[1] for item in outcomes if item[0] == "rejected") == "function_memory_parent_revision_conflict"
    assert catalog.get("record-search")["revision_sha256"] == next(item[1] for item in outcomes if item[0] == "saved")


def test_disable_serializes_with_authoritative_activation_callback(tmp_path):
    catalog = FunctionMemoryCatalog(tmp_path)
    entry = reviewed(catalog)
    revision = entry["revision_sha256"]
    trial = catalog.compile("record-search", revision, {"query": "X"})
    context = multiprocessing.get_context("spawn")
    entered, release, results = context.Event(), context.Event(), context.Queue()
    process = context.Process(target=_enable_while_locked, args=(tmp_path, revision, trial, entered, release, results))
    process.start()
    timer = Timer(.15, release.set)
    try:
        assert entered.wait(5)
        timer.start()
        disabled = catalog.disable("record-search", revision)
        assert disabled["status"] == "disabled"
    finally:
        release.set()
        if timer.ident is not None:
            timer.join(2)
        _join(process)
    assert results.get(timeout=2) == "enabled"
    assert catalog.get("record-search")["status"] == "disabled"
