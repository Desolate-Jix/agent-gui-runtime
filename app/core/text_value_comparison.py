"""Complete field values may differ only in CRLF/LF encoding, never content.

This policy is for final readback, after original selection offsets have been
applied. Raw snapshots, input bindings and input preconditions stay unchanged.
"""
from hashlib import sha256


def _summary(value):
    return {"sha256": sha256(value.encode("utf-8")).hexdigest(), "length": len(value)}


def compare_complete_text_values(expected, actual):
    if type(expected) is not str or type(actual) is not str:
        raise ValueError("complete_text_comparison_requires_strings")
    expected_lf, actual_lf = expected.replace("\r\n", "\n"), actual.replace("\r\n", "\n")
    matched = expected_lf == actual_lf
    offsets = None
    if matched:
        # Offsets describe encoding only, not a selection. They let a consumer
        # with the original expected text reconstruct the actual bytes and
        # check their ORIGINAL UIA hash, without trusting a normalized digest.
        offsets, raw_index, logical_index = [], 0, 0
        while raw_index < len(actual):
            if actual.startswith("\r\n", raw_index):
                offsets.append(logical_index)
                raw_index += 2
            else:
                raw_index += 1
            logical_index += 1
    return {"policy": "crlf_lf_equivalent_v1", "matched": matched,
        "expected": _summary(expected), "actual": _summary(actual),
        "expected_lf": _summary(expected_lf), "actual_lf": _summary(actual_lf),
        "actual_crlf_offsets": offsets}


def complete_text_comparison_matches(comparison, *, expected, actual_sha256, actual_length):
    """Reconstruct an encoding of the original expected value and check raw SHA.

    The caller must bind actual_sha256/length to its authenticated field read.
    A claimed matching pair of normalized hashes is insufficient.
    """
    if type(comparison) is not dict or type(expected) is not str:
        return False
    offsets = comparison.get("actual_crlf_offsets")
    logical = expected.replace("\r\n", "\n")
    if (type(offsets) is not list or any(type(index) is not int or not 0 <= index < len(logical)
            or logical[index] != "\n" for index in offsets)
            or offsets != sorted(set(offsets))):
        return False
    encoded_at = set(offsets)
    actual = "".join("\r\n" if index in encoded_at else char for index, char in enumerate(logical))
    recomputed = compare_complete_text_values(expected, actual)
    return (recomputed["matched"] is True and recomputed == comparison
        and type(actual_length) is int and actual_length == recomputed["actual"]["length"]
        and actual_sha256 == recomputed["actual"]["sha256"])


__all__ = ["compare_complete_text_values", "complete_text_comparison_matches"]
