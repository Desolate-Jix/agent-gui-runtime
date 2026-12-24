"""Immutable function definitions and explicit review/trial/activation state.

``validate_run(run_id)`` is a host-supplied authority, not a caller result flag.
It must verify a completed run and its final-goal proof, then return that run's
full frozen plan. Activation additionally reconstructs and compares the plan.
"""
from __future__ import annotations


from contextlib import contextmanager
from hashlib import sha256
import errno
import json
import os
import re
from threading import Lock
import time
from uuid import uuid4
from app.core.artifact_paths import artifact_io_path, read_artifact_bytes, resolved_artifact_path


_STUDIO_DEFAULT_COPY = {
    "title": ("recording_title", "未命名示范", "Untitled recording"),
    "goal": ("recording_goal", "重复示范中的软件操作。", "Repeat the demonstrated steps."),
    "agent_prepares": ("prepare_task", "准备本次任务数据并进入该功能的起始界面。", "Prepare the data for this task and open the feature’s starting screen."),
    "business_checklist": ("check_task", "核对本次任务的实际数据和结果。", "Check the data and results for this task."),
}


_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,159}\Z")
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")
_TYPES = {"string": str, "boolean": bool, "integer": int}
_LOCKS: dict[str, Lock] = {}
_LOCKS_GUARD = Lock()
_LOCK_TIMEOUT_SECONDS = 5.0
_MAX_JSON_BYTES = 1024 * 1024


def _identifier(value, label, pattern=_ID):
    if type(value) is not str or not pattern.fullmatch(value):
        raise ValueError(f"function_memory_{label}_invalid")
    return value


def _text(value, label, maximum=4000):
    if type(value) is not str or not value.strip() or len(value) > maximum:
        raise ValueError(f"function_memory_{label}_invalid")
    return value


def _canonical(value):
    def check(item):
        if type(item) is dict:
            for key, child in item.items():
                if type(key) is not str:
                    raise ValueError("function_memory_json_key_invalid")
                check(child)
        elif type(item) is list:
            for child in item:
                check(child)
        elif item is not None and type(item) not in (str, int, float, bool):
            raise ValueError("function_memory_json_value_invalid")
    try:
        check(value)
        result = json.dumps(value, ensure_ascii=False, sort_keys=True,
                            separators=(",", ":"), allow_nan=False).encode("utf-8")
    except (ValueError, TypeError, RecursionError, UnicodeError) as error:
        raise ValueError("function_memory_json_invalid") from error
    if len(result) > _MAX_JSON_BYTES:
        raise ValueError("function_memory_json_too_large")
    return result


def _copy(value):
    return json.loads(_canonical(value))


def _references(value):
    """Only existing task-plan input references are parameters, never text eval."""
    if type(value) is dict:
        if value.get("source") == "input":
            if set(value) != {"source", "name"}:
                raise ValueError("function_memory_input_reference_invalid")
            yield _identifier(value["name"], "input_reference")
        for child in value.values():
            yield from _references(child)
    elif type(value) is list:
        for child in value:
            yield from _references(child)


def _placeholder_inputs(definition):
    parameters = definition["parameters"]
    result = {name: item.get("default", {"string": "x", "boolean": False,
                                       "integer": 0}[item["type"]])
              for name, item in parameters.items()}
    # Existing condition templates can constrain a string's length. Choose a
    # valid representative without weakening validation of declared defaults.
    limits = {}
    def visit(value):
        if type(value) is dict:
            if value.get("schema") == "condition_binding.v1":
                template = value.get("template")
                specs = template.get("parameters", {}) if type(template) is dict else {}
                references = value.get("typed_parameters")
                if type(specs) is not dict:
                    specs = {}
                for name, reference in (references.items() if type(references) is dict else ()):
                    if type(reference) is dict and reference.get("source") == "input":
                        key, spec = reference.get("name"), specs.get(name, {})
                        if type(key) is not str or type(spec) is not dict:
                            continue
                        low, high = spec.get("min_length"), spec.get("max_length")
                        if key in parameters and type(low) is int and type(high) is int:
                            old_low, old_high = limits.get(key, (1, 20000))
                            limits[key] = max(low, old_low), min(high, old_high)
            for child in value.values():
                visit(child)
        elif type(value) is list:
            for child in value:
                visit(child)
    visit(definition["plan"])
    for name, (low, high) in limits.items():
        if parameters[name]["type"] == "string" and "default" not in parameters[name]:
            if not 1 <= low <= high <= 20000:
                raise ValueError("function_memory_parameter_constraints_invalid")
            result[name] = "x" * low
    return result


