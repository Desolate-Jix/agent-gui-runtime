"""同一 Instant MCP 连接上的基准调用与原请求回读。"""
from __future__ import annotations

import asyncio
from contextlib import AsyncExitStack
from contextvars import ContextVar
from copy import deepcopy
import json
import inspect
import math
import os
from pathlib import Path
import re
import sys
from time import monotonic, monotonic_ns
from uuid import uuid4

from scripts.session_cleanup import stop_and_wait_async
from scripts.smoke_instant_mcp import server_arguments


_READ_ONLY_KINDS = frozenset({
    "discover", "capture", "read_text", "grounding_status", "agent_command_status",
    "learning_start", "learning_status", "learning_stop", "learning_recover",
    "learning_event", "learning_review", "learning_projection", "learning_import",
    "learning_library", "learning_memory", "learning_save_interface", "learning_commit",
    "learning_project", "learning_reuse", "learning_adopt_source", "learning_template",
    "learning_feedback",
})
_READ_ONLY_WORKFLOW_ACTIONS = frozenset({
    "compile", "read", "save", "start", "prepare", "review", "verify", "status", "cancel",
    "synthesis_prepare", "synthesis_status", "synthesis_complete", "synthesis_resume",
})
_READ_ONLY_PLAN_ACTIONS = frozenset({"status", "cancel", "observe"})
_PLAN_TERMINAL = frozenset({"completed", "failed", "cancelled"})
_TOOLS = frozenset({"instant_status", "instant_submit", "instant_result", "instant_run", "instant_image"})


def _validate_pre_action_review_packet(packet, snapshot, previous):
    """Validate host evidence bindings without reading files or issuing approval."""
    from app.execution.task_plan_review import digest
    try:
        pending = snapshot['pending']
        envelope, assessment, frame = packet['envelope'], packet['assessment'], packet['before']
        request = assessment['evaluation_request']
        raw = assessment['judgment']['judgment_result']
        root = Path(packet['session_directory'])
        path = Path(frame['image_path'])
        refs = packet['evidence_refs']
        prior = (previous or {}).get('review_packet')
        if (snapshot['status'] != 'pending' or snapshot['runner_state'] != 'waiting'
                or snapshot['wait_reason'] != 'verification_required'
                or packet['stage'] != 'before_dispatch' or packet['action_executed'] is not False
                or packet['authorizes_action'] is not False or packet['automatic_retry_allowed'] is not False
                or packet['original_input_status'] != 'not_dispatched' or type(packet['assessment_round']) is not int
                or packet['assessment_round'] != 0
                or any(packet[key] != snapshot[key] for key in ('run_id', 'plan_sha256', 'session_directory'))
                or packet['command_id'] != packet['execution_request_id']
                or packet['execution_request_id'] != snapshot['active_command_id']
                or pending['execution_request_id'] != packet['execution_request_id']
                or pending['step_id'] != packet['step_id'] or packet['step_id'] != snapshot['current_step_id']
                or packet['packet_sha256'] != digest({k: v for k, v in packet.items() if k != 'packet_sha256'})
                or packet['evidence_set_sha256'] != digest(refs) or type(refs) is not list or not refs
                or frame['role'] != 'before' or frame['window_identity'] != snapshot['target_identity']
                or frame != envelope['frame'] or packet['candidate'] != envelope['candidate']
                or packet['profile_sha256'] != envelope['profile_sha256']
                or any(envelope[key] != packet[key] for key in ('run_id', 'step_id', 'attempt_id'))
                or envelope['review_context']['source_sha256'] != packet['plan_sha256']
                or assessment['scope'] != 'candidate' or assessment['disposition'] != 'review'
                or assessment['envelope_sha256'] != envelope['envelope_sha256']
                or raw['status'] != 'completed' or raw['adopted'] is not False
                or raw['choice_result']['choice'] not in {'condition_not_met', 'evidence_insufficient'}
                or raw['ordinary_review']['status'] != 'completed'
                or raw['ordinary_review']['review_result']['choice'] not in {'condition_not_met', 'evidence_insufficient'}
                or request['frames'] != [frame] or request['review_context']['source_id'] != packet['run_id']
                or request['review_context']['source_sha256'] != packet['plan_sha256']
                or not root.is_absolute() or not path.is_absolute() or not path.is_relative_to(root)
                or '..' in path.parts or {'path': path.relative_to(root).as_posix(), 'sha256': frame['sha256']} not in refs
                or prior is not None and prior != packet):
            raise ValueError('benchmark_task_plan_pre_action_review_binding_invalid')
        for ref in refs:
            relative = Path(ref['path'])
            if (set(ref) != {'path', 'sha256'} or relative.is_absolute() or relative.drive
                    or '..' in relative.parts or not relative.parts or relative.as_posix() != ref['path']
                    or re.fullmatch(r'[0-9a-f]{64}', ref['sha256']) is None):
                raise ValueError('benchmark_task_plan_pre_action_review_evidence_invalid')
    except (KeyError, TypeError, AttributeError) as error:
        raise ValueError('benchmark_task_plan_pre_action_review_binding_invalid') from error


