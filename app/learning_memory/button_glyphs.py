"""Exact, background-normalized caption pixels for a bound function pair.

No text is read or inferred here. This only supports a complete, separated row
of contrasting glyphs on a plain surface; icons, clipped captions and layout reflow
remain unsupported. Its caller must verify an independent matching anchor and
the pair's relative geometry before accepting any current click candidate.
"""
from io import BytesIO

import cv2
import numpy as np
from PIL import Image


def _foreground(image, inverted=False):
    pixels = np.asarray(image.convert("RGB"))
    if inverted:
        pixels = 255-pixels
    background = cv2.dilate(pixels, np.ones((9, 9), np.uint8)).astype(np.float32)
    ratio = pixels.astype(np.float32) / np.maximum(background, 1)
    # Relative luminance retains the same glyph core when hover changes a pale
    # surface. Coloured focus outlines do not become black caption strokes.
    return ((background.min(axis=2) >= 128) & (ratio.max(axis=2) < .5)
            & (np.ptp(ratio, axis=2) < .25)).astype(np.float32)


def _caption(mask):
    yy, xx = np.nonzero(mask)
    if not len(xx):
        return None
    x, y, right, bottom = int(xx.min()), int(yy.min()), int(xx.max())+1, int(yy.max())+1
    height, width = bottom-y, right-x
    if not (6 <= height <= 32 and 12 <= width <= 600
            and x >= 1 and y >= 1 and right < mask.shape[1] and bottom < mask.shape[0]):
        return None
    ink = mask[y:bottom, x:right]
    if not .08 <= float(ink.mean()) <= .55:
        return None
    columns = np.flatnonzero(ink.any(axis=0))
    splits = np.where(np.diff(columns) > 1)[0] + 1
    groups = np.split(columns, splits)
    if not 3 <= len(groups) <= 40:
        return None
    boxes = []
    for group in groups:
        sy, _ = np.nonzero(ink[:, group[0]:group[-1]+1])
        boxes.append((int(group[-1]-group[0]+1), int(sy.max()-sy.min()+1), int(sy.max()+1)))
    typical_height = float(np.median([box[1] for box in boxes]))
    baseline = float(np.median([box[2] for box in boxes]))
    if (any(not (.45*typical_height <= h <= 1.8*typical_height
                 and w <= min(4*typical_height, .6*width))
            for w, h, _ in boxes)
            or sum(abs(edge-baseline) <= 2 for _, _, edge in boxes) < max(3, len(boxes)-1)):
        return None
    return [x, y, width, height]


def match_button_glyphs(recorded_png, current_band_png, *, recorded_to_current_y):
    """Find exactly equal complete caption masks on the demonstrated row.

    Every foreground and background bit in the caption plus its available
    seven-pixel margin must agree. A near match never becomes a candidate.
    """
    choices = []
    with Image.open(BytesIO(recorded_png)) as source, Image.open(BytesIO(current_band_png)) as current:
        for inverted in (False, True):
            recorded = _foreground(source, inverted)
            glyph = _caption(recorded)
            if glyph is not None:
                choices.append((recorded, glyph, inverted))
        if len(choices) == 1:
            recorded, glyph, inverted = choices[0]
            current_masks = [_foreground(current, polarity) for polarity in (False, True)]
    if len(choices) != 1:
        return {"status": "not_matched", "reason": "recorded_caption_not_supported"}
    x, y, w, h = glyph
    left, top = max(0, x-7), max(0, y-7)
    right, bottom = min(recorded.shape[1], x+w+7), min(recorded.shape[0], y+h+7)
    pattern = recorded[top:bottom, left:right]
    if pattern.shape[0] > current_masks[0].shape[0] or pattern.shape[1] > current_masks[0].shape[1]:
        return {"status": "not_matched", "reason": "current_caption_row_unavailable"}
    hits = []
    expected_center = y+h/2+recorded_to_current_y
    for now in current_masks:
        scores = cv2.matchTemplate(now, pattern, cv2.TM_SQDIFF)
        locations = np.argwhere(scores < .001)  # Float cancellation only; a changed bit costs >= 1.
        for py, px in locations:
            if abs(float(py)+y-top+h/2-expected_center) > 8:
                continue
            # Check exact bits again instead of trusting a floating-point score.
            patch = now[py:py+pattern.shape[0], px:px+pattern.shape[1]]
            box = [int(px)+x-left, int(py)+y-top, w, h]
            if np.array_equal(patch, pattern) and box not in hits:
                hits.append(box)
    if len(hits) != 1:
        return {"status": "ambiguous" if hits else "not_matched",
                "reason": "duplicate_current_caption_pixels" if hits else "current_caption_pixels_changed"}
    return {"status": "matched", "reason": "unique_exact_caption_pixels",
            "recorded_bbox": glyph, "current_bbox": hits[0]}


__all__ = ["match_button_glyphs"]
