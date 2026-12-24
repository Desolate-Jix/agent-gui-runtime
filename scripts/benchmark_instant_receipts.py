"""Measure one MCP connection (stdio, or --memory) with simulated form captures.

No desktop host, browser, input, model, client relay, or user data. Times exclude
startup. The executor may run between calls, so only its overlap is subtracted
from call time. The client verifies each returned image before the next request.
Two fixture-only measurements bracket each group outside the timed MCP calls.
CPU includes the synthetic worker and, with --memory, the client in this process.
Windows CPU time can be quantized to scheduler ticks. Compare process cycles
on the same machine and use --short-count 120 for a larger short-command group.
"""
import argparse
import asyncio
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, contextmanager
from hashlib import sha256
import json
from pathlib import Path
import statistics
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core.instant_attachment_transport import InstantAttachmentTransport
from app.instant_mcp import InstantSession, build_server, write_json


def process_cycles():
    """Own process only. No attempt to infer seconds from a variable clock rate."""
    if sys.platform == "win32":
        import ctypes
        cycles = ctypes.c_uint64()
        if ctypes.windll.kernel32.QueryProcessCycleTime(ctypes.c_void_p(-1), ctypes.byref(cycles)):
            return cycles.value
    return None


class Fixture(InstantAttachmentTransport):
    """Only a temporary command queue and a serial simulated capture worker."""
    image = InstantSession.image
    _receipt_image = getattr(InstantSession, "_receipt_image", None)
    reads = 0
    pending_reads = 0
    owner_checks = 0

    def result(self, request_id):
        value = super().result(request_id)
        self.reads += 1
        self.pending_reads += int(value["status"] == "pending")
        return value

    def fixture_metrics(self) -> dict:
        return {"cpu_ns": time.process_time_ns(), "cpu_cycles": process_cycles(), "reads": self.reads,
                "pending_reads": self.pending_reads, "owner_checks": self.owner_checks}

    def _host_alive(self):
        self.owner_checks += 1
        return True

    def submit(self, request_id, command):
        if command != {"kind": "capture"} or self._path(request_id, "commands").exists():
            raise ValueError("fixture accepts each unique capture request only once")
        value = super().submit(request_id, command)
        self.pool.submit(self.publish, request_id, command)
        return value

    def publish(self, request_id, command):
        start = time.perf_counter_ns()
        delay = {"run": .012, "poll": .230, "bounded": .230, "long": 1.230}
        time.sleep(delay[request_id.split("-", 1)[0]])
        end = time.perf_counter_ns()
        write_json(self._path(request_id, "responses"), {
            "command": command, "status": "returned", "observation": self.frame,
            "command_wall_ms": (end - start) / 1e6,
            "result": {"fixture_id": request_id, "start_ns": start, "end_ns": end}})


@contextmanager
def fixture():
    from PIL import Image, ImageDraw

    with tempfile.TemporaryDirectory() as tmp, ThreadPoolExecutor(max_workers=1) as pool:
        root = Path(tmp)
        session = Fixture(root, root, recognition_source="agent_current")
        session.session, session.pool = root, pool
        for folder in ("commands", "responses"):
            (root / folder).mkdir()
            for i in range(104):
                write_json(root / folder / f"old-{i}.json", {"kind": "capture"})
        write_json(root / "report.json", {"phase": "ready"})
        image = Image.new("RGB", (900, 500), "white")
        draw = ImageDraw.Draw(image)
        for i, text in enumerate(("Name   Example", "Email   trial@example.invalid", "Role   Trial")):
            y = 40 + 60 * i
            draw.rectangle((30, y, 510, y + 40), outline="black")
            draw.text((40, y + 10), text, fill="black")
        path = root / "fixture.png"
        image.save(path)
        session.frame = {"image_path": str(path), "sha256": sha256(path.read_bytes()).hexdigest()}
        app = build_server(session)
        app.add_tool(session.fixture_metrics, name="fixture_metrics")
        yield app


