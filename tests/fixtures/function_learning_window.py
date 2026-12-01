"""Controlled GUI fixture, launched explicitly by the live-test operator.

Usage: python tests/fixtures/function_learning_window.py --output NEW_FILE.json
Importing this module creates no GUI. No button is invoked programmatically.
Callback evidence proves this fixture's activations, not general application
success or the Runtime's physical input boundary.
"""
import argparse
from copy import deepcopy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
from time import monotonic_ns
import tkinter as tk
from uuid import uuid4


TITLE = "功能学习实机测试窗"
WIDTH, HEIGHT = 800, 600
BUTTONS = {
    "open_style": "① 打开样式",
    "choose_blue": "② 选择蓝色",
    "confirm_apply": "③ 确认应用",
    "reset": "重置步骤（保留计数）",
}
PHASE_LABELS = {
    "idle": "等待打开样式",
    "style_open": "样式已打开 · 请选择蓝色",
    "blue_ready": "已选择蓝色 · 等待确认应用",
    "applied": "蓝色已应用 · 本次三步完成",
}


class FixtureState:
    """Small deterministic model; tests exercise it without creating Tk."""

    def __init__(self, *, clock=monotonic_ns):
        self._clock = clock
        self.phase, self.color, self.selected_color = "idle", "#e2e8f0", None
        self.counts = {key: 0 for key in BUTTONS}
        self.completed_count = 0
        self.closed = False
        self.events = []
        self.session_id = uuid4().hex
        self.started_at_monotonic_ns = self._clock()

    def snapshot(self):
        return {"phase": self.phase, "color": self.color, "selected_color": self.selected_color,
                "counts": deepcopy(self.counts), "completed_count": self.completed_count,
                "closed": self.closed}

    def _event(self, action_id, before, *, accepted, reason, source):
        event = {"sequence": len(self.events) + 1, "action_id": action_id,
            "monotonic_ns": self._clock(), "at_utc": datetime.now(timezone.utc).isoformat(),
            "source": source, "accepted": accepted, "reason": reason,
            "before": before, "after": self.snapshot()}
        self.events.append(event)
        return deepcopy(event)

    def ready(self):
        return self._event("ready", self.snapshot(), accepted=True,
                           reason="widgets_constructed", source="window_lifecycle")

    def activate(self, action_id):
        if action_id not in BUTTONS:
            raise ValueError("unknown_fixture_button")
        if self.closed:
            raise ValueError("fixture_already_closed")
        before = self.snapshot()
        self.counts[action_id] += 1
        accepted, reason = True, "accepted"
        if action_id == "open_style":
            self.phase, self.selected_color = "style_open", None
        elif action_id == "choose_blue":
            if self.phase in {"style_open", "blue_ready"}:
                self.phase, self.selected_color = "blue_ready", "#2563eb"
            else:
                accepted, reason = False, "open_style_first"
        elif action_id == "confirm_apply":
            if self.phase == "blue_ready" and self.selected_color == "#2563eb":
                self.phase, self.color = "applied", self.selected_color
                self.completed_count += 1
            else:
                accepted, reason = False, "choose_blue_first"
        elif action_id == "reset":
            self.phase, self.color, self.selected_color = "idle", "#e2e8f0", None
        return self._event(action_id, before, accepted=accepted, reason=reason,
                           source="button_callback")

    def close(self):
        if self.closed:
            return None
        before = self.snapshot()
        self.closed = True
        return self._event("closed", before, accepted=True,
                           reason="tk_destroy_returned", source="window_lifecycle")

    def document(self):
        return {"schema_version": "function_learning_window.v1", "pid": os.getpid(),
            "session_id": self.session_id, "started_at_monotonic_ns": self.started_at_monotonic_ns,
            "window": {"title": TITLE, "client_width": WIDTH, "client_height": HEIGHT},
            "state": self.snapshot(), "events": deepcopy(self.events),
            "evidence_scope": "fixture_button_callbacks_only"}


