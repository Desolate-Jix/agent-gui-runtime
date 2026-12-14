"""Real package-observation composition; only Windows observation leaves are fake."""
from copy import deepcopy
import ctypes
from types import SimpleNamespace

import psutil
import pytest
import pywintypes

from app.agent import packaged_application_identity as package
from app.agent.native_identity import WindowsNativeIdentityReader, validate_native_identity_fact


HANDLE, HOST_PID, CONTENT_PID = 101, 202, 303
HOST_EXE = r"C:\Windows\System32\ApplicationFrameHost.exe"
FAMILY = "Microsoft.WindowsCalculator_8wekyb3d8bbwe"
AUMID = FAMILY + "!App"


def fact(*, pid=CONTENT_PID, family=FAMILY, created=15.5):
    return {"application_user_model_id": family.casefold() + "!app",
        "package_family_name": family.casefold(), "process_id": pid, "process_create_time": created}


def reader(executable=HOST_EXE):
    bound = SimpleNamespace(handle=HANDLE, process_id=HOST_PID)
    process = SimpleNamespace(exe=lambda: executable, create_time=lambda: 8.25)
    return WindowsNativeIdentityReader(window_manager=SimpleNamespace(get_bound_window=lambda: bound),
        process_factory=lambda pid: process if pid == HOST_PID else pytest.fail("Wrong root process"))


def test_unique_visible_owned_content_composes_into_native_reader_and_validator(monkeypatch):
    import win32gui
    import win32process
    # Repeated same-process children dedupe; hidden, foreign-root, zero-area and
    # frame-owned descendants cannot turn into alternative package candidates.
    children = {1: (CONTENT_PID, True, HANDLE, (1, 1, 50, 50)),
        2: (CONTENT_PID, True, HANDLE, (2, 2, 20, 20)),
        3: (404, False, HANDLE, (1, 1, 50, 50)),
        4: (505, True, 999, (1, 1, 50, 50)),
        5: (606, True, HANDLE, (1, 1, 1, 1)),
        6: (HOST_PID, True, HANDLE, (1, 1, 50, 50))}
    monkeypatch.setattr(win32gui, "IsWindow", lambda hwnd: hwnd == HANDLE)
    monkeypatch.setattr(win32gui, "IsWindowVisible", lambda hwnd: children[hwnd][1])
    monkeypatch.setattr(win32gui, "GetAncestor", lambda hwnd, flag: children[hwnd][2])
    monkeypatch.setattr(win32gui, "GetWindowRect", lambda hwnd: children[hwnd][3])
    monkeypatch.setattr(win32gui, "EnumChildWindows", lambda hwnd, callback, arg:
        [callback(child, arg) for child in children])
    monkeypatch.setattr(win32process, "GetWindowThreadProcessId", lambda hwnd:
        (77, HOST_PID if hwnd == HANDLE else children[hwnd][0]))
    observations = []
    def observe(pid):
        observations.append(pid)
        return fact()
    monkeypatch.setattr(package, "_process_package", observe)
    observed = reader().read_identity(HANDLE)
    assert observations == [CONTENT_PID, CONTENT_PID]
    assert observed["status"] == "observed" and observed["process_id"] == HOST_PID
    assert observed["packaged_application"] == fact()
    validated = validate_native_identity_fact(observed, target_window_handle=HANDLE,
        expected_process_id=HOST_PID, expected_executable_path=HOST_EXE.casefold())
    assert validated == observed
    observed["packaged_application"]["package_family_name"] = "caller mutation"
    assert validated["packaged_application"] == fact()


@pytest.mark.parametrize("pids", [[], [CONTENT_PID, 404]])
@pytest.mark.parametrize("second_package", [FAMILY, "Other.Package_publisher"])
def test_missing_or_multiple_visible_content_processes_never_choose_one(monkeypatch, pids, second_package):
    monkeypatch.setattr(package, "_content_processes", lambda *_: pids)
    monkeypatch.setattr(package, "_process_package", lambda pid:
        fact(pid=pid, family=FAMILY if pid == CONTENT_PID else second_package))
    assert package.read_window_package(HANDLE, HOST_PID) is None


