from io import BytesIO

from PIL import Image, ImageDraw
import pytest

from app.learning_memory import button_text


def png(size, *, fill="white", mark=True):
    image = Image.new("RGB", size, fill)
    if mark:
        ImageDraw.Draw(image).rectangle((5, 5, 10, 12), fill="black")
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


@pytest.fixture(autouse=True)
def clear_ocr_cache():
    button_text._read_rows.cache_clear()
    button_text._cached_tile.cache_clear()
    yield
    button_text._read_rows.cache_clear()
    button_text._cached_tile.cache_clear()


def test_exact_tile_reuses_inference_across_distinct_rows_only(monkeypatch):
    calls = []
    rows = (("File", .99, (7, 5, 30, 14)), ("Edit", .99, (15, 27, 31, 14)))

    def infer(image):
        calls.append(image.size)
        return rows

    monkeypatch.setattr(button_text, "_infer_tile", infer)
    source = png((100, 60), mark=False)
    assert button_text._read_rows(source, (9, 15)) == rows[:1]
    assert button_text._read_rows(source, (30, 38)) == rows[1:]
    assert calls == [(100, 60)]
    # Same RGB bytes with a different shape, or a change of just one pixel,
    # requires its own inference.
    image = Image.new("RGB", (60, 100), "white")
    button_text._scan_tile(image)
    image.putpixel((59, 99), (255, 255, 254))
    button_text._scan_tile(image)
    assert calls == [(100, 60), (60, 100), (60, 100)]


def test_identical_tiles_at_different_offsets_still_block_duplicate_labels(monkeypatch):
    calls = []

    def infer(image):
        calls.append(image.size)
        box = (8, 10, 26, 15) if image.width == 48 else (210, 20, 40, 15)
        return (("Filter", .99, box),)

    monkeypatch.setattr(button_text, "_infer_tile", infer)
    band = Image.new("RGB", (1104, 60), "white")
    for x in (210, 714):
        ImageDraw.Draw(band).rectangle((x, 20, x + 40, 35), fill="black")
    output = BytesIO()
    band.save(output, format="PNG")
    result = button_text.match_button_text(png((48, 38)), output.getvalue())
    assert result["status"] == "ambiguous"
    assert "current_label_bbox" not in result
    assert calls == [(48, 38), (600, 60)]


def test_tile_cache_never_retains_backend_failure_or_oversized_pixels(monkeypatch):
    calls = []

    def infer(image):
        calls.append(image.size)
        if len(calls) == 1:
            raise RuntimeError("unavailable")
        return ()

    monkeypatch.setattr(button_text, "_infer_tile", infer)
    small = Image.new("RGB", (80, 40))
    with pytest.raises(RuntimeError):
        button_text._scan_tile(small)
    assert button_text._scan_tile(small) == ()
    large = Image.new("RGB", (600, 145))
    button_text._scan_tile(large)
    button_text._scan_tile(large)
    assert calls == [(80, 40), (80, 40), (600, 145), (600, 145)]


def setup_rows(monkeypatch, original=None, current=None):
    recorded = png((48, 38))
    band = png((200, 60))
    original = [("数据", .99, (8, 10, 26, 15))] if original is None else original
    current = [("数据", .995, (80, 20, 26, 15))] if current is None else current
    monkeypatch.setattr(button_text, "_scan_ocr", lambda im:
        tuple(original if im.size == (48, 38) else current))
    return recorded, band


def test_exact_chinese_label_returns_two_local_label_boxes(monkeypatch):
    result = button_text.match_button_text(*setup_rows(monkeypatch))
    assert result["status"] == "matched"
    assert result["label"] == "数据"
    assert result["recorded_label_bbox"] == [8, 10, 26, 15]
    assert result["current_label_bbox"] == [80, 20, 26, 15]
    assert result["confidence"] == .99
    assert result["local_ocr_used"] is True
    assert result["recorded_text_status"] == "present"
    assert result["timing_ms"] >= 0


