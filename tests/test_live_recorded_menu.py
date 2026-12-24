"""Simulated physical gestures through the passive recorder and Live memory service."""
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

from PIL import Image, ImageDraw
import pytest

from app.core.function_recording_terminal import settle_function_recordings
from app.core.json_snapshot import read_json_snapshot, write_json_snapshot
from app.function_memory.automation_settings import set_learning_enabled, set_live_assistance_enabled
from app.function_memory.mixed_gestures import MixedGestures
from app.function_memory.recording_runtime import RecordingRuntime
from app.function_memory.service import FunctionMemoryService
from app.function_memory.verification import build_local_image_proof
from tests.test_recorded_click import IDENTITY, setup_adapter


_SCREENS = [("Batch", "April", "Other"), ("Items", "Analyze", "View"),
            ("Analysis", "By region", "Date"), ("Summary", "Print", "Back")]


def _record(tmp_path, setup_adapter, monkeypatch, *, stale_heading=False, local=False, refocus=False,
            body=(0, 1, 1, 2), screens=_SCREENS, columns=None):
    co, clock, _, controller, adapter, _ = setup_adapter
    co.bound.rect.right, co.bound.rect.bottom = 530, 400
    headers, hooks = {}, []
    state, number = 0, 0

    def capture(_self, **options):
        nonlocal number
        number += 1
        image = Image.new("RGB", (430, 200), "#f4f8fe")
        draw = ImageDraw.Draw(image)
        for column, text in enumerate(screens[state]):
            x = 20 + column * 128
            if stale_heading and state == 3 and column == 0:
                text = _SCREENS[2][0]
            draw.rounded_rectangle((x, 32, x+111, 71), radius=6, fill="#135caa" if column else "#192b3c")
            draw.text((x+8, 44), text, fill="white")
            headers[image.crop((x, 32, x+112, 72)).tobytes()] = text
        # Choosing a batch changes the data. Opening its menu leaves that data
        # untouched until the final option replaces it with the summary.
        if body[state]:
            draw.rectangle((24, 122, 312, 182), fill={1: "#d0e3fc", 2: "#4f8a62"}[body[state]])
            draw.text((36, 143), "April orders" if body[state] == 1 else "Regional totals", fill="black")
        options["_on_pixels"](image)
        return {"capture_id": f"frame-{number}", "image_size": {"width": 430, "height": 200},
                "window_rect": [100, 200, 530, 400], "capture_visibility": {"masked": False}}

    class GestureHook(MixedGestures):
        def snapshot(self):
            return {**super().snapshot(), "native_thread_alive": False, "cleanup_verified": self.state == "stopped"}

    def hook(**options):
        hooks.append(GestureHook(**options))
        return hooks[-1]

    # No physical hook, actual desktop, microphone, OCR model or network.
    # Keep the real contour detector, transition proof and stored PNGs.
    monkeypatch.setattr("app.function_memory.studio_shortcuts.read_window_identity", lambda: IDENTITY)
    monkeypatch.setattr("app.core.screenshot.ScreenshotService.capture_window", capture)
    monkeypatch.setattr("app.learning_memory.button_text._scan_ocr",
                        lambda image: [(headers[image.tobytes()], .99, (8, 12, 62, 16))])
    session = tmp_path / "session-live"
    engine = RecordingRuntime(session, co, hook_factory=lambda **_: pytest.fail("legacy hook selected"),
                              mixed_hook_factory=hook, input_authorized=lambda: True, idle=lambda: True,
                              adapter=adapter, clock=clock)
    request = {"action": "start", "recording_id": "menu", "click_kind": "auto"}
    engine.handle(request)
    gestures, = hooks
    start = 10
    if refocus:
        # Switching away fences off the post-key and pre-title frames. Use the
        # real recorder's boundaries, including the two independent captures
        # needed to settle the first click after focus returns.
        engine.tick()
        gestures.key(gestures.root, "press_key", "Ctrl+Alt+Tab", 10.05)
        gestures.focus(False, 10.08)
        start += 2
    for step in range(-1 if refocus else 0, len(screens) - 1):
        if step >= 0:
            clock.now = start + step
            engine.tick()
        for kind, offset in (("left_down", .035), ("left_up", .070)):
            clock.now = start + step + offset
            x = 176 + 128 * columns[step] if step >= 0 and columns else 304
            gestures.mouse(kind, gestures.root, x, 204 if step < 0 else 252,
                           stamp=round(clock.now * 1000), now=clock.now)
        if step >= 0:
            state += 1
        for offset in (.18, .35, .68):
            clock.now = start + step + offset
            gestures.tick(clock.now)
            engine.tick()
    final = engine.close()
    assert not controller.calls
    directory = session / "function-recordings" / "menu"
    snapshots = {p.relative_to(session).as_posix(): read_json_snapshot(p) for p in directory.rglob("*.json")}
    settled = settle_function_recordings({**snapshots, "report.json": {"function_recording": final}},
                                         {"record": {"kind": "function_recording", "request": request}})
    assert len(settled["menu"]["events"]) == len(screens) - 1 + (2 if refocus else 0)
    assert all(e["runtime_input_dispatched"] is False for e in settled["menu"]["events"].values())
    service = FunctionMemoryService(SimpleNamespace(session=session, data_root=tmp_path))
    set_learning_enabled(service.library_root, True)
    if refocus:
        assert final["events"][0]["gaps"] == ["no_eligible_post_input_frame"]
        assert final["events"][1]["gaps"] == ["no_eligible_pre_input_frame"]
    if local:
        return service, {"action": "learn_recording", "recording_id": "menu"}, directory
    set_live_assistance_enabled(service.library_root, True)
    events = [{"type": "session.started"}]
    for step, row in enumerate(final["events"], 1):
        assert row["observation_settled"] and row["action_executed"] is None
        for kind, side in (("pointer", "before"), ("result", "after")):
            events.append({"type": kind, "current": "watch", "step": step, "sha": row[side]["sha256"]})
    events.extend([{"type": "speak", "current": "extract"},
                   {"type": "session.output_transcript.delta", "current": "extract", "delta": "Title: Group"},
                   {"type": "spoke", "current": "extract"},
                   {"type": "session.output_transcript.delta", "current": "extract",
                    "delta": "Title: Group orders. Prepare: choose the batch. "
                             "Steps: Analyze then By region. Check: regional summary visible."},
                   {"type": "session.closed"}])
    return service, {"action": "learn_live", "recording_id": "menu", "events": events}, directory


