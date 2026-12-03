"""Narrow, clipboard-free keyboard entry into a proven blank Excel rectangle.

``prepare_excel_grid`` does read-only native-object-model preflight before focus.
After the caller's ordinary gated click, call ``prepared.write(type_unicode,
press_key, verify_target, cancelled=...)`` on the same thread. Key callbacks take
``Tab``, ``Down`` or ``Left``. Call ``close`` if the ordinary click fails. This
module never starts Excel, assigns a COM property, or grants input permission.
"""
from __future__ import annotations

import ctypes
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
import re
import time
from threading import get_ident
from typing import Any, Callable

from modules.click.geometry import resolve_window_and_screen_point


class ExcelGridError(RuntimeError):
    def __init__(self, code: str, *, input_attempted: bool = False,
                 input_unknown: bool = False, completed_cells: int = 0,
                 phase: str = "prepare"):
        super().__init__(code)
        self.code = code
        self.input_attempted = input_attempted
        self.input_unknown = input_unknown
        self.completed_cells = completed_cells
        self.phase = phase


_NUMBER = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?\Z")
_FUNCTIONS = frozenset({"AVERAGEIFS", "AVERAGEIF", "AVERAGE", "SUM", "SUMIF",
    "SUMIFS", "COUNT", "COUNTIF", "COUNTIFS", "MIN", "MAX", "IF", "ROUND"})
_SETTLE_SECONDS = 0.5
_POLL_SECONDS = 0.01


def _busy(exc: Exception) -> bool:
    return getattr(exc,"hresult",exc.args[0] if exc.args else None) in {-2147418111,-2147417846}


class _ExcelBusy(RuntimeError):
    hresult = -2147417846


def _parse(text: str) -> tuple[tuple[str, ...], ...]:
    if type(text) is not str or not text or len(text) > 65536 or "\r" in text.replace("\r\n", ""):
        raise ExcelGridError("excel_grid_text_unsupported")
    normalized = text.replace("\r\n", "\n")
    if normalized.endswith("\n"):
        normalized = normalized[:-1]
    rows = tuple(tuple(row.split("\t")) for row in normalized.split("\n"))
    width = len(rows[0])
    if len(rows) * width > 512 or any(len(row) != width for row in rows):
        raise ExcelGridError("excel_grid_shape_unsupported")
    if not any(value for row in rows for value in row):
        raise ExcelGridError("excel_grid_empty_payload")
    for row in rows:
        for value in row:
            if len(value) > 4096 or value != value.strip() or any(not c.isprintable() for c in value):
                raise ExcelGridError("excel_grid_value_unsupported")
            if value.startswith("="):
                # The first supported use is local ASCII summary formulas, not
                # external workbooks, DDE, array/spill or network functions.
                if (not value.isascii() or len(value) == 1 or any(c in value for c in "[]!|\\{}#@;")
                        or value.count('"') % 2
                        or any(name.upper() not in _FUNCTIONS for name in re.findall(r"([A-Za-z_][A-Za-z_0-9.]*)\s*\(", value))):
                    raise ExcelGridError("excel_grid_formula_unsupported")
            elif value and (value[0] in "'+@" or value.startswith("-") and not _NUMBER.fullmatch(value)
                    or re.fullmatch(r"[0-9][0-9./-]*", value) and not _NUMBER.fullmatch(value)):
                raise ExcelGridError("excel_grid_coercion_unsupported")
            if _NUMBER.fullmatch(value) and len(value.replace("-", "").replace(".", "").lstrip("0")) > 15:
                raise ExcelGridError("excel_grid_number_precision_unsupported")
    return rows


def _address(row: int, column: int) -> str:
    letters = ""
    while column:
        column, remainder = divmod(column - 1, 26)
        letters = chr(65 + remainder) + letters
    return f"${letters}${row}"


def _false(value: Any) -> bool:
    return value is False or type(value) is int and value == 0


