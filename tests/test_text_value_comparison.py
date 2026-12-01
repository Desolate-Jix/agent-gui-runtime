"""Readback equivalence is reconstructed against original raw value hashes."""
from copy import deepcopy
from hashlib import sha256

import pytest

from app.core.text_value_comparison import compare_complete_text_values, complete_text_comparison_matches


def test_mixed_line_encoding_can_be_reconstructed_without_changing_private_original_values():
    expected, actual = "a\nb\n\nc", "a\r\nb\n\r\nc"
    comparison = compare_complete_text_values(expected, actual)
    assert comparison["matched"] is True and comparison["actual_crlf_offsets"] == [1, 4]
    assert comparison["expected"] == {"sha256": sha256(expected.encode()).hexdigest(), "length": len(expected)}
    assert comparison["actual"] == {"sha256": sha256(actual.encode()).hexdigest(), "length": len(actual)}
    assert complete_text_comparison_matches(comparison, expected=expected,
        actual_sha256=sha256(actual.encode()).hexdigest(), actual_length=len(actual)) is True


@pytest.mark.parametrize("damage", ["actual_raw", "expected_raw", "logical_hash", "length", "negative", "bool",
    "duplicate", "order", "not_newline", "outside", "missing", "label", "extra", "wrong_expected", "wrong_source"])
def test_metadata_cannot_assert_equivalence_without_reconstructing_the_bound_raw_value(damage):
    expected, actual = "a\nb\n\nc", "a\r\nb\n\r\nc"
    original = compare_complete_text_values(expected, actual)
    comparison = deepcopy(original)
    source_hash = sha256(actual.encode()).hexdigest()
    if damage == "actual_raw": comparison["actual"]["sha256"] = "0" * 64
    elif damage == "expected_raw": comparison["expected"]["sha256"] = "0" * 64
    elif damage == "logical_hash": comparison["actual_lf"]["sha256"] = "0" * 64
    elif damage == "length": comparison["actual"]["length"] += 1
    elif damage == "negative": comparison["actual_crlf_offsets"] = [-1]
    elif damage == "bool": comparison["actual_crlf_offsets"] = [True]
    elif damage == "duplicate": comparison["actual_crlf_offsets"] = [1, 1, 4]
    elif damage == "order": comparison["actual_crlf_offsets"] = [4, 1]
    elif damage == "not_newline": comparison["actual_crlf_offsets"] = [2]
    elif damage == "outside": comparison["actual_crlf_offsets"] = [999]
    elif damage == "missing": comparison.pop("actual_crlf_offsets")
    elif damage == "label": comparison["matched"] = False
    elif damage == "extra": comparison["trusted"] = True
    elif damage == "wrong_expected": expected += "other"
    else: source_hash = sha256(b"wrong contents").hexdigest()
    assert complete_text_comparison_matches(comparison, expected=expected,
        actual_sha256=source_hash, actual_length=len(actual)) is False


def test_self_reported_matching_normalized_hashes_do_not_authenticate_wrong_raw_content():
    expected = "a\nb"
    comparison = compare_complete_text_values(expected, "a\r\nb")
    wrong = "a\r\nWRONG"
    comparison["actual"] = {"sha256": sha256(wrong.encode()).hexdigest(), "length": len(wrong)}
    assert comparison["actual_lf"] == comparison["expected_lf"]
    assert complete_text_comparison_matches(comparison, expected=expected,
        actual_sha256=sha256(wrong.encode()).hexdigest(), actual_length=len(wrong)) is False


@pytest.mark.parametrize("expected,actual,matched", [("a\rb", "a\nb", False), ("a\rb", "a\r\nb", False),
    ("a\rb", "a\rb", True), ("a\r\r\nb", "a\r\nb", False), ("a\r\r\nb", "a\r\r\nb", True),
    ("a\nb ", "a\r\nb", False), ("a\n\nb", "a\r\nb", False)])
def test_bare_cr_spaces_and_blank_lines_are_never_discarded(expected, actual, matched):
    comparison = compare_complete_text_values(expected, actual)
    assert comparison["matched"] is matched
    assert complete_text_comparison_matches(comparison, expected=expected,
        actual_sha256=sha256(actual.encode()).hexdigest(), actual_length=len(actual)) is matched
