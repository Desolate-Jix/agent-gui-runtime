"""Read a shared Windows frame's packaged content identity, never infer it.

ApplicationFrameHost's executable is not its content application's identity.
Only unique, stable, visible descendant content with real Windows package APIs
can supply the optional evidence. Unavailable evidence remains unavailable.
"""
from copy import deepcopy
from pathlib import PureWindowsPath


PACKAGE_FIELDS = frozenset({"application_user_model_id", "package_family_name"})
APPLICATION_FIELDS = frozenset({"executable_name", "window_class"}) | PACKAGE_FIELDS


def shared_application_host(executable):
    return type(executable) is str and PureWindowsPath(executable).name.casefold() == "applicationframehost.exe"


def package_scope(application):
    values = {key: application.get(key) for key in PACKAGE_FIELDS}
    if (any(type(value) is not str or not value.strip() or len(value) > 260 for value in values.values())
            or values["application_user_model_id"].split("!", 1)[0].casefold() != values["package_family_name"].casefold()
            or "!" not in values["application_user_model_id"]
            or not values["application_user_model_id"].split("!", 1)[1].strip()):
        return None
    return {key: value.casefold() for key, value in values.items()}


def validate_package_fact(value):
    if (type(value) is not dict or set(value) != PACKAGE_FIELDS | {"process_id", "process_create_time"}
            or type(value.get("process_id")) is not int or value["process_id"] <= 0
            or type(value.get("process_create_time")) not in (int, float)
            or not 0 < value["process_create_time"] < float("inf")):
        return None
    scope = package_scope(value)
    return {**scope, "process_id": value["process_id"],
        "process_create_time": float(value["process_create_time"])} if scope else None


def application_from_native_fact(fact):
    application = {"executable_name": PureWindowsPath(fact["executable_path"]).name.casefold()}
    if shared_application_host(application["executable_name"]):
        package = package_scope(fact.get("packaged_application") or {})
        if package is not None:
            application.update(package)
    return application


def _content_processes(handle, root_pid):
    import win32gui
    import win32process
    if not win32gui.IsWindow(handle) or win32process.GetWindowThreadProcessId(handle)[1] != root_pid:
        raise ValueError("packaged_application_root_changed")
    processes = set()

    def collect(child, _unused):
        if win32gui.IsWindowVisible(child) and win32gui.GetAncestor(child, 2) == handle:
            left, top, right, bottom = win32gui.GetWindowRect(child)
            pid = win32process.GetWindowThreadProcessId(child)[1]
            if right > left and bottom > top and pid != root_pid:
                processes.add(pid)

    win32gui.EnumChildWindows(handle, collect, None)
    if win32process.GetWindowThreadProcessId(handle)[1] != root_pid:
        raise ValueError("packaged_application_root_changed")
    return sorted(processes)


def _process_package(pid):
    import ctypes
    from ctypes import wintypes
    import psutil
    import win32api
    from app.core.window_manager import WindowManager

    process = psutil.Process(pid)
    created = process.create_time()
    # Reuse the maintained package-family reader; both are process APIs,
    # unrelated to titles, executable-name guesses or a caller declaration.
    family = WindowManager._windows_package_family(pid)
    if not family:
        return None
    native = win32api.OpenProcess(0x1000, False, pid)
    try:
        query = ctypes.WinDLL("kernel32").GetApplicationUserModelId
        query.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.UINT), wintypes.LPWSTR)
        query.restype = wintypes.LONG
        length = wintypes.UINT(0)
        if query(int(native), ctypes.byref(length), None) != 122 or not 2 <= length.value <= 261:
            return None
        output = ctypes.create_unicode_buffer(length.value)
        if query(int(native), ctypes.byref(length), output) != 0 or process.create_time() != created:
            return None
        return validate_package_fact({"application_user_model_id": output.value,
            "package_family_name": family, "process_id": pid, "process_create_time": created})
    finally:
        native.Close()


def read_window_package(handle, root_pid):
    """Return one stable package fact, or None without manufacturing an identity."""
    try:
        snapshots = []
        for _ in range(2):
            pids = _content_processes(handle, root_pid)
            if len(pids) != 1:
                return None
            fact = _process_package(pids[0])
            if fact is None or pids != _content_processes(handle, root_pid):
                return None
            snapshots.append(fact)
        if snapshots[0] != snapshots[1]:
            return None
        return deepcopy(snapshots[0])
    except Exception:
        # This optional OS observation grants no authority. In particular,
        # psutil.Error and pywintypes.error must not invalidate a separately
        # proven base native identity; semantic admission rejects missing data.
        return None


__all__ = ["APPLICATION_FIELDS", "PACKAGE_FIELDS", "package_scope", "read_window_package",
    "shared_application_host", "validate_package_fact", "application_from_native_fact"]