def _safe_cell(session: Any, row: int, column: int, *, blank: bool = True) -> Any:
    cell = session.cell(row, column)
    if (not _false(cell.MergeCells) or not _false(cell.EntireRow.Hidden)
            or not _false(cell.EntireColumn.Hidden) or not _false(cell.HasArray)):
        raise ExcelGridError("excel_grid_cell_not_plain_visible")
    if cell.ListObject is not None:
        raise ExcelGridError("excel_grid_table_unsupported")
    spill = session.has_spill(cell)
    if not _false(spill):
        raise ExcelGridError("excel_grid_spill_unsupported")
    if blank and (not _false(cell.HasFormula) or cell.Value2 is not None):
        raise ExcelGridError("excel_grid_target_occupied")
    return cell


def _region(session: Any, start: tuple[int, int], rows: int, columns: int) -> None:
    r, c = start
    # Every Tab must have a known cell to the right, including the final commit.
    if r < 1 or c < 1 or r + rows - 1 > session.row_count or c + columns > session.column_count:
        raise ExcelGridError("excel_grid_bounds_unsupported")
    filtered = session.filter_bounds()
    if filtered is not None:
        top, left, bottom, right = filtered
        if r <= bottom and r + rows - 1 >= top and c <= right and c + columns - 1 >= left:
            raise ExcelGridError("excel_grid_filter_range_unsupported")
    for row in range(r, r + rows):
        for col in range(c, c + columns):
            _safe_cell(session, row, col)
        # Navigation only: an occupied right-hand guard is allowed, but merged
        # or hidden navigation cells could make Tab jump unpredictably.
        _safe_cell(session, row, c + columns, blank=False)


def _matches(cell: Any, expected: str) -> bool:
    if expected.startswith("="):
        return cell.HasFormula is True and cell.Formula == expected
    if not _false(cell.HasFormula):
        return False
    value = cell.Value2
    if expected == "":
        return value is None
    if _NUMBER.fullmatch(expected):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return False
        try:
            return Decimal(str(value)) == Decimal(expected)
        except InvalidOperation:
            return False
    return type(value) is str and value == expected


