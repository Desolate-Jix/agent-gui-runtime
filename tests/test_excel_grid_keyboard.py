from types import SimpleNamespace

import pytest

from app.core import excel_grid_keyboard as grid


class Cell:
    def __init__(self):
        self.Value2=None
        self.Formula=""
        self.HasFormula=False
        self.HasArray=False
        self.HasSpill=False
        self.MergeCells=False
        self.EntireRow=SimpleNamespace(Hidden=False)
        self.EntireColumn=SimpleNamespace(Hidden=False)
        self.ListObject=None


class Session:
    start=(6,8)
    row_count=100
    column_count=20

    def __init__(self):
        self.cells={}
        self.active=self.start
        self.pending=None
        self.events=[]
        self.closed=0
        self.focus=True
        self.filter=None
        self.stale_reads=[]

    def cell(self,r,c):
        return self.cells.setdefault((r,c),Cell())

    def has_spill(self,cell):
        return cell.HasSpill

    def guard(self,*,foreground,editing=False):
        if foreground and not self.focus:
            raise grid.ExcelGridError("excel_grid_foreground_changed")

    def selection(self):
        if self.stale_reads:
            value=self.stale_reads.pop(0)
            if isinstance(value,Exception):
                raise value
            return value
        return self.active

    def filter_bounds(self):
        return self.filter

    def close(self):
        self.closed+=1

    def type(self,value):
        self.events.append(("type",value))
        self.pending=value

    def key(self,value):
        self.events.append(("key",value))
        r,c=self.active
        if value=="Tab":
            if self.pending is not None:
                cell=self.cell(r,c)
                if self.pending.startswith("="):
                    cell.Formula=self.pending;cell.HasFormula=True;cell.Value2=123.0
                elif grid._NUMBER.fullmatch(self.pending):
                    cell.Value2=float(self.pending)
                else:
                    cell.Value2=self.pending
                self.pending=None
            self.active=(r,c+1)
        elif value=="Down":
            self.active=(r+1,c)
        elif value=="Left":
            self.active=(r,c-1)
        else:
            raise AssertionError(value)


@pytest.fixture
def session(monkeypatch):
    session=Session()
    monkeypatch.setattr(grid,"_open_excel",lambda *_:session)
    return session


def prepare(text):
    return grid.prepare_excel_grid(SimpleNamespace(process_id=10),10,20,text)


def test_rectangular_labels_formulas_numeric_and_blank_fields_are_committed(session):
    prepared=prepare('Band\tMean\n1–10\t=AVERAGEIFS($E$7:$E$506,$D$7:$D$506,">=1")\n\t12.5\n')
    result=prepared.write(session.type,session.key,lambda:None)
    assert result=={"typed":True,"input_backend":"SendInput+unicode_excel_grid","clipboard_used":False,
        "grid_rows":3,"grid_columns":2,"start_cell":"$H$6","end_cell":"$I$8", "cells_verified":6,
        "typed_cells":5,"final_cell_verified":True,"final_active_cell":"$J$8"}
    assert session.cell(8,8).Value2 is None
    assert session.cell(8,9).Value2==12.5
    assert session.active==(8,10)
    assert [event for event in session.events if event==("key","Tab")]==[("key","Tab")]*6
    assert [event for event in session.events if event==("key","Down")]==[("key","Down")]*2
    assert session.closed==1
    with pytest.raises(grid.ExcelGridError,match="not_live"):
        prepared.write(session.type,session.key,lambda:None)


@pytest.mark.parametrize('value',['','\t','a\tb\nc','a\nb\tc','a\rb','x\x00',' a','1-10','01',
    "'text",'=WEBSERVICE("https://example.test")','=SUM([other]A1)','=SUM(Sheet1!A1)', '=SUM(@A1)',
    '1234567890123456'])
def test_unsupported_payload_is_rejected_before_native_probe(monkeypatch,value):
    monkeypatch.setattr(grid,"_open_excel",lambda *_:pytest.fail("must reject before COM"))
    with pytest.raises(grid.ExcelGridError):
        prepare(value)