class JsonEvidence:
    """Reserve a new evidence file; replace only this run's file atomically."""

    def __init__(self, output, model):
        self.path = Path(output).expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.model = model
        # Reusing a previous run's evidence path is an error, never a reset.
        with self.path.open("x", encoding="utf-8") as stream:
            json.dump(model.document(), stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")

    def save(self):
        temporary = self.path.with_name(self.path.name + "." + uuid4().hex + ".tmp")
        try:
            with temporary.open("x", encoding="utf-8") as stream:
                json.dump(self.model.document(), stream, ensure_ascii=False, indent=2, allow_nan=False)
                stream.write("\n")
                stream.flush()
            os.replace(temporary, self.path)
        finally:
            if temporary.exists():
                temporary.unlink()


def run(output):
    model = FixtureState()
    evidence = JsonEvidence(output, model)
    root = tk.Tk()
    root.title(TITLE)
    root.geometry(f"{WIDTH}x{HEIGHT}")
    root.resizable(False, False)
    root.configure(bg="#f4f6fb")
    root.option_add("*Font", ("Microsoft YaHei UI", 12))
    tk.Label(root, text="把预览卡片设为蓝色", font=("Microsoft YaHei UI", 25, "bold"),
        fg="#14213d", bg="#f4f6fb").place(x=38, y=24)
    tk.Label(root, text="依次单击 ① → ② → ③。所有触发次数都会保留。",
        fg="#475569", bg="#f4f6fb").place(x=40, y=79)
    complete = tk.Label(root, fg="#166534", bg="#eaf7ee", font=("Microsoft YaHei UI", 15, "bold"))
    complete.place(x=40, y=118, width=720, height=42)
    buttons, counters = {}, {}
    status = tk.Label(root, anchor="w", fg="#14213d", bg="#f4f6fb", font=("Microsoft YaHei UI", 15, "bold"))
    status.place(x=40, y=297, width=720, height=36)
    preview = tk.Label(root, text="预览卡片", font=("Microsoft YaHei UI", 22, "bold"),
                       relief="flat", borderwidth=0)
    preview.place(x=40, y=350, width=720, height=110)
    notice = tk.Label(root, text="只记录真实按钮回调；本窗口不自动点击、不自动重置。",
                      anchor="w", fg="#64748b", bg="#f4f6fb", wraplength=720)
    notice.place(x=40, y=535, width=720, height=42)

    def render():
        complete.configure(text=f"成功应用：{model.completed_count} 次")
        status.configure(text="当前状态：" + PHASE_LABELS[model.phase])
        preview.configure(bg=model.color, fg="white" if model.color == "#2563eb" else "#475569",
                          text="蓝色已应用" if model.phase == "applied" else "预览卡片")
        for key, label in counters.items():
            label.configure(text=f"真实触发：{model.counts[key]} 次")

    def save_or_stop():
        try:
            evidence.save()
            return True
        except OSError as error:
            notice.configure(text="证据写入失败，本次测试已停止。请保留原日志并正常关闭。", fg="#b91c1c")
            for button in buttons.values():
                button.configure(state="disabled")
            print("Fixture evidence write failed: " + type(error).__name__, file=sys.stderr, flush=True)
            return False

    def activated(key):
        model.activate(key)
        render()
        save_or_stop()

    for index, key in enumerate(("open_style", "choose_blue", "confirm_apply")):
        x = 40 + index * 248
        button = tk.Button(root, text=BUTTONS[key], command=lambda key=key: activated(key),
            bg="#14213d", fg="white", activebackground="#14213d", activeforeground="white",
            relief="flat", borderwidth=0, highlightthickness=0, takefocus=False,
            font=("Microsoft YaHei UI", 16, "bold"), cursor="hand2")
        button.place(x=x, y=192, width=224, height=60)
        buttons[key] = button
        counters[key] = tk.Label(root, fg="#475569", bg="#f4f6fb")
        counters[key].place(x=x, y=261, width=224, height=26)
    reset = tk.Button(root, text=BUTTONS["reset"], command=lambda: activated("reset"),
        bg="#e2e8f0", fg="#14213d", activebackground="#e2e8f0", relief="flat",
        borderwidth=0, highlightthickness=0, takefocus=False, cursor="hand2")
    reset.place(x=40, y=483, width=258, height=42)
    buttons["reset"] = reset
    counters["reset"] = tk.Label(root, fg="#64748b", bg="#f4f6fb")
    counters["reset"].place(x=320, y=490, width=180, height=28)

    def closed():
        root.destroy()
        model.close()
        try:
            evidence.save()
        except OSError as error:
            print("Fixture close evidence write failed: " + type(error).__name__, file=sys.stderr, flush=True)

    root.protocol("WM_DELETE_WINDOW", closed)
    render()
    root.update_idletasks()
    model.ready()
    save_or_stop()
    print("Fixture evidence: " + str(evidence.path), flush=True)
    root.mainloop()


NATIVE_DOUBLE_TITLE = "功能学习原生双击探针"


class NativeDoubleProbeState:
    """OS-message evidence only; it cannot identify an event as human input."""
    def __init__(self, *, clock=monotonic_ns):
        self.clock, self.window_handle = clock, None
        self.events, self.errors, self.closed = [], [], False
        self.counts = {key: 0 for key in ("left_down", "left_up", "left_double")}

    def record(self, message, *, window_handle, message_time_ms, client_position, screen_position):
        if message not in self.counts or self.closed:
            raise ValueError("native_double_probe_message_invalid")
        self.counts[message] += 1
        self.events.append({"sequence": len(self.events)+1, "message": message,
            "message_time_ms": message_time_ms & 0xffffffff, "monotonic_ns": self.clock(),
            "client_position": list(client_position), "screen_position": list(screen_position),
            "window_handle": int(window_handle)})

    def document(self):
        return {"schema_version": "function_learning_native_double_probe.v1", "pid": os.getpid(),
            "window": {"title": NATIVE_DOUBLE_TITLE, "handle": self.window_handle, "class_style": 8},
            "events": deepcopy(self.events), "counts": deepcopy(self.counts), "closed": self.closed,
            "errors": list(self.errors), "evidence_scope": "native_window_messages_only"}


def run_native_double_probe(output):
    """Create one CS_DBLCLKS window; never inject, hook or capture input."""
    if os.name != "nt":
        raise RuntimeError("native_double_probe_windows_required")
    import ctypes
    from ctypes import wintypes
    model = NativeDoubleProbeState()
    evidence = JsonEvidence(output, model)
    user, kernel = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("kernel32", use_last_error=True)
    proc_type = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    class WindowClass(ctypes.Structure):
        _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", proc_type), ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
            ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
            ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR)]
    class Paint(ctypes.Structure):
        _fields_ = [("hdc", wintypes.HDC), ("fErase", wintypes.BOOL), ("rcPaint", wintypes.RECT),
            ("fRestore", wintypes.BOOL), ("fIncUpdate", wintypes.BOOL), ("rgbReserved", ctypes.c_ubyte * 32)]
    signatures = {
        "RegisterClassW": ([ctypes.POINTER(WindowClass)], wintypes.ATOM),
        "UnregisterClassW": ([wintypes.LPCWSTR, wintypes.HINSTANCE], wintypes.BOOL),
        "CreateWindowExW": ([wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.HMENU,
            wintypes.HINSTANCE, ctypes.c_void_p], wintypes.HWND),
        "DefWindowProcW": ([wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM], ctypes.c_ssize_t),
        "DestroyWindow": ([wintypes.HWND], wintypes.BOOL), "IsWindow": ([wintypes.HWND], wintypes.BOOL),
        "ShowWindow": ([wintypes.HWND, ctypes.c_int], wintypes.BOOL), "UpdateWindow": ([wintypes.HWND], wintypes.BOOL),
        "GetMessageW": ([ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT], wintypes.BOOL),
        "TranslateMessage": ([ctypes.POINTER(wintypes.MSG)], wintypes.BOOL),
        "DispatchMessageW": ([ctypes.POINTER(wintypes.MSG)], ctypes.c_ssize_t),
        "PostQuitMessage": ([ctypes.c_int], None), "GetMessageTime": ([], wintypes.LONG),
        "ClientToScreen": ([wintypes.HWND, ctypes.POINTER(wintypes.POINT)], wintypes.BOOL),
        "GetClientRect": ([wintypes.HWND, ctypes.POINTER(wintypes.RECT)], wintypes.BOOL),
        "InvalidateRect": ([wintypes.HWND, ctypes.c_void_p, wintypes.BOOL], wintypes.BOOL),
        "BeginPaint": ([wintypes.HWND, ctypes.POINTER(Paint)], wintypes.HDC),
        "EndPaint": ([wintypes.HWND, ctypes.POINTER(Paint)], wintypes.BOOL),
        "DrawTextW": ([wintypes.HDC, wintypes.LPCWSTR, ctypes.c_int, ctypes.POINTER(wintypes.RECT), wintypes.UINT], ctypes.c_int),
    }
    for name, (arguments, result) in signatures.items():
        function = getattr(user, name)
        function.argtypes, function.restype = arguments, result
    kernel.GetModuleHandleW.argtypes, kernel.GetModuleHandleW.restype = [wintypes.LPCWSTR], wintypes.HMODULE
    instance = kernel.GetModuleHandleW(None)
    name = "FunctionLearningDoubleProbe_" + uuid4().hex

    @proc_type
    def procedure(hwnd, message, wparam, lparam):
        try:
            if message in {0x0201, 0x0202, 0x0203}:
                x, y = ctypes.c_short(lparam & 0xffff).value, ctypes.c_short((lparam >> 16) & 0xffff).value
                screen = wintypes.POINT(x, y)
                if not user.ClientToScreen(hwnd, ctypes.byref(screen)):
                    raise ctypes.WinError(ctypes.get_last_error())
                model.record({0x0201: "left_down", 0x0202: "left_up", 0x0203: "left_double"}[message],
                    window_handle=hwnd, message_time_ms=user.GetMessageTime(), client_position=[x, y],
                    screen_position=[screen.x, screen.y])
                evidence.save()
                user.InvalidateRect(hwnd, None, True)
                return 0
            if message == 0x000f:
                paint, rect = Paint(), wintypes.RECT()
                context = user.BeginPaint(hwnd, ctypes.byref(paint))
                try:
                    user.GetClientRect(hwnd, ctypes.byref(rect))
                    text = "双击此区域\n原生双击次数：" + str(model.counts["left_double"])
                    user.DrawTextW(context, text, -1, ctypes.byref(rect), 0x0001 | 0x0010)
                finally:
                    user.EndPaint(hwnd, ctypes.byref(paint))
                return 0
            if message == 0x0010:
                user.DestroyWindow(hwnd)
                return 0
            if message == 0x0002:
                model.closed = True
                evidence.save()
                user.PostQuitMessage(0)
                return 0
        except BaseException as error:
            model.errors.append(type(error).__name__ + ": " + str(error))
            print("Native probe failed: " + model.errors[-1], file=sys.stderr, flush=True)
            user.PostQuitMessage(1)
            return 0
        return user.DefWindowProcW(hwnd, message, wparam, lparam)

    window_class = WindowClass(style=8, lpfnWndProc=procedure, hInstance=instance,
        hbrBackground=6, lpszClassName=name)
    if not user.RegisterClassW(ctypes.byref(window_class)):
        raise ctypes.WinError(ctypes.get_last_error())
    hwnd = None
    try:
        hwnd = user.CreateWindowExW(0, name, NATIVE_DOUBLE_TITLE, 0x00cf0000,
            -2147483648, -2147483648, WIDTH, HEIGHT, None, None, instance, None)
        if not hwnd:
            raise ctypes.WinError(ctypes.get_last_error())
        model.window_handle = int(hwnd)
        evidence.save()
        user.ShowWindow(hwnd, 5)
        user.UpdateWindow(hwnd)
        print("Native double probe evidence: " + str(evidence.path), flush=True)
        message = wintypes.MSG()
        while True:
            result = user.GetMessageW(ctypes.byref(message), None, 0, 0)
            if result == -1:
                raise ctypes.WinError(ctypes.get_last_error())
            if result == 0:
                break
            user.TranslateMessage(ctypes.byref(message))
            user.DispatchMessageW(ctypes.byref(message))
        if model.errors:
            raise RuntimeError("native_double_probe_message_failed")
    finally:
        if hwnd and user.IsWindow(hwnd):
            user.DestroyWindow(hwnd)
        user.UnregisterClassW(name, instance)


def main(argv=None):
    parser = argparse.ArgumentParser(description="受控功能学习窗口；不自动触发任何按钮。")
    parser.add_argument("--output", required=True, type=Path, help="本次新建的 JSON 证据路径（不能已存在）。")
    parser.add_argument("--native-double-probe", action="store_true", help="独立 CS_DBLCLKS 原生消息探针；不注入输入。")
    args = parser.parse_args(argv)
    (run_native_double_probe if args.native_double_probe else run)(args.output)


if __name__ == "__main__":
    main()