def test_label_normalization_keeps_punctuation_and_word_boundaries(monkeypatch):
    images = setup_rows(monkeypatch,
        original=[("Ｓａｖｅ  As", .99, (4, 8, 40, 18))],
        current=[("save as", .99, (40, 8, 40, 18))])
    assert button_text.match_button_text(*images)["status"] == "matched"
    button_text._read_rows.cache_clear()
    setup_rows(monkeypatch,
        original=[("Save As", .99, (4, 8, 40, 18))],
        current=[("SaveAs", .99, (40, 8, 40, 18))])
    assert button_text.match_button_text(*images)["status"] == "not_matched"


@pytest.mark.parametrize("second_score", [.99, .6])
def test_two_distinct_same_labels_are_ambiguous_even_if_one_is_uncertain(monkeypatch, second_score):
    images = setup_rows(monkeypatch, current=[
        ("数据", .99, (20, 20, 26, 15)), ("数据", second_score, (100, 20, 26, 15))])
    result = button_text.match_button_text(*images)
    assert result["status"] == "ambiguous"
    assert "current_label_bbox" not in result


@pytest.mark.parametrize("original,current,reason", [
    ([("数据", .8, (8, 10, 26, 15))], None, "recorded_label_uncertain"),
    (None, [("数据", .8, (80, 20, 26, 15))], "current_label_uncertain"),
    ([("数据", .99, (-1, 10, 26, 15))], None, "recorded_label_incomplete"),
    (None, [("数据", .99, (180, 20, 26, 15))], "current_label_incomplete"),
    ([("数据", .99, (8, 10, 26, 15)), ("保存", .99, (8, 25, 26, 12))], None,
     "multiple_recorded_labels"),
    (None, [("数据分析", .99, (80, 20, 80, 15))], "current_label_not_found"),
    (None, [], "current_label_not_found"),
    ([], None, "recorded_label_unreadable"),
])
def test_uncertain_incomplete_extra_and_substring_labels_do_not_match(monkeypatch, original, current, reason):
    result = button_text.match_button_text(*setup_rows(monkeypatch, original, current))
    assert result["status"] != "matched"
    assert result["reason"] == reason


@pytest.mark.parametrize("text", ["▼", "🔍", "A", "AZ", "ZA", "A/Z", "123", "�"])
def test_icon_artwork_and_unreadable_tokens_do_not_supply_a_label(monkeypatch, text):
    result = button_text.match_button_text(*setup_rows(monkeypatch,
        original=[(text, .999, (8, 10, 20, 15))]))
    assert result["reason"] == "recorded_label_unreadable"


def test_ribbon_letter_artwork_does_not_obscure_complete_chinese_label(monkeypatch):
    images = setup_rows(monkeypatch, original=[("ZA", .999, (4, 3, 10, 8)),
        ("AZ", .999, (20, 3, 10, 8)), ("排序", .999, (8, 20, 26, 15))],
        current=[("排序", .999, (80, 20, 26, 15))])
    assert button_text.match_button_text(*images)["status"] == "matched"


@pytest.mark.parametrize("recorded", [b"bad png", png((48, 38), mark=False)])
def test_invalid_and_flat_images_never_start_ocr(monkeypatch, recorded):
    monkeypatch.setattr(button_text, "_scan_ocr", lambda _: pytest.fail("must reject before OCR"))
    result = button_text.match_button_text(recorded, png((200, 60)))
    assert result["status"] == "not_matched"
    assert result["local_ocr_used"] is False
    assert result["recorded_text_status"] == "unknown"


def test_backend_failure_is_unavailable(monkeypatch):
    images = setup_rows(monkeypatch)
    def failed(_):
        raise RuntimeError("missing local model")
    monkeypatch.setattr(button_text, "_scan_ocr", failed)
    result = button_text.match_button_text(*images)
    assert result["status"] == "unavailable"
    assert result["local_ocr_used"] is False
    assert result["recorded_text_status"] == "unknown"
    assert "current_label_bbox" not in result