def _validate_field_review_packet(packet, snapshot, previous):
    from app.execution.task_plan_review import digest
    body = {key: value for key, value in packet.items() if key != "packet_sha256"}
    pending, request = snapshot.get("pending"), packet.get("request")
    assessment, frames = packet.get("assessment"), packet.get("frames")
    refs, progress = packet.get("evidence_refs"), packet.get("progress_snapshot")
    is_hash = lambda value: isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None
    if (snapshot.get("status") != "pending" or snapshot.get("runner_state") != "waiting"
            or snapshot.get("wait_reason") != "verification_required" or not isinstance(pending, dict)
            or any(packet.get(key) != snapshot.get(key) for key in ("run_id", "plan_sha256", "session_directory"))
            or packet.get("step_id") != snapshot.get("current_step_id")
            or pending.get("step_id") != packet.get("step_id")
            or packet.get("command_id") != packet.get("execution_request_id")
            or packet.get("execution_request_id") != snapshot.get("active_command_id")
            or pending.get("execution_request_id") != packet.get("execution_request_id")
            or packet.get("stage") != "after_type" or type(packet.get("assessment_round")) is not int
            or packet["assessment_round"] != 0 or packet.get("authorizes_action") is not False
            or packet.get("automatic_retry_allowed") is not False or not is_hash(packet.get("plan_sha256"))
            or not isinstance(packet.get("session_directory"), str)
            or packet.get("packet_sha256") != digest(body)
            or not isinstance(refs, list) or not refs or packet.get("evidence_set_sha256") != digest(refs)
            or not isinstance(progress, dict) or progress not in refs or not is_hash(packet.get("progress_sha256"))
            or packet.get("progress_sha256") != progress.get("sha256")
            or not isinstance(request, dict) or not isinstance(assessment, dict)
            or not isinstance(request.get("review_context"), dict)
            or not isinstance(frames, list) or len(frames) != 1 or packet.get("after") != frames[-1]
            or request.get("frames") != frames or request.get("execution_request_id") != packet.get("execution_request_id")
            or not isinstance(packet.get("condition"), str) or not packet["condition"].strip()
            or packet.get("condition") != request.get("condition")
            or any(assessment.get(key) != request.get(key) for key in (
                "request_id", "execution_request_id", "step_id", "condition", "frames", "review_context"))
            or (request.get("review_context") or {}).get("source_id") != packet.get("run_id")
            or (request.get("review_context") or {}).get("source_sha256") != packet.get("plan_sha256")):
        raise ValueError("benchmark_task_plan_field_review_binding_invalid")
    # 只映射宿主已绑定的引用；客户端不读取截图，也不将输入前缀推断为整个命令完成。
    root = Path(packet["session_directory"])
    paths = set()
    for ref in refs:
        if (not isinstance(ref, dict) or set(ref) != {"path", "sha256"}
                or not isinstance(ref["path"], str) or not ref["path"] or not is_hash(ref["sha256"])):
            raise ValueError("benchmark_task_plan_field_review_evidence_invalid")
        path = Path(ref["path"])
        if (not root.is_absolute() or not path.parts or path.is_absolute() or path.drive or ".." in path.parts
                or path.as_posix() != ref["path"] or ref["path"] in paths):
            raise ValueError("benchmark_task_plan_field_review_evidence_invalid")
        paths.add(ref["path"])
    for frame in frames:
        if (not isinstance(frame, dict) or not isinstance(frame.get("image_path"), str)
                or not is_hash(frame.get("sha256")) or frame.get("role") != "after"
                or not isinstance(frame.get("capture_id"), str) or not frame["capture_id"]
                or frame.get("window_identity") != snapshot.get("target_identity")):
            raise ValueError("benchmark_task_plan_field_review_evidence_invalid")
        path = Path(frame["image_path"])
        if not path.is_absolute() or not path.is_relative_to(root):
            raise ValueError("benchmark_task_plan_field_review_evidence_invalid")
        relative = path.relative_to(root)
        if not relative.parts or ".." in relative.parts or {"path": relative.as_posix(), "sha256": frame["sha256"]} not in refs:
            raise ValueError("benchmark_task_plan_field_review_evidence_invalid")
    prior = (previous or {}).get("review_packet")
    if prior is not None and prior != packet:
        raise ValueError("benchmark_task_plan_field_review_packet_changed")


