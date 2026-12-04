"""Start the installed Function Learning service using the maintained shared host."""
from __future__ import annotations

import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def default_data_root():
    """Keep an existing preview library in place; never merge user libraries."""
    local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    current = local / "AgentGUIRuntime" / "data"
    preview = local / "AgentGuiRuntime" / "FunctionLearningPreview" / "data"
    if not (current / "memory-library").exists() and (preview / "memory-library").is_dir():
        return preview.resolve()
    return current.resolve()


def main(argv=None):
    from scripts.start_learning_preview import main as start_shared_learning
    arguments = list(sys.argv[1:] if argv is None else argv)
    if not any(value == "--data-root" or value.startswith("--data-root=") for value in arguments):
        arguments.extend(("--data-root", str(default_data_root())))
    # The service, token validation, ownership lease and input permission stay
    # shared. Installation upgrades are handled by the execution updater.
    start_shared_learning(arguments)


if __name__ == "__main__":
    main()