async def measure(client, mode, count):
    async def metrics():
        result = await client.call_tool("fixture_metrics", {})
        return json.loads(result.content[0].text)

    before = await metrics()
    calls, executions, lags = [], [], []
    for i in range(count):
        request_id = f"{mode}-{i}"
        tool = "instant_run"
        args = {"request_id": request_id, "command": {"kind": "capture"},
                "wait_ms": 2000 if mode in {"run", "long"} else 0, "images": "after"}
        for attempt in range(20):
            start = time.perf_counter_ns()
            response = await client.call_tool(tool, args, read_timeout_seconds=5)
            end = time.perf_counter_ns()
            calls.append((start, end))
            receipt = json.loads(response.content[0].text)
            if response.is_error or receipt["request_id"] != request_id:
                raise RuntimeError("missing original receipt")
            if receipt["status"] != "pending":
                break
            if attempt and mode == "poll":
                await asyncio.sleep(.1)
            tool = "instant_result"
            args = {"request_id": request_id, "detail": "compact", "images": "after"}
            if mode == "bounded":
                args["wait_ms"] = 2000
        result = receipt.get("result", {})
        if receipt["status"] != "returned" or result.get("fixture_id") != request_id:
            raise RuntimeError("fixture did not return its original result")
        original = base64.b64decode(response.content[1].data, validate=True)
        if sha256(original).hexdigest() != receipt["image_delivery"][0]["sha256"]:
            raise RuntimeError("image digest mismatch")
        executions.append((result["start_ns"], result["end_ns"]))
        lags.append(end - result["end_ns"])
    after = await metrics()
    total = calls[-1][1] - calls[0][0]
    in_calls = sum(b - a for a, b in calls)
    executor = sum(d - c for c, d in executions)
    overlap = sum(max(0, min(b, d) - max(a, c)) for a, b in calls for c, d in executions)
    values = {"total": total, "executor": executor, "in_calls": in_calls,
              "other_in_calls": in_calls - overlap, "caller_gaps": total - in_calls,
              "executor_during_gaps": executor - overlap, "explicit_user_wait": 0,
              "median_retrieval_lag": statistics.median(lags), "server_process_cpu": after["cpu_ns"] - before["cpu_ns"]}
    cycles = (after["cpu_cycles"] - before["cpu_cycles"]
              if None not in (before["cpu_cycles"], after["cpu_cycles"]) else None)
    return {"requests": count, "mcp_calls": len(calls), "server_process_cycles": cycles,
            "receipt_reads": after["reads"] - before["reads"],
            "pending_reads": after["pending_reads"] - before["pending_reads"],
            "owner_checks": after["owner_checks"] - before["owner_checks"],
            **{key + "_ms": round(value / 1e6, 3) for key, value in values.items()}}


@asynccontextmanager
async def transport(memory):
    if memory:
        from mcp.shared.memory import create_client_server_memory_streams

        with fixture() as app:
            server = app._lowlevel_server
            async with create_client_server_memory_streams() as (pair, other):
                task = asyncio.create_task(server.run(*other, server.create_initialization_options()))
                try:
                    yield pair
                finally:
                    await pair[1].aclose()
                    await task
        return

    from mcp import StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(command=sys.executable,
        args=["-B", "-X", "utf8", str(Path(__file__).resolve()), "--fixture"], cwd=str(ROOT))
    async with stdio_client(params) as streams:
        yield streams


async def main(memory, short_count=12):
    from mcp import ClientSession

    async with transport(memory) as streams, ClientSession(*streams) as client:
        await client.initialize()
        tools = (await client.list_tools()).tools
        schema = next(tool.input_schema for tool in tools if tool.name == "instant_result")
        data = {"scope": "synthetic_captures", "transport": "memory" if memory else "stdio",
                "history_at_start": 104, "actual_input_executed": False,
                "run": await measure(client, "run", short_count),
                "poll": await measure(client, "poll", 5)}
        if "wait_ms" in schema["properties"]:
            data["bounded"] = await measure(client, "bounded", 5)
        data["long"] = await measure(client, "long", 1)
        print(json.dumps(data, indent=2))


if __name__ == "__main__":
    if sys.argv[1:] == ["--fixture"]:
        with fixture() as server:
            server.run()
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("--memory", action="store_true")
        parser.add_argument("--short-count", type=int, default=12)
        args = parser.parse_args()
        if args.short_count < 1:
            parser.error("--short-count must be positive")
        asyncio.run(main(args.memory, args.short_count))
