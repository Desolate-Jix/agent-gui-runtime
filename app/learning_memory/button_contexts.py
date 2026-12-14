"""Suggest independent, unchanged caption pixels near a demonstrated button.

This is image segmentation, not text recognition. Suggestions do not establish
an application's identity or authorize input: callers still bind the original
screenshots, retain the pair geometry gate, and verify the current template.
"""
from io import BytesIO
import math


_MAX_BYTES = 32 * 1024 * 1024
_MAX_PIXELS = 4096 * 4096
_MAX_PROPOSALS = 16


def _grid_at(pixels, point):
    """A repeated two-axis grid needs task/selection semantics from the Agent."""
    import cv2
    import numpy as np

    x, y = point
    height, width = pixels.shape[:2]
    area = pixels[max(0, y-100):min(height, y+101), max(0, x-220):min(width, x+221)]
    if min(area.shape[:2]) < 60:
        return False
    gray = cv2.cvtColor(area, cv2.COLOR_RGB2GRAY)
    edges = cv2.Canny(gray, 30, 90)
    horizontal = cv2.morphologyEx(edges, cv2.MORPH_OPEN, np.ones((1, 50), np.uint8))
    vertical = cv2.morphologyEx(edges, cv2.MORPH_OPEN, np.ones((40, 1), np.uint8))
    rows = (horizontal > 0).sum(axis=1) >= area.shape[1] * .6
    columns = (vertical > 0).sum(axis=0) >= area.shape[0] * .4

    def lines(mask):
        positions = np.flatnonzero(mask)
        return [int(group.mean()) for group in np.split(positions,
            np.flatnonzero(np.diff(positions) > 3)+1) if len(group)]

    row_lines, column_lines = lines(rows), lines(columns)
    gaps = np.diff(row_lines)
    regular_rows = any(8 <= min(run) <= max(run) <= 80
        and max(run)-min(run) <= max(3, float(np.mean(run))*.15)
        for run in (gaps[index:index+2] for index in range(len(gaps)-1)))
    # Nearby table borders do not make a caption or toolbar outside the table
    # a data cell. Require the observed grid's lines to extend across the
    # point's row/column. Do not require surrounding borders: a scrolled table
    # can expose only part of its first visible data cell.
    local_x, local_y = x-max(0, x-220), y-max(0, y-100)
    return (regular_rows and len(column_lines) >= 2
        and any(horizontal[max(0, row-2):row+3, max(0, local_x-2):local_x+3].any()
                for row in row_lines)
        and sum(vertical[max(0, local_y-2):local_y+3, max(0, column-2):column+3].any()
                for column in column_lines) >= 2)


def _box(value, size):
    if isinstance(value, dict):
        values = [value.get(key) for key in ("x", "y", "w", "h")]
    elif isinstance(value, (list, tuple)) and len(value) == 4:
        values = value
    else:
        return None
    if any(isinstance(v, bool) or not isinstance(v, (int, float))
            or not math.isfinite(v) for v in values):
        return None
    x, y, width, height = values
    left, top = math.floor(x), math.floor(y)
    right, bottom = math.ceil(x + width), math.ceil(y + height)
    if not (0 <= left < right <= size[0] and 0 <= top < bottom <= size[1]):
        return None
    return left, top, right-left, bottom-top


def _intersects(first, second, margin=0):
    x, y, width, height = first
    sx, sy, sw, sh = second
    return (x < sx+sw+margin and sx-margin < x+width
        and y < sy+sh+margin and sy-margin < y+height)


