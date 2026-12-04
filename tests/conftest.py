from __future__ import annotations

import os
from pathlib import Path

import pytest


os.environ.setdefault(
    "AGENT_GUI_LEARNING_WORKFLOW_STORE_PATH",
    ":memory:",
)


@pytest.fixture
def windows_default_max_path(monkeypatch):
    """Exercise real I/O with the Windows default ordinary-path limit.

    Developer machines may have LongPathsEnabled. Reject only ordinary paths
    which would fail without that setting; all admitted operations still reach
    the real filesystem/kernel, including atomic MoveFileExW operations.
    """
    if os.name != "nt":
        return
    import ctypes
    from ctypes import wintypes
    def check(path):
        text = os.fspath(path)
        if not text.startswith(("\\\\?\\", "\\\\.\\")) and len(os.path.abspath(text).encode("utf-16-le")) // 2 >= 260:
            raise ctypes.WinError(206)
    def limited(original):
        def call(path, *args, **kwargs):
            check(path)
            return original(path, *args, **kwargs)
        return call
    for name in ("mkdir", "open", "stat", "lstat", "iterdir", "unlink"):
        monkeypatch.setattr(Path, name, limited(getattr(Path, name)))
    native_windll = ctypes.WinDLL
    def load_library(name, *args, **kwargs):
        library = native_windll(name, *args, **kwargs)
        if str(name).casefold() == "kernel32":
            native_move = library.MoveFileExW
            native_move.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD]
            native_move.restype = wintypes.BOOL
            def move(source, destination, flags):
                check(source)
                check(destination)
                return native_move(source, destination, flags)
            library.MoveFileExW = move
        return library
    monkeypatch.setattr(ctypes, "WinDLL", load_library)