@dataclass
class PreparedExcelGrid:
    _session: Any = field(repr=False)
    values: tuple[tuple[str, ...], ...]
    start: tuple[int, int]
    _thread: int = field(default_factory=get_ident, repr=False)
    _consumed: bool = field(default=False, init=False, repr=False)
    _attempted: bool = field(default=False, init=False, repr=False)
    _inflight: bool = field(default=False, init=False, repr=False)
    _completed: int = field(default=0, init=False, repr=False)
    _phase: str = field(default="before_input", init=False, repr=False)

    def close(self) -> None:
        if self._session is not None and get_ident() == self._thread:
            session, self._session = self._session, None
            session.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def write(self, type_unicode: Callable[[str], Any], press_key: Callable[[str], Any],
              verify_target: Callable[[], Any], *, cancelled: Callable[[], bool] | None = None) -> dict[str, Any]:
        if self._consumed or self._session is None or get_ident() != self._thread:
            raise ExcelGridError("excel_grid_preparation_not_live")
        if not all(callable(f) for f in (type_unicode, press_key, verify_target)):
            raise ExcelGridError("excel_grid_callbacks_required")
        self._consumed = True
        session = self._session
        rows, columns = len(self.values), len(self.values[0])
        typed = 0

        def guard(expected=None, *, editing=False):
            self._phase = "commit_pending" if editing else "target_check"
            if cancelled is not None and cancelled():
                raise ExcelGridError("excel_grid_cancelled")
            if verify_target() is False:
                raise ExcelGridError("excel_grid_target_changed")
            session.guard(foreground=True, editing=editing)
            if expected is not None and session.selection() != expected:
                raise ExcelGridError("excel_grid_active_cell_changed")
            if cancelled is not None and cancelled():
                raise ExcelGridError("excel_grid_cancelled")

        def send(callback, value, phase):
            self._phase = phase
            self._attempted = self._inflight = True
            if callback(value) is False:
                raise ExcelGridError("excel_grid_dispatch_not_confirmed")

        def settle(before, after, entered=None):
            deadline=time.monotonic()+_SETTLE_SECONDS
            while True:
                try:
                    guard()
                    actual=session.selection()
                    if actual not in {before,after}:
                        raise ExcelGridError("excel_grid_active_cell_changed")
                    if actual == after:
                        if entered is None:
                            return
                        r,c,value=entered
                        cell=session.cell(r,c)
                        if _matches(cell,value):
                            return
                        if not _false(cell.HasFormula) or cell.Value2 is not None:
                            raise ExcelGridError("excel_grid_result_mismatch")
                except Exception as exc:
                    if not _busy(exc):
                        raise
                if time.monotonic() >= deadline:
                    raise ExcelGridError("excel_grid_settle_timeout")
                time.sleep(_POLL_SECONDS)

        def navigate(key, before, after):
            guard(before)
            send(press_key, key, "navigation")
            settle(before,after)
            self._inflight = False

        try:
            guard(self.start)
            _region(session, self.start, rows, columns)
            for ri, values in enumerate(self.values):
                row = self.start[0] + ri
                for ci, value in enumerate(values):
                    column = self.start[1] + ci
                    guard((row, column))
                    _safe_cell(session, row, column)
                    if value:
                        send(type_unicode, value, "typing")
                    # Excel may reject COM reads while editing. Recheck physical
                    # identity and the caller gate before Tab, then read COM only
                    # after commit. Never retry text or a failed/unknown commit.
                    guard(editing=True)
                    send(press_key, "Tab", "commit")
                    self._phase = "result_verification"
                    settle((row,column),(row,column+1),(row,column,value))
                    self._inflight = False
                    self._completed += 1
                    typed += bool(value)
                if ri < rows - 1:
                    right = self.start[1] + columns
                    navigate("Down", (row, right), (row + 1, right))
                    for column in range(right, self.start[1], -1):
                        navigate("Left", (row + 1, column), (row + 1, column - 1))
            end = (self.start[0] + rows - 1, self.start[1] + columns - 1)
            return {"typed": True, "input_backend": "SendInput+unicode_excel_grid", "clipboard_used": False,
                "grid_rows": rows, "grid_columns": columns, "start_cell": _address(*self.start),
                "end_cell": _address(*end), "cells_verified": self._completed, "typed_cells": typed,
                "final_cell_verified": True, "final_active_cell": _address(end[0], end[1] + 1)}
        except Exception as exc:
            error = exc if isinstance(exc, ExcelGridError) else ExcelGridError("excel_grid_operation_failed")
            error.input_attempted = self._attempted
            error.input_unknown = self._inflight
            error.completed_cells = self._completed
            error.phase = self._phase
            if error is exc:
                raise
            raise error from exc
        finally:
            self.close()


