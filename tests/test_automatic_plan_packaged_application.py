"""Ordinary automatic plans preserve package scope across IDs, queue and claims."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from app.core.json_snapshot import read_json_snapshot, write_json_snapshot
from app.function_memory import automatic_plan
from app.function_memory.automation_settings import set_learning_enabled
from app.function_memory.catalog import FunctionMemoryCatalog
from tests import test_automatic_plan_learning as normal
from tests.test_session_input_task_plan import control
from tests.test_session_input_terminal import inspect
from tests.test_task_plan_adaptive_review import OfflineAssessment


HOST = "applicationframehost.exe"
PACKAGE_A = {"application_user_model_id": "vendor.calculator_123!app", "package_family_name": "vendor.calculator_123",
             "process_id": 44, "process_create_time": 55.0}
PACKAGE_B = {"application_user_model_id": "vendor.notes_123!app", "package_family_name": "vendor.notes_123",
             "process_id": 66, "process_create_time": 77.0}


def shared_scene(tmp_path, monkeypatch):
    scene = normal._scene(tmp_path, monkeypatch)
    scene.root = tmp_path / "memory-library"
    scene.co._memory_library_root = scene.root
    scene.co._runtime_output_root = scene.session / "runtime-output"
    set_learning_enabled(scene.root, True)
    scene.reopen()
    scene.current_package = deepcopy(PACKAGE_A)
    monkeypatch.setattr(automatic_plan, "_application", lambda _: HOST)

    def actual(_target):
        application = {"executable_name": HOST, "window_class": "ApplicationFrameWindow"}
        if scene.current_package is not None:
            application.update({key: scene.current_package[key] for key in
                ("application_user_model_id", "package_family_name")})
        return application
    scene.actual = actual
    monkeypatch.setattr("app.function_memory.invocation_admission._actual_application", actual)
    original = normal._original

    def packaged_original(value, **options):
        result = original(value, **options)
        assert not options.get("async_receipt")
        package = deepcopy(scene.current_package)
        result.result["target_identity"]["executable_path"] = "C:/Windows/System32/ApplicationFrameHost.exe"
        if package is not None:
            result.result["target_identity"]["packaged_application"] = package
        application = actual(normal.TARGET)
        for frame in (result.result["capture"], result.result["observation"]["capture"], result.receipt["observation"]):
            frame["application"] = deepcopy(application)
        write_json_snapshot(scene.session / "responses" / (result.command_id + ".json"), result.receipt)
        return result
    monkeypatch.setattr(normal, "_original", packaged_original)
    return scene


def learn(scene, plan, request_id="scoped-learn"):
    started = normal._start(scene, plan, request_id)
    assert started["automatic_learning"]["mode"] == "learn"
    completed, _ = normal._finish(scene)
    assert completed["automatic_learning"]["status"] == "saved_for_trial"
    return completed


def legacy_learn(scene, plan, monkeypatch):
    original_id = automatic_plan._id
    with monkeypatch.context() as legacy:
        legacy.setattr(automatic_plan, "_id", lambda executable, plan, **_: original_id(executable, plan))
        result = learn(scene, plan, "legacy-original-learn")
    return result


def test_same_host_packages_get_distinct_ordinary_plan_ids_and_same_package_trials_reuse(tmp_path, monkeypatch):
    scene = shared_scene(tmp_path, monkeypatch)
    plan = normal._plan()
    first = learn(scene, plan)
    package_a_id = first["automatic_learning"]["memory_id"]
    scene.current_package = deepcopy(PACKAGE_B)
    other = learn(scene, plan, "other-package-learn")
    assert other["automatic_learning"]["memory_id"] != package_a_id
    scene.current_package = deepcopy(PACKAGE_A)
    for mode, outcome in (("trial", "trial_passed_enabled"), ("reuse", "reused")):
        scene.reopen()
        started = normal._start(scene, plan, "same-package-" + mode)
        assert started["automatic_learning"]["memory_id"] == package_a_id
        assert started["automatic_learning"]["mode"] == mode
        final, _ = normal._finish(scene)
        assert final["automatic_learning"]["status"] == outcome
    entry = FunctionMemoryCatalog(scene.root / "function-memory").get(package_a_id)
    assert entry["definition"]["application"]["package_family_name"] == PACKAGE_A["package_family_name"]


def test_unknown_shared_package_keeps_ordinary_execution_without_borrowing_an_automatic_revision(tmp_path, monkeypatch):
    scene = shared_scene(tmp_path, monkeypatch)
    scene.current_package = None
    started = normal._start(scene, normal._plan(), "unknown-package")
    assert "automatic_learning" not in started
    final, _ = normal._finish(scene)
    assert final["status"] == "completed" and "automatic_learning" not in final
    assert FunctionMemoryCatalog(scene.root / "function-memory").list() == []


def test_legacy_hash_reuses_only_its_original_proven_package_revision(tmp_path, monkeypatch):
    scene = shared_scene(tmp_path, monkeypatch)
    plan = normal._plan()
    learned = legacy_learn(scene, plan, monkeypatch)
    legacy_id = learned["automatic_learning"]["memory_id"]
    assert legacy_id == automatic_plan._id(HOST, plan)
    assert legacy_id != automatic_plan._id(HOST, plan, application=scene.actual(normal.TARGET))
    scene.reopen()
    started = normal._start(scene, plan, "legacy-package-trial")
    assert started["automatic_learning"]["memory_id"] == legacy_id
    assert started["automatic_learning"]["mode"] == "trial"
    final, _ = normal._finish(scene)
    assert final["automatic_learning"]["status"] == "trial_passed_enabled"


def test_legacy_hash_with_another_original_package_is_not_borrowed(tmp_path, monkeypatch):
    scene = shared_scene(tmp_path, monkeypatch)
    plan = normal._plan()
    learned = legacy_learn(scene, plan, monkeypatch)
    scene.current_package = deepcopy(PACKAGE_B)
    scene.reopen()
    started = normal._start(scene, plan, "foreign-legacy-fresh-plan")
    assert started["automatic_learning"]["mode"] == "learn"
    assert started["automatic_learning"]["memory_id"] != learned["automatic_learning"]["memory_id"]
    assert "target_memory" not in started["pending"]["suggested_command"]["request"]


def test_new_package_scoped_ids_preserve_the_callers_original_semantic_checks(tmp_path, monkeypatch):
    scene = shared_scene(tmp_path, monkeypatch)
    decision = OfflineAssessment(disposition="continue")
    scene.co._decision_service = decision
    plan = normal._plan(semantic=True)
    for index, (mode, outcome) in enumerate((("learn", "saved_for_trial"),
            ("trial", "trial_passed_enabled"), ("reuse", "reused"))):
        scene.reopen()
        started = normal._start(scene, plan, "scoped-semantic-" + mode)
        assert started["automatic_learning"]["mode"] == mode
        completed, _ = normal._finish(scene, native=False)
        assert completed["automatic_learning"]["status"] == outcome
        assert completed["history"][0]["judged_by"] == "decision"
        assert len(decision.calls) == index + 1
        assert decision.calls[-1]["condition"] == plan["completion"]["verification"]["decision_condition"]


@pytest.mark.parametrize("damage", ["missing_package", "agent_review"])
def test_legacy_hash_name_alone_cannot_authorize_an_unproven_shared_revision(tmp_path, monkeypatch, damage):
    scene = shared_scene(tmp_path, monkeypatch)
    plan = normal._plan()
    learned = legacy_learn(scene, plan, monkeypatch)
    catalog = FunctionMemoryCatalog(scene.root / "function-memory")
    entry = catalog.get(learned["automatic_learning"]["memory_id"])
    definition = deepcopy(entry["definition"])
    if damage == "missing_package":
        for key in ("application_user_model_id", "package_family_name"):
            definition["application"].pop(key)
    else:
        definition["presentation"] = {"step_labels": {"step-0": "Agent annotation"}}
    saved = catalog.save(definition, parent_revision_sha256=entry["revision_sha256"])
    catalog.review(saved["memory_id"], saved["revision_sha256"], reviewer_kind="agent", reviewer_id="caller",
                   reason="An arbitrary old automatic-looking name is not runtime package proof")
    scene.reopen()
    started = normal._start(scene, plan, "unproven-legacy-fresh-plan")
    assert started["automatic_learning"]["mode"] == "learn"
    assert started["automatic_learning"]["memory_id"] != entry["memory_id"]
    assert "target_memory" not in started["pending"]["suggested_command"]["request"]


@pytest.mark.parametrize("package,error", [(PACKAGE_B, "automatic_learning_application_changed"),
    (None, "automatic_learning_package_unavailable")])
def test_package_change_before_first_unlearned_field_is_rejected_before_input_queue(tmp_path, monkeypatch, package, error):
    scene = shared_scene(tmp_path, monkeypatch)
    actual = scene.actual
    reads = []
    def changes_before_queue(target):
        reads.append(target)
        if len(reads) > 1:
            scene.current_package = deepcopy(package)
        return actual(target)
    monkeypatch.setattr("app.function_memory.invocation_admission._actual_application", changes_before_queue)
    started = normal._start(scene, normal._plan(with_input=True), "changed-before-mixed-field")
    assert started["wait"]["error"]["message"] == error
    assert list((scene.session / "commands").glob("*.json")) == []


@pytest.mark.parametrize("package,error", [(PACKAGE_B, "automatic_learning_application_changed"),
    (None, "automatic_learning_package_unavailable")])
def test_ordinary_memory_claim_rechecks_current_package_and_never_replays_original_input(tmp_path, monkeypatch, package, error):
    scene = shared_scene(tmp_path, monkeypatch)
    plan = normal._plan()
    learn(scene, plan)
    scene.reopen()
    started = normal._start(scene, plan, "package-claim-trial")
    pending = started["pending"]
    bindings = scene.runtime.function_memory_bindings(pending["execution_request_id"], pending["suggested_command"])
    target = SimpleNamespace(reference=deepcopy(bindings["action"]["target_memory"]))
    target.bind_admission_validator = lambda callback: setattr(target, "validate", callback)
    automatic_plan.bind_automatic_plan_admission(scene.co, target, bindings, window_identity=normal.TARGET)
    target.validate()
    before = list((scene.session / "commands").glob("*.json"))
    scene.current_package = deepcopy(package)
    with pytest.raises(ValueError, match=error):
        target.validate()
    assert list((scene.session / "commands").glob("*.json")) == before


def test_scoped_automatic_journal_settles_original_inputs_and_rejects_a_changed_package(tmp_path, monkeypatch):
    scene = shared_scene(tmp_path, monkeypatch)
    source = normal._plan()
    started = control(scene, {"action": "start", "plan": source}, "package-proof-start")
    scene.run_id = started["run_id"]
    final, _ = normal._finish(scene)
    assert final["status"] == "completed"
    proof = inspect(scene.session)
    assert proof["input_terminal_settlement_verified"] is True
    path = automatic_plan._journal(scene.runtime.backend, scene.run_id)
    journal = read_json_snapshot(path)
    journal["application"].update({key: PACKAGE_B[key] for key in ("application_user_model_id", "package_family_name")})
    write_json_snapshot(path, journal)
    with pytest.raises(ValueError, match="automatic_learning_binding"):
        inspect(scene.session)
