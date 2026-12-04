"""Owned temporary roots for offline payload health checks."""
from contextlib import contextmanager
import os
from pathlib import Path
import shutil
import stat
import tempfile

from app.core.artifact_paths import resolved_artifact_path


def _recursive_io_root(root):
    # Even a short root can contain MAX_PATH descendants. Prefix the traversal
    # root unconditionally so every child opened by rmtree retains the namespace.
    text = str(root)
    if os.name == "nt" and not text.startswith(("\\\\?\\", "\\\\.\\")):
        text = "\\\\?\\UNC\\" + text[2:] if text.startswith("\\\\") else "\\\\?\\" + text
    return Path(text)


@contextmanager
def payload_health_temporary_directory(*, prefix, dir=None):
    """Yield a plain canonical root; delete only this exact created directory."""
    root = resolved_artifact_path(tempfile.mkdtemp(prefix=prefix, dir=dir), strict=True)
    current = _recursive_io_root(root)
    owned = current.lstat()

    def cleanup():
        facts = current.lstat()
        if (not stat.S_ISDIR(facts.st_mode) or stat.S_ISLNK(facts.st_mode)
                or getattr(facts, "st_file_attributes", 0) & 0x400
                or (facts.st_dev, facts.st_ino) != (owned.st_dev, owned.st_ino)
                or resolved_artifact_path(root, strict=True) != root):
            raise RuntimeError("payload_health_temporary_root_changed")
        shutil.rmtree(current)
        if current.exists():
            raise RuntimeError("payload_health_temporary_cleanup_incomplete")

    try:
        yield root
    except BaseException as original:
        try:
            cleanup()
        except Exception as error:
            # Keep the real health failure visible if cleanup also fails.
            original.add_note("Owned payload health cleanup also failed: " + repr(error))
        raise
    else:
        cleanup()
