"""A one-shot Windows hotkey for demonstrating in the foreground application."""
from __future__ import annotations

import os
from threading import Event, Lock, Thread
from time import monotonic, sleep


SHORTCUT = "Ctrl+Alt+F8"


WINDOWS = os.name == "nt"


def window_pair(window):
    if not isinstance(window, dict):
        return None
    handle = window.get("handle", window.get("target_window_handle"))
    pid = window.get("process_id")
    if type(handle) is int and handle > 0 and type(pid) is int and pid > 0:
        return {"handle": handle, "process_id": pid}
    return None


def read_window_identity(handle=None):
    """Observe a real, visible top-level window without binding or focusing it."""
    try:
        import psutil
        import win32gui
        import win32process

        foreground = handle is None
        if foreground:
            handle = win32gui.GetForegroundWindow()
        if (not handle or not win32gui.IsWindowVisible(handle) or win32gui.IsIconic(handle)
                or win32gui.GetAncestor(handle, 2) != handle
                or win32gui.GetClassName(handle) in {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}):
            return None
        title = win32gui.GetWindowText(handle).strip()
        if not title or any(name in title for name in (
                "操作学习工作台 · Agent GUI Runtime", "Function Learning Studio · Agent GUI Runtime")):
            return None
        _, pid = win32process.GetWindowThreadProcessId(handle)
        birth = psutil.Process(pid).create_time()
        if (not birth or pid == os.getpid() or win32process.GetWindowThreadProcessId(handle)[1] != pid
                or (foreground and win32gui.GetForegroundWindow() != handle)):
            return None
        return {"handle": handle, "process_id": pid, "process_create_time": birth}
    except Exception:
        # Includes a disappeared window, an unavailable backend and access denied.
        return None


class WindowsRecordingHotkey:
    """Register one chord for one teaching session. No keyboard hook or text capture."""

    def __init__(self, pressed):
        self.pressed = pressed
        self.closed = Event()
        self.ready = Event()
        self.busy = Lock()
        self.error = None
        self.thread = Thread(target=self._listen, name="function-studio-hotkey", daemon=True)

    def start(self):
        if not WINDOWS:
            raise ValueError("桌面录制快捷键仅适用于 Windows。")
        self.thread.start()
        self.ready.wait()
        if self.error is not None:
            raise ValueError(self.error)

    def close(self):
        self.closed.set()
        if self.thread.is_alive():
            self.thread.join()

    def _deliver(self, foreground):
        try:
            if not self.closed.is_set():
                self.pressed(foreground)
        finally:
            self.busy.release()

    def _listen(self):
        import ctypes
        from ctypes import wintypes

        registered = False
        try:
            user = ctypes.WinDLL("user32", use_last_error=True)
            user.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
            user.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
            # ctypes' wintypes.MSG omits the final lPrivate member (on 32-bit
            # Windows the padding does not cover it). Use the full native layout.
            class Message(ctypes.Structure):
                _fields_ = [("hwnd", wintypes.HWND), ("message", wintypes.UINT),
                            ("wParam", wintypes.WPARAM), ("lParam", wintypes.LPARAM),
                            ("time", wintypes.DWORD), ("pt", wintypes.POINT), ("lPrivate", wintypes.DWORD)]

            user.PeekMessageW.argtypes = [ctypes.POINTER(Message), wintypes.HWND, wintypes.UINT,
                                          wintypes.UINT, wintypes.UINT]
            registered = bool(user.RegisterHotKey(None, 1, 0x4000 | 0x0002 | 0x0001, 0x77))
            if not registered:
                self.error = "无法启用 Ctrl+Alt+F8，可能已被其他程序占用。可使用工作台里的录制按钮。"
                return
            self.ready.set()
            msg = Message()
            while not self.closed.is_set():
                while user.PeekMessageW(ctypes.byref(msg), None, 0x0312, 0x0312, 1):
                    if msg.wParam == 1 and not self.closed.is_set() and self.busy.acquire(blocking=False):
                        foreground = read_window_identity()
                        Thread(target=self._deliver, args=(foreground,), name="function-studio-control",
                               daemon=True).start()
                self.closed.wait(0.04)
        except Exception:
            self.error = "系统录制快捷键不可用，请使用工作台里的录制按钮。"
        finally:
            if registered:
                user.UnregisterHotKey(None, 1)
            self.ready.set()