@pytest.fixture
def recording(tmp_path, setup_adapter, monkeypatch):
    return _record(tmp_path, setup_adapter, monkeypatch)


@pytest.fixture
def refocused_menu(tmp_path, setup_adapter, monkeypatch):
    return _record(tmp_path, setup_adapter, monkeypatch, local=True, refocus=True)


@pytest.mark.parametrize("refocus", [False, True])
def test_local_menu_learns_only_fixed_clicks_from_original_passive_recording(
        tmp_path, setup_adapter, monkeypatch, refocus):
    service, request, directory = _record(tmp_path, setup_adapter, monkeypatch, local=True, refocus=refocus)
    monkeypatch.setattr("app.function_memory.live_learning.interpret_demo",
                        lambda *_: pytest.fail("Local recording must not consume a Live turn"))

    def snapshot():
        return {p: p.read_bytes() for p in service.session.session.rglob("*") if p.is_file()}

    original = snapshot()
    rows = read_json_snapshot(directory / "state.json")["events"]
    ids = [row["event_id"] for row in rows]
    learned = service.handle(request)
    assert learned["status"] == "saved_for_trial" and learned["input_executed"] is False
    assert learned["excluded_focus_ids"] == ids[:-3]
    assert learned["preparation_ids"] == ids[-3:-2]
    assert learned["step_source_ids"] == ids[-2:]
    assert learned["labels"] == ["Analyze", "By region"]
    assert service.handle(request) == learned
    assert snapshot() == original
    binding = {k: learned[k] for k in ("memory_id", "revision_sha256")}
    memory = service.handle({"action": "get", **binding})["memory"]
    assert memory["status"] == "reviewed" and memory["enabled_revision_sha256"] is None
    assert "April" not in str(memory["definition"])
    steps = memory["definition"]["plan"]["steps"]
    assert [step["verification"]["image_check"]["reference_sha256"] for step in steps] == [
        row["after"]["sha256"] for row in rows[-2:]]


def test_local_menu_requires_opt_in_and_accepts_no_external_evidence(refocused_menu):
    service, request, _ = refocused_menu
    for extra in ({"events": []}, {"execution_request_ids": []}, {"exclude": [0, 1]}):
        with pytest.raises(ValueError, match="request_fields_invalid"):
            service.handle({**request, **extra})
    set_learning_enabled(service.library_root, False)
    assert service.handle(request) == {"status": "off", "input_executed": False}
    assert not service.handle({"action": "list"})["memories"]


