"""树外执行组件预检：真实输入入口与描述一致性，不创建宿主或输入。"""
import argparse
from contextlib import ExitStack, contextmanager
from copy import deepcopy
from hashlib import sha256
import importlib
import json
from pathlib import Path
import sys
import traceback
from unittest.mock import patch


@contextmanager
def offline_socket_guard():
    """Fail if a dependency probe starts a listener, resolves DNS or connects."""
    def denied(*args, **kwargs):
        raise RuntimeError("execution component preflight forbids socket/network operations")

    operations = ("socket.socket.bind", "socket.socket.listen", "socket.socket.connect",
                  "socket.socket.connect_ex", "socket.create_connection", "socket.getaddrinfo")
    with ExitStack() as stack:
        for name in operations:
            stack.enter_context(patch(name, denied))
        yield operations


def offline_asgi_loop_factory():
    """Use a local Windows pipe for TestClient's cross-thread loop wakeup.

    CPython's Windows Proactor loop normally implements this private wakeup
    with an AF_INET socketpair. The offline probe instead keeps the same IOCP
    read/cancel/close flow over Windows pipe handles; no listener is needed.
    This factory is used only by the in-process payload probe below.
    """
    import asyncio
    if sys.platform != "win32":
        return asyncio.new_event_loop()
    import _winapi
    from asyncio import windows_utils

    class PipeWriter(windows_utils.PipeHandle):
        def send(self, data):
            written, error = _winapi.WriteFile(self.fileno(), data)
            if error:
                raise OSError(error, "offline ASGI wakeup pipe write failed")
            return written

    class OfflineProactorLoop(asyncio.ProactorEventLoop):
        def _make_self_pipe(self):
            reader, writer = windows_utils.pipe(overlapped=(True, False))
            self._ssock = windows_utils.PipeHandle(reader)
            self._csock = PipeWriter(writer)
            self._internal_fds += 1

    # TestClient constructs and closes this loop on its portal thread. Unlike
    # the main thread, that thread never installs a signal wakeup socket fd.
    return OfflineProactorLoop()


