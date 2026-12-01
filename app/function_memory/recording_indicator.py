"""Small, non-interactive bilingual status card for a visible teaching session."""
import json
from pathlib import Path, PureWindowsPath

from PIL import Image, ImageDraw

from app.runtime_status_overlay import NativeStatusOverlay, _font
from app.runtime_activity import without_status_overlay


def indicator_label(executable_path):
    name = PureWindowsPath(executable_path).stem
    return "Excel" if name.casefold() == "excel" else name[:28]


def indicator_language(session_dir, recording_id, default="zh-CN", *, after_stamp=None):
    """Read optional presentation settings; never submit or retry an input."""
    try:
        path = Path(session_dir) / "function-recording-display.json"
        if after_stamp is not None and path.stat().st_mtime_ns <= after_stamp:
            return default
        value = json.loads(path.read_text(encoding="utf-8"))
        if (type(value) is dict and value.get("recording_id") == recording_id
                and value.get("ui_language") in ("zh-CN", "en")):
            return value["ui_language"]
    except (OSError, ValueError, TypeError):
        pass
    return default


def render_indicator(snapshot, _language="en", scale=1.0):
    zh = str(snapshot.get("ui_language", _language)).lower().startswith("zh")
    px = lambda value: round(value * scale)
    image = Image.new("RGBA", (px(330), px(63)), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((0, 0, image.width-1, image.height-1), radius=px(10),
        fill=(31, 35, 41, 255), outline=(77, 86, 98, 255), width=max(1, px(1)))
    draw.ellipse((px(12), px(15), px(20), px(23)), fill=(247, 96, 94, 255))
    draw.text((px(28), px(6)), "正在录制" if zh else "Recording", font=_font(px(15), True, True), fill="white")
    steps = snapshot["steps"]
    progress = f"已记录 {steps} 步" if zh else f"{steps} {'step' if steps == 1 else 'steps'} recorded"
    font = _font(px(12), True)
    progress_x = image.width - px(12) - draw.textlength(progress, font=font)
    application = snapshot["application"]
    while application and draw.textlength(application, font=font) > progress_x - px(30):
        application = application[:-1]
    draw.text((px(13), px(36)), application, font=font, fill=(192, 207, 226, 255))
    draw.text((progress_x, px(36)), progress, font=font, fill=(192, 207, 226, 255))
    return image


class _RecordingIndicator(NativeStatusOverlay):
    """Keep the execution card hidden until teaching presentation is cleaned."""

    def __init__(self, snapshot):
        super().__init__(snapshot, render=render_indicator, exclude_from_hit_tests=True)
        self._execution_suspension = None

    def start(self):
        if self._execution_suspension is None:
            suspension = without_status_overlay()
            suspension.__enter__()
            self._execution_suspension = suspension
        return super().start()

    def close(self):
        # Retain the hidden execution card if recording cleanup is unconfirmed.
        super().close()
        if self._execution_suspension is not None:
            self._execution_suspension.__exit__(None, None, None)
            self._execution_suspension = None


def create_recording_indicator(snapshot):
    return _RecordingIndicator(snapshot)