@pytest.mark.parametrize("damage", [
    "wrong_key", "client_click", "window_controls", "missing_physical_click", "unsettled", "wrong_focus_image",
    "extra_gap", "wrong_reason", "missing_receipt", "incomplete_step", "disconnected_frames", "still_recording", "moved_window",
])
def test_local_menu_does_not_drop_unexplained_input_or_splice_evidence(refocused_menu, damage):
    service, request, directory = refocused_menu
    state = read_json_snapshot(directory / "state.json")
    key, title, batch, menu, option = state["events"]

    if damage == "wrong_key":
        key["action"]["key"] = "Ctrl+S"
    elif damage in ("client_click", "window_controls"):
        point = [204, 52] if damage == "client_click" else [425, 4]
        title["action"]["position"] = point
        for field in ("down_position", "up_position"):
            title["physical_clicks"][0][field] = point
    elif damage == "missing_physical_click":
        title.pop("physical_clicks")
    elif damage == "unsettled":
        title["observation_settled"] = None
        title.pop("stability_witness")
    elif damage in ("wrong_focus_image", "disconnected_frames"):
        # A genuine PNG with the same labels and data but a different frame.
        # Neither OCR nor the body-change check can detect this splice.
        frame = key["before"] if damage == "wrong_focus_image" else option["before"]
        path = Path(frame["image_path"]).with_name("different.png")
        with Image.open(frame["image_path"]) as image:
            image.putpixel((1, 1), (255, 255, 255))
            image.save(path)
        digest = sha256(path.read_bytes()).hexdigest()
        path = path.rename(path.with_name(digest + ".png"))
        frame.update(image_path=str(path), sha256=digest)
    elif damage == "extra_gap":
        key["gaps"].append("unknown_gap")
    elif damage == "wrong_reason":
        title["before"]["reason"] = "capture_error"
    elif damage == "missing_receipt":
        state["receipts"].pop(1)
    elif damage == "incomplete_step":
        menu["before"] = {"status": "missing", "reason": "no_eligible_pre_input_frame"}
        menu["gaps"] = ["no_eligible_pre_input_frame"]
    elif damage == "moved_window":
        key["window_rect"] = key["before"]["window_rect"] = [104, 200, 534, 400]
    elif damage == "still_recording":
        state["state"] = "recording"
    for row in state["events"]:
        write_json_snapshot(directory / "events" / (row["event_id"] + ".json"), row)
    write_json_snapshot(directory / "state.json", state)
    with pytest.raises(ValueError):
        service.handle(request)
    assert not service.handle({"action": "list"})["memories"]


def test_two_scattered_pixels_cannot_establish_data_selection():
    from io import BytesIO
    from app.function_memory.live_learning import _body_changed

    raws = {}
    frame = Image.new("RGB", (430, 200), "white")
    for side in ("before", "after"):
        stream = BytesIO()
        frame.save(stream, format="PNG")
        raws[side] = stream.getvalue()
        frame.putpixel((20, 125), (0, 0, 0))
        frame.putpixel((388, 181), (0, 0, 0))
    with pytest.raises(ValueError, match="body_uncertain"):
        _body_changed(raws, [148, 32, 112, 40])


@pytest.mark.parametrize("body", [(0, 1, 2, 1), (0, 1, 1, 1)])
def test_local_menu_needs_a_unique_data_transition_at_completion(tmp_path, setup_adapter, monkeypatch, body):
    service, request, _ = _record(tmp_path, setup_adapter, monkeypatch, local=True, body=body)
    with pytest.raises(ValueError):
        service.handle(request)
    assert not service.handle({"action": "list"})["memories"]


def test_passive_menu_persists_one_reviewed_trial_with_local_step_checks(recording):
    service, request, directory = recording
    state = read_json_snapshot(directory / "state.json")
    result = service.handle(request)
    assert result["status"] == "saved_for_trial" and not result["input_executed"]
    assert result["task_effect_verified"] is None
    assert result["step_source_ids"] == [row["event_id"] for row in state["events"][1:]]
    assert result["labels"] == ["Analyze", "By region"]
    binding = {k: result[k] for k in ("memory_id", "revision_sha256")}
    assert service.handle(request) == result
    assert read_json_snapshot(directory / "state.json") == state
    assert not (service.session.session / "commands").exists()

    # A new caller can trial this revision. Observation alone must not enable it.
    other = FunctionMemoryService(SimpleNamespace(session=None, data_root=service.data_root))
    stored = other.handle({"action": "get", **binding})["memory"]
    assert stored["review"]["reviewer_kind"] == "runtime" and stored["status"] == "reviewed"
    assert stored["enabled_revision_sha256"] is None
    assert stored["definition"]["function_contract"]["agent_prepares"] == ["choose the batch"]
    invocation = {"action": "compile", **binding, "inputs": {}, "prepared_context": {"task_summary": "May"}}
    with pytest.raises(ValueError, match="activation_required"):
        other.handle({**invocation, "mode": "reuse"})
    plan = other.handle({**invocation, "mode": "trial"})["plan"]
    assert len(plan["steps"]) == 2
    for step, row in zip(plan["steps"], state["events"][1:]):
        assert step["action"]["target_memory"]["recipe_id"]
        rule = step["verification"]
        assert rule.get("review_policy") != "always_main"
        assert rule["image_check"]["reference_sha256"] == row["after"]["sha256"]
        unchanged = build_local_image_proof(plan, step, {**row["before"], "role": "after"},
                                            library_root=other.library_root)
        assert not unchanged["image_match"]["matched"]

        # The next caller sees different data with the toolbar shifted in both axes.
        path = service.data_root / (step["step_id"] + "-fresh.png")
        fresh = Image.new("RGB", (430, 200), "white")
        with Image.open(row["after"]["image_path"]) as source:
            fresh.paste(source.crop((0, 32, 420, 72)), (6, 96))
        ImageDraw.Draw(fresh).text((20, 150), "May orders", fill="black")
        fresh.save(path)
        frame = {**row["after"], "capture_id": path.stem, "role": "after", "image_path": str(path),
                 "sha256": sha256(path.read_bytes()).hexdigest()}
        proof = build_local_image_proof(plan, step, frame, library_root=other.library_root)
        assert proof["image_match"]["matched"] and proof["image_match"]["bbox"] == [26, 96, 112, 40]
    assert plan["completion"]["verification"] == plan["steps"][-1]["verification"]


