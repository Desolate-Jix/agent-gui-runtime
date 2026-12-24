"""Conservative local label correspondence for a recorded button and a current band.

This produces label geometry only. The caller must bind both images and project the
recorded button geometry, and must retain all normal input authorization gates.
"""
from functools import lru_cache
from io import BytesIO
import math
from threading import Lock
from time import perf_counter
import unicodedata

from PIL import Image, ImageOps, UnidentifiedImageError


_MIN_SCORE = .95
_MAX_BYTES = 2 * 1024 * 1024
_MAX_PIXELS = 2 * 1024 * 1024
_SCALE = 3
_PADDING = 16
_TILE_WIDTH = 600
_TILE_OVERLAP = 96
_MAX_CACHED_TILE_PIXELS = _TILE_WIDTH * 144
_EDGE_MARGIN = 16
_MAX_ROW_SHIFT = 8
_OCR_LOCK = Lock()


class _OCRRows(tuple):
    """Rows plus coverage evidence, retaining the existing tuple interface."""

    def __new__(cls, rows, *, coverage_complete=True, text_present=None, unresolved_fragments=()):
        value = super().__new__(cls, rows)
        value.coverage_complete = coverage_complete
        value.text_present = (any(row[0].strip() for row in value)
            if text_present is None else text_present)
        value.unresolved_fragments = tuple(unresolved_fragments)
        return value


def _image(png):
    if not isinstance(png, bytes) or not png or len(png) > _MAX_BYTES:
        raise ValueError("invalid_png_bytes")
    with Image.open(BytesIO(png)) as source:
        if source.format != "PNG" or source.width * source.height > _MAX_PIXELS:
            raise ValueError("invalid_png_image")
        source.load()
        return source.convert("RGB")


def _normalize(text):
    # Keep punctuation and word boundaries: this is exact label matching, not a
    # substring, spelling correction, or semantic/fuzzy match.
    return " ".join(unicodedata.normalize("NFKC", text).split()).casefold()


def _is_label(text):
    normalized = _normalize(text)
    letters = [c for c in normalized if unicodedata.category(c).startswith("L")]
    if len(letters) < 2 or len(normalized) > 80:
        return False
    if any(unicodedata.category(c).startswith(("C", "S")) for c in normalized):
        return False
    # Tiny Latin tokens are frequently ribbon icon artwork (A/Z, AZ, ZA).
    # They cannot independently establish a text fallback target.
    if normalized.isascii() and len(letters) <= 2 and normalized not in {"ok", "no"}:
        return False
    return True


@lru_cache(maxsize=1)
def _local_service():
    from app.core.ocr_service import OCRService
    return OCRService()


def _scan_tile(image):
    # A menu anchor and its target often share the same pixels but have
    # different label baselines. Only reuse the raw local observations.
    if image.mode == "RGB" and image.width * image.height <= _MAX_CACHED_TILE_PIXELS:
        return _cached_tile(image.size, image.tobytes())
    return _infer_tile(image)


@lru_cache(maxsize=16)
def _cached_tile(size, pixels):
    # Bound retained pixel data to <4 MiB. Row filtering, translation, seam
    # coverage and uniqueness are still computed for the calling search.
    return _infer_tile(Image.frombytes("RGB", size, pixels))


def _infer_tile(image):
    import numpy as np

    # This installed backend loads the models bundled in rapidocr_onnxruntime.
    # Do not use scan_image/prepare, whose Paddle fallback may fetch models.
    prepared = ImageOps.expand(image.resize(
        (image.width * _SCALE, image.height * _SCALE), Image.Resampling.LANCZOS),
        border=_PADDING, fill=image.getpixel((0, 0)))
    # RapidOCR mutates detector preprocessing state even without kwargs. Keep a
    # lazy dedicated instance and serialize it, leaving other project OCR paths
    # and their configured thresholds untouched.
    with _OCR_LOCK:
        service = _local_service()
        engine = service._get_rapidocr_engine()
        raw = engine(np.asarray(prepared)[:, :, ::-1].copy())
        matches = service._parse_matches(raw)
    rows = []
    for match in matches:
        box = match.bbox
        rows.append((match.text, float(match.score),
            (float(box.x - _PADDING) / _SCALE,
             float(box.y - _PADDING) / _SCALE,
             float(box.width) / _SCALE, float(box.height) / _SCALE)))
    return tuple(rows)


