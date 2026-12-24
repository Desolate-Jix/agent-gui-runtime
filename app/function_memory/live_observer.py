"""Read-only Live observations of a completed menu demonstration.

The caller supplies records projected from inspected, successful receipts.
Live can name a sequence, never produce coordinates, attest execution, or
authorize reuse. Authoring still resolves the original requests and images.
"""
from collections import Counter
from hashlib import sha256
import re
import unicodedata


_FIELD = re.compile(r"(Title|Prepare|Steps|Check)\s*[:：]\s*", re.IGNORECASE)
_DELTA = "session.output_transcript.delta"


def _key(text):
    # Preserve symbols, accents and punctuation within control names (C++, C#).
    return " ".join(unicodedata.normalize("NFC", text).casefold().split())


def _sources(records):
    source_ids, labels, frames = [], [], []
    seen = set()
    for step, record in enumerate(records, 1):
        entry = record.get("entry") if isinstance(record, dict) else None
        if not isinstance(entry, dict):
            raise ValueError("function_memory_live_invalid_record")
        rid, label = record.get("id"), entry.get("label")
        if (not isinstance(rid, str) or not rid.strip() or rid in seen
                or entry.get("execution_request_id") != rid
                or not isinstance(label, str) or not label.strip()
                or record.get("status", "completed") not in ("completed", "success", "succeeded")
                or record.get("action_executed", True) is not True
                or record.get("success", True) is not True or record.get("error") is not None):
            raise ValueError("function_memory_live_invalid_record")
        seen.add(rid)
        source_ids.append(rid)
        labels.append(label)
        for kind, side in (("pointer", "before"), ("result", "after")):
            digest = record.get(side + "_sha256")
            if not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest):
                raise ValueError("function_memory_live_invalid_frame")
            frames.append((kind, step, digest))
    return source_ids, labels, frames


def _answer(events, frames):
    phase, index = "new", 0
    early, final = [], []
    last_span = None
    for event in events:
        kind = event.get("type") if isinstance(event, dict) else None
        if (not isinstance(kind, str) or event.get("delegated")
                or re.search(r"error|interrupt|cancel|timeout|delegation|failed", kind)
                or kind == "end" and (event.get("reason") != "complete" or not event.get("closed"))):
            raise ValueError("function_memory_live_incomplete_session")
        if kind == "session.started" and phase == "new":
            phase = "watch"
        elif kind in ("pointer", "result"):
            if (phase != "watch" or index >= len(frames) or type(event.get("step")) is not int
                    or (kind, event["step"], event.get("sha")) != frames[index]):
                raise ValueError("function_memory_live_frame_mismatch")
            index += 1
        elif kind == "speak" and event.get("current") == "extract" and phase == "watch":
            if index != len(frames):
                raise ValueError("function_memory_live_frame_mismatch")
            phase = "asking"
        elif kind == "spoke" and event.get("current") == "extract" and phase == "asking":
            phase = "answer"
        elif kind == _DELTA:
            delta = event.get("delta")
            if (phase not in ("asking", "answer") or event.get("current") != "extract"
                    or not isinstance(delta, str)):
                raise ValueError("function_memory_live_wrong_turn")
            if "t0" in event or "t1" in event:
                start, stop = event.get("t0"), event.get("t1")
                if type(start) is not int or type(stop) is not int or not 0 <= start < stop:
                    raise ValueError("function_memory_live_invalid_span")
                if last_span == (start, stop, delta):
                    continue
                if last_span and start < last_span[1]:
                    raise ValueError("function_memory_live_conflicting_delta")
                last_span = start, stop, delta
            (early if phase == "asking" else final).append(delta)
        elif kind == "session.closed" and phase == "answer":
            phase = "closed"
        elif kind in ("session.started", "session.closed") or (
                kind in ("speak", "spoke") and (phase != "watch" or event.get("current") != "watch")):
            raise ValueError("function_memory_live_wrong_turn")

    prefix, suffix = "".join(early), "".join(final)
    if phase != "closed" or not suffix.strip():
        raise ValueError("function_memory_live_incomplete_session")
    # Live can begin a sentence before the end of the question. Keep a
    # continuous answer, but discard a restarted heading only when it agrees
    # with the final answer. Never merge two competing instructions.
    if prefix and re.match(r"\s*title\s*[:：]", suffix, re.IGNORECASE):
        def heading(text):
            return _key(re.sub(r"[:：.,。]", " ", text))

        if re.search(r"\b(?:steps|check)\b", prefix, re.IGNORECASE) or not heading(suffix).startswith(heading(prefix)):
            raise ValueError("function_memory_live_conflicting_answers")
        prefix = ""
    return (prefix + suffix).strip()


def bound_transcript(events, records):
    """Require one complete turn and an ordered pair of hashes for every click."""
    return _answer(events, _sources(records)[2])


def interpret_demo(events, records):
    """Bind one observer session to the final contiguous menu sequence.

    Prepare can cover variable steps before that sequence. Never silently
    skip an intermediate action or bind a partial result to the final screen.
    ValueError means there is no usable automatic proposal.
    """
    source_ids, labels, frames = _sources(records)
    transcript = _answer(events, frames)
    parts = _FIELD.split(transcript)
    if (parts[0].strip() or [s.lower() for s in parts[1::2]] != ["title", "prepare", "steps", "check"]
            or re.search(r"\b(?:uncertain|unsure|not sure)\b", transcript, re.IGNORECASE)):
        raise ValueError("function_memory_live_invalid_answer")
    title, prepare, steps, check = [s.strip(" \n\t\r.,;。") for s in parts[2::2]]
    if not all(re.search(r"\w", field) for field in (title, prepare, check)):
        raise ValueError("function_memory_live_invalid_answer")
    names = [_key(s.strip(' \r\n\t,"“”')) for s in re.split(r"\bthen\b", steps, flags=re.IGNORECASE)]
    recorded = [_key(label) for label in labels]
    occurrences = Counter(recorded)
    if (len(names) < 2 or not all(names) or recorded[-len(names):] != names
            or any(occurrences[name] != 1 for name in names)):
        raise ValueError("function_memory_live_ambiguous_sequence")
    slug = "-".join(re.findall("[a-z0-9]+", title.casefold()))[:42].strip("-")
    return {"title": title, "prepare": prepare, "check": check, "transcript": transcript,
            "labels": labels[-len(names):], "source_ids": source_ids, "step_source_ids": source_ids[-len(names):],
            "slug": slug or "live-" + sha256(title.encode("utf-8")).hexdigest()[:16]}