def test_learning_off_never_writes_even_when_all_frames_match(recording):
    service, request, _ = recording
    set_learning_enabled(service.library_root, False)
    assert service.handle(request) == {"status": "off", "input_executed": False}
    assert service.handle({"action": "list"})["memories"] == []


@pytest.mark.parametrize("damage", ["recording", "owns_input", "settlement_pending", "hook", "queue",
                                     "receipt_gap", "source", "image", "observer"])
def test_incomplete_observation_is_not_saved(recording, damage):
    service, request, directory = recording
    state = read_json_snapshot(directory / "state.json")
    if damage == "recording":
        state["state"] = "recording"
    elif damage in ("owns_input", "settlement_pending"):
        state[damage] = True
    elif damage == "hook":
        state["hook_cleanup_verified"] = False
    elif damage == "queue":
        state["queue_size"] = 1
    elif damage == "receipt_gap":
        state["receipts"].pop()
    elif damage == "source":
        row = state["events"][1]
        row["observation_settled"] = False
        write_json_snapshot(directory / "events" / (row["event_id"] + ".json"), row)
    elif damage == "image":
        Path(state["events"][-1]["after"]["image_path"]).write_bytes(b"changed")
    elif damage == "observer":
        request["events"][2]["sha"] = "1" * 64
    write_json_snapshot(directory / "state.json", state)
    with pytest.raises(ValueError):
        service.handle(request)
    assert service.handle({"action": "list"})["memories"] == []


def test_button_change_without_new_heading_cannot_prove_completion(tmp_path, setup_adapter, monkeypatch):
    service, request, _ = _record(tmp_path, setup_adapter, monkeypatch, stale_heading=True)
    with pytest.raises(ValueError, match="heading_unchanged"):
        service.handle(request)
    assert service.handle({"action": "list"})["memories"] == []


@pytest.mark.parametrize("damage", ["wrong_order", "missing_event"])
def test_live_recording_rejects_reordered_or_incomplete_catalog(recording, damage):
    service, request, directory = recording
    state = read_json_snapshot(directory / "state.json")
    # Make both state lists and the observer agree. The original on-disk
    # receipts still prove the actual order and the existence of the prefix.
    order = [0, 2, 1] if damage == "wrong_order" else [1, 2]
    for key in ("events", "receipts"):
        state[key] = [state[key][i] for i in order]
    write_json_snapshot(directory / "state.json", state)
    events = request["events"]
    frames = [dict(events[1 + 2*i + side], step=step)
              for step, i in enumerate(order, 1) for side in (0, 1)]
    request["events"] = events[:1] + frames + events[7:]
    if damage == "wrong_order":
        answer = request["events"][-2]
        answer["delta"] = answer["delta"].replace("Analyze then By region", "By region then Analyze")
    with pytest.raises(ValueError):
        service.handle(request)
    assert service.handle({"action": "list"})["memories"] == []

_MULTI = [("Batch", "March", "Other"), ("Main", "Sort", "Find"),
          ("Sorting", "Low first", "High first"), ("Sorted", "Filter", "View"),
          ("Filtering", "Open only", "Closed"), ("Filtered", "Analyze", "View"),
          ("Analysis", "Charts", "Group totals"), ("Charts", "Back", "Line"),
          ("Analysis", "Charts", "Group totals"), ("Group", "By region", "Date"),
          ("Summary", "Print", "Back")]


