"""Synthetic current-row evidence for selection contracts; no desktop access."""
from tests.test_workflow_uia_rows import scene


def name_scene():
    snapshot, strategy, capture, bindings = scene()
    controls = {control["control_id"]: control for control in snapshot["controls"]}
    for row_id, label_id in (("a", "aid"), ("b", "bid")):
        controls[row_id]["name"] = controls[label_id]["name"]
        controls[label_id]["control_type"] = "Edit"
    strategy["properties"] = [{"property": "record_id", "source": "row",
                                "control_type": "ListItem", "read": "name"}]
    strategy["action"] = {"source": "row_name", "control_type": "Edit"}
    return snapshot, strategy, capture, bindings