def _phrases(mask, cv2, np, *, row_labels=None):
    """Group complete visual lines at glyph-size word gaps, never substrings."""
    count, _, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), 8)
    if count > 12000:
        return []
    glyphs = [tuple(int(n) for n in row[:4]) for row in stats[1:]
        if 4 <= row[3] <= 36 and 1 <= row[2] <= 64 and row[4] >= 3]
    rows = []
    for box in sorted(glyphs, key=lambda b: (b[1], b[0], b[3], b[2])):
        x, y, width, height = box
        found = None
        for row in rows:
            top, bottom = row[0], row[1]
            overlap = min(y+height, bottom)-max(y, top)
            if overlap >= .55*min(height, bottom-top):
                found = row
                break
        if found is None:
            rows.append([y, y+height, [box]])
        else:
            found[0], found[1] = min(found[0], y), max(found[1], y+height)
            found[2].append(box)
    proposals = []
    for top, bottom, boxes in rows:
        if not 6 <= bottom-top <= 36:
            continue
        gap = max(10, round(float(np.median([b[3] for b in boxes]))*1.5))
        groups = []
        for box in sorted(boxes):
            if not groups or box[0] - groups[-1][-1][0] - groups[-1][-1][2] > gap:
                groups.append([box])
            else:
                groups[-1].append(box)
        for group in groups:
            left = min(b[0] for b in group)
            right = max(b[0]+b[2] for b in group)
            # Read the full line's vertical ink, including detached dots and
            # punctuation omitted from the baseline-component grouping.
            y0, y1 = max(0, top-3), min(mask.shape[0], bottom+3)
            yy, xx = np.nonzero(mask[y0:y1, left:right])
            if not len(xx):
                continue
            y, end = y0+int(yy.min()), y0+int(yy.max())+1
            box = (left, y, right-left, end-y)
            if not (16 <= box[2] <= 480 and 6 <= box[3] <= 36 and len(group) >= 3):
                continue
            ink = mask[y:end, left:right]
            if not .07 <= float(ink.mean()) <= .65:
                continue
            if row_labels is not None:
                row_labels.append(box)
            if box[2] >= 24 and len(group) >= 4:
                proposals.append(box)
    return sorted(set(proposals))


def _menu_peers(labels, target):
    """Prefer a neighbouring command over text in the document below it.

    Require a row of at least three separated, aligned labels, including
    the clicked label. Never use an adjacent fragment of that label.
    """
    tx, ty, tw, th = target
    cx, cy = tx + tw // 2, ty + th // 2
    hits = [box for box in labels if box[0] <= cx < box[0]+box[2]
            and box[1] <= cy < box[1]+box[3] and box[2] <= tw+12]
    if len(hits) != 1:
        return set()
    x, y, w, h = hits[0]
    peers = set()
    for left, top, width, height in labels:
        gap = max(x-left-width, left-x-w)
        if (max(12, h) <= gap <= 4*th and width <= 8*h
                and abs(top-y) <= 3 and abs(top+height-y-h) <= 3):
            peers.add((left, top, width, height))
    return peers if len(peers) >= 2 else set()


def _unique(masks, pattern, expected, cv2, np):
    found = []
    # A changed binary pixel costs one. OpenCV's floating point cancellation
    # is only a proposal filter; the authoritative check compares every bit.
    for mask in masks:
        scores = cv2.matchTemplate(mask, pattern, cv2.TM_SQDIFF)
        for y, x in np.argwhere(scores < .5):
            y, x = int(y), int(x)
            if np.array_equal(mask[y:y+pattern.shape[0], x:x+pattern.shape[1]], pattern):
                found.append((x, y))
                if len(found) > 1:
                    return False
    return found == [expected]


def _foreground_masks(image, foreground, np):
    """Normalize original pixels in bounded strips, retaining global identity.

    The normalizer's 9-pixel dilation needs four context rows on either side.
    Keeping that halo makes each strip identical to a full-image pass without
    allocating full-screen RGB/float intermediates for a 4K screenshot.
    """
    gray = image.convert("L")
    masks = [np.empty((image.height, image.width), np.uint8) for _ in range(2)]
    for top in range(0, image.height, 256):
        bottom = min(image.height, top+256)
        source_top, source_bottom = max(0, top-4), min(image.height, bottom+4)
        strip = gray.crop((0, source_top, image.width, source_bottom))
        for polarity, mask in enumerate(masks):
            normalized = foreground(strip, bool(polarity))
            mask[top:bottom] = normalized[top-source_top:bottom-source_top]
    return masks