def _multi(tmp_path, setup_adapter, monkeypatch):
    return _record(tmp_path, setup_adapter, monkeypatch, screens=_MULTI,
                   body=(0, 1, 1, 2, 2, 1, 1, 1, 1, 1, 2),
                   columns=[1, 1, 2, 1, 1, 1, 1, 1, 2, 1], local=True)


def _turn(rows, answer):
    frames = [{"type": kind, "current": "watch", "step": n, "sha": row[side]["sha256"]}
              for n, row in enumerate(rows, 1) for kind, side in (("pointer", "before"), ("result", "after"))]
    return [{"type": "session.started"}, *frames, {"type": "speak", "current": "extract"},
            {"type": "spoke", "current": "extract"},
            {"type": "session.output_transcript.delta", "current": "extract", "delta": answer},
            {"type": "session.closed"}]


def test_ten_clicks_keep_seven_original_steps_and_both_methods_reuse_the_same_revisions(
        tmp_path, setup_adapter, monkeypatch):
    service, request, directory = _multi(tmp_path, setup_adapter, monkeypatch)
    rows = read_json_snapshot(directory / "state.json")["events"]
    ids = [r["event_id"] for r in rows]
    result = service.handle(request)
    functions = result["functions"]
    assert [f["labels"] for f in functions] == [
        ["Sort", "High first"], ["Filter", "Open only"], ["Analyze", "Group totals", "By region"]]
    assert [f["step_source_ids"] for f in functions] == [ids[1:3], ids[3:5], [ids[5], *ids[8:]]]
    assert result["preparation_ids"] == ids[:1] and result["correction_ids"] == ids[6:8]
    for item in functions:
        assert item["status"] == "saved_for_trial"
        binding = {k: item[k] for k in ("memory_id", "revision_sha256")}
        plan = service.handle({"action": "compile", **binding, "mode": "trial", "inputs": {},
                               "prepared_context": {"task_summary": "July"}})["plan"]
        assert [s["verification"]["image_check"]["reference_sha256"] for s in plan["steps"]] == [
            rows[ids.index(rid)]["after"]["sha256"] for rid in item["step_source_ids"]]
    events = _turn(rows, "Function 2 then 3. Function 4 then 5. Function 6 then 9 then 10. Skip 1 and 7 and 8.")
    live = {**request, "action": "learn_live", "events": events}
    with pytest.raises(ValueError, match="live_assistance_disabled"):
        service.handle(live)
    set_live_assistance_enabled(service.library_root, True)
    assert service.handle(live) == service.handle(request) == result
    assert len(service.handle({"action": "list"})["memories"]) == 3
    set_live_assistance_enabled(service.library_root, False)
    new_agent = FunctionMemoryService(SimpleNamespace(session=None, data_root=service.data_root))
    cards = new_agent.handle({"action": "discover"})["cards"]
    assert {(c["memory_id"], c["revision_sha256"]) for c in cards} == {
        (f["memory_id"], f["revision_sha256"]) for f in functions}
    assert all(c["recommended_mode"] == "trial" and not c["eligibility"]["reuse"] for c in cards)
    assert read_json_snapshot(directory / "state.json")["events"] == rows


def test_separate_selection_needs_opt_in_and_bound_prepare_not_an_arbitrary_skip(
        tmp_path, setup_adapter, monkeypatch):
    service, request, directory = _record(tmp_path, setup_adapter, monkeypatch, local=True,
        screens=[*_MULTI[:3], ("Batch", "July", "Other"), *_MULTI[3:6]], body=(0, 1, 1, 2, 1, 1, 2))
    rows = read_json_snapshot(directory / "state.json")["events"]
    with pytest.raises(ValueError, match="menu_preparation_ambiguous"):
        service.handle(request)
    set_live_assistance_enabled(service.library_root, True)
    wait = service.handle(request)
    assert wait["status"] == "live_assistance_required" and not wait["input_executed"]
    assert wait["recording_id"] == "menu" and len(wait["frames"]) == 6
    assert all(set(x) == {"id", "n", "before_sha256", "after_sha256"} for x in wait["frames"])
    live = {**request, "action": "learn_live"}
    answer = "Function 2 then 3. Function 5 then 6. Skip 1. Prepare 4."
    with pytest.raises(ValueError, match="invalid_answer"):
        service.handle({**live, "events": _turn(rows, answer.replace("1. Prepare", "1 and"))})
    damaged = _turn(rows, answer)
    damaged[7]["sha"] = "1" * 64
    with pytest.raises(ValueError, match="frame_mismatch"):
        service.handle({**live, "events": damaged})
    assert not service.handle({"action": "list"})["memories"]
    result = service.handle({**live, "events": _turn(rows, answer)})
    assert result["preparation_ids"] == [rows[i]["event_id"] for i in (0, 3)]
    assert [f["labels"] for f in result["functions"]] == [["Sort", "Low first"], ["Filter", "Open only"]]