def _check_adaptive_decision_dependencies(session):
    from PIL import Image
    from app.judgment import DecisionProfile, DecisionService
    from scripts.payload_health_temp import _recursive_io_root
    session.mkdir()
    condition = "Offline adaptive dependency probe."
    calls = []
    frames = []
    for role, color in (("after", "white"), ("observation", "blue")):
        image = session / (role + ".png")
        Image.new("RGB", (4, 3), color).save(image)
        frames.append({"capture_id": "offline-adaptive-" + role, "image_path": str(image),
            "sha256": sha256(image.read_bytes()).hexdigest(), "role": role,
            "window_identity": {"handle": 1, "process_id": 2, "process_create_time": 3.0}})
    context = {"goal": "Read the completed offline result", "step_goal": condition,
        "remaining_plan": ["Read the completed result"], "allowed_states": ["Loading", "Completed"],
        "source_id": "offline-adaptive-source", "source_sha256": sha256(b"offline-source").hexdigest(),
        "wait_policy": {"loading_condition": "A visible loading indicator is present",
                        "completion_excludes_loading": True}}
    round_context = {"assessment_round": 0, "original_receipt_sha256": sha256(b"offline-receipt").hexdigest(),
        "evidence_set_sha256": sha256(b"offline-initial-evidence").hexdigest(),
        "elapsed_ms": 0, "timeout_seconds": 8}
    initial = {"request_id": "offline-adaptive-observe", "execution_request_id": "offline-adaptive-execution",
        "condition": condition, "frames": frames[:1], "review_context": context, "assessment_context": round_context}
    completion = deepcopy(initial)
    completion.update(request_id="offline-adaptive-complete", frames=frames)
    completion["assessment_context"].update(assessment_round=1, elapsed_ms=100,
        timeout_seconds=7, evidence_set_sha256=sha256(b"offline-followup-evidence").hexdigest())
    review = {key: deepcopy(value) for key, value in initial.items() if key != "assessment_context"}
    review["request_id"] = "offline-adaptive-review"
    review["review_context"].pop("wait_policy")
    manual = deepcopy(review)
    manual["request_id"] = "offline-adaptive-always-main"
    manual["review_context"]["review_policy"] = "always_main"

    class OfflineAdaptiveProvider:
        def judge(self, request):
            # 模拟最低层返回，策略、证据读取、持久化和认证均走公开服务。
            calls.append(deepcopy(request))
            waiting = request.get("assessment_context", {}).get("assessment_round") == 0
            probabilities = {"condition_met": 0.01 if waiting else 0.99, "visible_error": 0.01,
                "needs_agent_review": 0.99 if "assessment_context" not in request else 0.01,
                "still_progressing": 0.99 if waiting else 0.01}
            return {"request_sha256": request["request_sha256"], "predicates": {
                name: {"type": "predicate", "probability": probabilities[name]}
                for name in request["enabled_predicates"]},
                "usage": {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0},
                "http_elapsed_ms": 0.0, "server_processing_ms": None,
                "provider_request_id": "offline-adaptive-dependency-probe"}

    profile = DecisionProfile(contract_version="decision_profile.v2", mode="auto",
        api_key_env="DECISION_CLOSURE_KEY_UNUSED", auto_conditions=[condition])
    service = DecisionService(session, profile=profile, provider=OfflineAdaptiveProvider())
    try:
        results = [service.evaluate(**binding) for binding in (initial, completion, review)]
        expected = [("uncertain", "observe", False), ("success", "continue", True),
                    ("success", "review_required", False)]
        if (len(calls) != 3 or any(result.get("status") != "completed"
                or result.get("schema_version") != "decision_assessment.v2"
                or (result.get("verdict"), result.get("disposition"), result.get("adopted")) != wanted
                for result, wanted in zip(results, expected))
                or [frame["role"] for frame in calls[1]["frames"]] != ["after", "observation"]
                or calls[0]["enabled_predicates"] != ["condition_met", "visible_error", "needs_agent_review", "still_progressing"]
                or calls[2]["enabled_predicates"] != ["condition_met", "visible_error", "needs_agent_review"]):
            raise ValueError("adaptive decision dependency routing probe failed")
        manual_result = service.evaluate(**manual)
        manual_zero_request = (len(calls) == 3 and manual_result.get("status") == "skipped"
            and manual_result.get("reason") == "decision_always_main"
            and manual_result.get("disposition") == "review_required" and manual_result.get("adopted") is False)
        cached_zero_request = service.evaluate(**completion) == results[1] and len(calls) == 3
        if not manual_zero_request or not cached_zero_request:
            raise ValueError("adaptive decision dependency zero-request policy probe failed")
    finally:
        service.close()
    io_session = _recursive_io_root(session)
    before = {path.relative_to(io_session).as_posix(): path.read_bytes()
              for path in io_session.rglob("*") if path.is_file()}
    reopened = DecisionService(session, profile=profile)
    try:
        authenticated = all(reopened.validate_result(result, **binding)
            for result, binding in zip([*results, manual_result], [initial, completion, review, manual]))
        tampered = deepcopy(results[1])
        tampered["disposition"] = "review_required"
        rejected = not reopened.validate_result(tampered, **completion)
        changed_review = deepcopy(completion)
        changed_review["review_context"]["remaining_plan"] = ["A changed suffix"]
        review_mismatch = not reopened.validate_result(results[1], **changed_review)
        changed_round = deepcopy(completion)
        changed_round["assessment_context"]["elapsed_ms"] += 1
        round_mismatch = not reopened.validate_result(results[1], **changed_round)
        changed_frame = deepcopy(completion)
        changed_frame["frames"][1]["capture_id"] = "another-observation"
        frame_mismatch = not reopened.validate_result(results[1], **changed_frame)
    finally:
        reopened.close()
    after = {path.relative_to(io_session).as_posix(): path.read_bytes()
             for path in io_session.rglob("*") if path.is_file()}
    if not all((authenticated, rejected, review_mismatch, round_mismatch, frame_mismatch, before == after)):
        raise ValueError("adaptive decision dependency readonly authentication probe failed")
    return {"passed": True, "profile_contract": profile.contract_version,
        "result_schema": results[0]["schema_version"], "dispositions": [result["disposition"] for result in results],
        "review_success_not_adopted": results[2]["adopted"] is False,
        "always_main_zero_request": manual_zero_request, "cached_replay_zero_request": cached_zero_request,
        "dpapi_authenticated": authenticated, "tampered_result_rejected": rejected,
        "review_context_mismatch_rejected": review_mismatch, "assessment_context_mismatch_rejected": round_mismatch,
        "observation_frame_binding_rejected": frame_mismatch, "readonly_source_unchanged": True,
        "synthetic_provider_calls": len(calls), "network_used": False, "key_required": False,
        "input_executed": False, "synthetic_evidence": True}