def _validate_manual_packet_progress(packet, previous):
    ancestors = packet.get("packet_ancestors")
    revision = packet.get("packet_revision")
    basis = packet.get("assessment_basis")
    if (type(revision) is not int or not 1 <= revision <= 2
            or not isinstance(ancestors, list) or len(ancestors) != revision
            or any(not isinstance(item, str) or not re.fullmatch(r"[0-9a-f]{64}", item) for item in ancestors)
            or len(set(ancestors)) != len(ancestors) or packet["packet_sha256"] in ancestors
            or packet.get("previous_packet_sha256") != ancestors[-1]
            or not isinstance(basis, dict) or set(basis) != {"packet_sha256", "evidence_set_sha256", "assessment_round"}
            or basis["packet_sha256"] != ancestors[0]
            or type(basis["assessment_round"]) is not int or basis["assessment_round"] != packet["assessment_round"]
            or not isinstance(basis["evidence_set_sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", basis["evidence_set_sha256"])
            or not isinstance(packet.get("latest_observation"), dict)
            or packet["latest_observation"].get("role") != "observation"
            or not isinstance(packet.get("input_evidence_refs"), list)
            or not any(isinstance(ref, dict) and ref.get("sha256") == packet["latest_observation"].get("sha256")
                for ref in packet["input_evidence_refs"])):
        raise ValueError("benchmark_task_plan_review_packet_revision_invalid")
    if previous is None or previous == packet:
        return
    old_revision = previous.get("packet_revision", 0)
    if (type(old_revision) is not int or old_revision >= revision
            or ancestors[:old_revision] != previous.get("packet_ancestors", [])
            or ancestors[old_revision] != previous["packet_sha256"]
            or any(packet.get(key) != previous.get(key) for key in ("after", "assessment_round",
                "original_input_status", "action_executed", "wait_id", "execution_request_id"))
            or any(ref not in packet["input_evidence_refs"] for ref in previous.get("input_evidence_refs", previous["evidence_refs"]))
            or any(ref not in packet["evidence_refs"] for ref in previous["evidence_refs"])):
        raise ValueError("benchmark_task_plan_stale_review_packet")


class BenchmarkCallError(RuntimeError):
    def __init__(self, tool: str, status: str, request_id: str | None, *, response: dict | None = None):
        self.tool, self.status, self.request_id = tool, status, request_id
        self.response = deepcopy(response)
        super().__init__(f"{tool} returned {status} for request_id={request_id}")


_command_clock = ContextVar("execution_command_clock", default=None)


class _CommandClock:
    """One client.run, including its MCP round trips and worker polling.

    Context follows wait_for into the actual transport task. Count the actual
    tool there: replay protection can redirect instant_run to instant_result.
    Never attach the clock to the stored server receipt or use it as evidence.
    """
    def __init__(self):
        self.start = monotonic_ns()
        self.counts = dict(mcp_calls=0, status_calls=0, result_reads=0)
        self.ns = dict(mcp=0, status=0, result_read=0, poll_sleep=0, decode=0)
        self.server_totals = dict(worker_wait_ms=0., admission_ms=0., receipt_wait_ms=0., evidence_ms=0.)
        self.server_samples = 0

    def server_sample(self, value):
        timing = value.get("server_timing")
        if isinstance(timing, dict) and all(type(timing.get(key)) in (int, float)
                and 0 <= timing[key] < math.inf for key in self.server_totals):
            self.server_samples += 1
            for key in self.server_totals:
                self.server_totals[key] += timing[key]

    def call(self, tool, args, elapsed):
        self.counts["mcp_calls"] += 1
        self.ns["mcp"] += elapsed
        if tool == "instant_result":
            self.counts["result_reads"] += 1
            self.ns["result_read"] += elapsed
        elif tool == "instant_run" and args["command"]["kind"] == "agent_command_status":
            self.counts["status_calls"] += 1
            self.ns["status"] += elapsed

    async def sleep(self, seconds):
        start = monotonic_ns()
        await asyncio.sleep(seconds)
        self.ns["poll_sleep"] += monotonic_ns() - start

    def summary(self, receipt):
        # These are nested observations of the last command/attempt, not
        # additional phases to add to elapsed_ms. Preserve missing as null.
        def obj(value):
            return value if isinstance(value, dict) else {}

        def ms(value):
            if type(value) in (int, float) and 0 <= value < math.inf:
                return value

        result = obj(receipt.get("result"))
        if result.get("contract_version") == "agent_command.v1":
            result = obj(obj(result.get("last_execution")).get("receipt")) or obj(result.get("result"))
        steps = obj(result.get("local_step_timings")).get("steps")
        phases = {row["name"]: ms(row.get("elapsed_ms")) for row in steps
                  if isinstance(row, dict) and isinstance(row.get("name"), str)} if isinstance(steps, list) else {}
        return {**self.counts,
                **({"server_totals": {"measured_calls": self.server_samples,
                    "unmeasured_calls": self.counts["mcp_calls"] - self.server_samples,
                    **{k: round(v, 3) for k, v in self.server_totals.items()}}} if self.server_samples else {}),
                **{name + "_ms": round(value / 1e6, 3) for name, value in self.ns.items()},
                "elapsed_ms": round((monotonic_ns() - self.start) / 1e6, 3),
                "last_command_wall_ms": ms(receipt.get("command_wall_ms")),
                "last_invocation_ms": ms(obj(result.get("invocation_timings")).get("total_ms")),
                "last_route_ms": phases.get("route_call"),
                "last_observation_ms": phases.get("post_action_observation")}


class LearningBenchmarkClient:
    def __init__(self, *, root: Path, data_root: Path, evidence_dir: Path,
                 recognition_source: str = "local", model_directory: Path | None = None,
                 delegate_profile: str | None = None, api_profile: Path | None = None,
                 decision_profile: Path | None = None,
                 administrator: bool = False, allow_actions: bool = False,
                 ready_timeout: float = 90, cleanup_timeout: float = 60,
                 poll_interval: float = .1, transport_factory=None, client_factory=None,
                 params_factory=None):
        if type(allow_actions) is not bool or type(administrator) is not bool:
            raise ValueError("benchmark_client_options_invalid")
        for name, value in (("ready_timeout", ready_timeout), ("cleanup_timeout", cleanup_timeout),
                            ("poll_interval", poll_interval)):
            if type(value) not in (int, float) or value <= 0:
                raise ValueError(name + "_invalid")
        self.root = Path(root).resolve()
        self.data_root = Path(data_root).resolve()
        self.evidence_dir = Path(evidence_dir).resolve()
        self.recognition_source = recognition_source
        self.model_directory = Path(model_directory).resolve() if model_directory is not None else None
        self.delegate_profile = delegate_profile
        self.api_profile = Path(api_profile).resolve() if api_profile is not None else None
        if decision_profile is not None and not Path(decision_profile).is_absolute():
            raise ValueError("benchmark_decision_profile_absolute_path_required")
        self.decision_profile = Path(decision_profile).resolve() if decision_profile is not None else None
        self.administrator = administrator
        self.allow_actions = allow_actions
        self.ready_timeout = ready_timeout
        self.cleanup_timeout = cleanup_timeout
        self.poll_interval = poll_interval
        self._transport_factory = transport_factory
        self._client_factory = client_factory
        self._params_factory = params_factory
        self._stack = None
        self._session = None
        self._status = None
        self._start_attempted = False
        self.cleanup_error = None
        self._plan_bindings = {}
        self._plan_progress = {}
        self._plan_events = set()

    @property
    def status(self):
        return deepcopy(self._status)

    @property
    def session_directory(self):
        return self._status.get("session_directory") if self._status else None

    def _journal(self, tool, request_id, status, elapsed_ms):
        self.evidence_dir.mkdir(parents=True, exist_ok=True)
        row = {"tool": tool, "request_id": request_id, "status": status, "elapsed_ms": round(elapsed_ms, 3)}
        with (self.evidence_dir / "calls.jsonl").open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")

    def _decode_response(self, response, tool, args):
        value = getattr(response, "structuredContent", None)
        if not isinstance(value, dict):
            blocks = [block.text for block in response.content if block.type == "text"]
            if not blocks:
                raise ValueError("benchmark_client_response_missing")
            value = json.loads(blocks[0])
        return value

    async def _invoke(self, tool, args):
        if self._session is None:
            raise ValueError("benchmark_client_not_connected")
        request_id = args.get("request_id") if isinstance(args, dict) else None
        clock = _command_clock.get()
        started = monotonic_ns()
        try:
            response = await self._session.call_tool(tool, args)
            received = monotonic_ns()
            value = self._decode_response(response, tool, args)
            if clock is not None:
                clock.ns["decode"] += monotonic_ns() - received
                clock.server_sample(value)
            status = str(value.get("status") or value.get("phase") or "returned")
            self._journal(tool, request_id, status, (monotonic_ns() - started) / 1_000_000)
            if getattr(response, "is_error", False) or getattr(response, "isError", False):
                raise BenchmarkCallError(tool, status, request_id, response=value)
            return value
        except BenchmarkCallError:
            raise
        except Exception:
            self._journal(tool, request_id, "transport_error", (monotonic_ns() - started) / 1_000_000)
            raise
        finally:
            if clock is not None:
                clock.call(tool, args, monotonic_ns() - started)

    async def __aenter__(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        transport = self._transport_factory or stdio_client
        client = self._client_factory or ClientSession
        params = self._params_factory or (lambda **kwargs: StdioServerParameters(**kwargs))
        arguments = server_arguments(self.root, self.model_directory, self.data_root,
            self.administrator, self.recognition_source, self.delegate_profile, self.api_profile,
            self.decision_profile)
        env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
        env.pop("PYTHONPATH", None)
        self._stack = AsyncExitStack()
        try:
            from app.runtime_lifecycle import InstallationLease
            self._stack.enter_context(InstallationLease(self.root))
            streams = await self._stack.enter_async_context(transport(params(
                command=sys.executable, args=arguments, env=env, cwd=str(self.root))))
            self._session = await self._stack.enter_async_context(client(*streams))
            await self._session.initialize()
            self._start_attempted = True
            await self._invoke("instant_start", {"new_session": True})
            deadline = monotonic() + self.ready_timeout
            while True:
                self._status = await self._invoke("instant_status", {})
                if self._status.get("phase") == "ready":
                    return self
                if self._status.get("host_alive") is False or monotonic() >= deadline:
                    raise TimeoutError("benchmark_host_not_ready")
                await asyncio.sleep(self.poll_interval)
        except BaseException:
            if self._start_attempted and self._session is not None:
                try:
                    await self._stop_and_wait()
                except BaseException as error:
                    self.cleanup_error = error
            await self._stack.aclose()
            self._session = None
            raise

    async def _stop_and_wait(self):
        async def invoke(tool, arguments):
            value = await self._invoke(tool, arguments)
            if tool == "instant_status":
                # Preserve the last live diagnostics even if cleanup times out.
                self._status = value
            return value

        self._status = await stop_and_wait_async(invoke,
            timeout=self.cleanup_timeout, interval=self.poll_interval)

    async def __aexit__(self, exc_type, exc, tb):
        cleanup_error = None
        try:
            if self._session is not None and self._start_attempted:
                await self._stop_and_wait()
        except BaseException as error:
            cleanup_error = error
            self.cleanup_error = error
        finally:
            if self._stack is not None:
                await self._stack.aclose()
            self._session = None
            self._stack = None
        if cleanup_error is not None and exc_type is None:
            raise cleanup_error
        return False

    def _check_command(self, tool, args):
        if not isinstance(args, dict) or not isinstance(args.get("request_id"), str) or not args["request_id"]:
            raise ValueError("benchmark_request_id_required")
        command = args.get("command")
        if not isinstance(command, dict) or not isinstance(command.get("kind"), str):
            raise ValueError("benchmark_command_invalid")
        safe = command["kind"] in _READ_ONLY_KINDS
        if command["kind"] == "learning_workflow":
            request = command.get("request")
            action = request.get("action") if isinstance(request, dict) else None
            safe = isinstance(action, str) and action in _READ_ONLY_WORKFLOW_ACTIONS
        elif command["kind"] == "task_plan":
            request = command.get("request")
            action = request.get("action") if isinstance(request, dict) else None
            safe = isinstance(action, str) and action in _READ_ONLY_PLAN_ACTIONS
        if not self.allow_actions and not safe:
            self._journal(tool, args["request_id"], "client_read_only_rejected", 0)
            raise ValueError("benchmark_client_read_only")

    async def call(self, name: str, args: dict | None = None):
        if name not in _TOOLS:
            raise ValueError("benchmark_tool_invalid")
        arguments = args or {}
        if name in {"instant_run", "instant_submit"}:
            self._check_command(name, arguments)
        value = await self._invoke(name, arguments)
        if name == "instant_status":
            self._status = deepcopy(value)
        return value

    @staticmethod
    def _receipt_wait(receipt, request_id, seconds_left):
        """Only adopt the server's wait hint for the same pending outer receipt."""
        if (not isinstance(receipt, dict) or receipt.get("status") != "pending"
                or receipt.get("request_id") != request_id):
            return {}
        next_read = receipt.get("next")
        if not isinstance(next_read, dict) or next_read.get("tool") != "instant_result":
            return {}
        args = next_read.get("arguments")
        if not isinstance(args, dict) or args.get("request_id") != request_id:
            return {}
        wait = args.get("wait_ms")
        if type(wait) is not int or not 0 < wait <= 120000:
            return {}
        # Reserve time for delivery and keep the legacy polling interval on tiny budgets.
        wait = min(wait, 1000, int(seconds_left * 1000) - 100)
        return {"wait_ms": wait} if wait >= 100 else {}

    def _plan_snapshot(self, value, *, run_id, start_request_id, previous):
        if (not isinstance(value, dict) or value.get("schema") != "task_plan_trial.v1"
                or value.get("source_kind") != "caller_plan"
                or any(not isinstance(value.get(key), str) or not value[key]
                       for key in ("run_id", "plan_id", "plan_sha256", "start_request_id"))
                or not isinstance(value.get("target_identity"), dict)
                or not isinstance(value.get("history"), list)):
            raise ValueError("benchmark_task_plan_contract_invalid")
        if (run_id is not None and value["run_id"] != run_id
                or start_request_id is not None and value["start_request_id"] != start_request_id):
            raise ValueError("benchmark_task_plan_identity_mismatch")
        binding = {key: deepcopy(value.get(key)) for key in (
            "run_id", "plan_id", "plan_sha256", "start_request_id", "target_identity", "owner_id", "session_directory",
            "plan_schema_version", "lineage_generation", "successor", "successor_of", "start_transport_request_id",
            "recovery_policy", "completion_snapshot_sha256")}
        known = self._plan_bindings.get(value["run_id"])
        if known is not None and known != binding:
            raise ValueError("benchmark_task_plan_binding_mismatch")
        history = value["history"]
        if any(not isinstance(row, dict) or not isinstance(row.get("execution_request_id"), str)
               or not row["execution_request_id"] or row.get("verdict") not in {"success", "failure", "cancelled"}
               for row in history):
            raise ValueError("benchmark_task_plan_history_invalid")
        previous = previous or self._plan_progress.get(value["run_id"])
        resumed_ticket = False
        if previous is not None:
            if history[:len(previous["history"])] != previous["history"]:
                raise ValueError("benchmark_task_plan_stale_history")
            if (len(history) == len(previous["history"]) and previous.get("active_command_id")
                    and value.get("active_command_id") and previous["active_command_id"] != value["active_command_id"]):
                from app.execution.task_plan_review import digest
                packet = previous.get("review_packet")
                rows = value.get("intervention_resumes", {})
                step_id = previous.get("current_step_id")
                expected_id = "trial-exec-" + digest([value["run_id"], step_id, 1])[:32]
                resumed_ticket = (value.get("recovery_policy") == "intervention_v1"
                    and isinstance(packet, dict) and packet.get("reason") == "blocked_before_dispatch"
                    and packet.get("action_executed") is False and packet.get("after") is None
                    and value.get("current_step_id") == step_id
                    and value.get("step_attempts", {}).get(step_id) == 1
                    and value["active_command_id"] == expected_id and isinstance(rows, dict)
                    and any(isinstance(row, dict) and row.get("packet") == packet
                        and row.get("request_sha256") == digest(row.get("request"))
                        and row.get("request", {}).get("review_packet_sha256") == packet.get("packet_sha256")
                        for row in rows.values()))
                if not resumed_ticket:
                    raise ValueError("benchmark_task_plan_original_ticket_changed")
        status, runner = value.get("status"), value.get("runner_state")
        if (status not in {"ready", "pending", "paused_uncertain", "cancel_requested", *_PLAN_TERMINAL}
                or runner not in {"ready", "dispatching", "waiting", "cancel_requested", *_PLAN_TERMINAL}):
            raise ValueError("benchmark_task_plan_state_invalid")
        wait = value.get("wait")
        reviewed_wait = False
        if (previous is not None and isinstance(wait, dict) and runner == "waiting"
                and status in {"ready", "completed", "failed"} and value.get("pending") is None
                and value.get("wait_reason") == "verification_required" and history):
            prior_wait = previous.get("wait") or {}
            settled = history[-1]
            same_wait = all(wait.get(key) == prior_wait.get(key) and wait.get(key) is not None
                for key in ("wait_id", "run_id", "step_id", "command_id", "reason"))
            history_added = len(history) == len(previous["history"]) + 1
            history_retained = previous.get("reviewed_wait") is True and history == previous["history"]
            reviewed_wait = (same_wait and (history_added or history_retained)
                and settled.get("step_id") == wait["step_id"]
                and settled.get("execution_request_id") == wait["command_id"]
                and settled.get("judged_by") == "agent" and settled.get("original_input_status") == "completed"
                and isinstance(settled.get("verification_request_id"), str) and bool(settled["verification_request_id"]))
        if runner == "waiting" and (not isinstance(value.get("wait_reason"), str) or not value["wait_reason"]):
            raise ValueError("benchmark_task_plan_wait_missing")
        if wait is not None:
            if (not isinstance(wait, dict) or not isinstance(wait.get("wait_id"), str) or not wait["wait_id"]
                    or wait.get("run_id") != value["run_id"] or wait.get("reason") != value.get("wait_reason")
                    or wait.get("command_id") != value.get("active_command_id")
                    or not reviewed_wait and wait.get("step_id") != value.get("current_step_id")):
                raise ValueError("benchmark_task_plan_wait_binding_mismatch")
        if value.get("wait_reason") in {"grounding_required", "verification_required", "execution_pending"}:
            pending = value.get("pending")
            if (wait is None or not isinstance(value.get("active_command_id"), str)
                    or not reviewed_wait and (not isinstance(pending, dict)
                        or pending.get("execution_request_id") != value.get("active_command_id")
                        or pending.get("step_id") != value.get("current_step_id"))):
                raise ValueError("benchmark_task_plan_ticket_binding_mismatch")
        if value.get("wait_reason") == "grounding_required":
            grounding = wait.get("pending_grounding")
            capture = grounding.get("capture") if isinstance(grounding, dict) else None
            if (not isinstance(grounding, dict) or not isinstance(grounding.get("request_id"), str)
                    or not grounding["request_id"] or not isinstance(capture, dict)
                    or any(not isinstance(capture.get(key), str) or not capture[key]
                           for key in ("capture_id", "image_path", "sha256"))):
                raise ValueError("benchmark_task_plan_grounding_evidence_invalid")
        packet = value.get("review_packet")
        if isinstance(packet, dict) and packet.get('schema') == 'pre_action_review_packet.v1':
            _validate_pre_action_review_packet(packet, value, previous)
        elif isinstance(packet, dict) and packet.get("schema") == "field_review_packet.v1":
            _validate_field_review_packet(packet, value, previous)
        elif packet is not None:
            from app.execution.task_plan_review import digest
            body = {key: item for key, item in packet.items() if key != "packet_sha256"} if isinstance(packet, dict) else {}
            v2_packet = isinstance(packet, dict) and packet.get("schema") in {"review_packet.v2", "review_packet.v3", "review_packet.v4"}
            if (not isinstance(packet, dict) or packet.get("schema") not in {"review_packet.v1", "review_packet.v2", "review_packet.v3", "review_packet.v4"}
                    or packet.get("packet_sha256") != digest(body)
                    or packet.get("evidence_set_sha256") != digest(packet.get("input_evidence_refs" if v2_packet else "evidence_refs"))
                    or type(packet.get("assessment_round")) is not int
                    or packet["assessment_round"] not in ((0, 1, 2) if v2_packet else (0,))
                    or v2_packet and (packet.get("artifact_refs") != packet.get("evidence_refs")
                        or packet.get("artifact_set_sha256") != digest(packet.get("artifact_refs")))
                    or value.get("wait_reason") != "verification_required" or not isinstance(wait, dict)
                    or packet.get("wait_id") != wait["wait_id"]
                    or packet.get("execution_request_id") != value.get("active_command_id")
                    or packet.get("step_id") != value.get("current_step_id")
                    or any(packet.get(key) != value.get(key) for key in
                        ("run_id", "plan_id", "plan_sha256", "target_identity", "owner_id", "session_directory"))):
                raise ValueError("benchmark_task_plan_review_packet_binding_invalid")
            if packet.get("schema") == "review_packet.v4":
                video = packet.get("video_playback")
                if (not isinstance(video, dict) or video.get("schema") not in {"video_playback_binding.v1", "video_playback_binding.v2", "dynamic_content_binding.v1"}
                        or packet["assessment_round"] not in (0, 1)
                        or any(video.get(key) != packet.get(key) for key in ("execution_request_id",
                            "input_evidence_refs", "evidence_set_sha256", "assessment_round", "assessment_ref",
                            "original_receipt_sha256"))
                        or not isinstance(video.get("ledger_refs"), list) or not video["ledger_refs"]
                        or video.get("ledger_sha256") != digest(video["ledger_refs"])
                        or any(ref not in packet["artifact_refs"] for ref in video["ledger_refs"])):
                    raise ValueError("benchmark_task_plan_video_review_packet_binding_invalid")
            previous_packet = (previous or {}).get("review_packet")
            field_completed = (isinstance(previous_packet, dict)
                and previous_packet.get("schema") in {"field_review_packet.v1", "pre_action_review_packet.v1"}
                and packet.get("original_input_status") == "completed"
                and all(packet.get(key) == previous_packet.get(key) for key in (
                    "run_id", "step_id", "execution_request_id", "plan_sha256", "session_directory")))
            if packet.get("schema") == "review_packet.v3":
                _validate_manual_packet_progress(packet, previous_packet)
            elif previous_packet is not None and previous_packet != packet and not resumed_ticket and not field_completed:
                raise ValueError("benchmark_task_plan_stale_review_packet")
        if value.get("observation_pending") is True and (packet is not None
                or value.get("wait_reason") != "verification_required" or value.get("pending") is None
                or runner != "waiting" or status not in {"pending", "paused_uncertain"}):
            raise ValueError("benchmark_task_plan_observation_state_invalid")
        if status in _PLAN_TERMINAL or runner in _PLAN_TERMINAL:
            if not reviewed_wait and (status != runner or wait is not None or value.get("pending") is not None
                    or value.get("active_command_id") is not None):
                raise ValueError("benchmark_task_plan_terminal_invalid")
            if status == "completed":
                metrics = value.get("metrics") or {}
                count = metrics.get("planned_steps")
                if (value.get("current_step_id") is not None or type(count) is not int or count < 1
                        or len(history) != count or metrics.get("successful_steps") != count
                        or any(row["verdict"] != "success" for row in history)):
                    raise ValueError("benchmark_task_plan_completion_unproven")
        self._plan_bindings[value["run_id"]] = binding
        self._plan_progress[value["run_id"]] = {**binding, **self._compact_plan(value),
            "history": deepcopy(history), "wait": deepcopy(value.get("wait")), "reviewed_wait": reviewed_wait}
        return deepcopy(value)

    @staticmethod
    def _compact_plan(snapshot):
        value = {key: deepcopy(snapshot[key]) for key in (
            "schema", "source_kind", "run_id", "plan_id", "plan_sha256", "start_request_id", "status",
            "runner_state", "mode", "current_step_id", "active_command_id", "wait_reason", "metrics",
            "plan_schema_version", "review_packet", "review_required", "caller_controls", "main_handoff", "prefix_sha256", "lineage_generation", "successor_of",
            "successor", "start_transport_request_id", "recovery_policy", "step_attempts",
            "intervention_resumes", "intervention_recovery", "completion_snapshot_sha256")
            if key in snapshot}
        value.update({key: deepcopy(snapshot[key]) for key in ("observation_pending", "observation", "observation_read_only",
            "manual_observation", "manual_observation_budget", "allowed_controls")
            if key in snapshot})
        wait = snapshot.get("wait")
        if wait is not None:
            value["wait"] = {key: deepcopy(wait[key]) for key in (
                "wait_id", "reason", "run_id", "step_id", "command_id", "error") if key in wait}
        value["history"] = [{key: deepcopy(row[key]) for key in (
            "step_id", "execution_request_id", "verdict", "judged_by", "reason", "action_executed",
             "original_input_status", "verification_request_id", "verification_result_sha256", "evidence_refs", "goal_completion")
            if key in row} for row in snapshot["history"]]
        return value

    @staticmethod
    def _receipt_reference(request_id):
        return {"tool": "instant_result", "arguments": {"request_id": request_id,
            "detail": "full", "images": "none"}}

    def _plan_result(self, receipt, *, original_request_id, status_request_id, snapshot, client_state, known_run_id=None):
        if (snapshot or {}).get("observation_pending") is True and client_state in {"pending", "verification_required"}:
            client_state = "observation_pending"
        if client_state == "verification_required" and (snapshot or {}).get("review_packet") is not None:
            client_state = "review_required"
        if client_state in {"terminal", "verification_required"} and (snapshot or {}).get("main_handoff") is not None:
            client_state = "review_required"
        value = {key: deepcopy(receipt[key]) for key in (
            "request_id", "status", "error", "error_type", "operation_success_scope", "command_wall_ms",
            "started_at", "finished_at", "wait_expired", "command_cancelled", "partial_execution",
            "accepted", "action_executed", "status_source", "snapshot_unavailable", "host_status", "next") if key in receipt}
        value.update(original_request_id=original_request_id, current_status_request_id=status_request_id,
                     client_state=client_state, automatic_retry_allowed=False, no_replay=True,
                     original_receipt=self._receipt_reference(original_request_id),
                     current_receipt=self._receipt_reference(receipt["request_id"]))
        if snapshot is not None:
            value["result"] = self._compact_plan(snapshot)
            value.update({key: deepcopy(snapshot.get(key)) for key in (
                "run_id", "plan_id", "start_request_id", "active_command_id", "wait_reason")})
            value["wait_id"] = (snapshot.get("wait") or {}).get("wait_id")
            value["start_receipt"] = self._receipt_reference(snapshot.get("start_transport_request_id") or snapshot["start_request_id"])
            executions = list(dict.fromkeys([row["execution_request_id"] for row in snapshot["history"]]
                + ([snapshot["active_command_id"]] if snapshot.get("active_command_id") else [])))
            value["execution_receipts"] = [self._receipt_reference(item) for item in executions]
            value["images"] = [{"tool": "instant_image", "arguments": {"request_id": item,
                "view": ("before" if item == snapshot.get("active_command_id") and
                    (snapshot.get("review_packet") or {}).get("reason") in {"blocked_before_dispatch", "repeated_obstruction"}
                    else "after")}}
                               for item in executions]
            manual = snapshot.get("manual_observation") or {}
            packet = snapshot.get("review_packet") or {}
            # 状态投影没有冻结当前审核包，不能把原 start 回执当作这条采样链。
            if packet.get("schema") == "review_packet.v4" and receipt.get("status_source") != "instant_status":
                value["video_playback_images"] = {"tool": "instant_result", "arguments": {
                    "request_id": receipt["request_id"], "detail": "full", "images": "after"},
                    "role": "observation_sequence", "packet_sha256": packet["packet_sha256"]}
            if (manual.get("status") == "captured" and receipt.get("status_source") != "instant_status"
                    and manual.get("packet_sha256") in [packet.get("packet_sha256"), *packet.get("packet_ancestors", [])]):
                value["observation_image"] = {"tool": "instant_result", "arguments": {
                    "request_id": receipt["request_id"], "detail": "full", "images": "after"},
                    "role": "observation", "packet_sha256": manual["packet_sha256"]}
        else:
            value["execution_receipts"], value["images"] = [], []
            if known_run_id is not None:
                value.update(run_id=known_run_id, run_binding_verified=False)
        if client_state in {"pending", "observation_pending", "result_unknown", "control_failed"}:
            value.setdefault("command_cancelled", False)
            if client_state == "control_failed" and isinstance(receipt.get("next"), dict):
                value["next"] = deepcopy(receipt["next"])
            elif receipt.get("status") in {"pending", "not_found", "result_unknown"} or snapshot is None:
                value["next"] = self._receipt_reference(receipt["request_id"])
            else:
                value["next"] = {"tool": "instant_run", "arguments": {
                    "request_id": "plan-status-" + uuid4().hex, "command": {"kind": "task_plan",
                        "request": {"action": "status", "run_id": snapshot["run_id"]}},
                        "detail": "full", "images": "none", "wait_ms": 25000}}
        if receipt.get("status_source") == "instant_status":
            value["current_status"] = {"tool": "instant_status", "arguments": {},
                "field": "task_plan_run", "run_id": value.get("run_id")}
            if client_state != "terminal":
                value["next"] = {"tool": "instant_status", "arguments": {}}
        return value

    async def _plan_event(self, result, snapshot, callback):
        if callback is None or result["client_state"] == "observation_pending":
            return
        wait = (snapshot or {}).get("wait") or {}
        grounding = wait.get("pending_grounding") or {}
        key = (result.get("run_id") or result["original_request_id"], wait.get("wait_id"),
                result["client_state"], grounding.get("request_id"),
                (snapshot or {}).get("review_packet", {}).get("packet_sha256"),
                ((snapshot or {}).get("main_handoff") or {}).get("evidence_set_sha256")
                    or (None if wait.get("wait_id") else result["request_id"]))
        if key in self._plan_events:
            return
        self._plan_events.add(key)
        event = {"schema": "task_plan_client_event.v1", **deepcopy(result)}
        event["command_id"] = result.get("active_command_id")
        event["timing"] = {key: result[key] for key in ("command_wall_ms", "started_at", "finished_at") if key in result}
        if grounding:
            event["grounding"] = {key: deepcopy(grounding[key]) for key in (
                "contract_version", "request_id", "phase", "goal", "capture", "configuration", "expires_at",
                "requires_live_revalidation", "next_action") if key in grounding}
            event["grounding_status"] = {"kind": "grounding_status", "request": {"request_id": grounding["request_id"]}}
        returned = callback(event)
        if inspect.isawaitable(returned):
            await returned

    async def run_plan(self, request_id: str, command: dict, *, event_callback=None, total_timeout: float = 120):
        """提交一次短计划；只回读原请求，正常推进不交接主 Agent。"""
        if (type(total_timeout) not in (int, float) or not math.isfinite(total_timeout) or total_timeout < 0
                or event_callback is not None and not callable(event_callback)):
            raise ValueError("benchmark_task_plan_options_invalid")
        request = command.get("request") if isinstance(command, dict) else None
        if (not isinstance(command, dict) or command.get("kind") != "task_plan" or not isinstance(request, dict)
                or request.get("action") not in {"start", "status", "continue", "cancel", "review", "observe", "recover", "resume_pre_dispatch"}):
            raise ValueError("benchmark_task_plan_command_invalid")
        self._check_command("instant_run", {"request_id": request_id, "command": command})
        run_id = request.get("run_id")
        expected_start_id = ((request.get("successor") or {}).get("successor_request_id", request_id)
                             if request["action"] == "start" else None)
        if request["action"] != "start" and (not isinstance(run_id, str) or not run_id):
            raise ValueError("benchmark_task_plan_run_id_required")
        deadline = monotonic() + total_timeout
        current_id = request_id
        status_id = request_id if request["action"] != "start" else None
        snapshot, signature = deepcopy(self._plan_progress.get(run_id)), None
        tool = "instant_run"
        args = {"request_id": request_id, "command": deepcopy(command), "detail": "full", "images": "none",
                "wait_ms": min(int(total_timeout * 1000), 25000)}
        while True:
            try:
                # 本地等待结束只中断调用方等待；不发送任何取消或替换动作。
                value = await asyncio.wait_for(self.call(tool, args), timeout=max(.001, deadline - monotonic()))
            except BenchmarkCallError as error:
                value = error.response
                if not isinstance(value, dict) or value.get("request_id") != current_id:
                    raise ValueError("benchmark_task_plan_receipt_identity_mismatch") from error
                result = self._plan_result(value, original_request_id=request_id, status_request_id=status_id,
                    snapshot=snapshot, client_state="control_failed", known_run_id=run_id)
                await self._plan_event(result, snapshot, event_callback)
                return result
            except TimeoutError:
                value = {"request_id": current_id, "status": "result_unknown", "wait_expired": True,
                         "command_cancelled": False}
                if tool == "instant_status":
                    value["status_source"] = "instant_status"
                result = self._plan_result(value, original_request_id=request_id, status_request_id=status_id,
                                           snapshot=snapshot, client_state="pending", known_run_id=run_id)
                await self._plan_event(result, snapshot, event_callback)
                return result
            if tool == "instant_status":
                if not isinstance(value, dict):
                    raise ValueError("benchmark_task_plan_status_projection_invalid")
                projected = value.get("task_plan_run")
                if projected is not None:
                    snapshot = self._plan_snapshot(projected, run_id=run_id,
                        start_request_id=expected_start_id, previous=snapshot)
                host = {key: deepcopy(value[key]) for key in (
                    "phase", "host_alive", "task_plan_runtime_error") if key in value}
                if value.get("host_alive") is not True:
                    value = {"request_id": current_id, "status": "result_unknown", "host_status": host}
                elif value.get("task_plan_runtime_error"):
                    value = {"request_id": current_id, "status": "failed", "host_status": host,
                        "error": deepcopy(value["task_plan_runtime_error"])}
                elif projected is None:
                    value = {"request_id": current_id, "status": "pending", "snapshot_unavailable": True}
                else:
                    value = {"request_id": current_id, "status": "returned", "result": projected}
                value["status_source"] = "instant_status"
            if not isinstance(value, dict) or value.get("request_id") != current_id:
                raise ValueError("benchmark_task_plan_receipt_identity_mismatch")
            if value.get("status") in {"result_unknown", "not_found"}:
                state = "result_unknown"
            elif value.get("status") == "pending":
                if monotonic() < deadline:
                    wait = self._receipt_wait(value, current_id, deadline - monotonic())
                    if not wait:
                        await asyncio.sleep(min(self.poll_interval, deadline - monotonic()))
                    if monotonic() < deadline:
                        tool, args = (("instant_status", {}) if value.get("status_source") == "instant_status" else
                            ("instant_result", {"request_id": current_id, "detail": "full", "images": "none", **wait}))
                        continue
                state = "pending"
            elif value.get("status") == "returned":
                snapshot = self._plan_snapshot(value.get("result"), run_id=run_id,
                    start_request_id=expected_start_id, previous=snapshot)
                run_id = snapshot["run_id"]
                runner, reason = snapshot["runner_state"], snapshot.get("wait_reason")
                if runner in _PLAN_TERMINAL:
                    state = "terminal"
                elif self._plan_progress[run_id].get("reviewed_wait"):
                    if request["action"] == "review":
                        settled = snapshot["history"][-1]
                        if (any(settled.get(key) != request.get(key) for key in (
                                "execution_request_id", "step_id", "verdict", "reason"))
                                or settled.get("verification_request_id") != request_id):
                            raise ValueError("benchmark_task_plan_review_receipt_mismatch")
                    state = "continue_required"
                elif reason and reason != "execution_pending" and snapshot.get("observation_pending") is not True and snapshot["status"] != "cancel_requested" and runner != "cancel_requested":
                    state = reason
                elif monotonic() >= deadline:
                    state = "pending"
                else:
                    current_signature = (snapshot["status"], runner, snapshot.get("current_step_id"),
                        snapshot.get("active_command_id"), (snapshot.get("wait") or {}).get("wait_id"),
                        len(snapshot["history"]))
                    if current_signature == signature:
                        await asyncio.sleep(min(self.poll_interval, deadline - monotonic()))
                        if monotonic() >= deadline:
                            result = self._plan_result(value, original_request_id=request_id, status_request_id=status_id,
                                                       snapshot=snapshot, client_state="pending", known_run_id=run_id)
                            await self._plan_event(result, snapshot, event_callback)
                            return result
                    signature = current_signature
                    # 宿主投影不进输入队列，原步骤尚在执行也能安全观察计划推进。
                    tool, args = "instant_status", {}
                    continue
            elif value.get("status") in {"failed", "validation_rejected", "state_rejected"}:
                state = "runtime_error" if value.get("host_status", {}).get("task_plan_runtime_error") else "control_failed"
            else:
                raise ValueError("benchmark_task_plan_receipt_invalid")
            result = self._plan_result(value, original_request_id=request_id, status_request_id=status_id,
                                       snapshot=snapshot, client_state=state, known_run_id=run_id)
            if result["client_state"] not in {"terminal", "continue_required"}:
                await self._plan_event(result, snapshot, event_callback)
            return result

    def _unsubmitted_result(self, request_id, command, status_request_id, command_id, *, images='none'):
        value = {"request_id": request_id, "original_request_id": request_id,
            "current_status_request_id": status_request_id, "status": "not_submitted",
            "client_state": "not_submitted", "accepted": False, "action_executed": False,
            "wait_expired": True, "command_cancelled": False, "automatic_retry_allowed": False}
        if command_id is not None:
            value["command_id"] = command_id
        return value

    async def run(self, request_id: str, command: dict, *, total_timeout: float = 120, images="none"):
        clock = _CommandClock()
        token = _command_clock.set(clock)
        try:
            result = await self._run_command(request_id, command, total_timeout, images, clock)
            result["client_timing"] = clock.summary(result)
            return result
        finally:
            _command_clock.reset(token)

    def _worker_marker(self, command_id):
        return None

    async def _run_command(self, request_id, command, total_timeout, images, clock):
        if type(total_timeout) not in (int, float) or not math.isfinite(total_timeout) or total_timeout < 0:
            raise ValueError("benchmark_total_timeout_invalid")
        if images not in ("none", "after", "both"):
            raise ValueError("benchmark_images_invalid")
        self._check_command("instant_run", {"request_id": request_id, "command": command})
        deadline = monotonic() + total_timeout

        async def bounded_call(tool, arguments):
            remaining = deadline - monotonic()
            if remaining <= 0:
                return None
            try:
                return await asyncio.wait_for(self.call(tool, arguments), timeout=remaining)
            except TimeoutError:
                # MCP 等待可能被取消；不发送业务取消，也不推断已入队动作停止。
                return {"request_id": arguments["request_id"], "status": "result_unknown",
                    "wait_expired": True, "command_cancelled": False}

        original_request_id = request_id
        # 控制回执属于外层请求，worker 身份只能来自明确的原输入引用。
        controls_worker = command.get("kind") in {
            "agent_command_status", "agent_command_continue", "agent_command_cancel"}
        expected_command_id = ((command.get("request") or {}).get("command_id")
                               if controls_worker else original_request_id)
        if not isinstance(expected_command_id, str) or not expected_command_id:
            raise ValueError("benchmark_agent_command_identity_missing")
        status_request_id = original_request_id if controls_worker else None
        command_id = expected_command_id if controls_worker else None
        previous_marker = None
        initial_budget = min(int(total_timeout * 1000), 25000)
        if command.get("kind") == "form_fill":
            # Keep delivery inside the caller's total timeout even on a short batch budget.
            initial_budget = min(45000, max(0, int(total_timeout * 1000) - 100))
        value = await bounded_call("instant_run", {"request_id": request_id, "command": command,
                                                "wait_ms": initial_budget,
                                                "detail": "full", "images": images})
        if value is None:
            return self._unsubmitted_result(request_id, command, status_request_id, command_id, images=images)
        while True:
            expected_id = status_request_id or original_request_id
            if value.get("request_id") != expected_id:
                raise ValueError("benchmark_receipt_request_id_mismatch")
            if value.get("status") in {"result_unknown", "not_found"}:
                # Missing outer receipts settle neither the input nor a worker query.
                # A local wait expiry still has its established pending contract.
                state = ("pending" if value["status"] == "result_unknown" and value.get("wait_expired") is True
                         else "result_unknown")
                return self._result(value, original_request_id, status_request_id, command_id, state, images=images)
            result = value.get("result") if isinstance(value, dict) else None
            if isinstance(result, dict) and result.get("contract_version") == "agent_command.v1":
                if result.get("command_id") != expected_command_id:
                    raise ValueError("benchmark_agent_command_identity_mismatch")
                command_id = expected_command_id
                state = result.get("status")
                if state in {"completed", "failed", "cancelled"}:
                    return self._result(value, original_request_id, status_request_id, command_id, "terminal")
                if state == "awaiting_grounding":
                    return self._result(value, original_request_id, status_request_id, command_id, "awaiting_grounding")
                if state in {"awaiting_field_review", "awaiting_pre_action_review"}:
                    return self._result(value, original_request_id, status_request_id, command_id, "review_required")
                if state != "running":
                    raise ValueError("benchmark_agent_command_state_invalid")
                if monotonic() >= deadline:
                    return self._result(value, original_request_id, status_request_id, command_id, "pending", images=images)
                # Only delay a repeat status query while the original local
                # worker snapshot has not changed since *before* the last read.
                # A change is a wake-up hint. Only MCP can report the outcome.
                marker = self._worker_marker(command_id)
                if marker is None:
                    await clock.sleep(min(self.poll_interval, max(0, deadline - monotonic())))
                elif marker == previous_marker:
                    now = monotonic()
                    # A cold desktop worker can spend tens of seconds importing
                    # UIA and reading a field. Avoid reserializing its growing
                    # history twice a second while the snapshot is identical.
                    # The short sampling interval still wakes on publication.
                    # Bound the fallback in case a filesystem misses a change.
                    until = min(deadline, now + 4., max(now + min(.025, self.poll_interval), deadline - .1))
                    while marker == previous_marker and (remaining := until - monotonic()) > 0:
                        await clock.sleep(min(.025, self.poll_interval, remaining))
                        marker = self._worker_marker(command_id)
                else:
                    await clock.sleep(min(.025, self.poll_interval, max(0, deadline - monotonic())))
                previous_marker = marker
                if monotonic() >= deadline:
                    return self._result(value, original_request_id, status_request_id, command_id, "pending", images=images)
                next_status_id = "agent-status-" + uuid4().hex
                updated = await bounded_call("instant_run", {"request_id": next_status_id,
                    "command": {"kind": "agent_command_status", "request": {"command_id": command_id}},
                    "wait_ms": min(int(max(0, deadline - monotonic()) * 1000), 25000),
                    "detail": "full", "images": images})
                if updated is None:
                    return self._result(value, original_request_id, status_request_id, command_id, "pending", images=images)
                status_request_id, value = next_status_id, updated
                continue
            if value.get("status") == "pending":
                if monotonic() >= deadline:
                    return self._result(value, original_request_id, status_request_id, command_id, "pending", images=images)
                wait = self._receipt_wait(value, expected_id, deadline - monotonic())
                if not wait:
                    await clock.sleep(min(self.poll_interval, max(0, deadline - monotonic())))
                if monotonic() >= deadline:
                    return self._result(value, original_request_id, status_request_id, command_id, "pending", images=images)
                # 尚未形成回执的查询只回读它自己的 ID；执行命令不会重交。
                updated = await bounded_call("instant_result", {"request_id": expected_id,
                                                           "detail": "full", "images": images, **wait})
                if updated is None:
                    return self._result(value, original_request_id, status_request_id, command_id, "pending", images=images)
                value = updated
                continue
            if status_request_id is not None:
                raise ValueError("benchmark_agent_status_contract_invalid")
            return self._result(value, original_request_id, status_request_id, command_id, "terminal")

    @staticmethod
    def _result(receipt, original_request_id, status_request_id, command_id, client_state, *, images="none"):
        value = deepcopy(receipt)
        value.update(original_request_id=original_request_id,
                     current_status_request_id=status_request_id,
                     client_state=client_state, automatic_retry_allowed=False)
        if command_id is not None:
            value["command_id"] = command_id
        if client_state in {"pending", "result_unknown"}:
            current_id = status_request_id or original_request_id
            if value.get("status") in {"pending", "result_unknown", "not_found"}:
                value["next"] = {"tool": "instant_result", "arguments": {"request_id": current_id,
                    "detail": "full", "images": images}}
            elif command_id is not None:
                value["next"] = {"tool": "instant_run", "arguments": {
                    "request_id": "agent-status-" + uuid4().hex,
                    "command": {"kind": "agent_command_status", "request": {"command_id": command_id}},
                    "detail": "full", "images": images}}
            value["no_replay"] = True
        return value


__all__ = ["BenchmarkCallError", "LearningBenchmarkClient"]
