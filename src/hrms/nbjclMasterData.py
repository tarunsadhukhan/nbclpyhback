"""
NBJCL "Master Data" menu: ports of the legacy Smart-Eye Northbrook Master_Data forms onto the legacy tables
mirrored in the tenant DB (nbjcl). One contract for every screen, so one frontend component drives them all:

    GET    /{screen}/setup   options of the selects (key fields and grid columns)
    GET    /{screen}/list    entries: page, limit, search
    GET    /{screen}/doc     one entry by its key: saved lines, Fill lines, Add candidates, editable
    POST   /{screen}/lines   default lines for employees picked with Add Employee
    POST   /{screen}/save    the whole entry: its lines replace what was saved under the key
    DELETE /{screen}/delete  the whole entry

Screens (legacy form -> table):
    da_setup   DA Rate Setup        FrmDARate              PayODARate     date + category (Category column)
    da_update  DA Rate Update       FrmDAUpdate            PayODARate     date + employee (one row)
    wages      Wages Rate Setup     FrmWagesRate           PayOWagesRate  date
    staff      Staff Salary Setup   FrmPayOSAL_NJB         PayOSAL        date + location / grade / sub group
    ptax       PTAX Rate Setup      FrmPTaxRate            PayOMiscRate   location + date (All_Type 'PTAX')
    work_type  Work Type Master     FrmWorkTypeMst         WType          one list
    work_alloc Work Type Allocation FrmWorkTypeAllocation  WType1         one list
    dept_vch   Dept. Voucher Rate   FrmDptVchRate_NBJCL    PayDptVchRate  date + department + shift
    emp_vch    Emp. Voucher Rate    FrmEmpVchRate_Dept_Ocp PayVchRate     date
(Holiday Master is the existing HRMS Master page, holidayMaster.py.)

Screen code lives in src/hrms/nbjclmd/ (common.py helpers, one module per screen group).

Workers are the tenant's employees (hrms_ed_*, status 35 JOINED, branch 87); PayODARate / PayOWagesRate /
PayVchRate carry eb_id. Staff stay on PayOEMP / PayOSAL ECode, as staffSalaryProcess.py reads them.

The web wages process takes DA, basic and the flags from worker_rate_mst, so DA and wages rate saves also write it
(the rule of dbqueries/migrations/migrate_worker_rates.py): the worker's row of that effective date gets the new
values, or a copy of the rate in force before it is added; deleting a line puts the earlier values back. The newest
row stays the active one. A rate can't be changed once the employee has a later one (legacy: "You can't make
Earlier/Same Day Entry"), and nothing can be saved into a locked salary period (PaySalaryPeriod.Locked).
"""



from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from src.authorization.utils import get_current_user_with_refresh
from src.common.utils import parse_json_body
from src.config.db import get_tenant_db
from src.hrms.nbjclmd.common import _ctx, _paging, _user
from src.hrms.nbjclmd.da import da_setup, da_list, da_doc, da_lines, da_save
from src.hrms.nbjclmd.wages import wages_list, wages_doc, wages_lines, wages_save
from src.hrms.nbjclmd.staff import staff_setup, staff_list, staff_doc, staff_lines, staff_save, staff_delete
from src.hrms.nbjclmd.ptax import ptax_setup, ptax_list, ptax_doc, ptax_save, ptax_delete
from src.hrms.nbjclmd.worktype import one_list, work_type_doc, work_type_save, work_alloc_setup, work_alloc_doc, work_alloc_save
from src.hrms.nbjclmd.voucher import vch_setup, dept_list, dept_doc, dept_save, emp_list, emp_doc, emp_save

router = APIRouter()


def _none(*_a, **_k):
    return {}


def _save_delete(save_fn):
    """Delete = save with no lines (the save puts back what the lines changed)."""
    def fn(db, ctx, q, user, mode):
        return save_fn(db, ctx, {**q, "lines": []}, mode, user)
    return fn


SCREENS = {
    # name: (mode, setup, list, doc, lines, save, delete(db, ctx, q, user, mode))
    "da_setup": ("setup", da_setup, da_list, da_doc, da_lines, da_save, _save_delete(da_save)),
    "da_update": ("update", da_setup, da_list, da_doc, None, da_save, None),  # single employee, no delete (legacy)
    "wages": ("", _none, wages_list, wages_doc, wages_lines, wages_save, _save_delete(wages_save)),
    "staff": ("", staff_setup, staff_list, staff_doc, staff_lines, staff_save, staff_delete),
    "ptax": ("", ptax_setup, ptax_list, ptax_doc, None, ptax_save, ptax_delete),
    "work_type": ("", _none, one_list("WType", "Work Types"), work_type_doc, None, work_type_save, None),
    "work_alloc": ("", work_alloc_setup, one_list("WType1", "Work Type Allocation"), work_alloc_doc, None,
                   work_alloc_save, None),
    "dept_vch": ("dept", vch_setup, dept_list, dept_doc, None, dept_save, None),  # legacy has no delete
    "emp_vch": ("emp", vch_setup, emp_list, emp_doc, None, emp_save, None),  # legacy has no delete
}


def _screen(name: str, part: int):
    s = SCREENS.get(name)
    if not s or s[part] is None:
        raise HTTPException(status_code=404, detail="Unknown screen")
    return s[0], s[part]


def _write(db: Session, fn):
    try:
        out = fn()
        db.commit()
        return out
    except HTTPException:
        db.rollback()
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/{screen}/setup")
def screen_setup(screen: str, request: Request, db: Session = Depends(get_tenant_db),
                 token_data: dict = Depends(get_current_user_with_refresh)):
    mode, fn = _screen(screen, 1)
    q = request.query_params
    ctx = _ctx(q)
    try:
        return {"data": fn(db, ctx, q, mode)}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/{screen}/list")
def screen_list(screen: str, request: Request, db: Session = Depends(get_tenant_db),
                token_data: dict = Depends(get_current_user_with_refresh)):
    mode, fn = _screen(screen, 2)
    q = request.query_params
    ctx, pg = _ctx(q), _paging(q)
    try:
        total, rows = fn(db, ctx, pg, mode)
        return {"data": rows, "total": total}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/{screen}/doc")
def screen_doc(screen: str, request: Request, db: Session = Depends(get_tenant_db),
               token_data: dict = Depends(get_current_user_with_refresh)):
    mode, fn = _screen(screen, 3)
    q = request.query_params
    ctx = _ctx(q)
    try:
        return {"data": fn(db, ctx, q, mode)}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{screen}/lines")
def screen_lines(screen: str, request: Request, db: Session = Depends(get_tenant_db),
                 token_data: dict = Depends(get_current_user_with_refresh)):
    mode, fn = _screen(screen, 4)
    body = parse_json_body(request) or {}
    ctx = _ctx(body)
    try:
        return {"data": fn(db, ctx, body, mode)}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{screen}/save")
def screen_save(screen: str, request: Request, db: Session = Depends(get_tenant_db),
                token_data: dict = Depends(get_current_user_with_refresh)):
    mode, fn = _screen(screen, 5)
    body = parse_json_body(request) or {}
    ctx = _ctx(body)
    return {"message": _write(db, lambda: fn(db, ctx, body, mode, _user(token_data)))}


@router.delete("/{screen}/delete")
def screen_delete(screen: str, request: Request, db: Session = Depends(get_tenant_db),
                  token_data: dict = Depends(get_current_user_with_refresh)):
    mode, fn = _screen(screen, 6)
    q = dict(request.query_params)
    ctx = _ctx(q)
    return {"message": _write(db, lambda: fn(db, ctx, q, _user(token_data), mode))}