def check_decision_dependencies():
    from PIL import Image
    from app.judgment import DecisionProfile, DecisionService, OpenAIDecisionsProvider
    from scripts.payload_health_temp import _recursive_io_root, payload_health_temporary_directory
    if not callable(OpenAIDecisionsProvider.judge):
        raise ValueError("decision dependency provider entrypoint unavailable")
    condition = "Offline package dependency probe."
    calls = []

    class OfflineProvider:
        def judge(self, request):
            # 仅返回本探针合成合同，认证与图像读取仍使用真实生产实现。
            calls.append(request)
            return {"request_sha256": request["request_sha256"], "predicates": {
                "condition_met": {"type": "predicate", "probability": 0.99},
                "visible_error": {"type": "predicate", "probability": 0.01}},
                "usage": {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0},
                "http_elapsed_ms": 0.0, "server_processing_ms": None, "provider_request_id": "offline-dependency-probe"}

    with payload_health_temporary_directory(prefix="decision-closure-") as temporary:
        session = Path(temporary)
        image = session / "fresh.png"
        Image.new("RGB", (4, 3), "white").save(image)
        binding = {"request_id": "offline-decision-probe", "execution_request_id": "offline-execution-probe",
            "condition": condition, "mode": "execution", "phase": "after_action", "run_id": None,
            "step_id": None, "action": None, "frames": [{"capture_id": "fresh-package-probe",
                "image_path": str(image), "sha256": sha256(image.read_bytes()).hexdigest(), "role": "after",
                "window_identity": {"handle": 1, "process_id": 2, "process_create_time": 3.0}}]}
        profile = DecisionProfile(mode="auto", api_key_env="DECISION_CLOSURE_KEY_UNUSED", auto_conditions=[condition])
        service = DecisionService(session, profile=profile, provider=OfflineProvider())
        try:
            result = service.evaluate(**binding)
        finally:
            service.close()
        if result.get("status") != "completed" or result.get("adopted") is not True or len(calls) != 1:
            raise ValueError("decision dependency persistence or contract probe failed")
        io_session = _recursive_io_root(session)
        before = {path.relative_to(io_session).as_posix(): path.read_bytes()
                  for path in io_session.rglob("*") if path.is_file()}
        reopened = DecisionService(session, profile=profile)
        try:
            authenticated = reopened.validate_result(result, **binding)
            tampered = deepcopy(result)
            tampered["verdict"] = "failure"
            rejected = not reopened.validate_result(tampered, **binding)
            mismatched = not reopened.validate_result(result, **{**binding, "execution_request_id": "another-execution"})
        finally:
            reopened.close()
        after = {path.relative_to(io_session).as_posix(): path.read_bytes()
                 for path in io_session.rglob("*") if path.is_file()}
        if not authenticated or not rejected or not mismatched or before != after:
            raise ValueError("decision dependency readonly authentication probe failed")
        adaptive = _check_adaptive_decision_dependencies(session / "adaptive-v2")
    return {"passed": True, "dpapi_authenticated": authenticated, "tampered_result_rejected": rejected,
        "binding_mismatch_rejected": mismatched, "readonly_source_unchanged": True,
        "adaptive_v2": adaptive,
        "synthetic_provider_calls": len(calls), "network_used": False, "key_required": False,
        "input_executed": False, "synthetic_evidence": True,
        "limitation": "Offline dependency and durable authentication check; no provider accuracy or desktop acceptance"}


