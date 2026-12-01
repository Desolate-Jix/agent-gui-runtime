"""Current Agent drag uses original receipts, permission and explicit review."""
import asyncio
from copy import deepcopy

import pytest

from app.execution.local_action_contract import LocalDragRequest
from tests.test_current_agent_client import CurrentSDK, client, verification


DRAG = {"kind": "step", "operation": "drag", "request": {"start": {"x": 25, "y": 30},
    "end": {"x": 60, "y": 40}, "source_request_id": "before", "source_capture_id": "capture-before", "source_sha256": "a" * 64}}


class DragSDK(CurrentSDK):
    def _run(self, request_id, command):
        if command.get("operation") == "drag":
            self.inputs.append(request_id)
            capture = self._capture(request_id)
            expected = LocalDragRequest.model_validate(command["request"]).model_dump()
            return self._receipt(request_id, {"contract_version": "local_direct_step_v1", "operation": "drag",
                "phase": "returned",
                "response": {"success": True, "data": {"contract_version": "drag_action.v1",
                    **{key: expected[key] for key in ("start", "end", "duration_ms")},
                    "source_binding": {key: expected[key] for key in ("source_request_id", "source_capture_id", "source_sha256")},
                    "execution_path": {"action_executed": True}}},
                "observation": {"status": "captured", "capture": capture}})
        return super()._run(request_id, command)


def test_current_agent_drag_pending_reads_original_once_and_requires_review(tmp_path):
    sdk = DragSDK(tmp_path / "runtime")
    sdk.pending_once.add("drag-1")
    async def scenario():
        async with client(tmp_path, sdk) as opened:
            value = await opened.agent_prepare(deepcopy(DRAG), "drag-1")
            assert value["status"] == "pending"
            with pytest.raises(ValueError, match="pending_receipt_id_required"):
                await opened.agent_status("new-id")
            value = await opened.agent_status("drag-1")
            assert value["status"] == "verification_required"
            assert value["current_agent"]["action_executed"] is True
            with pytest.raises(ValueError, match="verification_or_terminal_required"):
                await opened.agent_prepare(deepcopy(DRAG), "drag-2")
            await opened.agent_verify("success", verification(value["current_agent"]))
            await opened.agent_complete()
    asyncio.run(scenario())
    assert sdk.inputs == ["drag-1"]
    assert sum(name == "instant_result" and args["request_id"] == "drag-1" for name, args in sdk.calls) == 1


def test_current_agent_drag_keeps_read_only_permission_gate(tmp_path):
    sdk = DragSDK(tmp_path / "runtime")
    async def scenario():
        async with client(tmp_path, sdk, allow_actions=False) as opened:
            with pytest.raises(ValueError, match="read_only"):
                await opened.agent_prepare(deepcopy(DRAG), "drag-1")
    asyncio.run(scenario())
    assert sdk.inputs == []


@pytest.mark.parametrize("capabilities", [
    {"image_transport": "unknown", "current_vision": "supported"},
    {"image_transport": "supported", "current_vision": "unsupported"},
])
def test_current_agent_drag_requires_declared_original_image_and_vision(tmp_path, capabilities):
    sdk = DragSDK(tmp_path / "runtime")
    async def scenario():
        async with client(tmp_path, sdk, client_vision_capabilities=capabilities) as opened:
            with pytest.raises(ValueError, match="vision_capability_required"):
                await opened.agent_prepare(deepcopy(DRAG), "drag-1")
    asyncio.run(scenario())
    assert sdk.inputs == []