def _overlap_fraction(first, second):
    ax, ay, aw, ah = first
    bx, by, bw, bh = second
    area = max(0, min(ax + aw, bx + bw) - max(ax, bx)) * max(
        0, min(ay + ah, by + bh) - max(ay, by))
    return area / min(aw * ah, bw * bh) if min(aw, ah, bw, bh) > 0 else 0


def _covered_by(fragment, rows, image_size):
    x, y, width, height = fragment[2]
    if min(width, height) <= 0:
        return False
    for row in rows:
        bx, by, bw, bh = row[2]
        intersection = max(0, min(x+width, bx+bw) - max(x, bx)) * max(
            0, min(y+height, by+bh) - max(y, by))
        if (_complete(row, image_size) and row[1] >= _MIN_SCORE
                and intersection >= .8 * width * height):
            return True
    return False


def _merge_observations(observations):
    merged = []
    for row, origin in observations:
        text, score, box = row
        duplicates = [index for index, (other, other_origin) in enumerate(merged)
            if other_origin != origin and _normalize(other[0]) == _normalize(text)
            and _overlap_fraction(other[2], box) >= .6]
        if duplicates:
            index = duplicates[0]
            if score > merged[index][0][1]:
                merged[index] = (row, origin)
        else:
            merged.append((row, origin))
    return tuple(row for row, _ in merged)


def _scan_ocr(image, *, row_center_range=None):
    def on_row(row):
        if row_center_range is None:
            return True
        _, y, _, height = row[2]
        return row_center_range[0] <= y + height/2 <= row_center_range[1]

    if image.width <= _TILE_WIDTH:
        return _OCRRows(row for row in _scan_tile(image) if on_row(row))
    # Wide bands otherwise shrink small adjacent labels into one OCR line.
    # Cover the whole band, including off-origin duplicate controls, and use
    # overlap to retain labels near an internal tile boundary.
    starts = sorted({min(x, image.width - _TILE_WIDTH)
        for x in range(0, image.width, _TILE_WIDTH - _TILE_OVERLAP)})
    full, fragments = [], []

    def scan(offset):
        tile = image.crop((offset, 0, offset + _TILE_WIDTH, image.height))
        for text, score, box in _scan_tile(tile):
            if not on_row((text, score, box)):
                continue
            x, y, width, height = box
            translated = (x + offset, y, width, height)
            row = (text, score, translated)
            if ((offset and x < _EDGE_MARGIN) or (offset + _TILE_WIDTH < image.width
                    and x + width > _TILE_WIDTH - _EDGE_MARGIN)):
                # Keep these as unresolved evidence. Dropping them could hide a
                # second same-label control split across both overlapping tiles.
                fragments.append(row)
            else:
                full.append((row, offset))

    def covered(fragment):
        return _covered_by(fragment, (row for row, _ in full), image.size)

    for offset in starts:
        scan(offset)
    # Overlapping fragments from the same seam form one observed span. Read a
    # fresh tile centred on that span, rather than guessing missing characters.
    pending = [row[2] for row in fragments if not covered(row)]
    groups = []
    for box in sorted(pending):
        x, y, width, height = box
        remaining = []
        for other in groups:
            if _overlap_fraction((x, y, width, height), other) > 0:
                bx, by, bw, bh = other
                right, bottom = max(x+width, bx+bw), max(y+height, by+bh)
                x, y = min(x, bx), min(y, by)
                width, height = right-x, bottom-y
            else:
                remaining.append(other)
        groups = [*remaining, (x, y, width, height)]
    scanned = set(starts)
    for x, _, width, _ in groups:
        # A label wider than one readable tile cannot establish complete search
        # coverage. Refuse uniqueness even if another full occurrence was found.
        if width + 2 * _EDGE_MARGIN > _TILE_WIDTH:
            continue
        offset = max(0, min(image.width-_TILE_WIDTH,
            round(x + width/2 - _TILE_WIDTH/2)))
        if offset not in scanned:
            scanned.add(offset)
            scan(offset)
    unresolved = tuple(row for row in fragments if not covered(row))
    return _OCRRows(_merge_observations(full), coverage_complete=not unresolved,
        unresolved_fragments=unresolved,
        text_present=any(row[0].strip() for row, _ in full) or any(row[0].strip() for row in fragments))


@lru_cache(maxsize=24)
def _read_rows(png, row_center_range=None):
    """Cache only exact image bytes, in memory, with no persistent OCR artifacts."""
    image = _image(png)
    if row_center_range is None:
        return _scan_ocr(image)
    return _scan_ocr(image, row_center_range=row_center_range)


