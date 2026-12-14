"""Resolve the locked C++ runtime for the duration of a Windows OCR import."""
from contextlib import nullcontext
import os
from pathlib import Path
import sys


def ocr_dll_directory():
    # A Windows venv can launch the base Python executable. Its DLL search
    # then misses the DLLs installed beside pyvenv.cfg by msvc-runtime.
    if sys.platform == "win32" and sys.prefix != sys.base_prefix:
        prefix = Path(sys.prefix)
        if (prefix / "msvcp140.dll").is_file():
            return os.add_dll_directory(str(prefix))
    return nullcontext()
