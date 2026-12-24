"""Split inspected, single-window clicks. Proposals never authorize input.

The caller has already checked the receipts, window and original PNGs. All
numbers below refer to those clicks, starting at one. A transcript may
classify an ambiguous new selection, never supply missing image evidence.
"""
import re

from .live_observer import _key


_UNCERTAIN = "function_memory_recording_menu_uncertain"
_INVALID = "function_memory_live_invalid_answer"
_SHA = re.compile(r"[0-9a-f]{64}")


def _digest(value):
    return isinstance(value, str) and _SHA.fullmatch(value) is not None


def _evidence(rows):
    if not isinstance(rows, list) or len(rows) < 3:
        raise ValueError(_UNCERTAIN)
    strip = previous = None
    same_body = set()
    for number, row in enumerate(rows, 1):
        if not isinstance(row, dict) or type(row.get("n")) is not int or row["n"] != number:
            raise ValueError(_UNCERTAIN)
        label, shape = row.get("label"), row.get("strip")
        before, after = row.get("before_sha256"), row.get("after_sha256")
        if (not isinstance(label, str) or not label.isprintable() or not label.strip()
                or not isinstance(shape, (list, tuple)) or len(shape) != 2
                or any(type(v) is not int for v in shape) or shape[0] < 0 or shape[1] <= 0
                or strip is not None and tuple(shape) != strip
                or not _digest(before) or not _digest(after) or before == after
                or previous is not None and previous != before
                or type(row.get("body_changed")) is not bool):
            raise ValueError(_UNCERTAIN)
        # An identical original image cannot prove a data change, even if
        # the matching image belonged to a subsequently corrected detour.
        same_body.add(before)
        if row["body_changed"]:
            if after in same_body:
                raise ValueError(_UNCERTAIN)
            same_body.clear()
        strip, previous = tuple(shape), after
    if not rows[0]["body_changed"]:
        raise ValueError(_UNCERTAIN)


def _segments(rows):
    """Find the only supported segmentation, retaining all original event IDs."""
    _evidence(rows)
    groups, prepare, path = [], [], []
    selection = rows[0]
    # Each retained navigation step starts at a distinct image. Indexing that
    # image lets an exact return remove its excursion, including nested ones.
    positions = {}
    for row in rows[1:]:
        n = row["n"]
        if not row["body_changed"]:
            start = positions.get(row["after_sha256"])
            if start is None:
                positions[row["before_sha256"]] = len(path)
                path.append(n)
            else:
                for step in path[start:]:
                    del positions[rows[step - 1]["before_sha256"]]
                del path[start:]
            continue

        if not path:
            # A single intervening data change is not an ordinary detour.
            # Only a separate, explicitly identified selection from the same
            # original preparation heading can be considered by Live.
            context = rows[0].get("prepare_context")
            if (not groups or n != groups[-1][-1] + 1 or not _digest(context)
                    or row.get("prepare_context") != context):
                raise ValueError(_UNCERTAIN)
            selection = row
            prepare.append(n)
            continue

        if selection["n"] > 1 and selection["n"] != path[0] - 1:
            raise ValueError(_UNCERTAIN)
        group = path + [n]
        labels = [_key(rows[i - 1]["label"]) for i in group]
        if len(set(labels)) != len(labels) or _key(selection["label"]) in labels:
            raise ValueError(_UNCERTAIN)
        groups.append(group)
        path.clear()
        positions.clear()
        selection = rows[0]

    if path or not groups or selection["n"] > 1:
        raise ValueError(_UNCERTAIN)
    kept = {n for group in groups for n in group}
    kept.update(prepare)
    return {"groups": groups, "omit": [r["n"] for r in rows if r["n"] not in kept],
            **({"prepare": prepare} if prepare else {})}


def local(rows):
    """Do not request assistance unless all other boundaries are proven."""
    proposal = _segments(rows)
    if "prepare" in proposal:
        raise ValueError("function_memory_menu_preparation_ambiguous")
    return proposal


def validate(proposal, rows):
    """Require complete, ordered coverage and agreement with the original views."""
    expected = _segments(rows)
    if (type(proposal) is not dict or proposal != expected
            or type(proposal["groups"]) is not list
            or any(type(group) is not list or any(type(n) is not int for n in group)
                   for group in [*proposal["groups"], proposal["omit"], proposal.get("prepare", [])])):
        raise ValueError(_INVALID)
    return proposal


_NUMBERS = {word: n for n, word in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen "
    "fourteen fifteen sixteen seventeen eighteen nineteen".split())}
for _tens, _name in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2):
    _NUMBERS[_name] = _tens * 10
    for _unit, _suffix in enumerate("one two three four five six seven eight nine".split(), 1):
        _NUMBERS[_name + " " + _suffix] = _tens * 10 + _unit


def _number(token, digits):
    if len(token) <= digits and re.fullmatch(r"[1-9][0-9]*", token):
        return int(token)
    spoken = re.sub(r"\s+", " ", token.replace("-", " "))
    if spoken not in _NUMBERS:
        raise ValueError(_INVALID)
    return _NUMBERS[spoken]


def parse_live(transcript, rows):
    """Accept explicit click numbers only. No missing indices are inferred."""
    if not isinstance(transcript, str) or not isinstance(rows, list):
        raise ValueError(_INVALID)
    digits = len(str(len(rows)))
    parts = re.split(r"\b(function|skip|prepare)\b", transcript.casefold().strip())
    if parts[0]:
        raise ValueError(_INVALID)
    proposal = {"groups": []}
    for kind, text in zip(parts[1::2], parts[2::2]):
        text = text.strip().removeprefix(":").strip()
        text = re.sub(r"[.,;!]$", "", text).strip()
        tokens = re.split(r",\s*(?:and\b|then\b)?|\band\b|\bthen\b|→|->", text)
        numbers = [_number(token.strip(), digits) for token in tokens]
        if kind == "function":
            proposal["groups"].append(numbers)
        else:
            field = "omit" if kind == "skip" else "prepare"
            if field in proposal:
                raise ValueError(_INVALID)
            proposal[field] = numbers
    return validate(proposal, rows)