def _validate_plan(plan):
    # Keep catalog imports independent from desktop/runtime initialization.
    from app.execution.task_plan_contract import validate_task_plan
    return validate_task_plan(plan)


def _definition(value):
    value = _copy(value)
    version = value.get("schema_version") if type(value) is dict else None
    fields = {"schema_version", "memory_id", "title", "application", "parameters", "plan"}
    if version == "function_memory.v2":
        fields.add("function_contract")
    if (type(value) is not dict or set(value) - {"presentation"} != fields
            or type(version) is not str or version not in {"function_memory.v1", "function_memory.v2"}):
        raise ValueError("function_memory_definition_fields_invalid")
    if version == "function_memory.v2":
        from .capability import validate_function_contract
        validate_function_contract(value["function_contract"])
    _identifier(value["memory_id"], "id")
    _text(value["title"], "title")
    application = value["application"]
    from app.agent.packaged_application_identity import APPLICATION_FIELDS, PACKAGE_FIELDS, package_scope
    if (type(application) is not dict or "executable_name" not in application
            or set(application) - APPLICATION_FIELDS
            or PACKAGE_FIELDS.intersection(application) and package_scope(application) is None):
        raise ValueError("function_memory_application_invalid")
    for name, item in application.items():
        _text(item, name, 1000)
    parameters = value["parameters"]
    if type(parameters) is not dict or len(parameters) > 128:
        raise ValueError("function_memory_parameters_invalid")
    for name, item in parameters.items():
        _identifier(name, "parameter_name")
        if (type(item) is not dict or not {"type", "required"} <= set(item)
                or set(item) - {"type", "required", "default"}
                or type(item["type"]) is not str or item["type"] not in _TYPES
                or type(item["required"]) is not bool):
            raise ValueError("function_memory_parameter_invalid")
        if "default" in item and type(item["default"]) is not _TYPES[item["type"]]:
            raise ValueError("function_memory_parameter_default_type_invalid")
    plan = value["plan"]
    if (type(plan) is not dict or set(plan) != {"schema_version", "title", "goal", "steps", "completion"}
            or plan["schema_version"] != "task_plan.v3"):
        raise ValueError("function_memory_plan_template_invalid")
    if "presentation" in value:
        presentation = value["presentation"]
        if (type(presentation) is not dict or "step_labels" not in presentation
                or set(presentation) - {"step_labels", "step_evidence", "generated_copy"}):
            raise ValueError("function_memory_presentation_invalid")
        labels = presentation["step_labels"]
        if type(labels) is not dict or set(labels) - {step["step_id"] for step in plan["steps"]}:
            raise ValueError("function_memory_step_labels_invalid")
        for label in labels.values():
            _text(label, "step_label", 200)
        if "generated_copy" in presentation:
            generated = presentation["generated_copy"]
            if (type(generated) is not dict or set(generated) != {"fields", "labels"}
                    or type(generated["fields"]) is not dict or type(generated["labels"]) is not dict
                    or set(generated["fields"]) - set(_STUDIO_DEFAULT_COPY)
                    or set(generated["labels"]) - set(labels)):
                raise ValueError("function_memory_generated_copy_invalid")
            contract = value.get("function_contract", {})
            raw_fields = {"title": value["title"], "goal": plan["goal"],
                "agent_prepares": contract.get("agent_prepares", []),
                "business_checklist": contract.get("return_to_agent", {}).get("checklist", [])}
            for field, source in generated["fields"].items():
                key, *defaults = _STUDIO_DEFAULT_COPY[field]
                current = raw_fields[field]
                expected_fields = {"key", "value", "index"} if type(current) is list else {"key", "value"}
                if type(source) is not dict or set(source) != expected_fields or source.get("key") != key or source.get("value") not in defaults:
                    raise ValueError("function_memory_generated_copy_invalid")
                if type(current) is list:
                    index = source["index"]
                    if type(index) is not int or not 0 <= index < len(current):
                        raise ValueError("function_memory_generated_copy_invalid")
                    current = current[index]
                if current != source["value"]:
                    raise ValueError("function_memory_generated_copy_invalid")
            if any(labels[step_id] != label for step_id, label in generated["labels"].items()):
                raise ValueError("function_memory_generated_copy_invalid")
        evidence = presentation.get("step_evidence", {})
        steps_by_id = {step["step_id"]: step for step in plan["steps"]}
        if type(evidence) is not dict or set(evidence) - set(steps_by_id):
            raise ValueError("function_memory_step_evidence_invalid")
        for step_id, item in evidence.items():
            from app.learning_memory.image_verification import validate_image_check
            step = steps_by_id[step_id]
            rule = step["verification"]
            if (type(item) is not dict or set(item) != {"after_image_check"}
                    or step["action"]["kind"] != "click"
                    or step["action"].get("target_memory") is None or type(rule) is not dict
                    or set(rule) != {"kind", "decision_condition", "review_policy"}
                    or rule.get("kind") != "agent_judgment" or rule.get("review_policy") != "always_main"):
                raise ValueError("function_memory_step_evidence_binding_invalid")
            _text(rule.get("decision_condition"), "decision_condition")
            validate_image_check(item["after_image_check"])
    if set(_references(plan)) - set(parameters):
        raise ValueError("function_memory_input_reference_unknown")
    binding = {"schema_version": "function_memory_binding.v1", "memory_id": value["memory_id"],
               "revision_sha256": sha256(_canonical(value)).hexdigest(), "mode": "trial"}
    if version == "function_memory.v2":
        binding.update(schema_version="function_memory_binding.v2", prepared_context={
            name: {"string": "Agent declaration placeholder", "boolean": False, "integer": 0}[spec["type"]]
            for name, spec in value["function_contract"]["preparation"].items()})
    _validate_plan({**plan, "inputs": _placeholder_inputs(value), "function_memory": binding})
    return value


