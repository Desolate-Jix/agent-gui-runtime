"""Graceful stop for callers that own one live Runtime MCP connection."""
from __future__ import annotations

import asyncio
import math
from time import monotonic


async def stop_and_wait_async(call, *, timeout=35.0, interval=.2):
    """Drain a plan cancellation before closing the host, without sending input.

    Pass the original connection's async call(tool, arguments). A cancellation
    receipt only acknowledges the control command. The owner still has to settle
    the actual worker and admit stop. On failure keep the connection for diagnosis.
    """
    if any(type(n) not in (int, float) or not math.isfinite(n) or n <= 0
           for n in (timeout, interval)):
        raise ValueError("invalid_cleanup_budget")
    deadline = monotonic() + timeout
    stop = await call("instant_stop", {})
    attempts = 1
    cancel_read = None
    while True:
        state = await call("instant_status", {})
        waiting = stop.get("stop_requested") is False
        if state.get("cleanup_verified") is True:
            if waiting or state.get("host_alive") is not False or state.get("pending_ids"):
                raise ValueError("inconsistent_cleanup_status")
            return {**state, "stop_attempts": attempts,
                    **({"task_plan_cancel_request_id": cancel_read} if cancel_read else {})}
        if state.get("host_alive") is False:
            raise ValueError("host_exited_cleanup_unverified")
        if monotonic() >= deadline:
            raise TimeoutError("benchmark_cleanup_not_verified")
        if waiting and not state.get("pending_ids") and state.get("phase") != "cleanup_pending":
            cancel = stop.get("task_plan_cancel_request_id")
            if cancel and cancel != cancel_read:
                result = await call("instant_result", {"request_id": cancel, "images": "none", "detail": "full"})
                if result.get("request_id") != cancel or result.get("status") not in {"pending", "returned"}:
                    raise ValueError("benchmark_plan_cancel_unresolved")
                if result["status"] == "returned":
                    expected = stop.get("task_plan_stop_run_id")
                    if expected and (result.get("result") or {}).get("run_id") != expected:
                        raise ValueError("benchmark_plan_cancel_mismatch")
                    cancel_read = cancel
            if not cancel or cancel == cancel_read:
                # Only the original host decides when the plan and runner have
                # both settled. A stale status report never grants a release.
                stop = await call("instant_stop", {})
                attempts += 1
        await asyncio.sleep(min(interval, max(0, deadline - monotonic())))


def stop_and_wait(call, *, timeout=35.0, interval=.2):
    """Sync variant for a direct MCP caller. Pass its existing call function."""
    async def invoke(tool, arguments):
        return call(tool, arguments)

    return asyncio.run(stop_and_wait_async(invoke, timeout=timeout, interval=interval))
