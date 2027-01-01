"""
Winsome Attendance Process (Bulk) — the legacy Attn_Process (run for every date + shift, as ATTEN_PROCESS_BULK) writing
the tenant's ATTEN table, from the procedure the user gave on 2027-01-01.

Unlike "Attendance Process - BULK" (winsomeAttendanceProcess.py), which applies the rules to daily_attendance itself,
this only READS daily_attendance: the ATTEN rows of each date + shift with approved attendance are deleted, written
again and given the procedure's rules. daily_attendance takes the place of the legacy raw ATTENDANCE, whose copy in the
tenant stops in November 2026. What the other screen changed in a row is undone first, so the rules always start from
the attendance as entered.

The DUTY -> OT and one-loom rules are apply_rules, shared with the other screen. As in the procedure the days before the
range, needed by the "more than 6 duties in 7 days" rule, come from ATTEN: process a wages period from its first day.

A date + shift without approved attendance is left alone: its ATTEN rows are copied legacy history.
The Winsome wages and reports read daily_attendance, not ATTEN.

ponytail: not ported — @SPECode (one worker only), no screen passes it.
"""

from collections import defaultdict
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session
from sqlalchemy.sql import text

from src.authorization.utils import get_current_user_with_refresh
from src.common.utils import parse_json_body
from src.config.db import get_tenant_db
from src.hrms.winsomeAttendanceProcess import (
    DUTY, OT, VOUCHER, Row, _date, _k, _locked, _remarks, _run, _undo, _winsome_masters, apply_rules,
)
from src.hrms.winsomeWagesProcess import UNIT_CODE, _scope

router = APIRouter()

MAX_DAYS = 31
_WORK_TYPE = {DUTY: "DUTY", OT: "OT", VOUCHER: "VOUCHER"}
_TYPE = {name: code for code, name in _WORK_TYPE.items()}
_NO_DATE = datetime(1900, 1, 1)  # what ISNULL(<date>, '') gives in the procedure

_ATTENDANCE = text("""
    SELECT da.daily_atten_id, o.emp_code, da.attendance_date, sp.spell_code, da.attendance_type, da.idle_hours,
           da.remarks, d.dept_code, g.desig, da.entry_time, da.created_by, da.created_date_time, da.updated_by,
           da.update_date_time, da.attendance_source
    FROM daily_attendance da
    JOIN hrms_ed_official_details o ON o.eb_id = da.eb_id AND o.active = 1
    JOIN spell_mst sp ON sp.spell_id = da.spell_id
    LEFT JOIN designation_mst g ON g.designation_id = da.worked_designation_id
    LEFT JOIN sub_dept_mst sd ON sd.sub_dept_id = da.worked_department_id
    LEFT JOIN dept_mst d ON d.dept_id = IFNULL(g.dept_id, sd.dept_id)
    WHERE da.branch_id = :b AND da.attendance_date BETWEEN :f AND :t AND da.is_active = 1
      AND CAST(da.status_id AS UNSIGNED) = 3
    ORDER BY da.daily_atten_id""")

# the date comes from the attendance row: attendace_date is NULL on part of the machine rows
_MACHINES = text("""
    SELECT e.daily_atten_id, mm.mech_code FROM daily_ebmc_attendance e
    JOIN machine_mst mm ON mm.machine_id = e.mc_id
    JOIN daily_attendance da ON da.daily_atten_id = e.daily_atten_id
    WHERE da.branch_id = :b AND da.attendance_date BETWEEN :f AND :t AND e.is_active = 1""")

_COLUMNS = (
    "ID", "entry_id", "date_time", "shift_id", "emp_code", "dept_code", "ocp_code", "mch1_code", "mch2_code",
    "Job1_code", "Job2_code", "work_type", "userid", "WUnit", "WDate", "WTime", "WShift", "IsManual", "Shift_HR",
    "GatePass_HR", "Work_HR", "Night_HR", "HeadCount", "Reason", "AuthorisedBy", "Remarks", "CreatedDate",
    "UpdatedDate", "PCName", "UpdatedBy", "UpdatedPCName")
# every amount starts at 0
_ZERO = ("LayOff_HR", "FBasic_Amt", "FBasicInc_Amt", "VBasic_Amt", "DA_Amt", "NS_Amt", "OT_Amt", "BeamChange_Amt",
         "Incentive_Amt", "MiscEarn", "Oil_Amt", "HRA_Amt")
# every value is bound, also the zeros: pymysql's batch insert hangs on a VALUES list that mixes in literals
_INSERT = text(f"""INSERT INTO ATTEN ({', '.join(_COLUMNS + _ZERO)})
                   VALUES ({', '.join(':' + c for c in _COLUMNS + _ZERO)})""")


