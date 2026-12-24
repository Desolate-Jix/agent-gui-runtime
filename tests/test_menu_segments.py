"""Deterministic click streams, with no OCR, input or Live connection."""
from copy import deepcopy
from hashlib import sha256

import pytest

from app.function_memory.menu_segments import local, parse_live, validate


def digest(value):
    return sha256(value.encode()).hexdigest()


def trace(states, changes):
    return [dict(n=i, label=f"Control {i}", strip=[7, 30], body_changed=i in changes,
                 before_sha256=digest(before), after_sha256=digest(after))
            for i, (before, after) in enumerate(zip(states, states[1:]), 1)]


@pytest.mark.parametrize("answer", [
    "Function 2 then 3. Function 4 then 5. Function 6 then 9 then 10. Skip 1 and 7 and 8.",
    "Function two, then three. Function four → five. Function six then nine then ten. Skip one, seven, and eight.",
    "Skip: 1,7,8. Function: two -> 3; Function: 4,5; Function 6, 9 and 10.",
])
def test_recorded_turn_and_local_route_keep_three_groups_and_discard_only_excursion(answer):
    rows = trace("abcdefghgij", {1, 3, 5, 10})
    original = deepcopy(rows)
    expected = {"groups": [[2, 3], [4, 5], [6, 9, 10]], "omit": [1, 7, 8]}
    assert local(rows) == parse_live(answer, rows) == validate(expected, rows) == expected
    assert rows == original


def test_nested_reversals_and_return_before_next_function():
    rows = trace("abcdedcfgihgjk", {1, 7, 13})
    # 3–6: c → d → e → d → c. 9–11: g → i → h → g.
    assert local(rows) == {"groups": [[2, 7], [8, 12, 13]], "omit": [1, 3, 4, 5, 6, 9, 10, 11]}
    rows = trace("abcdfdgh", {1, 3, 7})
    assert local(rows) == {"groups": [[2, 3], [6, 7]], "omit": [1, 4, 5]}


def test_labels_may_repeat_between_functions_but_not_within_a_function():
    rows = trace("abcdef", {1, 3, 5})
    rows[1]["label"] = "Café Menu"
    rows[3]["label"] = "CAFE\u0301  menu"
    assert local(rows)["groups"] == [[2, 3], [4, 5]]
    rows[4]["label"] = rows[1]["label"]
    with pytest.raises(ValueError, match="menu_uncertain"):
        local(rows)
    with pytest.raises(ValueError, match="menu_uncertain"):
        parse_live("Function 2,3. Function 4,5. Skip 1.", rows)


@pytest.mark.parametrize(("states", "changes"), [
    ("abcd", {3}),                  # No preparation
    ("abcd", {1, 2, 3}),           # A single standalone change
    ("abcde", {1, 3}),             # Last menu still open
    ("abcdb", {1, 4}),             # Final frame returned to its initial state
    ("abcdcd", {1, 5}),            # The purported result already appeared in a detour
    ("abcdef", {1, 3, 4, 5}),      # Multiple unclassified changes
    ("abcdefg", {1, 3, 4, 6}),     # Unknown second preparation
])
def test_refuse_ambiguous_boundaries_without_escalating(states, changes):
    with pytest.raises(ValueError, match="menu_uncertain"):
        local(trace(states, changes))


@pytest.mark.parametrize(("key", "value"), [
    ("strip", [15, 30]), ("strip", [True, 30]), ("label", "  "), ("label", "Bad\nLabel"),
    ("n", True), ("n", 2), ("body_changed", None), ("body_changed", 1),
    ("before_sha256", "1" * 64), ("after_sha256", "2" * 64), ("before_sha256", "a"),
])
def test_missing_or_spliced_evidence_blocks_both_routes(key, value):
    rows = trace("abcde", {1, 4})
    rows[2][key] = value
    with pytest.raises(ValueError, match="menu_uncertain"):
        local(rows)
    with pytest.raises(ValueError, match="menu_uncertain"):
        parse_live("Function 2,3,4. Skip 1.", rows)