def _natural_whitespace(frames, box, np):
    """Retain a few observed blank rows on the less constrained line edge.

    The direction comes exclusively from the original screenshots: text beside
    a container boundary should not acquire that boundary as template pixels.
    """
    x, y, width, height = box

    def run(frame, direction):
        edge = y if direction < 0 else y+height-1
        baseline = None
        count = 0
        for offset in range(1, 13):
            row = edge+direction*offset
            if not 0 <= row < frame.shape[0]:
                break
            pixels = frame[row, x:x+width].astype(np.int16)
            if baseline is None:
                baseline = np.median(pixels, axis=0)
            if float(np.max(np.abs(pixels-baseline))) > 6:
                break
            count += 1
        return count

    above, below = (min(run(frame, direction) for frame in frames) for direction in (-1, 1))
    if above > below and above >= 4:
        top, bottom = 4, 0
    elif below > above and below >= 4:
        top, bottom = 0, 4
    elif above >= 2 and below >= 2:
        top, bottom = 2, 2
    else:
        top = bottom = 0
    return x, y-top, width, height+top+bottom


def extract_button_contexts(before_png: bytes, after_png: bytes, *,
        target_bbox, anchor_bbox=None, limit=3) -> dict:
    """Return at most three distinct, complete source caption rectangles.

    Both images must be original PNG screenshots with an identical viewport.
    ``anchor_bbox`` excludes an existing labelled anchor; it is not a hint.
    Every returned rectangle is disjoint from the button, old anchor and changed
    pixels. Both the saved crop and its whitespace margin must be unique. The
    rectangle contains the whole phrase with a few observed blank rows on its
    less constrained edge; callers should use zero additional template padding so
    later focus outlines do not become its identity.

    ``ready`` has candidates; ``not_found`` has no sufficient visual evidence;
    ``unavailable`` means the optional image backend failed. All failures carry
    an empty candidate list and leave existing rejection/input gates intact.
    """
    def result(status, reason, candidates=(), **extra):
        return {"status": status, "reason": reason, "candidates": list(candidates), **extra}

    if type(limit) is not int or not 1 <= limit <= 3:
        return result("not_found", "invalid_candidate_limit")
    if any(not isinstance(raw, bytes) or not raw or len(raw) > _MAX_BYTES
            for raw in (before_png, after_png)):
        return result("not_found", "invalid_image")
    try:
        import cv2
        import numpy as np
        from PIL import Image
        from .button_glyphs import _foreground
    except (ImportError, OSError) as exc:
        return result("unavailable", "image_backend_unavailable", error_type=type(exc).__name__)
    images = []
    try:
        for raw in (before_png, after_png):
            with Image.open(BytesIO(raw)) as original:
                if (original.format != "PNG" or original.width*original.height > _MAX_PIXELS
                        or max(original.size) > 4096):
                    return result("not_found", "invalid_image")
                original.load()
                images.append(original.convert("RGB"))
    except (ValueError, OSError, SyntaxError, Image.DecompressionBombError):
        return result("not_found", "invalid_image")
    if images[0].size != images[1].size:
        return result("not_found", "source_viewport_changed")
    size = images[0].size
    target = _box(target_bbox, size)
    anchor = _box(anchor_bbox, size) if anchor_bbox is not None else None
    if target is None or anchor_bbox is not None and anchor is None:
        return result("not_found", "invalid_source_bbox")
    try:
        before, after = [np.asarray(im) for im in images]
        center = (target[0]+target[2]//2, target[1]+target[3]//2)
        if _grid_at(before, center) or _grid_at(after, center):
            return result("not_found", "target_requires_grid_semantics")
        masks = [_foreground_masks(im, _foreground, np) for im in images]
        tx, ty, tw, th = target
        nearby_x = max(96, min(256, 6*th))
        nearby_y = max(72, min(160, 6*th))
        # Only nearby rows can supply a caption. Keep their full horizontal
        # extent so a long line cannot become an apparently complete fragment.
        # Global masks below still check for duplicates anywhere in the frame.
        phrase_top = max(0, ty-nearby_y-40)
        phrase_bottom = min(size[1], ty+th+nearby_y+40)
        proposals = []
        for polarity, mask in enumerate(masks[0]):
            row_labels = []
            phrases = _phrases(mask[phrase_top:phrase_bottom], cv2, np, row_labels=row_labels)
            peers = _menu_peers(row_labels, (tx, ty-phrase_top, tw, th)) if anchor is None else set()
            for x, local_y, width, height in sorted(set(phrases) | peers):
                y = local_y+phrase_top
                box = (x, y, width, height)
                peer = (x, local_y, width, height) in peers
                if (_intersects(box, target, 10) or anchor and _intersects(box, anchor, 10)
                        or (not peer and abs(y+height/2-(ty+th/2)) <= (height+th)/2+8)):
                    continue
                dx = max(tx-(x+width), x-(tx+tw), 0)
                dy = max(ty-(y+height), y-(ty+th), 0)
                if dx > nearby_x or dy > nearby_y:
                    continue
                complete_box = _natural_whitespace((before, after), box, np)
                bx, by, bw, bh = complete_box
                if (_intersects(complete_box, target, 10)
                        or anchor and _intersects(complete_box, anchor, 10)):
                    continue
                # Captions are complete in the source, including their edge
                # whitespace. Cropped fragments and frame-edge text cannot win.
                left, top, right, bottom = bx-3, by-2, bx+bw+3, by+bh+2
                if not (0 <= left < right <= size[0] and 0 <= top < bottom <= size[1]):
                    continue
                # A two-pixel halo is the same exclusion as dilating the full
                # changed screen with a 5x5 kernel, at bounded per-caption cost.
                comparison = (slice(max(0, top-2), min(size[1], bottom+2)),
                              slice(max(0, left-2), min(size[0], right+2)))
                delta = before[comparison].astype(np.int16)-after[comparison].astype(np.int16)
                if np.any(np.abs(delta) > 12):
                    continue
                patch = mask[top:bottom, left:right]
                if (patch[:2].any() or patch[-2:].any() or patch[:, :3].any()
                        or patch[:, -3:].any()):
                    continue
                if not np.array_equal(patch, masks[1][polarity][top:bottom, left:right]):
                    continue
                # Nearest line first, then edge alignment and enough distinct
                # ink. Large unrelated headings never outrank nearby captions.
                alignment = min(abs(x-tx), abs(x+width-tx-tw))
                rank = (not peer, dx+2*dy, alignment, -min(width, 240), y, x, polarity)
                proposals.append((rank, complete_box, polarity, (left, top, right, bottom)))
        chosen = []
        for _, box, polarity, extent in sorted(proposals)[:_MAX_PROPOSALS]:
            x, y, width, height = box
            center = (x+width//2, y+height//2)
            if _grid_at(before, center) or _grid_at(after, center):
                continue
            # Diversify rows and avoid overlapping / nested evidence of the
            # same source phrase, including opposite-polarity artifacts.
            if any(_intersects(box, tuple(other["bbox"][key] for key in ("x", "y", "w", "h")))
                    or abs(y+height/2-other["bbox"]["y"]-other["bbox"]["h"]/2) <= 8
                    for other in chosen):
                continue
            left, top, right, bottom = extent
            pattern = masks[0][polarity][top:bottom, left:right]
            if not all(_unique(frame_masks, pattern, (left, top), cv2, np)
                    for frame_masks in masks):
                continue
            # The caller saves exactly this crop with zero padding. Evidence
            # outside it (e.g. a period beside a duplicate label) cannot make
            # that saved template unique.
            saved_pattern = masks[0][polarity][y:y+height, x:x+width]
            if not all(_unique(frame_masks, saved_pattern, (x, y), cv2, np)
                    for frame_masks in masks):
                continue
            # Keep observed natural whitespace around the whole phrase. A
            # tightly clipped ink bbox can exclude a legitimate label
            # detector's antialiasing envelope. Every margin pixel was checked
            # above for unchanged, empty source evidence.
            chosen.append({"bbox": {"x": x, "y": y, "w": width, "h": height},
                "kind": "stable_caption_pixels", "polarity": "light" if polarity else "dark"})
            if len(chosen) == limit:
                break
    except Exception as exc:
        # Optional segmentation failure must never promote a looser locator.
        return result("unavailable", "image_analysis_failed", error_type=type(exc).__name__)
    return result("ready", "independent_stable_caption_pixels", chosen) if chosen else result(
        "not_found", "no_independent_stable_caption_pixels")


__all__ = ["extract_button_contexts"]
