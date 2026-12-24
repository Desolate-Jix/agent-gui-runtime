"""Small caller helpers for one observed run of contiguous text fields.

Use one ExecutionClient with recognition_source="agent_current". Pass the
command to execute once. Resolve any required grounding on the current
original image and continue the original worker. Always inspect outcomes
and the final image. These pure functions never send input or approve retries.
"""
from __future__ import annotations

from itertools import takewhile

from app.execution.form_fill import FormFillRequest
from app.execution.form_progress import summarize_text_batch as summarize_text_batch
from app.vision.recognition_source import (
    ClientVisionCapabilities, RecognitionSourceConfig, resolve_recognition_route,
)


def build_text_batch(fields, *, vision_capabilities):
    """Declare one visible, independent set in known Tab order.

    Each entry requires label (the exact accessible name) and text. End
    the set before an autocomplete, option, modal, submission or navigation.
    The Runtime owns first-field grounding, focus checks and value readback.
    """
    capabilities = ClientVisionCapabilities.model_validate(vision_capabilities)
    route = resolve_recognition_route(RecognitionSourceConfig(source="agent_current"), capabilities)
    if route.status != "eligible":
        raise ValueError("form_batch_current_vision_required")
    if not isinstance(fields, (list, tuple)) or not fields or not isinstance(fields[0], dict):
        raise ValueError("form_batch_fields_invalid")
    group = fields[0].get("tab_group", "current")
    rows = []
    for field in fields:
        if (not isinstance(field, dict) or field.get("kind", "text") != "text"
                or field.get("tab_group", "current") != group or group is None
                or field.get("clear_existing", True) is not True):
            raise ValueError("form_batch_boundary")
        rows.append({"kind": "text", "field_goal": field.get("label"),
                     "tab_group": group, "clear_existing": True, **field})
    request = {"text_navigation": "tab_groups", "fields": rows}
    try:
        FormFillRequest.model_validate(request)
    except ValueError:
        # Validation errors can contain copies of the original user data.
        raise ValueError("form_batch_fields_invalid") from None
    return {"kind": "form_fill", "request": request,
            "vision_capabilities": capabilities.model_dump(exclude_unset=True)}


def next_text_batch(fields, *, vision_capabilities):
    """Take only the first explicitly grouped text run from an observed page.

    A mixed list uses kind="text", tab_group="<stable group>" for known
    consecutive fields. Missing groups and all other controls are boundaries.
    Return None when the caller must inspect the leading control. Never skip a
    boundary or prebuild the commands for a future screen.
    """
    if not fields:
        return None
    group = fields[0].get("tab_group")
    if not group or fields[0].get("kind") != "text":
        return None
    batch = list(takewhile(lambda f: f.get("kind") == "text" and f.get("tab_group") == group, fields))
    return build_text_batch(batch, vision_capabilities=vision_capabilities)