@pytest.mark.parametrize(("later", "column"), [
    (("Batch", "July", "Delete"), 2),
    (("Batch", "July", "Cancel"), 1),
])
def test_same_heading_does_not_justify_a_different_control_or_toolbar(
        tmp_path, setup_adapter, monkeypatch, later, column):
    service, request, directory = _record(tmp_path, setup_adapter, monkeypatch, local=True,
        screens=[("Batch", "March", "Delete"), *_MULTI[1:3], later, *_MULTI[3:6]],
        body=(0, 1, 1, 2, 1, 1, 2), columns=[1, 1, 1, column, 1, 1])
    rows = read_json_snapshot(directory / "state.json")["events"]
    set_live_assistance_enabled(service.library_root, True)
    answer = _turn(rows, "Function 2 then 3. Function 5 then 6. Skip 1. Prepare 4.")
    for attempt in (request, {**request, "action": "learn_live", "events": answer}):
        with pytest.raises(ValueError, match="menu_uncertain"):
            service.handle(attempt)
    assert not service.handle({"action": "list"})["memories"]


def test_revocation_during_import_keeps_catalog_empty(recording, monkeypatch):
    service, request, _ = recording
    save = service.catalog.save_menus

    def revoke(*args, **kwargs):
        set_live_assistance_enabled(service.library_root, False)
        return save(*args, **kwargs)

    monkeypatch.setattr(service.catalog, "save_menus", revoke)
    with pytest.raises(ValueError, match="live_assistance_disabled"):
        service.handle(request)
    assert not service.handle({"action": "list"})["memories"]


def test_partially_written_multi_menu_is_rolled_back_and_retryable(tmp_path, setup_adapter, monkeypatch):
    service, request, _ = _multi(tmp_path, setup_adapter, monkeypatch)
    write = service.catalog._write_state
    writes = []

    def interrupt(state):
        write(state)
        writes.append(state["memory_id"])
        if len(writes) == 2:
            raise OSError("interrupted save")

    with monkeypatch.context() as context:
        context.setattr(service.catalog, "_write_state", interrupt)
        with pytest.raises(OSError, match="interrupted save"):
            service.handle(request)
    assert len(writes) == 2 and not service.handle({"action": "list"})["memories"]
    assert not list(service.catalog.root.glob("*/revisions/*.json"))
    assert len(service.handle(request)["functions"]) == 3


@pytest.mark.parametrize("again", ["Open only", "Open any", None])
def test_low_score_rounded_button_requires_two_agreeing_rereads(monkeypatch, again):
    import numpy as np
    from app.function_memory.live_learning import _caption

    def scan(image):
        pad = (image.width - 112) // 2
        text = {0: "Open c", 8: "Open only", 12: again}[pad]
        return [(text, .86 if pad == 0 else .99, (8+pad, 12+pad, 62, 16))] if text else []

    monkeypatch.setattr("app.learning_memory.button_text._scan_ocr", scan)
    args = np.zeros((40, 112, 3), dtype=np.uint8), [0, 0, 112, 40]
    if again == "Open only":
        assert _caption(*args) == again
    else:
        with pytest.raises(ValueError, match="live_label_uncertain"):
            _caption(*args)


def _runtime_menu(tmp_path, setup_adapter, monkeypatch):
    service, _, directory = _record(tmp_path, setup_adapter, monkeypatch, local=True)
    session = service.session.session
    (session / "commands").mkdir()
    (session / "responses").mkdir()
    ids = ["teaching-a", "teaching-b", "teaching-c"]
    rows = read_json_snapshot(directory / "state.json")["events"]
    for rid, row, label in zip(ids, rows, ("April", "Analyze", "By region")):
        command = {"kind": "step", "operation": "execute_recognition_plan",
                   "request": {"goal": f"Click {label} for April orders", "click_kind": "single"}}
        frames = {side: {"capture_id": rid + side, "image_path": row[side]["image_path"],
                  "sha256": row[side]["sha256"], "window_size": {"width": 430, "height": 200},
                  "window_identity": {"handle": 11, "process_id": 22, "process_create_time": 33.0},
                  "window_rect": [100, 200, 530, 400], "application": {"executable_name": "Records.exe"}}
                  for side in ("before", "after")}
        point = {"x": 204, "y": 52}
        result = {"contract_version": "local_direct_step_v1", "phase": "returned", "action_executed": True,
            "capture": frames["before"], "observation": {"status": "captured", "capture": frames["after"]},
            "operation": command["operation"], "request": command["request"], "local_input_scope_closed": True,
            "automatic_retry_allowed": False, "response": {"success": True, "data": {"result": {
                "execution_path": {"action_executed": True}, "selected_click_point": point,
                "selected_click_point_coordinate_space": "capture_image_pixels",
                "click_result": {"clicked": True, "window_handle": 11, "window_point": point}}}}}
        receipt = {"status": "returned", "command": command, "result": result, "observation": frames["after"]}
        write_json_snapshot(session / "commands" / (rid + ".json"), command)
        write_json_snapshot(session / "responses" / (rid + ".json"), receipt)
    request = {"action": "learn_actions", "execution_request_ids": ids}
    return service, request, rows