def _bind_inputs(definition, inputs):
    inputs = _copy(inputs)
    parameters = definition["parameters"]
    if type(inputs) is not dict or set(inputs) - set(parameters):
        raise ValueError("function_memory_inputs_unknown")
    result = {}
    referenced = set(_references(definition["plan"]))
    for name, spec in parameters.items():
        if name in inputs:
            item = inputs[name]
        elif "default" in spec:
            item = spec["default"]
        elif spec["required"] or name in referenced:
            raise ValueError("function_memory_required_input_missing")
        else:
            continue
        if type(item) is not _TYPES[spec["type"]]:
            raise ValueError("function_memory_input_type_invalid")
        result[name] = item
    return result


def _atomic_write(path, value):
    artifact_io_path(path.parent).mkdir(parents=True, exist_ok=True)
    temporary = artifact_io_path(path.with_name(f".{uuid4().hex}.tmp"))
    path = artifact_io_path(path)
    handle = temporary.open("xb")
    try:
        with handle:
            handle.write(_canonical(value) + b"\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


@contextmanager
def _exclusive(root):
    key = os.path.normcase(str(root))
    with _LOCKS_GUARD:
        lock = _LOCKS.setdefault(key, Lock())
    with lock:
        artifact_io_path(root).mkdir(parents=True, exist_ok=True)
        with artifact_io_path(root / ".catalog.lock").open("a+b") as handle:
            # Windows denies reads of another process's locked byte as well.
            if os.fstat(handle.fileno()).st_size == 0:
                handle.write(b"0")
                handle.flush()
            deadline = time.monotonic() + _LOCK_TIMEOUT_SECONDS
            while True:
                try:
                    if os.name == "nt":
                        import msvcrt
                        handle.seek(0)
                        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError as error:
                    if error.errno not in {errno.EACCES, errno.EAGAIN} and getattr(error, "winerror", None) != 33:
                        raise
                    if time.monotonic() >= deadline:
                        raise TimeoutError("function_memory_catalog_busy") from error
                    time.sleep(.01)
            try:
                yield
            finally:
                if os.name == "nt":
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


class FunctionMemoryCatalog:
    def __init__(self, root):
        self.root = resolved_artifact_path(root)

    def _state_path(self, memory_id):
        return self.root / _identifier(memory_id, "id") / "state.json"

    def _read_state(self, memory_id):
        try:
            value = _copy(json.loads(read_artifact_bytes(self._state_path(memory_id))))
        except FileNotFoundError as error:
            raise ValueError("function_memory_not_found") from error
        if (type(value) is not dict or set(value) != {"schema_version", "memory_id", "latest_revision_sha256",
                "enabled_revision_sha256", "revisions"} or value["schema_version"] != "function_memory_catalog.v1"
                or value["memory_id"] != memory_id or type(value["revisions"]) is not dict
                or value["latest_revision_sha256"] not in value["revisions"]):
            raise ValueError("function_memory_catalog_state_invalid")
        for revision, metadata in value["revisions"].items():
            _identifier(revision, "revision", _SHA256)
            if (type(metadata) is not dict or set(metadata) != {"parent_revision_sha256", "status", "review", "validation_run_id"}
                    or metadata["status"] not in {"draft", "reviewed", "enabled", "disabled"}
                    or metadata["parent_revision_sha256"] is not None
                    and metadata["parent_revision_sha256"] not in value["revisions"]):
                raise ValueError("function_memory_catalog_state_invalid")
            review = metadata["review"]
            if review is not None:
                if type(review) is not dict or set(review) != {"reviewer_kind", "reviewer_id", "reason"}:
                    raise ValueError("function_memory_catalog_state_invalid")
                self._review_record(**review)
            if metadata["status"] in {"reviewed", "enabled"} and review is None:
                raise ValueError("function_memory_catalog_state_invalid")
            if metadata["validation_run_id"] is not None:
                _identifier(metadata["validation_run_id"], "validation_run_id")
            if (metadata["status"] == "enabled") != (revision == value["enabled_revision_sha256"]):
                raise ValueError("function_memory_catalog_state_invalid")
            if metadata["status"] == "enabled" and metadata["validation_run_id"] is None:
                raise ValueError("function_memory_catalog_state_invalid")
        if value["enabled_revision_sha256"] is not None and value["enabled_revision_sha256"] not in value["revisions"]:
            raise ValueError("function_memory_catalog_state_invalid")
        return value

    def _entry(self, state, revision=None):
        revision = state["latest_revision_sha256"] if revision is None else _identifier(revision, "revision", _SHA256)
        if revision not in state["revisions"]:
            raise ValueError("function_memory_revision_not_found")
        path = self.root / state["memory_id"] / "revisions" / f"{revision}.json"
        definition = _definition(json.loads(read_artifact_bytes(path)))
        if definition["memory_id"] != state["memory_id"] or sha256(_canonical(definition)).hexdigest() != revision:
            raise ValueError("function_memory_revision_digest_invalid")
        return _copy({"memory_id": state["memory_id"], "revision_sha256": revision,
            "definition": definition, **state["revisions"][revision],
            "latest_revision_sha256": state["latest_revision_sha256"],
            "enabled_revision_sha256": state["enabled_revision_sha256"]})

    def _write_state(self, state):
        _atomic_write(self._state_path(state["memory_id"]), state)

    def _require_learning(self):
        from .automation_settings import learning_enabled
        if not learning_enabled(self.root.parent):
            raise ValueError("function_memory_automatic_learning_disabled")

    def save(self, definition, *, parent_revision_sha256=None, automatic_review=None, standalone_source=None):
        definition = _definition(definition)
        revision = sha256(_canonical(definition)).hexdigest()
        if automatic_review is not None:
            automatic_review = self._review_record(**automatic_review)
            if automatic_review["reviewer_kind"] != "runtime":
                raise ValueError("function_memory_runtime_review_required")
        if parent_revision_sha256 is not None:
            _identifier(parent_revision_sha256, "parent_revision", _SHA256)
        with _exclusive(self.root):
            if automatic_review is not None:
                self._require_learning()
            if standalone_source is not None:
                from .menu_sources import check_standalone
                check_standalone(self.root, *standalone_source)
            return self._save_locked(definition, revision, parent_revision_sha256, automatic_review)

    def save_menus(self, definitions, *, live=False, legacy=False, sources=(), preparations=()):
        """Publish a proven demonstration together. Never advance an existing revision."""
        from .automation_settings import live_assistance_enabled

        definitions = [_definition(value) for value in definitions]
        if not definitions or len({item["memory_id"] for item in definitions}) != len(definitions):
            raise ValueError("function_memory_duplicate_menu")
        review = self._review_record(reviewer_kind="runtime",
            reviewer_id="verified-live-menu" if legacy else "verified-recorded-menu",
            reason="Verified original click sources, local labels, distinct menu captions and changed "
                   "after-images. Current task verification remains required.")
        entries, created = [], []
        with _exclusive(self.root):
            self._require_learning()
            if live and not live_assistance_enabled(self.root.parent):
                raise ValueError("function_memory_live_assistance_disabled")
            try:
                for definition in definitions:
                    identity = definition["memory_id"]
                    revision = sha256(_canonical(definition)).hexdigest()
                    state_path = artifact_io_path(self._state_path(identity))
                    if not state_path.exists():
                        path = artifact_io_path(self.root / identity / "revisions" / f"{revision}.json")
                        new_dirs = [d for d in (path.parent, state_path.parent) if not d.exists()]
                        created.append((state_path, None if path.exists() else path, new_dirs))
                    else:
                        # Source IDs affect recipe IDs even for byte-identical demonstrations.
                        state = self._read_state(identity)
                        if len(state["revisions"]) == 1 and revision not in state["revisions"]:
                            from .menu_sources import same_menu_pixels
                            existing = self._entry(state)
                            if (existing["status"] in {"reviewed", "enabled"} and existing["review"] == review
                                    and same_menu_pixels(self.root.parent, existing["definition"], definition)):
                                entries.append(existing)
                                continue
                    entries.append(self._save_locked(definition, revision, None, review))
                if sources or preparations:
                    from .menu_sources import absorb_sources
                    absorb_sources(self, sources, preparations)
            except Exception:
                # Only remove files absent on entry while still holding the
                # catalog lock. Existing or disabled revisions are untouched.
                for state_path, path, new_dirs in reversed(created):
                    state_path.unlink(missing_ok=True)
                    if path is not None:
                        path.unlink(missing_ok=True)
                        for directory in new_dirs:
                            try:
                                directory.rmdir()
                            except OSError:
                                pass  # A pre-existing nonempty directory is not ours.
                raise
        return entries

    def _save_locked(self, definition, revision, parent_revision_sha256, automatic_review):
        identity = definition["memory_id"]
        if artifact_io_path(self._state_path(identity)).exists():
            state = self._read_state(identity)
            if revision in state["revisions"]:
                entry = self._entry(state, revision)
                if automatic_review is not None and (
                    entry["latest_revision_sha256"] != revision or entry["review"] != automatic_review
                    or entry["status"] not in {"reviewed", "enabled"}
                ):
                    raise ValueError("function_memory_automatic_revision_changed")
                return entry
            if parent_revision_sha256 != state["latest_revision_sha256"]:
                raise ValueError("function_memory_parent_revision_conflict")
        else:
            if parent_revision_sha256 is not None:
                raise ValueError("function_memory_parent_revision_conflict")
            state = {"schema_version": "function_memory_catalog.v1", "memory_id": identity,
                     "latest_revision_sha256": revision, "enabled_revision_sha256": None, "revisions": {}}
        path = self.root / identity / "revisions" / f"{revision}.json"
        if artifact_io_path(path).exists():
            if _canonical(json.loads(read_artifact_bytes(path))) != _canonical(definition):
                raise ValueError("function_memory_revision_conflict")
        else:
            _atomic_write(path, definition)
        state["revisions"][revision] = {"parent_revision_sha256": parent_revision_sha256,
            "status": "reviewed" if automatic_review is not None else "draft",
            "review": automatic_review, "validation_run_id": None}
        state["latest_revision_sha256"] = revision
        self._write_state(state)
        return self._entry(state, revision)

    def get(self, memory_id, revision_sha256=None):
        with _exclusive(self.root):
            return self._entry(self._read_state(memory_id), revision_sha256)

    @staticmethod
    def _revision_order(state):
        order, seen = [], set()
        revision = state["latest_revision_sha256"]
        while revision is not None:
            if revision in seen:
                raise ValueError("function_memory_catalog_state_invalid")
            seen.add(revision)
            order.append(revision)
            revision = state["revisions"][revision]["parent_revision_sha256"]
        if len(seen) != len(state["revisions"]):
            raise ValueError("function_memory_catalog_state_invalid")
        return order

    def list_revisions(self, memory_id):
        """Return full entries, latest first then ancestors in reverse save order.

        Save accepts only the current latest parent. Its persisted parent chain
        preserves save order even though canonical JSON sorts revision hashes.
        All entries use one locked state snapshot; this method never saves one.
        """
        if not artifact_io_path(self._state_path(memory_id)).is_file():
            raise ValueError("function_memory_not_found")
        with _exclusive(self.root):
            state = self._read_state(memory_id)
            return [self._entry(state, revision) for revision in self._revision_order(state)]

    def browse_revisions(self):
        """Read the picker in one snapshot. Omit unreadable entries from selectable results."""
        groups, unavailable = [], []
        with _exclusive(self.root):
            for directory in sorted(artifact_io_path(self.root).iterdir()):
                memory_id = directory.name
                if not _ID.fullmatch(memory_id) or not artifact_io_path(directory).is_dir():
                    continue
                try:
                    state = self._read_state(memory_id)
                    order = self._revision_order(state)
                except (OSError, ValueError, KeyError, TypeError):
                    unavailable.append({"memory_id": memory_id})
                    continue
                entries = []
                for revision in order:
                    try:
                        entries.append(self._entry(state, revision))
                    except (OSError, ValueError, KeyError, TypeError):
                        unavailable.append({"memory_id": memory_id, "revision_sha256": revision})
                if entries:
                    groups.append(entries)
        return groups, unavailable

    def list(self, application=None):
        from app.agent.packaged_application_identity import APPLICATION_FIELDS, PACKAGE_FIELDS, package_scope
        if type(application) is str:
            application = {"executable_name": application}
        if application is not None:
            if (type(application) is not dict or not application
                    or set(application) - APPLICATION_FIELDS
                    or PACKAGE_FIELDS.intersection(application) and package_scope(application) is None):
                raise ValueError("function_memory_application_filter_invalid")
            for name, value in application.items():
                _text(value, name, 1000)
        with _exclusive(self.root):
            result = []
            for path in sorted(artifact_io_path(self.root).iterdir()):
                if _ID.fullmatch(path.name) and artifact_io_path(path / "state.json").is_file():
                    entry = self._entry(self._read_state(path.name))
                    actual = entry["definition"]["application"]
                    if application is None or all(actual.get(key, "").casefold() == value.casefold()
                                                   for key, value in application.items()):
                        result.append(entry)
            return result

    def discover(self, application=None):
        """Project callable cards from one snapshot without exposing definitions.

        Preserve the enabled revision when a later draft exists, and expose a
        newer reviewed revision as trial-only. Damaged records cannot make
        another valid function disappear or become an execution fallback.
        """
        from .cards import application_filter, application_matches, function_card
        application = application_filter(application)
        if not artifact_io_path(self.root).is_dir():
            return {"cards": [], "unavailable_count": 0}
        cards, unavailable = [], 0
        with _exclusive(self.root):
            for directory in sorted(artifact_io_path(self.root).iterdir()):
                if not _ID.fullmatch(directory.name) or not directory.is_dir():
                    continue
                try:
                    state = self._read_state(directory.name)
                    revisions = []
                    if state["enabled_revision_sha256"] is not None:
                        revisions.append(state["enabled_revision_sha256"])
                    latest = state["latest_revision_sha256"]
                    if state["revisions"][latest]["status"] == "reviewed" and latest not in revisions:
                        revisions.append(latest)
                except (OSError, ValueError, KeyError, TypeError):
                    unavailable += 1
                    continue
                for revision in revisions:
                    try:
                        entry = self._entry(state, revision)
                        if application_matches(entry["definition"]["application"], application, allow_unknown_package=True):
                            card = function_card(entry, library_root=self.root.parent)
                            if card is not None:
                                cards.append(card)
                    except (OSError, ValueError, KeyError, TypeError):
                        unavailable += 1
        return {"cards": cards, "unavailable_count": unavailable}

    @staticmethod
    def _review_record(*, reviewer_kind, reviewer_id, reason):
        if type(reviewer_kind) is not str or reviewer_kind not in {"user", "agent", "runtime"}:
            raise ValueError("function_memory_reviewer_kind_invalid")
        return {"reviewer_kind": reviewer_kind, "reviewer_id": _text(reviewer_id, "reviewer_id", 200),
                "reason": _text(reason, "review_reason")}

    def review(self, memory_id, revision_sha256, *, reviewer_kind, reviewer_id, reason):
        _identifier(revision_sha256, "revision", _SHA256)
        record = self._review_record(reviewer_kind=reviewer_kind, reviewer_id=reviewer_id, reason=reason)
        with _exclusive(self.root):
            state = self._read_state(memory_id)
            entry = self._entry(state, revision_sha256)
            if entry["status"] == "disabled":
                raise ValueError("function_memory_disabled")
            if entry["review"] is not None:
                if entry["review"] != record:
                    raise ValueError("function_memory_review_already_recorded")
                return entry
            state["revisions"][revision_sha256].update(status="reviewed", review=record)
            self._write_state(state)
            return self._entry(state, revision_sha256)

    def disable(self, memory_id, revision_sha256):
        _identifier(revision_sha256, "revision", _SHA256)
        with _exclusive(self.root):
            state = self._read_state(memory_id)
            self._entry(state, revision_sha256)
            state["revisions"][revision_sha256]["status"] = "disabled"
            if state["enabled_revision_sha256"] == revision_sha256:
                state["enabled_revision_sha256"] = None
            self._write_state(state)
            return self._entry(state, revision_sha256)

    @staticmethod
    def _compile(entry, inputs, mode, prepared_context=None):
        if type(mode) is not str or mode not in {"trial", "reuse"}:
            raise ValueError("function_memory_mode_invalid")
        if entry["status"] == "disabled":
            raise ValueError("function_memory_disabled")
        if entry["status"] == "draft":
            raise ValueError("function_memory_review_required")
        if mode == "reuse" and (entry["status"] != "enabled"
                or entry["enabled_revision_sha256"] != entry["revision_sha256"]):
            raise ValueError("function_memory_activation_required")
        definition = entry["definition"]
        binding = {"schema_version": "function_memory_binding.v1", "memory_id": entry["memory_id"],
                   "revision_sha256": entry["revision_sha256"], "mode": mode}
        if definition["schema_version"] == "function_memory.v2":
            from .capability import bind_prepared_context
            binding.update(schema_version="function_memory_binding.v2",
                prepared_context=bind_prepared_context(definition["function_contract"], prepared_context))
        elif prepared_context is not None:
            raise ValueError("function_memory_prepared_context_unsupported")
        plan = {**definition["plan"], "inputs": _bind_inputs(definition, inputs), "function_memory": binding}
        return _copy(_validate_plan(plan))

    def compile(self, memory_id, revision_sha256, inputs, *, mode="trial", prepared_context=None):
        _identifier(revision_sha256, "revision", _SHA256)
        with _exclusive(self.root):
            return self._compile(self._entry(self._read_state(memory_id), revision_sha256), inputs, mode,
                                 prepared_context=prepared_context)

    def enable_standalone(self, memory_id, revision_sha256, *, session_dir, execution_request_id, standalone_source=None):
        """Enable a single automatic click from its own original standalone trial."""
        from .automatic_step import validate_standalone_trial
        _identifier(revision_sha256, "revision", _SHA256)
        _identifier(execution_request_id, "execution_request_id")
        with _exclusive(self.root):
            self._require_learning()
            if standalone_source is not None:
                from .menu_sources import check_standalone
                check_standalone(self.root, *standalone_source)
            state = self._read_state(memory_id)
            entry = self._entry(state, revision_sha256)
            if entry["status"] == "disabled":
                raise ValueError("function_memory_disabled")
            if entry["status"] not in {"reviewed", "enabled"}:
                raise ValueError("function_memory_review_required")
            if entry["latest_revision_sha256"] != revision_sha256:
                raise ValueError("function_memory_standalone_latest_revision_changed")
            proof = validate_standalone_trial(self.root.parent, entry, session_dir, execution_request_id)
            path = self.root / memory_id / "standalone-validations" / (proof["validation_id"] + ".json")
            if artifact_io_path(path).exists() and _canonical(json.loads(read_artifact_bytes(path))) != _canonical(proof):
                raise ValueError("function_memory_standalone_validation_changed")
            _atomic_write(path, proof)
            previous = state["enabled_revision_sha256"]
            if previous is not None and previous != revision_sha256:
                state["revisions"][previous]["status"] = "reviewed"
            state["enabled_revision_sha256"] = revision_sha256
            state["revisions"][revision_sha256].update(status="enabled", validation_run_id=proof["validation_id"])
            self._write_state(state)
            return self._entry(state, revision_sha256)

    def enable(self, memory_id, revision_sha256, *, validation_run_id, validate_run, require_learning_enabled=False):
        _identifier(revision_sha256, "revision", _SHA256)
        _identifier(validation_run_id, "validation_run_id")
        if not callable(validate_run):
            raise ValueError("function_memory_run_validator_required")
        with _exclusive(self.root):
            if require_learning_enabled:
                self._require_learning()
            state = self._read_state(memory_id)
            entry = self._entry(state, revision_sha256)
            if require_learning_enabled and entry["latest_revision_sha256"] != revision_sha256:
                raise ValueError("function_memory_automatic_revision_changed")
            if entry["status"] == "disabled":
                raise ValueError("function_memory_disabled")
            if entry["status"] == "draft":
                raise ValueError("function_memory_review_required")
            frozen = _copy(validate_run(validation_run_id))
            if type(frozen) is not dict or "inputs" not in frozen:
                raise ValueError("function_memory_validation_plan_invalid")
            binding = frozen.get("function_memory")
            binding = binding if type(binding) is dict else {}
            expected = self._compile(entry, frozen["inputs"], "trial", prepared_context=binding.get("prepared_context"))
            if _canonical(frozen) != _canonical(expected):
                raise ValueError("function_memory_validation_plan_mismatch")
            previous = state["enabled_revision_sha256"]
            if previous is not None and previous != revision_sha256:
                # The caller may still have the enable action from an older
                # completed trial. Check the lineage under the activation lock.
                order = self._revision_order(state)
                if order.index(previous) < order.index(revision_sha256):
                    raise ValueError("function_memory_activation_revision_superseded")
                state["revisions"][previous]["status"] = "reviewed"
            state["enabled_revision_sha256"] = revision_sha256
            state["revisions"][revision_sha256].update(status="enabled", validation_run_id=validation_run_id)
            self._write_state(state)
            return self._entry(state, revision_sha256)
