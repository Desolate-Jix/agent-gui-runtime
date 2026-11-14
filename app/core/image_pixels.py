"""Bounded reuse of decoded image content, never of file or capture identities."""
from collections import OrderedDict
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from threading import RLock

import cv2
import numpy as np
from PIL import Image


@dataclass(frozen=True)
class DecodedPixels:
    sha256: str
    pixels: np.ndarray
    image_format: str | None = None

    @property
    def size(self):
        return (self.pixels.shape[1], self.pixels.shape[0])


class PixelCache:
    """One process-local LRU for pixels and their prepared matching arrays.

    Keys include the digest of the bytes actually supplied by the caller. Files
    must still be read and capture/descriptor bindings checked on every use.
    The lock also prevents concurrent requests from decoding the same content
    more than once; failures and entries larger than the budget are not kept.
    """

    def __init__(self, *, max_bytes=96 * 1024 * 1024, max_entries=64):
        self.max_bytes = max_bytes
        self.max_entries = max_entries
        self._entries = OrderedDict()
        self._bytes = 0
        self._lock = RLock()

    def get_or_create(self, key, create):
        with self._lock:
            if key in self._entries:
                value, cost = self._entries.pop(key)
                self._entries[key] = (value, cost)
                return value
            value = create()
            array = value.pixels if isinstance(value, DecodedPixels) else value
            array.setflags(write=False)
            cost = array.nbytes
            if self.max_entries > 0 and cost <= self.max_bytes:
                while self._entries and (len(self._entries) >= self.max_entries
                                         or self._bytes + cost > self.max_bytes):
                    _, (_, evicted_cost) = self._entries.popitem(last=False)
                    self._bytes -= evicted_cost
                self._entries[key] = (value, cost)
                self._bytes += cost
            return value

    def clear(self):
        with self._lock:
            self._entries.clear()
            self._bytes = 0


PIXEL_CACHE = PixelCache()


def decode_pixels(raw, *, mode="pil_rgb", expected_sha256=None,
                  changed_reason="image_sha256_changed", expected_format=None, expected_size=None,
                  metadata_reason="image_metadata_changed"):
    """Hash this byte snapshot before looking up any reusable pixels."""
    digest = sha256(raw).hexdigest()
    if expected_sha256 is not None and digest != expected_sha256:
        raise ValueError(changed_reason)

    def check_metadata(image_format, size):
        if ((expected_format is not None and image_format != expected_format)
                or (expected_size is not None and tuple(size) != tuple(expected_size))):
            raise ValueError(metadata_reason)

    def decode():
        if mode == "pil_rgb":
            with Image.open(BytesIO(raw)) as image:
                # Reject incompatible headers before allocating or caching RGB pixels.
                check_metadata(image.format, image.size)
                return DecodedPixels(digest, np.array(image.convert("RGB")), image.format)
        flags = {"bgr": cv2.IMREAD_COLOR, "gray": cv2.IMREAD_GRAYSCALE}
        if mode not in flags:
            raise ValueError("unsupported image pixel mode")
        pixels = cv2.imdecode(np.frombuffer(raw, dtype=np.uint8), flags[mode])
        if pixels is None:
            raise ValueError("image_unreadable")
        check_metadata(None, (pixels.shape[1], pixels.shape[0]))
        return DecodedPixels(digest, pixels)

    decoded = PIXEL_CACHE.get_or_create(("decode", mode, digest), decode)
    # Constraints belong to this call, including when another call warmed the bytes.
    check_metadata(decoded.image_format, decoded.size)
    return decoded


def prepared_pixels(key, create):
    """Cache an owned array derived from content digests and full parameters."""
    return PIXEL_CACHE.get_or_create(("prepared", *key), create)
