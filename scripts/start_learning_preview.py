"""Launch the local learning candidate with persistent data and explicit input permission."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import importlib
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
DEFAULT_PORT = 17675


def default_data_root():
    """A candidate can move or be replaced without moving its user's library."""
    local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    return (local / "AgentGuiRuntime" / "FunctionLearningPreview" / "data").resolve()


def check_dependencies():
    # These imports load installed dependencies only, never a desktop host.
    for name in ("fastapi", "uvicorn", "httpx", "mcp", "PIL.Image", "numpy", "cv2",
                 "pywinauto", "win32api", "mss", "loguru", "psutil"):
        try:
            importlib.import_module(name)
        except (ImportError, OSError) as error:
            raise ValueError(
                "Cannot load installed dependency " + name + ". Select the prepared Python with "
                "AGENT_GUI_PREVIEW_PYTHON (preview) or AGENT_GUI_PYTHON (installed), or prepare "
                ".venv-agent using scripts/setup_function_learning.ps1 or the preview quick start. "
                "No dependencies were installed by this launcher.") from error


@contextmanager
def current_agent_environment():
    # This preview uses the connected Agent, matching configure_instant_mcp
    # --current-agent. Do not inherit an unrelated optional Decision provider.
    key = "AGENT_GUI_DECISION_PROFILE"
    previous = os.environ.get(key)
    os.environ[key] = ""
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = previous


def main(argv=None, *, require_button_ocr=False):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("studio", "agent"), default="studio")
    parser.add_argument("--data-root", type=Path, default=default_data_root(),
                        help="Existing or new persistent learning directory; never replaced or cleared")
    parser.add_argument("--port", type=int, default=None,
                        help="Loopback port; agent defaults to 17675, editor chooses an available port")
    parser.add_argument("--token-env", default="AGENT_GUI_MCP_TOKEN")
    parser.add_argument("--decision-profile", type=Path,
                        help="Explicit Decision profile for agent-mode task plans")
    parser.add_argument("--allow-local-input", action="store_true",
                        help="Explicitly authorize local input for this shared Agent session")
    parser.add_argument("--check", action="store_true",
                        help="Check installed dependencies and show paths, without starting any service")
    parser.add_argument("--show-paths", action="store_true",
                        help="Show resolved paths without loading dependencies or starting any service")
    args = parser.parse_args(argv)
    if args.mode == "studio" and args.allow_local_input:
        parser.error("--allow-local-input requires --mode agent; editor connections ask for permission in the page")
    if args.decision_profile is not None:
        if args.mode != "agent":
            parser.error("--decision-profile requires --mode agent")
        if not args.decision_profile.is_absolute() or not args.decision_profile.is_file():
            parser.error("--decision-profile must be an existing absolute JSON path")
        from app.judgment.profile import load_decision_profile
        try:
            load_decision_profile(args.decision_profile)
        except (ValueError, OSError):
            parser.error("Invalid --decision-profile; check the Decision profile schema")
    if args.port is not None and not 0 <= args.port <= 65535:
        parser.error("--port must be in 0..65535")
    data = args.data_root.expanduser().resolve()
    paths = {"mode": args.mode, "runtime_root": str(ROOT), "python": sys.executable,
             "data_root": str(data), "memory_library": str(data / "memory-library"),
             "input_authorized": args.allow_local_input,
             "automatic_update_check": False}
    if args.show_paths:
        print(json.dumps(paths, ensure_ascii=False, indent=2))
        return
    try:
        check_dependencies()
        if require_button_ocr:
            # Only the installed runtime ships the button verification dependencies.
            # Probe the actual imports without loading models or starting a host.
            from app.core.ocr_native import ocr_dll_directory
            name, symbol = "onnxruntime", "InferenceSession"
            try:
                with ocr_dll_directory():
                    getattr(importlib.import_module(name), symbol)
                    name, symbol = "rapidocr_onnxruntime", "RapidOCR"
                    getattr(importlib.import_module(name), symbol)
            except (ImportError, OSError, AttributeError) as error:
                # setup_function_learning.ps1 handles this exit only for its managed environment.
                remedy = ("Select a prepared AGENT_GUI_PYTHON or unset it and run "
                          if os.environ.get("AGENT_GUI_PYTHON") else "Run ")
                parser.exit(3, f"Cannot load button OCR dependency {name}.{symbol} ({error}). "
                            f"{remedy}scripts/setup_function_learning.ps1 for .venv-agent.\n")
        if args.check:
            print(json.dumps({**paths, "dependencies_available": True,
                              "service_started": False, "host_started": False}, ensure_ascii=False, indent=2))
            return
        if args.mode == "agent":
            from app.instant_mcp_http import load_token_digest
            load_token_digest(args.token_env)
    except ValueError as error:
        parser.error(str(error))
    print("Learning data / 学习数据: " + str(data), flush=True)
    print("Memory library / 功能库: " + str(data / "memory-library"), flush=True)
    if args.mode == "studio":
        from scripts.function_learning_studio import main as start_studio
        with current_agent_environment():
            start_studio(["--data-root", str(data), "--port", str(args.port or 0)])
        return
    from scripts.start_instant_mcp_http import main as start_agent
    from app.runtime_lifecycle import InstallationLease
    port = DEFAULT_PORT if args.port is None else args.port
    arguments = ["--data-dir", str(data), "--port", str(port), "--token-env", args.token_env,
                 "--recognition-source", "agent_current", "--learning-studio"]
    if args.allow_local_input:
        arguments.append("--allow-local-input")
    if args.decision_profile is not None:
        arguments.extend(["--decision-profile", str(args.decision_profile)])
    print("Agent input / Agent 输入: " + ("authorized for this session / 本轮已授权" if args.allow_local_input
          else "disabled; restart with --allow-local-input to authorize / 未授权"), flush=True)
    print("Use one Agent connection. Open the Learning Studio URL printed below; MCP is at that origin + /mcp.", flush=True)
    # Use the maintained service and original lifecycle, without joining the
    # separately installed execution component's stable update schedule.
    with current_agent_environment(), InstallationLease(ROOT):
        start_agent(arguments)


if __name__ == "__main__":
    main()