def check_function_studio(root):
    """Load real ASGI pages from the payload; no listener or Runtime is started."""
    from html.parser import HTMLParser
    from fastapi.testclient import TestClient
    from app.function_memory import studio as studio_module, studio_http
    from scripts.payload_health_temp import payload_health_temporary_directory
    root = Path(root).resolve()
    for module in (studio_module, studio_http):
        if not Path(module.__file__).resolve().is_relative_to(root):
            raise ValueError("Studio source leaked outside execution component: " + module.__name__)
    calls = []

    def no_desktop(*args, **kwargs):
        calls.append(True)
        raise AssertionError("offline Studio preflight must not construct a Runtime session")

    class Page(HTMLParser):
        def __init__(self):
            super().__init__()
            self.tags = []

        def handle_starttag(self, tag, attributes):
            self.tags.append({"tag": tag, **dict(attributes)})

    origin, token = "http://127.0.0.1:17871", "offline-studio-payload-token"
    with payload_health_temporary_directory(prefix="function-studio-closure-") as temporary:
        studio = studio_module.FunctionStudio(root, Path(temporary) / "data", session_factory=no_desktop)
        try:
            app = studio_http.create_studio_app(studio, origin=origin, token=token)
            with TestClient(app, base_url=origin,
                            backend_options={"loop_factory": offline_asgi_loop_factory}) as client:
                index = client.get("/")
                if index.status_code != 200 or "__STUDIO_TOKEN__" in index.text:
                    raise ValueError("Studio payload HTML failed to load")
                page = Page()
                page.feed(index.text)
                authorization = next((row for row in page.tags if row.get("id") == "allow-actions"), {})
                if (authorization.get("tag") != "input" or authorization.get("type") != "checkbox"
                        or "checked" in authorization
                        or not any(row.get("name") == "studio-token" and row.get("content") == token for row in page.tags)
                        or not any(row.get("tag") == "script" and row.get("src") == "/studio.js" for row in page.tags)
                        or not any(row.get("rel") == "stylesheet" and row.get("href") == "/studio.css" for row in page.tags)):
                    raise ValueError("Studio payload HTML defaults or asset bindings are invalid")
                scripts = [row.get("src") for row in page.tags if row.get("tag") == "script"]
                if scripts != ["/studio.js"]:
                    raise ValueError("Studio assets must load through the existing standalone editor routes")
                static_paths = ["/"]
                for path, media in [(src, "text/javascript") for src in scripts] + [("/studio.css", "text/css")]:
                    response = client.get(path)
                    expected = (root / "app/function_memory/web" / path[1:]).read_bytes()
                    if (response.status_code != 200 or response.content != expected
                            or not response.headers.get("content-type", "").startswith(media)):
                        raise ValueError("Studio payload static asset failed to load: " + path)
                    static_paths.append(path)
                headers = {"X-Studio-Token": token}
                response = client.get("/api/state", headers=headers)
                state = response.json()
                if (response.status_code != 200 or state["session"]["allow_actions"] is not False
                        or state["draft"] is not None or state["run"] is not None
                        or state["recording"]["state"] != "idle"
                        or {"start_recording", "trial", "reuse"}.intersection(state["actions"])):
                    raise ValueError("Studio payload default is not an offline editor")
                response = client.post("/api/actions", headers=headers, json={"action": "new_draft",
                    "title": "Offline package draft", "goal": "Prepare a fixed UI function",
                    "previous_draft": {key: (state["draft"] or {}).get(key)
                        for key in ("draft_id", "revision_sha256", "draft_edit_token")}})
                edited = response.json()
                if (response.status_code != 200 or edited["draft"]["dirty"] is not True
                        or edited["draft"]["steps"] != [] or edited["session"]["allow_actions"] is not False
                        or studio.session is not None or calls):
                    raise ValueError("Studio payload offline editing invoked a Runtime or failed")
        finally:
            studio.close()
    qt = any(name.startswith(("PySide", "PyQt")) for name in sys.modules)
    if qt:
        raise ValueError("Studio payload imported the retired Qt workbench")
    return {"passed": True, "static_paths": static_paths, "default_read_only": True,
        "offline_edit_completed": True, "desktop_factory_calls": len(calls), "host_started": False,
        "input_executed": False, "network_used": False, "qt_imported": False,
        "asyncio_wakeup": "windows_pipe" if sys.platform == "win32" else "platform_local",
        "limitation": "In-process ASGI page and offline editing check; no browser, fresh environment install or desktop acceptance"}


