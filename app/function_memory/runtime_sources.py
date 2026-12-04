"""Read-only, text-free views of already completed local Runtime operations."""
from copy import deepcopy
from datetime import datetime, timezone
import re
from app.core.artifact_paths import artifact_io_path, resolved_artifact_path

from app.learning_memory.receipt_adapter import ExecutionReceiptPending
from .authoring import inspect_runtime_step


_SESSION = re.compile(r"session-[a-z0-9][a-z0-9_-]{0,79}\Z")
_REQUEST = re.compile(r"[a-z0-9][a-z0-9_-]{0,79}\Z")
_HASH = re.compile(r"[a-f0-9]{64}\Z")


def _session(data_root, session_id):
    if type(session_id) is not str or not _SESSION.fullmatch(session_id):
        raise ValueError("function_memory_runtime_session_invalid")
    root = resolved_artifact_path(data_root)
    session = resolved_artifact_path(root / session_id)
    if session.parent != root or session.name != session_id or not artifact_io_path(session).is_dir():
        raise ValueError("function_memory_runtime_session_invalid")
    return session


def _responses(session):
    folder = session / "responses"
    if resolved_artifact_path(folder) != folder:
        raise ValueError("function_memory_runtime_responses_invalid")
    return sorted(resolved_artifact_path(path) for path in artifact_io_path(folder).glob("*.json")
                  if _REQUEST.fullmatch(path.stem) and artifact_io_path(path).is_file())


def list_runtime_sessions(data_root):
    """List direct historical session directories; never attach or start a host."""
    root = resolved_artifact_path(data_root)
    if not artifact_io_path(root).is_dir():
        return []
    rows = []
    for path in artifact_io_path(root).iterdir():
        if not _SESSION.fullmatch(path.name):
            continue
        try:
            session = _session(root, path.name)
            responses = _responses(session)
            modified = max([artifact_io_path(session).stat().st_mtime,
                            *(artifact_io_path(p).lstat().st_mtime for p in responses)])
        except (OSError, ValueError):
            continue
        rows.append({"session_id": path.name, "request_count": len(responses),
            "modified_at": datetime.fromtimestamp(modified, timezone.utc).isoformat()})
    return sorted(rows, key=lambda row: (row["modified_at"], row["session_id"]), reverse=True)


def _reason(error):
    # Exceptions from malformed JSON/images may contain paths or values. Publish
    # bounded codes only, never an exception repr or original private text.
    if isinstance(error, ExecutionReceiptPending):
        return "awaiting_execution_result"
    if isinstance(error, OSError):
        return "runtime_source_unreadable"
    code = str(error)
    return code if re.fullmatch(r"function_memory_[a-z0-9_]+", code) else "runtime_source_invalid"


def _read(session, execution_request_id):
    path = session / "responses" / (execution_request_id + ".json")
    try:
        inspected = inspect_runtime_step(session, execution_request_id)
        modified = datetime.fromtimestamp(artifact_io_path(path).stat().st_mtime, timezone.utc).isoformat()
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        return {"execution_request_id": execution_request_id, "status": "unavailable", "reason": _reason(error)}
    action = inspected["action"]
    completed = inspected["completed_at"]
    try:
        completed = datetime.fromisoformat(completed)
        completed = completed.astimezone(timezone.utc).isoformat() if completed.tzinfo is not None else None
    except (TypeError, ValueError):
        completed = None
    return {"execution_request_id": execution_request_id, "status": "available",
        "source_fingerprint": inspected["source_fingerprint"], "kind": action["kind"],
        **({"click_kind": action["click_kind"]} if action["kind"] == "click" else {}),
        "label": action.get("goal", action.get("field_goal")),
        "application": deepcopy(inspected["application"]), "window_identity": deepcopy(inspected["window_identity"]),
        "before": deepcopy(inspected["frames"]["before"]), "after": deepcopy(inspected["frames"]["after"]),
        "modified_at": modified, **({"completed_at": completed} if completed is not None else {}),
        **({"execution_timing": deepcopy(inspected["execution_timing"])} if "execution_timing" in inspected else {}),
        "parameter_required": bool(inspected["parameters"])}


def list_runtime_sources(data_root, session_id):
    session = _session(data_root, session_id)
    rows = []
    for path in _responses(session):
        try:
            modified = datetime.fromtimestamp(artifact_io_path(path).lstat().st_mtime, timezone.utc).isoformat()
        except OSError:
            continue  # It vanished before this read-only inventory snapshot.
        row = _read(session, path.stem)
        if "modified_at" not in row:
            row["modified_at"] = modified
        rows.append(row)
    return {"session_id": session_id, "sources": sorted(rows,
        key=lambda row: (row.get("completed_at", row["modified_at"]), row["execution_request_id"]))}


def read_runtime_source(data_root, session_id, execution_request_id, expected_fingerprint=None):
    if type(execution_request_id) is not str or not _REQUEST.fullmatch(execution_request_id):
        raise ValueError("function_memory_runtime_request_invalid")
    if expected_fingerprint is not None and (type(expected_fingerprint) is not str
                                            or not _HASH.fullmatch(expected_fingerprint)):
        raise ValueError("function_memory_runtime_fingerprint_invalid")
    session = _session(data_root, session_id)
    _responses(session)  # Validate the same confined responses directory as list.
    row = _read(session, execution_request_id)
    if row["status"] != "available":
        raise ValueError("function_memory_runtime_source_unavailable:" + row["reason"])
    if expected_fingerprint is not None and row["source_fingerprint"] != expected_fingerprint:
        raise ValueError("function_memory_runtime_source_changed")
    return row


__all__ = ["list_runtime_sessions", "list_runtime_sources", "read_runtime_source"]
