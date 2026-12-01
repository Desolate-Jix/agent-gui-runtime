"""Open and save synthetic learning drafts through maintained services only."""
from copy import deepcopy

from app.learning_memory.workspace import MemoryWorkspace
from tests.helpers.memory_evidence import _reply, _stop


def read_learning(store, root):
    with MemoryWorkspace(root) as library:
        return library.read_workflow_learning(store.session)


def ready_learning(store, root):
    request = _stop(store)["synthesis_request"]
    store.control("learning_workflow", _reply(request), "draft-ready")
    return read_learning(store, root)


def save_learning_draft(root, state, request_id, *, definition=None):
    baseline, draft = state["program"], state["synthesis"]["draft"]
    edited = deepcopy(draft["definition"] if definition is None else definition)
    references = {step["action"]["target_memory"]["recipe_id"] for step in edited["steps"]
                  if "target_memory" in step["action"]}
    recipes = [item["recipe"] for item in draft["proposed_target_recipes"]
               if item["recipe"]["recipe_id"] in references]
    with MemoryWorkspace(root) as library:
        return library.save_workflow_program(baseline["workflow_id"], baseline["content_sha256"],
            edited, request_id, target_recipes=recipes)