@pytest.mark.parametrize('fault',['occupied','formula_empty','merged','hidden_row','hidden_column','array','spill','table'])
def test_complete_rectangle_preflight_rejects_an_unsafe_later_cell_without_input(session,fault):
    cell=session.cell(7,9)
    if fault=='occupied':cell.Value2='existing'
    elif fault=='formula_empty':cell.HasFormula=True;cell.Value2=''
    elif fault=='merged':cell.MergeCells=True
    elif fault=='hidden_row':cell.EntireRow.Hidden=True
    elif fault=='hidden_column':cell.EntireColumn.Hidden=True
    elif fault=='array':cell.HasArray=True
    elif fault=='spill':cell.HasSpill=True
    else:cell.ListObject=object()
    with pytest.raises(grid.ExcelGridError) as caught:
        prepare('a\tb\nc\td')
    assert not caught.value.input_attempted
    assert session.events==[]
    assert session.closed==1


def test_an_unrelated_filter_does_not_block_the_summary(session):
    session.filter=(6,3,100,5)
    prepared=prepare('a\tb')
    assert prepared.write(session.type,session.key,lambda:True)['cells_verified']==2


def test_filter_intersection_is_rejected(session):
    session.filter=(1,7,100,9)
    with pytest.raises(grid.ExcelGridError,match='filter_range'):
        prepare('a\tb')
    assert session.events==[]


def test_preparation_can_run_before_foreground_but_write_requires_real_focus(session):
    session.focus=False
    prepared=prepare('a\tb')
    with pytest.raises(grid.ExcelGridError,match='foreground') as caught:
        prepared.write(session.type,session.key,lambda:None)
    assert not caught.value.input_attempted
    assert session.events==[]


def test_wrong_start_after_the_callers_click_is_rejected_without_typing(session):
    prepared=prepare('a\tb');session.active=(7,8)
    with pytest.raises(grid.ExcelGridError,match='active_cell'):
        prepared.write(session.type,session.key,lambda:None)
    assert session.events==[]


def test_occupation_after_prepare_is_rechecked_before_any_input(session):
    prepared=prepare('a\tb');session.cell(6,9).Value2='user changed'
    with pytest.raises(grid.ExcelGridError,match='occupied'):
        prepared.write(session.type,session.key,lambda:None)
    assert session.events==[]


def test_later_cell_is_rechecked_after_the_previous_commit(session):
    prepared=prepare('a\tb')
    def key(value):
        session.key(value)
        session.cell(6,9).Value2='user changed'
    with pytest.raises(grid.ExcelGridError,match='occupied') as caught:
        prepared.write(session.type,key,lambda:None)
    assert caught.value.completed_cells==1
    assert caught.value.input_attempted and not caught.value.input_unknown
    assert [e for e in session.events if e[0]=='type']==[('type','a')]


def test_cancellation_before_text_has_no_input(session):
    prepared=prepare('a')
    with pytest.raises(grid.ExcelGridError,match='cancelled') as caught:
        prepared.write(session.type,session.key,lambda:None,cancelled=lambda:True)
    assert not caught.value.input_attempted
    assert session.events==[]


def test_cancellation_after_text_does_not_send_commit_or_retry(session):
    prepared=prepare('a')
    with pytest.raises(grid.ExcelGridError,match='cancelled') as caught:
        prepared.write(session.type,session.key,lambda:None,cancelled=lambda:session.pending is not None)
    assert caught.value.input_attempted and caught.value.input_unknown
    assert caught.value.completed_cells==0
    assert session.events==[('type','a')]


def test_a_callback_exception_is_unknown_and_never_retyped(session):
    prepared=prepare('a\tb')
    def broken(value):
        session.type(value)
        raise RuntimeError('SendInput might have partially completed')
    with pytest.raises(grid.ExcelGridError) as caught:
        prepared.write(broken,session.key,lambda:None)
    assert caught.value.input_attempted and caught.value.input_unknown
    assert session.events==[('type','a')]


def test_wrong_navigation_does_not_correct_or_type_another_cell(session):
    prepared=prepare('a\tb')
    def wrong(value):
        session.key(value);session.active=(20,20)
    with pytest.raises(grid.ExcelGridError,match='active_cell') as caught:
        prepared.write(session.type,wrong,lambda:None)
    assert caught.value.input_unknown
    assert session.events==[('type','a'),('key','Tab')]


def test_delayed_selection_and_busy_com_are_read_only_waited_without_resending(session):
    prepared=prepare('a')
    def delayed(value):
        before=session.active;session.key(value)
        session.stale_reads=[grid._ExcelBusy(),before,session.active]
    result=prepared.write(session.type,delayed,lambda:None)
    assert result['final_cell_verified']
    assert session.events==[('type','a'),('key','Tab')]


