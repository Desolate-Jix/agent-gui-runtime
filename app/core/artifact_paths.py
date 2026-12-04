"""Windows artifact I/O without requiring a machine-wide long-path setting.

Keep persisted references in the ordinary namespace so containment checks and
relative evidence references keep one spelling. Only filesystem calls use the
extended namespace, including when the directory itself is already deep.
"""
from __future__ import annotations

from base64 import b32encode
import os
from pathlib import Path
from uuid import uuid4


def artifact_io_path(value: str | Path) -> Path:
    path = Path(value)
    if os.name != "nt":
        return path
    text = os.path.abspath(path)
    if (text.startswith("\\\\?\\") or text.startswith("\\\\.\\")
            or len(text.encode("utf-16-le")) // 2 < 248):
        return Path(text)
    if text.startswith("\\\\"):
        return Path("\\\\?\\UNC\\" + text[2:])
    return Path("\\\\?\\" + text)


def resolved_artifact_path(value: str | Path, *, strict: bool = False) -> Path:
    resolved = artifact_io_path(value).resolve(strict=strict)
    text = str(resolved)
    if os.name == "nt":
        if text.startswith("\\\\?\\UNC\\"):
            return Path("\\\\" + text[8:])
        if text.startswith("\\\\?\\") and len(text) >= 7 and text[5:7] == ":\\":
            return Path(text[4:])
    return resolved


def read_artifact_bytes(value: str | Path) -> bytes:
    return artifact_io_path(value).read_bytes()


def unique_image_artifact_path(directory: Path, labels: list[str]) -> Path:
    """Retain readable labels, an independent acquisition ID, and a safe basename.

    Budget against the actual destination (custom capture directories included),
    not the legacy screenshot directory. Very deep roots still work through
    artifact_io_path, rather than demanding a shorter user-selected data root.
    """
    directory = resolved_artifact_path(directory)
    identity = uuid4().hex
    suffix = "__" + identity + ".png"
    budget = 255
    if os.name == "nt":
        ordinary_budget = 259 - len(str(directory).encode("utf-16-le")) // 2 - 1
        if ordinary_budget >= len(suffix) + 8:
            budget = min(budget, ordinary_budget)
        elif ordinary_budget >= len(identity) + 4:
            # Tight ordinary paths still fit the complete UUID, without label
            # separators that would waste their remaining component budget.
            return directory / (identity + ".png")
        elif ordinary_budget >= 30:
            # Base32 carries all 128 UUID bits in 26 case-insensitive characters.
            compact = b32encode(bytes.fromhex(identity)).decode("ascii").rstrip("=").lower()
            return directory / (compact + ".png")
        else:
            # The directory cannot fit even a complete base32 UUID and PNG type.
            # Keep a compact readable name and let the I/O boundary extend the
            # path; falling back to 255 here needlessly adds hundreds of chars.
            budget = len(suffix) + 24
    label = "__".join(labels)
    return directory / (label[:budget - len(suffix)].rstrip("-_ .") + suffix)