def atten_row(r: Row, x) -> dict:
    """ATTEN values of a processed row. r.working = the shift's hours; x = its daily_attendance record."""
    work = max(r.working - r.idle, 0)
    machines = sorted(r.machines, key=lambda c: (c == "0000", c))  # '0000' is no machine: never the first
    mch1, mch2 = (machines + ["-1", "-1"])[:2]
    return {
        "ID": r.id, "entry_id": f"WEB-{r.id}", "date_time": str(x.entry_time or ""), "shift_id": r.shift,
        "emp_code": r.ecode, "dept_code": r.dept, "ocp_code": r.ocp,
        "mch1_code": mch1, "mch2_code": "-1" if mch2 == "0000" else mch2, "Job1_code": "-1", "Job2_code": "-1",
        "work_type": _WORK_TYPE.get(r.type, r.type), "userid": str(x.created_by or ""), "WUnit": UNIT_CODE,
        "WDate": r.wdate, "WTime": x.entry_time.strftime("%H:%M:%S") if x.entry_time else "", "WShift": r.shift,
        "IsManual": "Y" if x.attendance_source == "M" else "N",
        "Shift_HR": r.working, "GatePass_HR": r.idle, "Work_HR": work,
        "Night_HR": 0.5 if r.shift == "C" and work == 8 else 0, "HeadCount": round(work / 8, 3),
        "Reason": "", "AuthorisedBy": "", "Remarks": _remarks(r), "PCName": "",
        "CreatedDate": x.created_date_time or _NO_DATE, "UpdatedDate": x.update_date_time or _NO_DATE,
        "UpdatedBy": str(x.updated_by or ""), "UpdatedPCName": "",
        **dict.fromkeys(_ZERO, 0),
    }


def rebuild_atten_winsome(db: Session, branch_id: int, from_d: date, to_d: date) -> dict:
    """Attn_Process for each (date, shift) of the range that has approved attendance, in order. Caller commits."""
    k = {"b": branch_id, "f": from_d, "t": to_d}
    masters, ocps, none, _ = _winsome_masters(db, k)
    hours = {_k(s.SHIFTID): float(s.ShiftHrs or 0) for s in db.execute(text("SELECT SHIFTID, ShiftHrs FROM Shift"))}
    machines = defaultdict(set)
    for x in db.execute(_MACHINES, k):
        machines[x.daily_atten_id].add(_k(x.mech_code))

    latest: dict = {}  # of several rows of one worker, date and shift the last one counts
    for x in db.execute(_ATTENDANCE, k):
        ecode, shift, dept = _k(x.emp_code), _k(x.spell_code), _k(x.dept_code)
        if masters.grade.get(ecode) == "STAFF":
            continue
        r = Row(id=x.daily_atten_id, ecode=ecode, wdate=x.attendance_date, shift=shift, type=_k(x.attendance_type),
                working=hours.get(shift, 0.0), idle=float(x.idle_hours or 0), remarks=x.remarks or "", dept=dept,
                ocp=ocps.get((dept, _k(x.desig)), ""),
                machines=tuple(sorted(c for c in machines.get(x.daily_atten_id, ()) if (c, dept) not in none)))
        _undo(r)  # back to the attendance as entered
        latest[(ecode, r.wdate, shift)] = (r, x)
    by_day = defaultdict(list)
    for r, _ in latest.values():
        by_day[r.wdate].append(r)
    shifts = [(d, s) for d in sorted(by_day) for s in sorted({r.shift for r in by_day[d]})]

    for x in db.execute(text("""SELECT ID, emp_code, WDate, WShift, work_type, Shift_HR, GatePass_HR FROM ATTEN
                                WHERE WDate >= :p AND WDate < :f"""), {"p": from_d - timedelta(days=6), "f": from_d}):
        by_day[x.WDate].append(Row(id=x.ID, ecode=_k(x.emp_code), wdate=x.WDate, shift=_k(x.WShift),
                                   type=_TYPE.get(_k(x.work_type), _k(x.work_type)),
                                   working=float(x.Shift_HR or 0), idle=float(x.GatePass_HR or 0)))
    done = [{"wdate": d.isoformat(), "wshift": s, "rows": len(apply_rules(by_day, d, s, masters))} for d, s in shifts]

    deleted = 0
    for d, s in shifts:
        deleted += db.execute(text("DELETE FROM ATTEN WHERE WDate = :d AND WShift = :s"), {"d": d, "s": s}).rowcount
    rows = [atten_row(r, x) for r, x in latest.values()]
    if rows:
        db.execute(_INSERT, rows)
        db.execute(text("UPDATE PayOEMP SET OrgECode = ECode WHERE OrgECode = ''"))
    return {"shifts": done, "rows": len(rows), "changed": 0,  # daily_attendance: none
            "atten": {"deleted": deleted, "inserted": len(rows)}}


@router.post("/winsome_atten_rebuild_bulk")
def winsome_atten_rebuild_bulk(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Winsome Attendance Process (Bulk): rebuild ATTEN for every date + shift in a date range."""
    body = parse_json_body(request)
    _scope(body.get("branch_id"))
    from_d, to_d = _date(body.get("from_date"), "From"), _date(body.get("to_date"), "To")
    if from_d > to_d:
        raise HTTPException(status_code=400, detail="Start Date can not be greater than End Date.")
    if to_d - from_d >= timedelta(days=MAX_DAYS):  # keeps one request and its transaction short
        raise HTTPException(status_code=400, detail=f"Process at most {MAX_DAYS} days at a time.")
    _locked(db, to_d, from_d)
    done = _run(db, rebuild_atten_winsome, int(body["branch_id"]), from_d, to_d)
    return {"message": "Process Completed.",
            "data": {"from_date": from_d.isoformat(), "to_date": to_d.isoformat(), **done}}