class RecordingShortcut:
    """Freeze the user's selected draft and control only this one demonstration."""

    def __init__(self, studio):
        self.studio = studio
        self.registration = None
        self.binding = None
        self.message = ""

    def close(self, message=""):
        previous, self.registration = self.registration, None
        self.binding = None
        self.message = message
        if previous is not None:
            previous.close()

    def arm(self, request):
        studio = self.studio
        target = window_pair(studio._status.get("target"))
        supplied = request.get("target")
        if (studio._status.get("target") is not None and target is None
                or (supplied is not None and (supplied != target or window_pair(supplied) != target))):
            raise ValueError("选定的应用窗口已改变，请刷新后再准备录制。")
        mode = request.get("click_kind")
        if mode not in ("auto", "single", "double"):
            raise ValueError("录制模式必须是自动、单击或双击。")
        identity = read_window_identity(supplied["handle"]) if supplied else None
        if supplied and window_pair(identity) != supplied:
            raise ValueError("选定窗口已关闭或无法辨认，请重新选择。")
        binding = {"draft_id": studio.draft["draft_id"], "revision_sha256": studio.draft.get("revision_sha256"),
                   "draft_edit_token": studio._draft_edit_token(), "session": studio.session,
                   "directory": studio.session.session, "initial_target": target, "target": identity,
                   "mode": mode, "stage": "armed", "recording_id": None}
        registration = WindowsRecordingHotkey(lambda foreground: self._pressed(binding, foreground))
        registration.start()
        self.binding, self.registration = binding, registration
        self.message = ("切换到选定窗口，按 Ctrl+Alt+F8 开始录制。" if supplied else
                        "切换到要示范的窗口，按 Ctrl+Alt+F8 开始录制。")

    def snapshot(self, ready):
        binding = self.binding
        studio = self.studio
        if binding:
            draft = studio.draft or {}
            if getattr(self.registration, "error", None):
                self.close(self.registration.error)
            elif (not ready or studio.session is not binding["session"]
                    or studio.session.session != binding["directory"]
                    or draft.get("draft_id") != binding["draft_id"]
                    or draft.get("revision_sha256") != binding["revision_sha256"]
                    or draft.get("retake") or (binding["stage"] in ("armed", "selecting")
                        and studio._draft_edit_token() != binding["draft_edit_token"])):
                self.close("草稿、窗口或连接已改变，录制快捷键已取消。")
            elif binding["stage"] in ("armed", "selecting"):
                current = window_pair(studio._status.get("target"))
                allowed = [binding["initial_target"]]
                if binding["stage"] == "selecting":
                    allowed.append(window_pair(binding["target"]))
                if current not in allowed:
                    self.close("选定窗口已改变，录制快捷键已取消。")
            elif binding["recording_id"] and not studio.pending:
                if studio.recording.get("recording_id") != binding["recording_id"]:
                    # The host publishes the durable receipt before the status
                    # report. A previous recording in status is not a refusal.
                    request_id = studio.draft.get("recording_start_request_id")
                    if request_id and studio.session.result(request_id).get("status") == "failed":
                        self.close("本次录制未能启动，请查看工作台消息。")
                elif studio.recording.get("state") == "stopped":
                    self.close("本次录制已结束。")
                elif studio.recording.get("state") in ("recording", "paused"):
                    self.message = "按 Ctrl+Alt+F8 结束本次录制。"
        return {"armed": self.binding is not None, "shortcut": SHORTCUT, "message": self.message}

    def _command(self, binding, command, purpose):
        """Send once, then poll that original receipt while the binding is live."""
        studio = self.studio
        with studio.lock, studio._storage():
            if self.binding is not binding:
                return None
            if (read_window_identity() != binding["target"]
                    or (purpose == "select" and window_pair(studio.session.status().get("target"))
                        != binding["initial_target"])):
                raise ValueError("前台窗口已改变，录制尚未开始。")
            request_id = studio._submit(command, purpose)
        deadline = monotonic() + 10
        while True:
            with studio.lock, studio._storage():
                if self.binding is not binding:
                    return None
                receipt = studio.session.result(request_id)
                studio._adopt(request_id, receipt)
                if (receipt.get("status") == "returned"
                        and isinstance(receipt.get("result"), dict)
                        and not receipt.get("error")):
                    return receipt["result"]
                if receipt.get("status") != "pending" or monotonic() >= deadline:
                    raise ValueError("窗口操作的结果尚未确认。请回工作台查看原记录。")
            sleep(0.1)

    def _await_selected_target(self, binding, expected):
        deadline = monotonic() + 10
        studio = self.studio
        while monotonic() < deadline:
            with studio.lock, studio._storage():
                if self.binding is not binding:
                    return False
                state = studio.state()
                if self.binding is not binding:
                    return False
                if read_window_identity() != expected:
                    raise ValueError("前台窗口已改变，录制尚未开始。")
                if window_pair(state["session"]["window"]) == window_pair(expected):
                    return True
            sleep(0.05)
        raise ValueError("窗口绑定状态尚未确认，请回工作台查看原记录。")

    def _pressed(self, binding, foreground):
        studio = self.studio
        try:
            with studio.lock, studio._storage():
                if self.binding is not binding:
                    return
                state = studio.state()
                if self.binding is not binding or studio.pending:
                    return
                if binding["stage"] == "started":
                    if (not binding["recording_id"] or studio.recording.get("recording_id") != binding["recording_id"]
                            or "stop_recording" not in state["actions"]):
                        return
                    self.close("正在结束本次录制。")
                    studio.action({"action": "stop_recording", "draft_id": binding["draft_id"],
                                   "revision_sha256": binding["revision_sha256"]})
                    self.message = "结束请求已提交，请回工作台查看记录。"
                    return
                if binding["stage"] != "armed":
                    return
                if not foreground or (binding["target"] and binding["target"] != foreground):
                    self.message = "请切换到要示范的应用窗口，再按 Ctrl+Alt+F8。"
                    return
                if foreground != read_window_identity():
                    self.message = "前台窗口已改变，请在要示范的窗口再按一次快捷键。"
                    return
                binding.update(stage="selecting", target=foreground)
            if binding["initial_target"] != window_pair(foreground):
                found = self._command(binding, {"kind": "discover"}, "discover")
                if found is None:
                    return
                pair = window_pair(foreground)
                if sum(window_pair(w) == pair for w in found.get("running_windows", [])) != 1:
                    raise ValueError("无法在可操作的窗口中确认当前应用，请在工作台选择窗口。")
                selected = self._command(binding, {"kind": "select", **pair,
                                         "expected_window_identity": foreground}, "select")
                if selected is None:
                    return
                if selected.get("status") != "bound_foreground" or window_pair(selected.get("window")) != pair:
                    raise ValueError("未能确认前台窗口，录制尚未开始。")
                if not self._await_selected_target(binding, foreground):
                    return
            with studio.lock, studio._storage():
                if self.binding is not binding:
                    return
                state = studio.state()
                if self.binding is not binding:
                    return
                if (read_window_identity() != foreground
                        or window_pair(studio._status.get("target")) != window_pair(foreground)
                        or "start_recording" not in state["actions"]):
                    raise ValueError("前台窗口或任务状态已改变，录制尚未开始。")
                binding["stage"] = "started"
                studio.action({"action": "start_recording", "draft_id": binding["draft_id"],
                               "revision_sha256": binding["revision_sha256"], "click_kind": binding["mode"]},
                              shortcut_target=foreground)
                binding["recording_id"] = studio.draft["recording_id"]
                self.message = "开始请求已提交。在示范结束后再次按 Ctrl+Alt+F8。"
        except Exception as error:
            with studio.lock:
                if self.binding is binding:
                    self.close(str(error) or "录制控制未完成，请回工作台查看。")
                elif self.binding is None:
                    self.message = str(error) or "录制控制未完成，请回工作台查看。"