def test_cached_reading_is_bounded_and_bound_to_exact_png_bytes(monkeypatch):
    calls = []
    images = setup_rows(monkeypatch)
    def scan(image):
        calls.append(image.size)
        return (("数据", .99, (8, 10, 26, 15)),)
    monkeypatch.setattr(button_text, "_scan_ocr", scan)
    for _ in range(2):
        assert button_text.match_button_text(*images)["status"] == "matched"
    assert calls == [(48, 38), (200, 60)]
    changed = png((200, 60), fill="gray")
    assert button_text.match_button_text(images[0], changed)["status"] == "matched"
    assert len(calls) == 3
    assert button_text._read_rows.cache_info().maxsize == 24


@pytest.mark.parametrize("label", ["OK", "No"])
def test_common_short_buttons_are_text_labels(monkeypatch, label):
    images = setup_rows(monkeypatch, original=[(label, .999, (8, 10, 26, 15))],
        current=[(label.lower(), .999, (80, 20, 26, 15))])
    assert button_text.match_button_text(*images)["status"] == "matched"


def test_unreadable_original_does_not_scan_current_band(monkeypatch):
    calls = []
    def scan(image):
        calls.append(image.size)
        return ()
    monkeypatch.setattr(button_text, "_scan_ocr", scan)
    result = button_text.match_button_text(png((48, 38)), png((200, 60)))
    assert result["status"] == "not_matched"
    assert result["local_ocr_used"] is True
    assert result["recorded_text_status"] == "absent"
    assert calls == [(48, 38)]