class _NativeExcel:
    """Read-only Excel OM obtained from this HWND's EXCEL7 native object."""
    def __init__(self, bound, x, y):
        self._owned_com = False
        self._legacy_arrays = False
        self._window = self._app = self._sheet = self._book = self._pointer = None
        try:
            import pythoncom
            import win32gui
            import win32process
            from ctypes import wintypes
            from comtypes import GUID
            from comtypes.automation import IDispatch
            from comtypes.client.dynamic import Dispatch
            self._pythoncom, self._gui, self._process = pythoncom, win32gui, win32process
            try:
                pythoncom.CoInitializeEx(pythoncom.COINIT_APARTMENTTHREADED)
                self._owned_com = True
            except pythoncom.com_error as exc:
                if exc.hresult != -2147417850:  # Existing caller apartment is MTA.
                    raise
            self._handle, self._pid = int(bound.handle), int(bound.process_id)
            self._rect = tuple(int(v) for v in (bound.rect.left, bound.rect.top, bound.rect.right, bound.rect.bottom))
            self._physical(False)
            point = resolve_window_and_screen_point(bound=bound, x=x, y=y)
            self._point = point["screen_x"], point["screen_y"]
            grids=[]
            def child(hwnd, _):
                if win32gui.GetClassName(hwnd) == "EXCEL7" and win32process.GetWindowThreadProcessId(hwnd)[1] == self._pid:
                    left,top,right,bottom=win32gui.GetWindowRect(hwnd)
                    if left <= self._point[0] < right and top <= self._point[1] < bottom:
                        grids.append(hwnd)
            win32gui.EnumChildWindows(self._handle, child, None)
            if len(grids) != 1:
                raise ExcelGridError("excel_grid_point_not_unique")
            self._grid = grids[0]
            pointer = ctypes.POINTER(IDispatch)()
            native = ctypes.OleDLL("oleacc").AccessibleObjectFromWindow
            native.argtypes=(wintypes.HWND,wintypes.DWORD,ctypes.POINTER(GUID),ctypes.POINTER(ctypes.POINTER(IDispatch)))
            native.restype=ctypes.c_long
            if native(self._grid,0xFFFFFFF0,ctypes.byref(IDispatch._iid_),ctypes.byref(pointer)) != 0 or not pointer:
                raise ExcelGridError("excel_grid_native_object_unavailable")
            self._pointer=pointer
            self._window=Dispatch(pointer)
            self._app=self._window.Application
            self._book=self._app.ActiveWorkbook
            self._sheet=self._app.ActiveSheet
            self._book_id=str(self._book.FullName)
            self._sheet_id=(str(self._sheet.CodeName),str(self._sheet.Name))
            self.guard(foreground=False)
            cell=self._window.RangeFromPoint(*self._point)
            if (cell is None or int(cell.CountLarge) != 1 or self._sheet_identity(cell.Worksheet) != self._sheet_id
                    or str(cell.Worksheet.Parent.FullName) != self._book_id):
                raise ExcelGridError("excel_grid_point_not_cell")
            self.start=(int(cell.Row),int(cell.Column))
            self.row_count=int(self._sheet.Rows.Count)
            self.column_count=int(self._sheet.Columns.Count)
        except ExcelGridError:
            self.close()
            raise
        except Exception as exc:
            self.close()
            raise ExcelGridError("excel_grid_native_unavailable") from exc

    @staticmethod
    def _sheet_identity(sheet):
        return str(sheet.CodeName),str(sheet.Name)

    def _physical(self, foreground):
        from app.core.window_manager import WindowManager
        gui,process=self._gui,self._process
        if (not gui.IsWindow(self._handle) or gui.GetClassName(self._handle) != "XLMAIN"
                or process.GetWindowThreadProcessId(self._handle)[1] != self._pid
                or tuple(WindowManager._capture_surface_rect(self._handle,gui=gui)) != self._rect):
            raise ExcelGridError("excel_grid_bound_window_changed")
        if foreground and gui.GetForegroundWindow() != self._handle:
            raise ExcelGridError("excel_grid_foreground_changed")

    def _keyboard_focus(self):
        from ctypes import wintypes
        class Info(ctypes.Structure):
            _fields_=[("cbSize",wintypes.DWORD),("flags",wintypes.DWORD),
                *[(name,wintypes.HWND) for name in ("active","focus","capture","menu","move","caret")],
                ("rect",wintypes.RECT)]
        info=Info();info.cbSize=ctypes.sizeof(info)
        api=ctypes.WinDLL("user32",use_last_error=True).GetGUIThreadInfo
        api.argtypes=(wintypes.DWORD,ctypes.POINTER(Info));api.restype=wintypes.BOOL
        thread=self._process.GetWindowThreadProcessId(self._handle)[0]
        if not api(thread,ctypes.byref(info)) or info.flags & 0x1c:
            raise ExcelGridError("excel_grid_keyboard_focus_unknown")
        focus=int(info.focus or 0)
        if focus == self._grid or self._gui.IsChild(self._grid,focus):
            return
        # Excel's in-cell editor can be a sibling EXCEL6. The formula bar and
        # Name Box are outside the grid and must never receive these keys.
        if focus and self._gui.IsChild(self._handle,focus) and self._gui.GetClassName(focus)=="EXCEL6":
            left,top,right,bottom=self._gui.GetWindowRect(focus)
            gl,gt,gr,gb=self._gui.GetWindowRect(self._grid)
            if gl <= left < right <= gr and gt <= top < bottom <= gb:
                return
        raise ExcelGridError("excel_grid_keyboard_focus_changed")

    def guard(self, *, foreground, editing=False):
        self._physical(foreground)
        if foreground:
            self._keyboard_focus()
        if editing:
            return
        if self._app.Ready is not True:
            raise _ExcelBusy("Excel is still consuming its current input")
        if (int(self._window.Hwnd) != self._handle or int(self._app.ActiveWindow.Hwnd) != self._handle
                or int(self._app.Hwnd) != self._handle or self._app.Name != "Microsoft Excel"
                or str(self._app.ActiveWorkbook.FullName) != self._book_id
                or self._sheet_identity(self._app.ActiveSheet) != self._sheet_id
                or int(self._sheet.Type) != -4167 or self._book.ReadOnly is not False
                or not _false(self._sheet.ProtectContents) or self._app.Interactive is not True):
            raise ExcelGridError("excel_grid_workbook_or_sheet_changed")
        self._physical(foreground)

    def cell(self, row, column):
        return self._sheet.Cells.Item(row,column)

    def has_spill(self, cell):
        if self._legacy_arrays:
            return False
        try:
            return cell.HasSpill
        except Exception as exc:
            code=getattr(exc,"hresult",exc.args[0] if exc.args else None)
            if not isinstance(exc,AttributeError) and code not in {-2147352567,-2147352573,-2147352570}:
                raise
            # Perpetual Excel 2019 exposes Version=16, too. A fixed read-only
            # function capability probe, not a version guess, proves that this
            # instance has no dynamic-array engine. Any other result is unknown.
            probe=self._app.Evaluate("IFERROR(ERROR.TYPE(SEQUENCE(1,1)),0)")
            baseline=self._app.Evaluate("SUM(1,1)")
            if (type(probe) not in {int,float} or probe != 5
                    or type(baseline) not in {int,float} or baseline != 2):
                raise ExcelGridError("excel_grid_spill_capability_unknown") from exc
            self._legacy_arrays=True
            return False

    def selection(self):
        selection=self._app.Selection
        if int(selection.CountLarge) != 1 or int(selection.Areas.Count) != 1:
            raise ExcelGridError("excel_grid_selection_not_single_cell")
        cell=self._app.ActiveCell
        if (self._sheet_identity(cell.Worksheet) != self._sheet_id
                or str(cell.Worksheet.Parent.FullName) != self._book_id
                or int(selection.Row) != int(cell.Row) or int(selection.Column) != int(cell.Column)):
            raise ExcelGridError("excel_grid_selection_changed")
        return int(cell.Row),int(cell.Column)

    def filter_bounds(self):
        if not self._sheet.AutoFilterMode:
            return None
        area=self._sheet.AutoFilter.Range
        top,left=int(area.Row),int(area.Column)
        return top,left,top+int(area.Rows.Count)-1,left+int(area.Columns.Count)-1

    def close(self):
        self._window=self._app=self._sheet=self._book=self._pointer=None
        if self._owned_com:
            self._owned_com=False
            self._pythoncom.CoUninitialize()


def _open_excel(bound, x, y):
    return _NativeExcel(bound,x,y)


def prepare_excel_grid(bound, x: int, y: int, text: str) -> PreparedExcelGrid:
    """Read-only preflight. Caller retains focus, input authorization and dispatch.

    Labels, finite <=15-digit numbers and local ASCII formulas are supported.
    Empty TSV fields remain blank but are navigated and verified. Quoted/multiline
    fields, external formulas, tables and occupied/merged/hidden cells reject.
    """
    if type(x) is not int or type(y) is not int or getattr(bound,"process_id",None) is None:
        raise ExcelGridError("excel_grid_bound_point_required")
    values=_parse(text)
    session=_open_excel(bound,x,y)
    try:
        session.guard(foreground=False)
        _region(session,session.start,len(values),len(values[0]))
        return PreparedExcelGrid(session,values,session.start)
    except Exception as exc:
        session.close()
        if isinstance(exc,ExcelGridError):
            raise
        raise ExcelGridError("excel_grid_preflight_unavailable") from exc
