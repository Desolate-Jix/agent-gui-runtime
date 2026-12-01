"""Short authenticated reads around lock-free target matching.

The snapshot exposes only its pinned content and evidence. Immutable recipe,
descriptor and image files keep their normal digest checks; a second locked read
rejects changed evidence or a deleted interface before a result is returned.
"""
from contextlib import contextmanager
from copy import deepcopy

from app.desktop_review.interface_content import InterfaceContentService
from app.desktop_review.workspace import NativeReviewFacade
from .workspace import MemoryWorkspace


class TargetReadSnapshot:
    """Read-only, invocation-local facade; it never owns the workspace lock."""

    pinned_interface_references = True

    def __init__(self, library, reference, recipe):
        self._artifact_root = library._artifact_root
        self._workspace_root = library._workspace_root
        self._reference = deepcopy(reference)
        self._recipe = deepcopy(recipe)
        self._pin = (recipe["interface_id"], recipe["interface_version_id"])
        self._content = library.load_interface_content(*self._pin)
        self._evidence = library.load_interface_content_evidence(*self._pin)
        self._active = True

    def _require_open(self):
        if not self._active:
            raise ValueError("target_read_snapshot_closed")

    def _require_pin(self, interface_id, version_id):
        self._require_open()
        if (interface_id, version_id) != self._pin:
            raise ValueError("target_read_snapshot_reference_mismatch")

    def load_recipe(self, reference):
        self._require_open()
        if reference != self._reference:
            raise ValueError("target_read_snapshot_reference_mismatch")
        return deepcopy(self._recipe)

    def load_interface_content(self, interface_id, version_id=None):
        self._require_pin(interface_id, version_id)
        return deepcopy(self._content)

    def load_interface_content_evidence(self, interface_id, version_id=None):
        self._require_pin(interface_id, version_id)
        return deepcopy(self._evidence)

    def _artifact_file(self, value, label):
        self._require_open()
        return NativeReviewFacade._artifact_file(self, value, label)


def _active_templates(library, recipe):
    if any(row["kind"] == "template" for row in
           [*recipe["strategies"], *recipe["scope"].get("anchors", [])]):
        InterfaceContentService(library)._require_active(recipe["interface_id"])


@contextmanager
def target_read_scope(library_root, reference):
    """Authenticate fixed evidence, release the owner lock, then reauthenticate.

    Callers must leave their editing transaction before entering this scope.
    Matching runs against pinned semantic objects and digest-bound asset files,
    not an unlocked mutable workspace or a second execution implementation.
    """
    from .target_recipe import load_target_recipe

    with MemoryWorkspace(library_root) as library:
        recipe = load_target_recipe(library, reference)
        _active_templates(library, recipe)
        snapshot = TargetReadSnapshot(library, reference, recipe)
    try:
        yield snapshot
        with MemoryWorkspace(library_root) as library:
            current = load_target_recipe(library, reference)
            _active_templates(library, current)
            if (current != recipe or library.load_interface_content(*snapshot._pin) != snapshot._content
                    or library.load_interface_content_evidence(*snapshot._pin) != snapshot._evidence):
                raise ValueError("target_read_evidence_changed")
    finally:
        snapshot._active = False


__all__ = ["target_read_scope"]