def test_dedicated_backend_is_serialized_and_called_without_mutating_kwargs(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from types import SimpleNamespace
    import time
    active = 0
    peak = 0
    def engine(pixels):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        time.sleep(.01)
        active -= 1
        return None
    service = SimpleNamespace(_get_rapidocr_engine=lambda: engine, _parse_matches=lambda raw: [])
    monkeypatch.setattr(button_text, "_local_service", lambda: service)
    with ThreadPoolExecutor(max_workers=2) as pool:
        outputs = list(pool.map(button_text._scan_ocr, [Image.new("RGB", (48, 38))] * 2))
    assert outputs == [(), ()]
    assert peak == 1


def test_wide_band_tiles_deduplicate_only_overlapping_observations(monkeypatch):
    calls = []
    def scan(tile):
        offset = tile.getpixel((0, 0))[0]
        calls.append(offset)
        if offset == 0:
            return (("保存", .99, (180, 20, 40, 15)), ("保存", .99, (400, 20, 40, 15)))
        return (("保存", .98, (30, 20, 40, 15)), ("保存", .98, (250, 20, 40, 15)))
    image = Image.new("RGB", (750, 60), "white")
    image.putpixel((0, 0), (0, 0, 0))
    image.putpixel((150, 0), (150, 0, 0))
    monkeypatch.setattr(button_text, "_scan_tile", scan)
    rows = button_text._scan_ocr(image)
    assert calls == [0, 150]
    assert len(rows) == 2
    assert [row[2][0] for row in rows] == [180, 400]


def test_internal_tile_edge_clipping_cannot_supply_label(monkeypatch):
    monkeypatch.setattr(button_text, "_scan_tile", lambda im: (("保存", .999, (0, 20, 40, 15)),))
    rows = button_text._scan_ocr(Image.new("RGB", (750, 60)))
    assert len(rows) == 1  # Only the actual image edge, never the internal seam.


def test_conflicting_overlapping_label_segmentation_stays_ambiguous(monkeypatch):
    images = setup_rows(monkeypatch, original=[("保存", .999, (8, 10, 26, 15))],
        current=[("保存", .999, (80, 20, 26, 15)), ("保存文件", .999, (80, 20, 55, 15))])
    result = button_text.match_button_text(*images)
    assert result["status"] == "ambiguous"
    assert result["reason"] == "conflicting_current_labels"


@pytest.mark.parametrize("row", [
    ("AZ", .99, (8, 10, 20, 15)),
    ("保存", .6, (8, 10, 26, 15)),
    ("保存", .99, (-2, 10, 26, 15)),
])
def test_detected_unusable_source_text_is_present_not_absent(monkeypatch, row):
    result = button_text.match_button_text(*setup_rows(monkeypatch, original=[row]))
    assert result["recorded_text_status"] == "present"
    assert result["status"] != "matched"


def offset_image():
    """Encode tile origins for deterministic replay of observed OCR geometry."""
    image = Image.new("RGB", (1490, 60), "white")
    for x in range(image.width):
        image.putpixel((x, 0), (x % 256, x // 256, 0))
    output = BytesIO()
    image.save(output, format="PNG")
    return image, output.getvalue()


def replay_seam(monkeypatch, *, duplicate=True, recover=True, long=False):
    label = "Apply Advanced Filter"
    calls = []
    def scan(tile):
        if tile.width != 600:
            return ((label, .999, (7, 17, 157, 22)),)
        red, green, _ = tile.getpixel((0, 0))
        offset = red + 256 * green
        calls.append(offset)
        if offset == 0:
            return (("Apply Advanced F", .977, (478.67, 17.33, 123.67, 21.33)),)
        if offset == 504:
            return (("oly Advanced Filter", .984,
                (-1.33, 18, 590 if long else 129.33, 19)),)
        if offset == 890:
            return ((label, .981, (109.33, 18, 153.33, 19.67)),) if duplicate else ()
        if recover:
            return ((label, .997, (479.33-offset, 18, 153, 20)),)
        return ()
    monkeypatch.setattr(button_text, "_scan_tile", scan)
    return png((180, 50)), offset_image()[1], calls


@pytest.mark.parametrize("duplicate,expected", [(False, "matched"), (True, "ambiguous")])
def test_replay_real_seam_fragments_recovers_single_label_and_preserves_duplicate(monkeypatch, duplicate, expected):
    original, current, calls = replay_seam(monkeypatch, duplicate=duplicate)
    result = button_text.match_button_text(original, current)
    assert result["status"] == expected
    assert any(offset not in {0, 504, 890} for offset in calls)
    if duplicate:
        assert result["reason"] == "duplicate_current_labels"
    else:
        assert 478 <= result["current_label_bbox"][0] <= 481


@pytest.mark.parametrize("long", [False, True])
def test_unresolved_or_extremely_long_seam_cannot_leave_other_occurrence_unique(monkeypatch, long):
    original, current, _ = replay_seam(monkeypatch, recover=False, long=long)
    result = button_text.match_button_text(original, current)
    assert result["status"] == "ambiguous"
    assert result["reason"] == "current_text_coverage_incomplete"
    assert result["recorded_text_status"] == "present"
    assert "current_label_bbox" not in result


def test_too_wide_source_label_refuses_before_reading_current(monkeypatch):
    calls = []
    def scan(image):
        calls.append(image.size)
        return (("A very long button label", .999, (4, 10, 580, 20)),)
    monkeypatch.setattr(button_text, "_scan_ocr", scan)
    result = button_text.match_button_text(png((590, 50)), png((1490, 60)))
    assert result["status"] == "not_matched"
    assert result["reason"] == "recorded_label_too_wide"
    assert result["recorded_text_status"] == "present"
    assert calls == [(590, 50)]


def test_incomplete_coverage_is_cached_and_keeps_raw_text_presence(monkeypatch):
    _, current, calls = replay_seam(monkeypatch, duplicate=False, recover=False)
    first = button_text._read_rows(current)
    count = len(calls)
    assert not first.coverage_complete
    assert first.text_present
    assert not first
    assert button_text._read_rows(current) is first
    assert len(calls) == count


@pytest.mark.parametrize("positions,expected", [((480,), "matched"), ((480, 1000), "ambiguous"), ((1000,), "matched")])
def test_real_local_ocr_seam_label_and_duplicate(positions, expected):
    from pathlib import Path
    from PIL import ImageFont
    pytest.importorskip("rapidocr_onnxruntime")
    font_path = Path("C:/Windows/Fonts/segoeui.ttf")
    if not font_path.is_file():
        pytest.skip("Offline raster regression requires installed Segoe UI font")
    font = ImageFont.truetype(str(font_path), 16)
    label = "Apply Advanced Filter"
    original = Image.new("RGB", (171, 50), "white")
    ImageDraw.Draw(original).text((10, 14), label, font=font, fill="black")
    current = Image.new("RGB", (1490, 60), "white")
    for x in positions:
        ImageDraw.Draw(current).text((x, 14), label, font=font, fill="black")
    def encode(image):
        output = BytesIO()
        image.save(output, format="PNG")
        return output.getvalue()
    result = button_text.match_button_text(encode(original), encode(current))
    assert result["status"] == expected
    assert result["recorded_text_status"] == "present"
    if expected == "matched":
        assert abs(result["current_label_bbox"][0] - positions[0]) <= 3
    else:
        assert result["reason"] == "duplicate_current_labels"


def test_bound_row_preserves_original_pixel_context_and_band_coordinates(monkeypatch):
    calls = []
    def scan(image, **kwargs):
        calls.append((image.size, kwargs))
        if image.width == 48:
            return (("数据", .99, (8, 20, 26, 14)),)
        return (("数据", .99, (80, 30, 26, 14)),)
    monkeypatch.setattr(button_text, "_scan_ocr", scan)
    result = button_text.match_button_text(png((48, 50)), png((200, 100)), recorded_to_current_y=10)
    assert result["status"] == "matched"
    assert result["current_scan_bbox"] == [0, 0, 200, 100]
    assert result["current_label_bbox"] == [80, 30, 26, 14]
    assert "current_retry_bbox" not in result
    assert calls == [((48, 50), {}), ((200, 100), {"row_center_range": (29, 45)})]


@pytest.mark.parametrize("fragment_y,complete", [(0, True), (10, False), (25, True)])
def test_only_bound_row_geometry_limits_fragment_coverage(monkeypatch, fragment_y, complete):
    # Use the same glyph in every case: eligibility depends on its physical row,
    # never on whether the OCR string looks like ordinary text or icon artwork.
    monkeypatch.setattr(button_text, "_scan_tile", lambda im:
        (("数据", .99, (200, 8, 26, 14)), ("~", .7, (590, fragment_y, 18, 6))))
    reading = button_text._scan_ocr(Image.new("RGB", (750, 32)), row_center_range=(7, 23))
    assert reading.coverage_complete is complete
    assert bool([row for row in reading if row[0] == "数据"])


@pytest.mark.parametrize("duplicate", [False, True])
def test_bound_row_still_searches_entire_x_for_same_label(monkeypatch, duplicate):
    def scan(image, **kwargs):
        if image.width == 48:
            return (("数据", .99, (8, 20, 26, 14)),)
        rows = [("数据", .99, (30, 30, 26, 14))]
        if duplicate:
            rows.append(("数据", .99, (1400, 30, 26, 14)))
        return tuple(rows)
    monkeypatch.setattr(button_text, "_scan_ocr", scan)
    result = button_text.match_button_text(png((48, 50)), png((1490, 100)), recorded_to_current_y=10)
    assert result["status"] == ("ambiguous" if duplicate else "matched")
    if duplicate:
        assert result["reason"] == "duplicate_current_labels"


def test_label_cut_by_current_band_is_rejected(monkeypatch):
    def scan(image, **kwargs):
        if image.width == 48:
            return (("数据", .99, (8, 20, 26, 14)),)
        return (("数据", .99, (30, 95, 26, 16)),)
    monkeypatch.setattr(button_text, "_scan_ocr", scan)
    result = button_text.match_button_text(png((48, 50)), png((200, 100)), recorded_to_current_y=10)
    assert result["status"] == "not_matched"
    assert result["reason"] == "current_label_incomplete"


@pytest.mark.parametrize("retry_kind,expected", [
    ("explained", "matched"), ("missing", "ambiguous"),
    ("duplicate", "ambiguous"), ("clipped", "ambiguous"),
])
def test_row_retry_must_explain_full_band_fragments_and_retain_prior_hits(monkeypatch, retry_kind, expected):
    calls = []
    def scan(image, **kwargs):
        calls.append(image.size)
        if image.width == 48:
            return (("数据", .99, (8, 20, 26, 14)),)
        if image.height == 100:
            return button_text._OCRRows((("数据", .99, (30, 30, 26, 14)),),
                coverage_complete=False,
                unresolved_fragments=(("保", .99, (100, 30, 12, 14)),))
        if retry_kind == "missing":
            return button_text._OCRRows(())
        if retry_kind == "clipped":
            return button_text._OCRRows((("保存", .99, (100, 20, 26, 18)),))
        rows = [("保存", .99, (100, 8, 26, 14))]
        if retry_kind == "duplicate":
            # The healthy original hit must remain when a second same-label
            # control appears only in the row reread.
            rows.append(("数据", .99, (160, 8, 26, 14)))
        return button_text._OCRRows(rows)
    monkeypatch.setattr(button_text, "_scan_ocr", scan)
    result = button_text.match_button_text(png((48, 50)), png((200, 100)), recorded_to_current_y=10)
    assert result["status"] == expected
    assert result["current_scan_bbox"] == [0, 0, 200, 100]
    assert result["current_retry_bbox"] == [0, 22, 200, 30]
    assert calls == [(48, 50), (200, 100), (200, 30)]
    if expected == "matched":
        assert result["current_label_bbox"] == [30, 30, 26, 14]
    elif retry_kind == "duplicate":
        assert result["reason"] == "duplicate_current_labels"
    else:
        assert result["reason"] == "current_text_coverage_incomplete"


@pytest.mark.parametrize("offset", [False, 1.5, "1"])
def test_row_offset_requires_integer_and_does_not_start_ocr(monkeypatch, offset):
    monkeypatch.setattr(button_text, "_scan_ocr", lambda _: pytest.fail("invalid row binding"))
    result = button_text.match_button_text(png((48, 50)), png((200, 100)), recorded_to_current_y=offset)
    assert result["status"] == "not_matched"
    assert result["reason"] == "invalid_row_offset"
    assert result["recorded_text_status"] == "unknown"


@pytest.mark.parametrize("other_y,expected", [(14, "ambiguous"), (65, "matched")])
def test_real_local_ocr_bound_row_retains_same_row_duplicate(other_y, expected):
    from pathlib import Path
    from PIL import ImageFont
    pytest.importorskip("rapidocr_onnxruntime")
    font_path = Path("C:/Windows/Fonts/segoeui.ttf")
    if not font_path.is_file():
        pytest.skip("Offline raster regression requires installed Segoe UI font")
    font = ImageFont.truetype(str(font_path), 16)
    label = "Apply Advanced Filter"
    original = Image.new("RGB", (171, 50), "white")
    ImageDraw.Draw(original).text((10, 14), label, font=font, fill="black")
    current = Image.new("RGB", (1490, 100), "white")
    draw = ImageDraw.Draw(current)
    draw.text((480, 14), label, font=font, fill="black")
    draw.text((1000, other_y), label, font=font, fill="black")
    def encode(image):
        output = BytesIO()
        image.save(output, format="PNG")
        return output.getvalue()
    result = button_text.match_button_text(encode(original), encode(current), recorded_to_current_y=0)
    assert result["status"] == expected
    if expected == "matched":
        assert 477 <= result["current_label_bbox"][0] <= 483
        assert 16 <= result["current_label_bbox"][1] <= 21
    else:
        assert result["reason"] == "duplicate_current_labels"