def test_runtime_actions_and_recorded_gestures_share_the_menu_path(tmp_path, setup_adapter, monkeypatch):
    service, request, rows = _runtime_menu(tmp_path, setup_adapter, monkeypatch)
    session = service.session.session
    ids = request["execution_request_ids"]
    command = read_json_snapshot(session / "commands" / (ids[-1] + ".json"))
    with pytest.raises(ValueError):
        service.handle({**request, "execution_request_ids": ids[::-1]})
    assert not service.handle({"action": "list"})["memories"]
    saved = service.handle(request)
    assert saved["labels"] == ["Analyze", "By region"]
    assert saved["step_source_ids"] == ids[1:] and saved["preparation_ids"] == ids[:1]
    assert not saved["input_executed"]
    card, = service.handle({"action": "discover"})["cards"]
    assert "April" not in str(card) and card["recommended_mode"] == "trial"
    assert [s["goal"] for s in card["steps"]] == ["Click Analyze", "Click By region"]
    plan = service.handle({"action": "compile", "mode": "trial", "memory_id": saved["memory_id"],
        "revision_sha256": saved["revision_sha256"], "inputs": {}, "prepared_context": {"task_summary": "May"}})
    assert "April" not in str(plan["plan"])
    assert "April" in read_json_snapshot(session / "commands" / (ids[-1] + ".json"))["request"]["goal"]
    set_live_assistance_enabled(service.library_root, True)
    events = _turn(rows, "Function 2 then 3. Skip 1.")
    assert service.handle({**request, "action": "learn_live", "events": events}) == saved
    command["request"]["goal"] = "Changed"
    write_json_snapshot(session / "commands" / (ids[-1] + ".json"), command)
    with pytest.raises(ValueError, match="command_changed"):
        service.handle(request)


@pytest.mark.parametrize("fragment", ["only", "all"])
def test_padding_cannot_replace_a_confident_part_of_the_original_caption(monkeypatch, fragment):
    import numpy as np
    from app.function_memory.live_learning import _caption

    def scan(image):
        pad = (image.width - 112) // 2
        if pad:
            return [("Open only", .99, (10+pad, 12+pad, 85, 18))]
        return [("Open c", .86, (14, 12, 54, 17)), (fragment, .99, (58, 14, 38, 16))]

    monkeypatch.setattr("app.learning_memory.button_text._scan_ocr", scan)
    args = np.zeros((40, 112, 3), dtype=np.uint8), [0, 0, 112, 40]
    if fragment == "only":
        assert _caption(*args) == "Open only"
    else:
        with pytest.raises(ValueError, match="live_label_uncertain"):
            _caption(*args)


def test_an_existing_disabled_revision_stays_disabled_during_multi_menu_retry(
        tmp_path, setup_adapter, monkeypatch):
    service, request, _ = _multi(tmp_path, setup_adapter, monkeypatch)
    result = service.handle(request)
    second = result["functions"][1]
    service.handle({"action": "disable", "memory_id": second["memory_id"],
                    "revision_sha256": second["revision_sha256"]})
    catalog = service.handle({"action": "list"})
    with pytest.raises(ValueError, match="automatic_revision_changed"):
        service.handle(request)
    assert service.handle({"action": "list"}) == catalog
    assert len(service.handle({"action": "discover"})["cards"]) == 2