def _complete(row, size):
    _, score, box = row
    x, y, width, height = box
    if (not all(math.isfinite(v) for v in (score, *box))
            or not 0 <= score <= 1 or min(width, height) <= 0):
        return False
    return x >= 0 and y >= 0 and x + width <= size[0] and y + height <= size[1]


def _public_box(row):
    x, y, width, height = row[2]
    left, top = math.floor(x), math.floor(y)
    return [left, top, math.ceil(x + width) - left, math.ceil(y + height) - top]


def _confirm_identical_control(current, box, match):
    """Re-read one byte-identical image hit after the whole row proved uniqueness."""
    x, y, w, h = box
    if not (0 <= x < x+w <= current.width and 0 <= y < y+h <= current.height):
        return None
    raw = BytesIO()
    current.crop((x, y, x+w, y+h)).save(raw, format="PNG")
    rows = _read_rows(raw.getvalue())
    if len(rows) != 1 or not getattr(rows, "coverage_complete", True):
        return None
    row = rows[0]
    if not _complete(row, (w, h)) or _normalize(row[0]) != _normalize(match[0]):
        return None
    left, top, width, height = row[2]
    translated = (row[0], row[1], (left+x, top+y, width, height))
    if not _covered_by(match, (translated,), current.size):
        return None
    return row[1]