def test_stuck_selection_times_out_without_resubmitting(session,monkeypatch):
    prepared=prepare('a');monkeypatch.setattr(grid,'_SETTLE_SECONDS',0)
    def stuck(value):session.events.append(('key',value))
    with pytest.raises(grid.ExcelGridError,match='settle_timeout') as caught:
        prepared.write(session.type,stuck,lambda:None)
    assert caught.value.input_unknown
    assert session.events==[('type','a'),('key','Tab')]


def test_last_cell_is_verified_not_just_its_tab(session):
    prepared=prepare('a\tb')
    def corrupt(value):
        before=session.active;session.key(value)
        if before==(6,9):session.cell(*before).Value2='wrong'
    with pytest.raises(grid.ExcelGridError,match='result_mismatch') as caught:
        prepared.write(session.type,corrupt,lambda:None)
    assert caught.value.completed_cells==1
    assert caught.value.input_unknown


class MissingSpill:
    @property
    def HasSpill(self):
        error=RuntimeError('Excel 2019 member unsupported');error.hresult=-2147352567
        raise error


@pytest.mark.parametrize('probe,baseline,allowed',[(5.0,2.0,True),(0.0,2.0,False),(5.0,False,False),(None,2,False)])
def test_2019_missing_spill_requires_positive_read_only_no_dynamic_array_probe(probe,baseline,allowed):
    native=object.__new__(grid._NativeExcel);native._legacy_arrays=False
    calls=[]
    def evaluate(formula):calls.append(formula);return probe if 'SEQUENCE' in formula else baseline
    native._app=SimpleNamespace(Evaluate=evaluate)
    if allowed:
        assert native.has_spill(MissingSpill()) is False
        assert native.has_spill(MissingSpill()) is False
        assert len(calls)==2
    else:
        with pytest.raises(grid.ExcelGridError,match='capability_unknown'):
            native.has_spill(MissingSpill())


def test_unrelated_spill_failure_is_not_downgraded_to_legacy():
    native=object.__new__(grid._NativeExcel);native._legacy_arrays=False
    native._app=SimpleNamespace(Evaluate=lambda _:pytest.fail('must not probe unrelated error'))
    class Busy:
        @property
        def HasSpill(self):raise grid._ExcelBusy()
    with pytest.raises(grid._ExcelBusy):native.has_spill(Busy())


@pytest.mark.parametrize('text',['valid\tbad\u00a0space','valid\tbad\u200djoin'])
def test_all_cells_use_the_unicode_dispatch_printability_contract_before_any_probe(monkeypatch,text):
    monkeypatch.setattr(grid,'_open_excel',lambda *_:pytest.fail('later unsupported cell must reject first'))
    with pytest.raises(grid.ExcelGridError,match='value_unsupported'):
        prepare(text)


def test_bound_identity_uses_the_runtime_capture_client_rect_not_outer_frame():
    native=object.__new__(grid._NativeExcel)
    native._handle=42;native._pid=99;native._rect=(1,1,1279,1399)
    offset=[1,1]
    native._gui=SimpleNamespace(IsWindow=lambda _:True,GetClassName=lambda _:'XLMAIN',
        GetWindowRect=lambda _:(0,0,1280,1400),GetClientRect=lambda _:(0,0,1278,1398),
        ClientToScreen=lambda _,p:(p[0]+offset[0],p[1]+offset[1]),GetMenu=lambda _:None,
        GetForegroundWindow=lambda:42)
    native._process=SimpleNamespace(GetWindowThreadProcessId=lambda _:(12,99))
    native._physical(True)
    offset[0]+=1
    with pytest.raises(grid.ExcelGridError,match='bound_window_changed'):
        native._physical(True)


def test_unavailable_preflight_fact_has_a_zero_input_error_and_releases_native_session(session):
    def unavailable(*_):raise RuntimeError('read-only native property unavailable')
    session.cell=unavailable
    with pytest.raises(grid.ExcelGridError,match='preflight_unavailable') as caught:
        prepare('a\tb')
    assert not caught.value.input_attempted and not caught.value.input_unknown
    assert caught.value.completed_cells==0
    assert session.closed==1 and session.events==[]
