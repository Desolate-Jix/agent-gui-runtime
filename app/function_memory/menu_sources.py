"""Retain the evidence of an imported menu without publishing its individual clicks."""
from contextlib import ExitStack
from hashlib import sha256
import re

from app.core.artifact_paths import artifact_io_path, resolved_artifact_path
from app.learning_memory.receipt_adapter import content_hash


def selection_slot(pixels, controls, target):
    """Match the same picker after translation, ignoring just its selected value."""
    from .live_learning import _heading

    left = _heading(pixels, controls, target)[0]
    x, y, _, h = target
    row = sorted(b for b in controls if abs(b[1] - y) <= 2 and abs(b[3] - h) <= 2)
    # Edge can rasterize a rounded corner one RGB level differently after
    # translation. This fingerprint only suppresses card creation. Retain the
    # complete row geometry, heading and neighbouring labels, ignoring the
    # variable value and the four small anti-aliased corners of each control.
    parts = []
    for bx, by, bw, bh in row:
        patch = pixels[by:by+bh, bx:bx+bw].copy()
        if bx == x:
            patch[2:-2, 2:-2] = 0
        for edge in (patch[:4], patch[-4:]):
            edge[:, :4] = 0
            edge[:, -4:] = 0
        parts.append([bx-left, by-y, bw, bh, sha256(patch.tobytes()).hexdigest()])
    return content_hash([x-left, parts])


def preparation_key(application, slot):
    return content_hash([{k: v.casefold() for k, v in application.items()}, slot])


def observed_preparation(session, source, result):
    """Never dispatch from this heuristic. It can only suppress a new single-click card."""
    if source["action"].get("click_kind", "single") != "single":
        return None
    from .automatic import dispatched_point
    from .authoring import _image
    from .live_learning import _body_changed, _controls

    point = dispatched_point(result["response"]["data"]["result"], source)
    if not point:
        return None
    raw = _image(session, source["event"]["before"])[0]
    pixels, controls = _controls(raw)
    hits = [b for b in controls if b[0] <= point["x"] < b[0]+b[2] and b[1] <= point["y"] < b[1]+b[3]]
    if len(hits) != 1:
        return None
    try:
        key = preparation_key(source["application"], selection_slot(pixels, controls, hits[0]))
    except ValueError:
        return None
    after = _image(session, source["event"]["after"])[0]
    return key if _body_changed({"before": raw, "after": after}, hits[0]) else None


def check_standalone(root, source_id, preparation):
    # The final check runs under the same catalog lock as save_menus. A late
    # completion cannot republish a member after the menu has been committed.
    if artifact_io_path(root / ".menu-sources" / source_id).is_dir():
        raise ValueError("function_memory_menu_member")
    slots = artifact_io_path(root / ".menu-preparations")
    if slots.is_dir():
        key = preparation()
        if key and (slots / key).is_dir():
            raise ValueError("function_memory_variable_preparation")


def menu_member(session, rid, response):
    """A settled single may have been absorbed since the receipt was written."""
    from app.learning_memory.receipt_adapter import SHARED_CAPTURE_PROJECTION, runtime_source_id
    archive = artifact_io_path(session.parent / "memory-library" / "function-memory" / ".menu-sources")
    if not archive.is_dir():
        return False
    digest = content_hash(response)
    return any((archive / runtime_source_id(session.name, rid, digest, version)).is_dir()
               for version in (None, SHARED_CAPTURE_PROJECTION))


def same_menu_pixels(library_root, previous, current):
    """A new receipt may describe the exact same proven menu. Never match by name alone."""
    from copy import deepcopy
    from app.learning_memory.target_recipe import target_source_regions

    def normalized(definition):
        value = deepcopy(definition)
        for step in value["plan"]["steps"]:
            action = step["action"]
            action["target_memory"] = target_source_regions(library_root, action["target_memory"])
        return value

    return normalized(previous) == normalized(current)


def _same_unconfirmed_click(catalog, memory_id, source_id, rid):
    from app.learning_memory.target_recipe import target_source_identity
    from .automatic_step import _review

    if not artifact_io_path(catalog._state_path(memory_id)).is_file():
        return False
    state = catalog._read_state(memory_id)
    if len(state["revisions"]) != 1 or state["enabled_revision_sha256"] is not None:
        return False
    entry = catalog._entry(state)
    if (entry["status"] != "reviewed" or entry["review"] != _review()
            or entry["validation_run_id"] is not None):
        return False
    steps = entry["definition"]["plan"]["steps"]
    if len(steps) != 1 or steps[0]["action"].get("kind") != "click":
        return False
    reference = steps[0]["action"]["target_memory"]
    return target_source_identity(catalog.root.parent, reference) == (source_id, rid)


def _private_directory(root, name):
    path = root / name
    if resolved_artifact_path(path) != path:
        raise ValueError("function_memory_menu_directory_redirected")
    artifact_io_path(path).mkdir(exist_ok=True)
    return path


def absorb_sources(catalog, sources, preparations):
    """Run last in save_menus, under its lock. Restore moved cards on any error.

    Each private directory is a receipt-specific exclusion, with the original
    single-click catalog entry inside when settlement won the race. This leaves
    immutable definitions, templates and raw receipts intact.
    """
    with ExitStack() as undo:
        if preparations:
            slots = _private_directory(catalog.root, ".menu-preparations")
            for key in preparations:
                if not re.fullmatch("[a-f0-9]{64}", key):
                    raise ValueError("function_memory_preparation_invalid")
                marker = artifact_io_path(slots / key)
                if not marker.is_dir():
                    marker.mkdir()
                    undo.callback(marker.rmdir)
        if sources:
            archive = _private_directory(catalog.root, ".menu-sources")
            for memory_id, source_id, rid in sources:
                if (not re.fullmatch("learning-[a-f0-9]{32}", source_id)
                        or not re.fullmatch("auto-step-[a-f0-9]{64}", memory_id)):
                    raise ValueError("function_memory_menu_source_invalid")
                target = artifact_io_path(archive / source_id)
                if target.is_dir():
                    continue
                source = catalog.root / memory_id
                if resolved_artifact_path(source) != source:
                    raise ValueError("function_memory_menu_directory_redirected")
                if _same_unconfirmed_click(catalog, memory_id, source_id, rid):
                    original = artifact_io_path(source)
                    original.rename(target)
                    undo.callback(target.rename, original)
                else:
                    target.mkdir()
                    undo.callback(target.rmdir)
        undo.pop_all()