@pytest.mark.parametrize("changes", ["content_disappears", "content_pid", "package", "process_birth", "package_missing"])
def test_two_read_changes_or_missing_package_abstain(monkeypatch, changes):
    pids = iter(([CONTENT_PID], []) if changes == "content_disappears" else
        ([CONTENT_PID], [CONTENT_PID], [404], [404]) if changes == "content_pid" else
        ([CONTENT_PID],) * 4)
    monkeypatch.setattr(package, "_content_processes", lambda *_: next(pids))
    observations = iter((fact(), fact(family="Other.Package_publisher")) if changes == "package" else
        (fact(), fact(created=16.5)) if changes == "process_birth" else
        (fact(), fact(pid=404)) if changes == "content_pid" else
        (fact(), None) if changes == "package_missing" else (fact(), fact()))
    monkeypatch.setattr(package, "_process_package", lambda _pid: next(observations))
    assert package.read_window_package(HANDLE, HOST_PID) is None


@pytest.mark.parametrize("error", [psutil.NoSuchProcess(CONTENT_PID), psutil.AccessDenied(CONTENT_PID),
    OSError("observation failed"), RuntimeError("window changed"), ImportError("API unavailable"),
    pywintypes.error(5, "EnumChildWindows", "Access denied")])
@pytest.mark.parametrize("leaf", ["_content_processes", "_process_package"])
def test_os_observation_errors_omit_optional_package_without_fabricating_or_erasing_base_identity(monkeypatch, error, leaf):
    monkeypatch.setattr(package, "_content_processes", lambda *_: [CONTENT_PID])
    monkeypatch.setattr(package, "_process_package", lambda *_: fact())
    def fail(*_):
        raise error
    monkeypatch.setattr(package, leaf, fail)
    assert package.read_window_package(HANDLE, HOST_PID) is None
    observed = reader().read_identity(HANDLE)
    assert observed["status"] == "observed" and observed["process_id"] == HOST_PID
    assert "packaged_application" not in observed
    assert validate_native_identity_fact(observed, target_window_handle=HANDLE) == observed


def test_normal_executable_never_queries_package_apis_and_rejects_attached_package_fact(monkeypatch):
    def forbidden(*_):
        pytest.fail("A normal executable must not query Windows package identity")
    monkeypatch.setattr(package, "_content_processes", forbidden)
    monkeypatch.setattr(package, "_process_package", forbidden)
    observed = reader(r"C:\Tools\ordinary.exe").read_identity(HANDLE)
    assert observed["status"] == "observed" and "packaged_application" not in observed
    assert validate_native_identity_fact({**observed, "packaged_application": fact()}, target_window_handle=HANDLE) is None


@pytest.mark.parametrize("mutate", [lambda value: value.update(process_id=True),
    lambda value: value.update(process_create_time=float("nan")),
    lambda value: value.update(process_create_time=float("inf")),
    lambda value: value.update(application_user_model_id=FAMILY + "!"),
    lambda value: value.update(application_user_model_id="Other.Package_publisher!App"),
    lambda value: value.update(extra="caller authority")])
def test_invalid_package_facts_are_rejected_instead_of_silently_preserved(mutate):
    value = fact()
    mutate(value)
    assert package.validate_package_fact(value) is None
    observed = {"contract_version": "windows_native_identity_observation_v1", "provider": "windows_native_identity",
        "status": "observed", "target_window_handle": HANDLE, "process_id": HOST_PID,
        "process_create_time": 8.25, "executable_path": HOST_EXE, "packaged_application": value}
    assert validate_native_identity_fact(observed, target_window_handle=HANDLE) is None


@pytest.mark.parametrize("change", ["stable", "process_birth", "aumid_api_failure"])
def test_process_package_combines_real_reader_with_native_package_api_results_and_closes_handle(monkeypatch, change):
    import win32api
    from app.core.window_manager import WindowManager
    created = iter((15.5, 16.5) if change == "process_birth" else (15.5, 15.5))
    monkeypatch.setattr(psutil, "Process", lambda pid: SimpleNamespace(create_time=lambda: next(created)))
    monkeypatch.setattr(WindowManager, "_windows_package_family", staticmethod(lambda pid: FAMILY))
    closed = []
    class NativeHandle:
        def __int__(self): return 919
        def Close(self): closed.append(True)
    monkeypatch.setattr(win32api, "OpenProcess", lambda access, inherit, pid: NativeHandle())
    calls = []
    class Query:
        def __call__(self, handle, length, output):
            calls.append((handle, output is not None))
            if output is None:
                length._obj.value = len(AUMID) + 1
                return 122
            output.value = AUMID
            return 5 if change == "aumid_api_failure" else 0
    monkeypatch.setattr(ctypes, "WinDLL", lambda name: SimpleNamespace(GetApplicationUserModelId=Query()))
    result = package._process_package(CONTENT_PID)
    assert result == (fact() if change == "stable" else None)
    assert calls == [(919, False), (919, True)] and closed == [True]