def test_grouped_clicks_leave_only_the_menu_and_do_not_resurface(tmp_path, setup_adapter, monkeypatch):
    from app.function_memory.automatic_step import settle_automatic_step

    service, request, _ = _runtime_menu(tmp_path, setup_adapter, monkeypatch)
    session = service.session.session
    ids = request["execution_request_ids"]
    files = [session / "responses" / (rid + ".json") for rid in ids]
    originals = [p.read_bytes() for p in files]
    monkeypatch.setattr("app.function_memory.automatic.suggest_runtime_click",
        lambda *args, **kwargs: {"status": "suggested", "boxes": {
            "target_bbox": [148, 32, 112, 40], "anchor_bbox": [20, 32, 112, 40], "after_bbox": [20, 32, 112, 40]}})
    def settle(rid):
        return settle_automatic_step(session, service.library_root, rid)

    actions = [settle(rid) for rid in ids]
    assert [a["status"] for a in actions] == ["learned"] * 3, actions
    assert len(service.catalog.list()) == 3
    saved = service.handle(request)
    assert service.handle(request) == saved
    for rid, action in zip(ids, actions):
        assert settle(rid) == {"status": "excluded", "saved": False, "reason": "function_memory_menu_member"}
        with pytest.raises(ValueError, match="function_memory_not_found"):
            service.catalog.get(action["memory_id"])
    assert [p.read_bytes() for p in files] == originals

    def next_click(rid, x):
        receipt = read_json_snapshot(files[0])
        command = receipt["command"]
        command["request"]["goal"] = "Select another batch"
        receipt["result"]["request"] = command["request"]
        data = receipt["result"]["response"]["data"]["result"]
        data["selected_click_point"]["x"] = data["click_result"]["window_point"]["x"] = x
        write_json_snapshot(session / "commands" / (rid + ".json"), command)
        write_json_snapshot(session / "responses" / (rid + ".json"), receipt)
        return settle(rid)

    assert next_click("new-month", 204)["reason"] == "function_memory_variable_preparation"
    card, = service.handle({"action": "discover"})["cards"]
    assert card["memory_id"] == saved["memory_id"]
    groups, unavailable = service.catalog.browse_revisions()
    assert len(groups) == 1 and not unavailable and len(service.catalog.list()) == 1
    other = next_click("other-control", 332)
    assert other["status"] == "learned"

    # Same proven UI, new receipt IDs. Do not replace the first revision with a copy.
    repeated = ["second-" + rid for rid in ids]
    for old, new in zip(ids, repeated):
        for folder in ("commands", "responses"):
            path = session / folder
            (path / (new + ".json")).write_bytes((path / (old + ".json")).read_bytes())
        if old != ids[0]:
            assert settle(new)["status"] == "learned"
    again = service.handle({**request, "execution_request_ids": repeated})
    assert again["revision_sha256"] == saved["revision_sha256"]
    assert again["step_source_ids"] == repeated[1:]
    assert {c["memory_id"] for c in service.catalog.list()} == {saved["memory_id"], other["memory_id"]}


def test_picker_fingerprint_tolerates_translated_corners_but_not_different_controls():
    import numpy as np
    from app.function_memory.menu_sources import selection_slot

    row = [(16, 103, 102, 50), (126, 103, 111, 50), (244, 103, 111, 50)]
    image = np.zeros((220, 500, 3), dtype=np.uint8)
    for x, y, w, h in row:
        image[y:y+h, x:x+w] = (32, 59, 84) if x == 16 else (19, 92, 170)
    original = selection_slot(image, row, row[1])
    moved = np.roll(image, (64, 91), axis=(0, 1))
    shifted = [(x+91, y+64, w, h) for x, y, w, h in row]
    moved[187:197, 239:290] = 255  # New batch value
    for x, y, w, h in shifted:
        moved[y+1, x+2, 0] += 1
        moved[y+h-4, x+w-1, 1] += 1
    assert selection_slot(moved, shifted, shifted[1]) == original
    assert selection_slot(moved, shifted, shifted[2]) != original
    for x, y, w, h in (shifted[0], shifted[2]):
        different = moved.copy()
        different[y+20, x+24] = 255
        assert selection_slot(different, shifted, shifted[1]) != original


def test_new_batch_settlement_rechecks_preparation_if_menu_published_mid_analysis(
        tmp_path, setup_adapter, monkeypatch):
    from app.function_memory.automatic_step import settle_automatic_step

    service, request, _ = _runtime_menu(tmp_path, setup_adapter, monkeypatch)
    session = service.session.session
    original = request["execution_request_ids"][0]
    rid = "next-batch"
    for folder in ("commands", "responses"):
        path = session / folder
        (path / (rid + ".json")).write_bytes((path / (original + ".json")).read_bytes())

    def import_before_publish(*args, **kwargs):
        assert not service.catalog.list()
        assert service.handle(request)["status"] == "saved_for_trial"
        return {"status": "suggested", "boxes": {
            "target_bbox": [148, 32, 112, 40], "anchor_bbox": [20, 32, 112, 40], "after_bbox": [20, 32, 112, 40]}}

    monkeypatch.setattr("app.function_memory.automatic.suggest_runtime_click", import_before_publish)
    outcome = settle_automatic_step(session, service.library_root, rid)
    assert outcome == {"status": "excluded", "saved": False, "reason": "function_memory_variable_preparation"}
    entry, = service.catalog.list()
    assert entry["definition"]["title"] == "Analyze → By region"