def match_button_text(recorded_crop_png: bytes, current_band_png: bytes, *,
        recorded_to_current_y: int | None = None, exact_control_bbox=None) -> dict:
    """Return a unique exact label correspondence in each input's local pixels.

    ``matched`` includes ``recorded_label_bbox`` and ``current_label_bbox`` as
    [x, y, width, height]. Other statuses are ``not_matched``, ``ambiguous`` and
    ``unavailable``; none authorizes or executes an input action. Recorded crops
    should include a small margin from the bound original screenshot so clipped
    labels can be rejected rather than reconstructed from partial text.
    ``recorded_text_status`` is ``absent`` only after a successful empty source
    reading, ``present`` for any detected source text (even unusable text), and
    ``unknown`` when the source was not successfully read.
    When the caller binds a same-row search, ``recorded_to_current_y`` is the
    original crop's top minus the current band's top. Keep the original band's
    OCR context and limit label/coverage centres to that physical row, with the
    existing eight-pixel tolerance. Only incomplete coverage gets a cropped-row
    reread, which must explain the original fragments and retain its candidates.
    A unique visual match with identical control pixels can supply a tighter
    crop to confirm a low-confidence reading of the same label on that row.
    """
    started = perf_counter()
    local_ocr_used = False
    recorded_text_status = "unknown"
    current_scan_bbox = None
    current_retry_bbox = None

    def result(status, reason, **extra):
        return {"status": status, "reason": reason, "engine": "rapidocr_onnxruntime",
            "local_ocr_used": local_ocr_used,
            "recorded_text_status": recorded_text_status,
            **({"current_scan_bbox": current_scan_bbox} if current_scan_bbox is not None else {}),
            **({"current_retry_bbox": current_retry_bbox} if current_retry_bbox is not None else {}),
            **extra, "timing_ms": round((perf_counter() - started) * 1000, 3)}

    if recorded_to_current_y is not None and type(recorded_to_current_y) is not int:
        return result("not_matched", "invalid_row_offset")
    try:
        original, current = _image(recorded_crop_png), _image(current_band_png)
    except (ValueError, OSError, SyntaxError, UnidentifiedImageError,
            Image.DecompressionBombError):
        return result("not_matched", "invalid_image")
    for image in (original, current):
        low, high = image.convert("L").getextrema()
        if high - low < 12:
            return result("not_matched", "flat_image")
    try:
        recorded_rows = _read_rows(recorded_crop_png)
        local_ocr_used = True
        recorded_text_status = "present" if getattr(recorded_rows, "text_present",
            any(row[0].strip() for row in recorded_rows)) else "absent"
    except Exception as exc:
        # Recognition is optional fallback evidence. Missing local models or a
        # failed engine must leave the caller's normal rejection path intact.
        return result("unavailable", "local_ocr_failed", error_type=type(exc).__name__)

    if not getattr(recorded_rows, "coverage_complete", True):
        return result("ambiguous", "recorded_text_coverage_incomplete")
    recorded = [row for row in recorded_rows if _is_label(row[0])]
    if not recorded:
        return result("not_matched", "recorded_label_unreadable")
    if len(recorded) != 1:
        return result("ambiguous", "multiple_recorded_labels")
    reference = recorded[0]
    if not _complete(reference, original.size):
        return result("not_matched", "recorded_label_incomplete")
    if reference[1] < _MIN_SCORE:
        return result("not_matched", "recorded_label_uncertain")
    if reference[2][2] + 2 * _EDGE_MARGIN > _TILE_WIDTH:
        return result("not_matched", "recorded_label_too_wide")
    label = _normalize(reference[0])
    try:
        if recorded_to_current_y is None:
            current_rows = _read_rows(current_band_png)
        else:
            _, y, _, height = reference[2]
            y += recorded_to_current_y
            if y < 0 or y + height > current.height:
                return result("not_matched", "current_label_row_outside_band", label=label)
            center = y + height/2
            current_scan_bbox = [0, 0, current.width, current.height]
            current_rows = _read_rows(current_band_png,
                (center-_MAX_ROW_SHIFT, center+_MAX_ROW_SHIFT))
            unresolved = getattr(current_rows, "unresolved_fragments", ())
            if not getattr(current_rows, "coverage_complete", True) and unresolved:
                row_top = max(0, math.floor(y - _MAX_ROW_SHIFT))
                row_bottom = min(current.height, math.ceil(y + height + _MAX_ROW_SHIFT))
                current_retry_bbox = [0, row_top, current.width, row_bottom-row_top]
                row_png = BytesIO()
                row_image = current.crop((0, row_top, current.width, row_bottom))
                row_image.save(row_png, format="PNG")
                retry = _read_rows(row_png.getvalue(),
                    (center-_MAX_ROW_SHIFT-row_top, center+_MAX_ROW_SHIFT-row_top))

                def in_band(row):
                    return (row[0], row[1], (row[2][0], row[2][1]+row_top, *row[2][2:]))

                valid = [in_band(row) for row in retry if _complete(row, row_image.size)]
                remaining = [*unresolved,
                    *(in_band(row) for row in getattr(retry, "unresolved_fragments", ())),
                    *(in_band(row) for row in retry if not _complete(row, row_image.size))]
                combined = _merge_observations([
                    *((row, 0) for row in current_rows), *((row, 1) for row in valid)])
                # Rereading must account for all prior incomplete observations;
                # its own missing metadata cannot turn uncertainty into a hit.
                retry_explained = getattr(retry, "coverage_complete", True) or bool(
                    getattr(retry, "unresolved_fragments", ()))
                complete = retry_explained and all(_covered_by(row, combined, current.size)
                    for row in remaining)
                current_rows = _OCRRows(combined, coverage_complete=complete,
                    unresolved_fragments=[row for row in remaining
                        if not _covered_by(row, combined, current.size)])
    except Exception as exc:
        return result("unavailable", "local_ocr_failed", error_type=type(exc).__name__)
    if not getattr(current_rows, "coverage_complete", True):
        return result("ambiguous", "current_text_coverage_incomplete", label=label)
    found = [row for row in current_rows if _normalize(row[0]) == label]
    if not found:
        return result("not_matched", "current_label_not_found", label=label)
    if len(found) != 1:
        return result("ambiguous", "duplicate_current_labels", label=label)
    match = found[0]
    if any(_is_label(row[0]) and _normalize(row[0]) != label
            and _overlap_fraction(row[2], match[2]) >= .6 for row in current_rows):
        return result("ambiguous", "conflicting_current_labels", label=label)
    if not _complete(match, current.size):
        return result("not_matched", "current_label_incomplete", label=label)
    score = match[1]
    if score < _MIN_SCORE:
        if recorded_to_current_y is not None and exact_control_bbox is not None:
            try:
                score = _confirm_identical_control(current, exact_control_bbox, match)
            except Exception as exc:
                return result("unavailable", "local_ocr_failed", error_type=type(exc).__name__)
        if score is None or score < _MIN_SCORE:
            return result("not_matched", "current_label_uncertain", label=label)
    return result("matched", "unique_exact_button_label", label=label,
        recorded_label_bbox=_public_box(reference), current_label_bbox=_public_box(match),
        confidence=min(reference[1], score),
        **({"control_reread": True, "band_confidence": match[1]} if score != match[1] else {}))