@pytest.mark.parametrize("answer", [
    "Function 2 then 3.", "Function 2. Function 3. Skip 1.", "Function 2 then 3. Skip 1, 2.",
    "Function 3 then 2. Skip 1.", "Function 2 3. Skip 1.", "Function 2 or 3. Skip 1.",
    "Function 2 then 3. Skip.", "Function 2-3. Skip 1.", "Function 2 then 3. Skip 1. Skip 1.",
    "Possibly function 2 then 3. Skip 1.", "Function 2 then 3. Skip 1. Unsure.",
    "Function 2 then 3. Skip zero.", "Function 2 then 3. Skip 4.", None,
    "Function 2 then 3. Skip " + "9" * 5000,
])
def test_parse_requires_an_explicit_complete_answer(answer):
    with pytest.raises(ValueError, match="live_invalid_answer"):
        parse_live(answer, trace("abcd", {1, 3}))


def test_longer_functions_can_mix_digits_and_spoken_indices():
    rows = trace("abcdefghijklmnopqrstuv", {1, 21})
    answer = "Function " + ", ".join(map(str, range(2, 20))) + ", twenty, then twenty-one. Skip one."
    assert parse_live(answer, rows) == local(rows) == {"groups": [list(range(2, 22))], "omit": [1]}


@pytest.mark.parametrize("proposal", [
    {"groups": [[2, 3]], "omit": [True]},
    {"groups": [[2., 3]], "omit": [1]},
    {"groups": [[2, 3]], "omit": [1], "extra": []},
    {"groups": [[2, 3]], "omit": [1], "prepare": []},
])
def test_direct_validation_does_not_coerce_fields(proposal):
    with pytest.raises(ValueError):
        validate(proposal, trace("abcd", {1, 3}))


@pytest.mark.parametrize(("states", "changes", "answer"), [
    ("abcde", {1, 4}, "Function 2,4. Skip 1,3."),
    ("abcdcef", {1, 6}, "Function 2,3,4,5,6. Skip 1."),
    ("abcdcef", {1, 3, 6}, "Function 2,5,6. Skip 1,3,4."),
    ("abcdef", {1, 3, 5}, "Function 2,3,4,5. Skip 1."),
    ("abcdef", {1, 5}, "Function 2,3. Function 4,5. Skip 1."),
])
def test_full_numeric_coverage_cannot_override_a_transition(states, changes, answer):
    with pytest.raises(ValueError):
        parse_live(answer, trace(states, changes))


def test_live_can_explicitly_resolve_a_second_standalone_selection():
    rows = trace("abcdefg", {1, 3, 4, 6})
    rows[0]["prepare_context"] = rows[3]["prepare_context"] = digest("Original heading")
    with pytest.raises(ValueError, match="menu_preparation_ambiguous"):
        local(rows)
    answer = "Function 2,3. Function 5,6. Skip 1. Prepare 4."
    assert parse_live(answer, rows) == {"groups": [[2, 3], [5, 6]], "omit": [1], "prepare": [4]}
    with pytest.raises(ValueError, match="live_invalid_answer"):
        parse_live("Function 2,3. Function 5,6. Skip 1 and 4.", rows)
    rows[3]["prepare_context"] = digest("Other heading")
    with pytest.raises(ValueError, match="menu_uncertain"):
        parse_live(answer, rows)
    with pytest.raises(ValueError, match="menu_uncertain"):
        local(rows)


@pytest.mark.parametrize(("states", "changes"), [
    ("abcde", {1, 3, 4}),             # Nothing follows preparation
    ("abcdefg", {1, 3, 4, 5, 6}),     # Several consecutive changes
    ("abcdefg", {1, 3, 4}),           # Unfinished later group
    ("abcdcef", {1, 4, 6}),           # A data change during a navigation loop
    ("abcdefefg", {1, 3, 4, 8}),      # Non-adjacent next group
])
def test_same_heading_alone_cannot_classify_preparation(states, changes):
    rows = trace(states, changes)
    for row in rows:
        row["prepare_context"] = digest("Original heading")
    with pytest.raises(ValueError, match="menu_uncertain"):
        local(rows)
    with pytest.raises(ValueError, match="menu_uncertain"):
        parse_live("Function 2,3. Function 5,6. Skip 1. Prepare 4.", rows)