def check(root):
    root = Path(root).resolve()
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(root))
    from app.learning_memory.execution_installation import load_execution_installation
    installation = load_execution_installation(root)
    from app.instant_mcp import build_server
    mcp_version = build_server(None)._lowlevel_server.create_initialization_options().server_version
    if mcp_version != installation.version:
        raise ValueError("MCP version mismatch: actual=" + str(mcp_version)
                         + ", installation=" + installation.version)
    from scripts.check_instant_entrypoints import check as check_inputs
    inputs = check_inputs(root)
    from scripts.check_image_feature_closure import check as check_images
    image_feature = check_images()
    decision_feature = check_decision_dependencies()
    function_studio = check_function_studio(root)
    entries = {}
    for name in ("start_instant_mcp", "start_instant_mcp_http", "run_local_step_session", "start_instant_mcp_admin",
                 "instant_admin_worker", "configure_instant_mcp", "execution_client", "update_runtime", "function_learning_studio"):
        module = importlib.import_module("scripts." + name)
        if not callable(module.main):
            raise ValueError("execution entrypoint is unavailable: " + name)
        entries[name] = {"imported": True, "main_executed": False}
    adapter = importlib.import_module("scripts.current_agent_client")
    ordinary = importlib.import_module("scripts.execution_client")
    if not isinstance(adapter.CurrentAgentClient, type) or not issubclass(
            adapter.CurrentAgentClient, ordinary.ExecutionClient):
        raise ValueError("current Agent session adapter is unavailable")
    entries["current_agent_client"] = {"imported": True, "constructed": False}
    qt = [name for name in sys.modules if name.startswith(("PySide", "PyQt"))]
    if qt:
        raise ValueError("execution imported Qt: " + ", ".join(qt))
    for name, module in tuple(sys.modules.items()):
        if name.startswith(("app.", "modules.", "scripts.")) and getattr(module, "__file__", None):
            if not Path(module.__file__).resolve().is_relative_to(root):
                raise ValueError("original source leaked into execution component: " + name)
    return {"passed": True, "check": "execution_component_entrypoints.v1", "version": installation.version,
        "mcp_server_version": mcp_version,
        "image_feature_closure": image_feature,
        "decision_feature_closure": decision_feature,
        "function_studio": function_studio,
        "isolated_real_input_entrypoints": inputs, "entrypoints": entries,
        "qt_imported": False, "input_executed": False, "host_started": False,
        "interpreter": sys.executable, "python_isolated": bool(sys.flags.isolated),
        "publisher_verified": False,
        "limitation": "Dependency validation with an existing interpreter; no fresh environment install or real input acceptance"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    try:
        with offline_socket_guard() as blocked:
            result = check(args.root)
        result.update(network_used=False, socket_operations_blocked=list(blocked))
    except Exception as error:
        result = {"passed": False, "error_type": type(error).__name__, "error": str(error),
                  "traceback": traceback.format_exc()[-10000:],
                  "input_executed": False, "host_started": False}
    args.report.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: value for key, value in result.items() if key != "isolated_real_input_entrypoints"}, ensure_ascii=False))
    raise SystemExit(0 if result["passed"] else 1)
