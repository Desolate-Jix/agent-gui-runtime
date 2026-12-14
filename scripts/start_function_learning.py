"""Start the installed Function Learning service using the maintained shared host."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _data_roots():
    local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    return local / "AgentGUIRuntime" / "data", local / "AgentGuiRuntime" / "FunctionLearningPreview" / "data"


def default_data_root():
    """Keep an existing preview library in place; never merge user libraries."""
    current, preview = _data_roots()
    if not (current / "memory-library").exists() and (preview / "memory-library").is_dir():
        return preview.resolve()
    return current.resolve()


def _connection_hint(data_root):
    # Generated templates may have been edited or never imported. They cannot
    # establish which library the connected Agent actually uses.
    execution, _ = _data_roots()
    if (ROOT / ".component-install.json").is_file() and data_root != execution.resolve():
        print(f"当前使用预览版功能库。Windows 执行快捷方式默认使用 {execution}。\n"
              f"The preview library is open. The Windows execution shortcut defaults to {execution}.")
    elif not any((ROOT / name).is_file() for name in ("mcp-config.local.json", "mcp-config.local.toml")):
        return
    print("若另接的 Agent 使用其他 --data-dir，请用 -DataRoot 指定相同目录。\n"
          "To share settings with a separate Agent, match its --data-dir with "
          '.\\scripts\\setup_function_learning.ps1 -DataRoot "<Agent data directory>".', flush=True)


def main(argv=None):
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments == ["--print-default-data-root"]:
        # configure_instant.ps1 uses the same selection before any user data
        # exists. ASCII JSON survives Windows PowerShell's legacy code pages.
        print(json.dumps(str(default_data_root())))
        return
    from scripts.start_learning_preview import main as start_shared_learning
    if not any(value == "--data-root" or value.startswith("--data-root=") for value in arguments):
        data_root = default_data_root()
        arguments.extend(("--data-root", str(data_root)))
        if not {"--show-paths", "--check"}.intersection(arguments):
            _connection_hint(data_root)
    # The service, token validation, ownership lease and input permission stay
    # shared. Installation upgrades are handled by the execution updater.
    start_shared_learning(arguments, require_button_ocr=True)


if __name__ == "__main__":
    main()
