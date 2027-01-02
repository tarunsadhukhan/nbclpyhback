"""
Winsome Attendance Process — port of the legacy Smart-Eye Winsome (Smart_Eye_Jute_Purnasar_Winsome_Live)
menu Reports > "Attendance Process" (ProcessFrm -> EXEC Attn_Process WDate, WShift) and
"Attendance Process - BULK" (FrmProcessBulk -> EXEC ATTEN_PROCESS_BULK FromDate, ToDate).

Works directly on the approved web attendance `daily_attendance` (user, 2026-12-22): the legacy rules update
attendance_type (R = DUTY -> O = OT) and idle_hours (gate pass) of the rows, and each change is written into
`remarks`, e.g. "[Attendance Process: DUTY to OT - Holiday]". No row is added or deleted, and Winsome's legacy
ATTEN table is not written any more. The Winsome wages process and the reports read the same rows.

Running it again is safe: the change a remark records is undone first, then the rules are applied afresh, so a
corrected holiday / leave / shift takes effect. A value someone edited after the process is kept as entered.
When remarks would pass its 255 characters the entered text is shortened, never the process note.

NBJCL (branch 87) shares the screens and endpoints but has its own Attn_Process (Smart_Eye_Jute_Northbrook_Live,
read 2026-12-29), run by rebuild_atten_nbjcl: it rebuilds the tenant's ATTEN rows of the dates and shifts from
daily_attendance and NEVER changes daily_attendance (user, 2026-12-29). The hours, Night_HR, HeadCount and second duty
DUTY -> VOUCHER rules are the procedure's own (user, 2027-01-01: no second shift -> OT),
except that a C shift outside depts 16 / 17 counts 7.5 hours less gate pass, not 8 (user, 2027-01-02), and with
the web's shift codes A and B added to its shift lists, as A1 and B1. Not in the procedure (user, 2027-01-01): every row
of a worker on approved leave that day becomes VOUCHER. The NBJCL wages and reports read ATTEN (nbjclAtten.py): VOUCHER is left out of the wages.

The rest is Winsome. Only DUTY rows are changed; vouchers and other types stay as entered. Of several rows of one
worker in the same date + shift only the latest counts, as in legacy. Masters are the legacy ones mirrored into the
tenant DB: PayOEMP, ODPT, OMCH, Shift, PayJOLeave, PayOHoliday, PaySalaryPeriod.

ponytail: not ported — the Atten_L date/shift lock (empty in legacy, never used), SP_PLog audit rows, and
Attn_Process's optional @SPECode (no legacy screen passes it). Night hours and head count are worked out by the
readers of daily_attendance.
"""

import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session
from sqlalchemy.sql import bindparam, text

from src.authorization.utils import get_current_user_with_refresh
from src.common.utils import now_ist, parse_json_body
from src.config.db import get_tenant_db
from src.hrms.loanTransactions import LEGACY_SCOPE
from src.hrms.winsomeWagesProcess import _scope

router = APIRouter()

DUTY, OT, VOUCHER = "R", "O", "C"
_TYPE_NAME = {OT: "OT", VOUCHER: "VOUCHER"}
REMARKS_LEN = 255
_NOTE = re.compile(r"\s*\[Attendance Process: ([^\]]*)\]")
_NOTE_IDLE = re.compile(r"Gate pass 0 to ([\d.]+)")

# a DUTY row in one of the first shifts becomes OT when the worker is also on DUTY in one of the second (same day)
_SECOND_SHIFT = (
    (("B1", "B2"), ("A1", "A2")),
    (("G2",), ("G1", "A1", "A2")),
    (("C",), ("A1", "A2", "B1", "B2", "G1", "G2")),
)
# the same for NBJCL's ATTEN rows, where it becomes VOUCHER: Attn_Process's lists, plus the web's A (as A1) and B (as B1)
_SECOND_SHIFT_NBJCL = (
    (("B", "B1", "B2"), ("A", "A1")),
    (("G2",), ("G1", "A", "A1")),
    (("C",), ("A", "A1", "A2", "B", "B1", "B2", "G1", "G2")),
)
_ONE_LOOM_DEPT, _ONE_LOOM_OCPS = "111", ("070304", "070305")


@dataclass
class Row:
    """One approved daily_attendance row with what the rules need."""
    id: int
    ecode: str
    wdate: date
    shift: str
    type: str
    working: float  # gross: includes the gate pass
    idle: float
    remarks: str = ""
    dept: str = ""
    ocp: str = ""
    machines: tuple = ()
    notes: list = field(default_factory=list)


@dataclass
class Masters:
    """Legacy masters the rules look up. periods = (FromDate, ToDate) of the wages (P) periods."""
    grade: dict = field(default_factory=dict)
    egroup: dict = field(default_factory=dict)
    main_shift: dict = field(default_factory=dict)
    holidays: set = field(default_factory=set)
    leaves: dict = field(default_factory=dict)  # ecode -> [(from, to)]
    periods: list = field(default_factory=list)


def _undo(r: Row) -> None:
    """Take back what an earlier run recorded in remarks, unless the value was edited since, and what an
    earlier shift of this run changed (not saved yet: still in r.notes)."""
    for note in [*_NOTE.findall(r.remarks), *r.notes]:
        if any(r.type == t and f"DUTY to {name}" in note for t, name in _TYPE_NAME.items()):
            r.type = DUTY
        m = _NOTE_IDLE.search(note)
        if m and abs(r.idle - float(m.group(1))) < 0.06:  # tolerance: the column may round
            r.idle = 0.0
    if _NOTE.search(r.remarks):
        r.remarks = _NOTE.sub("", r.remarks).strip()
    r.notes = []


def _to_ot(rows, reason: str, new: str = OT) -> None:
    for r in rows:
        if r.type == DUTY:
            r.type = new
            r.notes.append(f"DUTY to {_TYPE_NAME[new]} - {reason}")


def _second_shift(day: list, rules: tuple, new: str) -> None:
    for targets, sources in rules:
        on_duty = {r.ecode: r.shift for r in day if r.type == DUTY and r.shift in sources}
        for r in day:
            if r.shift in targets and r.ecode in on_duty:
                _to_ot([r], f"Already on duty in {on_duty[r.ecode]}", new)


def _remarks(r: Row) -> str:
    """Entered remarks followed by one note: what an earlier run recorded (row not undone) + this run."""
    if not r.notes:
        return r.remarks
    note = f"[Attendance Process: {'; '.join(_NOTE.findall(r.remarks) + r.notes)}]"
    entered = _NOTE.sub("", r.remarks).strip()
    return f"{entered[:REMARKS_LEN - len(note) - 1].rstrip()} {note}".strip()


def apply_rules(by_day: dict, d: date, s: str, m: Masters) -> list[Row]:
    """Legacy Attn_Process for date d + shift s, in its order. by_day = date -> rows, holding d and the six
    days before it. Changes the rows in place and returns those of the shift."""
    day = by_day.get(d, [])
    cur = [r for r in day if r.shift == s]
    for r in cur:
        _undo(r)

    # weaver on one loom (second machine none or '0000') without gate pass: half the hours
    for r in cur:
        if (r.dept == _ONE_LOOM_DEPT and r.ocp in _ONE_LOOM_OCPS and r.idle == 0 and r.working > 0
                and r.machines and sum(c != "0000" for c in r.machines) <= 1):
            r.idle = round(r.working / 2, 2)
            r.notes.append(f"Gate pass 0 to {r.idle:g} - One loom")

    _second_shift(day, _SECOND_SHIFT, OT)

    _to_ot([r for r in cur if m.egroup.get(r.ecode) == "OUTSIDER"], "Outsider")
    if d < date(2022, 12, 1):
        _to_ot([r for r in cur if m.egroup.get(r.ecode) == "RETIRE"], "Retired")
    _to_ot([r for r in cur if any(f <= d <= t for f, t in m.leaves.get(r.ecode, ()))], "On PL/CL leave")
    if d in m.holidays:
        _to_ot(day, "Holiday")

    # more than 6 worked (date, main shift) DUTY slots in the last 7 days of this wages period
    start = max([d - timedelta(days=6)] + [f for f, t in m.periods if f <= d <= t][:1])
    workers = {r.ecode for r in cur if r.type == DUTY and m.grade.get(r.ecode, "OUTSIDER") != "OUTSIDER"}
    slots = defaultdict(set)
    for i in range((d - start).days + 1):
        for r in by_day.get(start + timedelta(days=i), []):
            if r.ecode in workers and r.type == DUTY and r.working - r.idle > 0 and r.shift in m.main_shift:
                slots[r.ecode].add((r.wdate, m.main_shift[r.shift]))
    _to_ot([r for r in cur if len(slots[r.ecode]) > 6], "More than 6 duties in 7 days")
    return cur


def _is_nbjcl(branch_id) -> bool:
    return str(branch_id) in {str(b) for b in LEGACY_SCOPE}


def _check_branch(branch_id) -> None:
    if not _is_nbjcl(branch_id):
        _scope(branch_id)


def _k(v) -> str:
    """Code as the legacy case-insensitive, space-padded comparison sees it."""
    return str(v or "").strip().upper()


def _winsome_masters(db: Session, k: dict) -> tuple:
    """Masters, (dept, occupation name) -> code, '(NONE)' machines and machines per attendance row."""
    m = Masters()
    for e in db.execute(text("SELECT ECode, Grade, EGroup FROM PayOEMP")):
        m.grade[_k(e.ECode)], m.egroup[_k(e.ECode)] = _k(e.Grade), _k(e.EGroup)
    m.main_shift = {_k(x.SHIFTMSTID): _k(x.DES) for x in db.execute(text("SELECT SHIFTMSTID, DES FROM Shift"))}
    m.holidays = {x[0] for x in db.execute(text(
        "SELECT DATE(HolidayDate) FROM PayOHoliday WHERE HolidayDate BETWEEN :f AND :t"), k)}
    for x in db.execute(text("""SELECT ECode, DATE(FromDate) from_d, DATE(ToDate) to_d FROM PayJOLeave
                                WHERE DocStatus = 'OPEN' AND FromDate <= :t AND ToDate >= :f"""), k):
        m.leaves.setdefault(_k(x.ECode), []).append((x.from_d, x.to_d))
    m.periods = [(x.from_d, x.to_d) for x in db.execute(text("""
        SELECT DATE(FromDate) from_d, DATE(ToDate) to_d FROM PaySalaryPeriod
        WHERE Code LIKE 'P%' AND FromDate <= :t AND ToDate >= :f ORDER BY FromDate"""), k)]
    ocps: dict = {}
    for x in db.execute(text("SELECT DeptCode, OCPName, OCPCode FROM ODPT ORDER BY OCPCode")):
        ocps.setdefault((_k(x.DeptCode), _k(x.OCPName)), _k(x.OCPCode))
    none = {(_k(x.CODE), _k(x.DEPT)) for x in db.execute(text("SELECT CODE, DEPT FROM OMCH WHERE DES = '(NONE)'"))}
    machines = defaultdict(set)
    for x in db.execute(text("""SELECT e.daily_atten_id, mm.mech_code FROM daily_ebmc_attendance e
                                JOIN machine_mst mm ON mm.machine_id = e.mc_id
                                WHERE e.attendace_date BETWEEN :f AND :t AND e.is_active = 1"""), k):
        machines[x.daily_atten_id].add(_k(x.mech_code))
    return m, ocps, none, machines


def _load(db: Session, branch_id: int, f: date, t: date) -> tuple[dict, Masters, dict]:
    """Rows of f..t plus the six days before, the masters, and each row's stored (type, idle, remarks)."""
    k = {"b": branch_id, "f": f - timedelta(days=6), "t": t}
    m, ocps, none, machines = _winsome_masters(db, k)

    latest: dict = {}
    for x in db.execute(text("""
            SELECT da.daily_atten_id, o.emp_code, da.attendance_date, sp.spell_code, da.attendance_type,
                   da.working_hours, da.idle_hours, da.remarks, d.dept_code, g.desig
            FROM daily_attendance da
            JOIN hrms_ed_official_details o ON o.eb_id = da.eb_id AND o.active = 1
            JOIN spell_mst sp ON sp.spell_id = da.spell_id
            LEFT JOIN designation_mst g ON g.designation_id = da.worked_designation_id
            LEFT JOIN sub_dept_mst sd ON sd.sub_dept_id = da.worked_department_id
            LEFT JOIN dept_mst d ON d.dept_id = IFNULL(g.dept_id, sd.dept_id)
            WHERE da.branch_id = :b AND da.attendance_date BETWEEN :f AND :t AND da.is_active = 1
              AND CAST(da.status_id AS UNSIGNED) = 3
            ORDER BY da.daily_atten_id"""), k):
        ecode, dept = _k(x.emp_code), _k(x.dept_code)
        if m.grade.get(ecode) == "STAFF":
            continue
        latest[(ecode, x.attendance_date, _k(x.spell_code))] = Row(
            id=x.daily_atten_id, ecode=ecode, wdate=x.attendance_date, shift=_k(x.spell_code),
            type=_k(x.attendance_type), working=float(x.working_hours or 0), idle=float(x.idle_hours or 0),
            remarks=x.remarks or "", dept=dept, ocp=ocps.get((dept, _k(x.desig)), ""),
            machines=tuple(sorted(c for c in machines.get(x.daily_atten_id, ()) if (c, dept) not in none)))
    by_day = defaultdict(list)
    for r in latest.values():
        by_day[r.wdate].append(r)
    return by_day, m, {r.id: (r.type, r.idle, r.remarks) for r in latest.values()}


def _save(db: Session, by_day: dict, before: dict, user_id: int) -> int:
    """Write the rows whose type, gate pass or remarks changed. Returns how many."""
    groups = defaultdict(list)  # most rows get one of a few identical changes: one UPDATE per change
    for rows in by_day.values():
        for r in rows:
            new = (r.type, r.idle, _remarks(r))
            if new != before[r.id]:
                groups[(before[r.id][0], *new)].append(r.id)
    st = text("""UPDATE daily_attendance
                 SET attendance_type = :type, idle_hours = :idle, remarks = :rem,
                     update_date_time = :now, updated_by = :u
                 WHERE daily_atten_id IN :ids AND attendance_type = :old AND is_active = 1
                   AND CAST(status_id AS UNSIGNED) = 3""").bindparams(bindparam("ids", expanding=True))
    for (old, typ, idle, rem), ids in groups.items():
        db.execute(st, {"ids": ids, "old": old, "type": typ, "idle": idle, "rem": rem or None,
                        "now": now_ist(), "u": user_id})
    return sum(len(ids) for ids in groups.values())


def _locked(db: Session, to_d: date, from_d: date | None = None) -> None:
    """Refuse when a wages (P) period touching the dates is locked. Legacy GetPeriodLockStatus looks at the
    period of the last date only; here the rows themselves change, so every period of the range counts."""
    if db.execute(text("""SELECT 1 FROM PaySalaryPeriod WHERE Code LIKE 'P%' AND FromDate <= :t AND ToDate >= :f
                          AND Locked = 'Y' LIMIT 1"""), {"f": from_d or to_d, "t": to_d}).first():
        raise HTTPException(status_code=409, detail="Selected Period Locked Process Not Allowed.")


def attn_process(db: Session, branch_id: int, wdate: date, wshift: str, user_id: int) -> dict:
    """Legacy Attn_Process for one date + shift. Caller commits."""
    if _is_nbjcl(branch_id):
        return rebuild_atten_nbjcl(db, branch_id, wdate, wdate, _k(wshift))
    by_day, m, before = _load(db, branch_id, wdate, wdate)
    rows = len(apply_rules(by_day, wdate, _k(wshift), m))
    return {"rows": rows, "changed": _save(db, by_day, before, user_id)}


def atten_process_bulk(db: Session, branch_id: int, from_d: date, to_d: date, user_id: int) -> dict:
    """Legacy ATTEN_PROCESS_BULK: Attn_Process for each (date, shift) that has approved attendance, in order."""
    if _is_nbjcl(branch_id):
        return rebuild_atten_nbjcl(db, branch_id, from_d, to_d)
    by_day, m, before = _load(db, branch_id, from_d, to_d)
    shifts = [{"wdate": d.isoformat(), "wshift": s, "rows": len(apply_rules(by_day, d, s, m))}
              for d in sorted(by_day) if d >= from_d for s in sorted({r.shift for r in by_day[d]})]
    return {"shifts": shifts, "rows": sum(x["rows"] for x in shifts),
            "changed": _save(db, by_day, before, user_id)}


# Legacy raw ATTENDANCE of the dates, from the approved web rows (columns as vw_qm_atten): the latest row per worker,
# date and shift. A VOUCHER that an earlier version of this process wrote into daily_attendance counts as the DUTY it was.
_RAW_ATTEN = """
    SELECT x.*, m.codes FROM (
        SELECT da.daily_atten_id AS ID, o.emp_code, da.attendance_date AS WDate, sp.spell_code AS WShift,
               da.entry_time, IFNULL(d.dept_code, '') AS dept_code, IFNULL(g.occu_code, '') AS ocp_code,
               CASE WHEN da.attendance_type = 'R' THEN 'DUTY' WHEN da.attendance_type = 'O' THEN 'OT'
                    WHEN da.attendance_type = 'C' AND da.remarks LIKE '%[Attendance Process: %DUTY to VOUCHER%'
                    THEN 'DUTY'
                    WHEN da.attendance_type = 'C' THEN 'VOUCHER' ELSE IFNULL(da.attendance_type, '') END AS work_type,
               IFNULL(CAST(da.created_by AS CHAR), '') AS userid, IF(da.attendance_source = 'M', 'Y', 'N') AS IsManual,
               IFNULL(da.spell_hours, 0) AS Shift_HR, IFNULL(da.idle_hours, 0) AS GatePass_HR,
               GREATEST(IFNULL(da.working_hours, 0) - IFNULL(da.idle_hours, 0), 0) AS Work_HR,
               da.created_date_time, IFNULL(CAST(da.updated_by AS CHAR), '') AS UpdatedBy,
               da.eb_id, 0 AS on_leave,  -- set by rebuild_atten_nbjcl
               ROW_NUMBER() OVER (PARTITION BY o.emp_code, da.attendance_date, sp.spell_code
                                  ORDER BY da.daily_atten_id DESC) AS rn
        FROM daily_attendance da
        JOIN hrms_ed_official_details o ON o.eb_id = da.eb_id AND o.active = 1
        JOIN spell_mst sp ON sp.spell_id = da.spell_id
        LEFT JOIN sub_dept_mst sd ON sd.sub_dept_id = da.worked_department_id
        LEFT JOIN dept_mst d ON d.dept_id = sd.dept_id
        LEFT JOIN designation_mst g ON g.designation_id = da.worked_designation_id
        WHERE da.branch_id = :b AND da.attendance_date BETWEEN :f AND :t AND da.is_active = 1
          AND CAST(da.status_id AS UNSIGNED) = 3 AND (:s IS NULL OR sp.spell_code = :s)) x
    LEFT JOIN (SELECT e.daily_atten_id, GROUP_CONCAT(mm.mech_code ORDER BY mm.mech_code) AS codes
               FROM daily_ebmc_attendance e JOIN machine_mst mm ON mm.machine_id = e.mc_id
               -- dates come from the parent: attendace_date is NULL on most machine rows since October 2026
               JOIN daily_attendance da ON da.daily_atten_id = e.daily_atten_id
               WHERE da.branch_id = :b AND da.attendance_date BETWEEN :f AND :t AND e.is_active = 1
               GROUP BY e.daily_atten_id) m ON m.daily_atten_id = x.ID
    WHERE x.rn = 1"""

_INSERT_ATTEN = """
    INSERT INTO ATTEN (ID, entry_id, date_time, shift_id, emp_code, dept_code, ocp_code, mch1_code, mch2_code,
        Job1_code, Job2_code, work_type, userid, WUnit, WDate, WTime, WShift, IsManual, Shift_HR, GatePass_HR,
        Work_HR, Night_HR, FBasic_Amt, VBasic_Amt, DA_Amt, NS_Amt, OT_Amt, BeamChange_Amt, Incentive_Amt, MiscEarn,
        Oil_Amt, HRA_Amt, HeadCount, Reason, AuthorisedBy, Remarks, CreatedDate, UpdatedDate, PCName, UpdatedBy,
        UpdatedPCName)
    SELECT r.ID, CAST(r.ID AS CHAR), IFNULL(DATE_FORMAT(r.entry_time, '%Y-%m-%d %H:%i:%s'), ''), r.WShift,
           r.emp_code, r.dept_code, r.ocp_code, IFNULL(SUBSTRING_INDEX(r.codes, ',', 1), '-1'),
           IF(r.codes LIKE '%,%', SUBSTRING_INDEX(SUBSTRING_INDEX(r.codes, ',', 2), ',', -1), '-1'), '-1', '-1',
           r.work_type, r.userid, '01', r.WDate, IFNULL(DATE_FORMAT(r.entry_time, '%H:%i:%s'), ''), r.WShift,
           r.IsManual, r.Shift_HR, r.GatePass_HR, r.Work_HR, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, '', '', '',
           r.created_date_time, '1900-01-01', '', r.UpdatedBy, ''
    FROM _raw_atten r"""

# Attn_Process's hour rules in its order; each runs on the processed dates only
_ATTEN_HOURS = (
    # every web date is after the procedure's 01/02/2026 switch from a fixed 7.5 to the shift's own hours
    """Shift_HR = (SELECT s.ShiftHrs FROM Shift s WHERE s.SHIFTID = 'C' LIMIT 1)
       WHERE work_type IN ('DUTY', 'OT') AND dept_code NOT IN ('16', '17') AND WShift = 'C'""",
    # 7.5 + 0.5 night hours for a full shift (user, 2027-01-02) where the procedure has Shift_HR, now 8; never below 0
    # for a gate pass of the whole shift. The worked hours entered on the web do not count here, only the gate pass
    """Work_HR = GREATEST(7.5 - GatePass_HR, 0), Night_HR = 0.066667 * GREATEST(7.5 - GatePass_HR, 0)
       WHERE work_type IN ('DUTY', 'OT') AND dept_code NOT IN ('16', '17') AND WShift = 'C'""",
    """Night_HR = 0.0625 * Work_HR
       WHERE work_type IN ('DUTY', 'OT') AND dept_code IN ('16', '17') AND WShift = 'C'""",
    """Night_HR = 0.0625 * Work_HR
       WHERE work_type = 'DUTY' AND WShift = 'G3' AND ocp_code IN ('1617', '1618', '1702', '1703', '1705')""",
    "Night_HR = 0 WHERE work_type IN ('DUTY', 'OT') AND WShift = 'C' AND Work_HR < 5",
)


def rebuild_atten_nbjcl(db: Session, branch_id: int, from_d: date, to_d: date, wshift: str | None = None) -> dict:
    """NBJCL's ATTEN_PROCESS_BULK (or, with wshift, Attn_Process) on the tenant's ATTEN: for each (date, shift) that has approved attendance delete
    the ATTEN rows, insert them again and apply Attn_Process's rules,
    then approved leave -> VOUCHER. Other dates / shifts are left alone. Set based: the procedure's shift-by-shift loop ends in the same rows. Caller commits.
    Unlike Attn_Process, a shift without approved attendance is not emptied: that would wipe the copied legacy
    history of dates the web has no attendance for.

    ponytail: not ported — Attn_Process also adds workers registered in the Android app (EMPImage, not in the
    tenant) to PayOEMP as OUTSIDER. The '(NONE)' machine lookup has no such rows in NBJCL's OMCH / OJOB."""
    k = {"b": branch_id, "f": from_d, "t": to_d, "s": wshift}
    db.execute(text("DROP TEMPORARY TABLE IF EXISTS _raw_atten"))
    # an empty copy of the select's columns, filled from a plain SELECT: CREATE ... AS SELECT / INSERT ... SELECT would
    # lock the daily_attendance rows read until the commit and hold up attendance being marked meanwhile
    db.execute(text(f"CREATE TEMPORARY TABLE _raw_atten (KEY (WDate, WShift)) AS {_RAW_ATTEN} LIMIT 0"), k)
    raw = [dict(r._mapping) for r in db.execute(text(_RAW_ATTEN), k)]
    # approved leaves of any type, read once: leave_transactions has no index for a lookup per attendance row
    leaves = defaultdict(list)
    for x in db.execute(text("""SELECT eb_id, leave_from_date, leave_to_date FROM leave_transactions
                                WHERE branch_id = :b AND status = '3' AND leave_from_date <= :t
                                  AND leave_to_date >= :f"""), k):
        leaves[x.eb_id].append((x.leave_from_date, x.leave_to_date))
    for r in raw:
        r["on_leave"] = int(any(a <= r["WDate"] <= z for a, z in leaves.get(r["eb_id"], ())))
    if raw:
        cols = list(raw[0])
        db.execute(text(f"INSERT INTO _raw_atten ({', '.join(cols)}) VALUES ({', '.join(':' + c for c in cols)})"), raw)
    shifts = [{"wdate": r.WDate.isoformat(), "wshift": r.WShift, "rows": r.n} for r in db.execute(text(
        "SELECT WDate, WShift, COUNT(*) AS n FROM _raw_atten GROUP BY WDate, WShift ORDER BY WDate, WShift"))]
    days = sorted({x["wdate"] for x in shifts})
    if not days:
        return {"shifts": [], "rows": 0, "changed": 0, "atten": {"deleted": 0, "inserted": 0}}

    def run(sql: str, **binds):
        stmt = text(sql)
        for name in ("days", *binds):
            stmt = stmt.bindparams(bindparam(name, expanding=True))
        return db.execute(stmt, {"days": days, **binds}).rowcount

    processed = "JOIN (SELECT DISTINCT WDate, WShift FROM _raw_atten) p ON p.WDate = a.WDate AND p.WShift = a.WShift"
    deleted = run(f"DELETE a FROM ATTEN a {processed} WHERE a.WDate IN :days")
    inserted = db.execute(text(_INSERT_ATTEN)).rowcount
    for rule in _ATTEN_HOURS:
        run(f"UPDATE ATTEN SET {rule} AND WDate IN :days")
    run(f"UPDATE ATTEN a {processed} SET a.HeadCount = (a.Work_HR + a.Night_HR) / 8 WHERE a.WDate IN :days")
    for targets, sources in _SECOND_SHIFT_NBJCL:
        run("""UPDATE ATTEN a
               JOIN (SELECT DISTINCT WDate, emp_code FROM ATTEN
                     WHERE WDate IN :days AND work_type = 'DUTY' AND WShift IN :src) s
                 ON s.WDate = a.WDate AND s.emp_code = a.emp_code
               SET a.work_type = 'VOUCHER'
               WHERE a.WDate IN :days AND a.work_type = 'DUTY' AND a.WShift IN :tgt""", src=sources, tgt=targets)
    # whatever type was entered: every row of a leave day becomes VOUCHER
    run("""UPDATE ATTEN a JOIN _raw_atten r ON r.ID = a.ID AND r.WDate = a.WDate
           SET a.work_type = 'VOUCHER' WHERE a.WDate IN :days AND r.on_leave = 1""")
    db.execute(text("DROP TEMPORARY TABLE IF EXISTS _raw_atten"))
    return {"shifts": shifts, "rows": sum(x["rows"] for x in shifts), "changed": 0,  # daily_attendance: none
            "atten": {"deleted": deleted, "inserted": inserted}}


def _date(v, name: str) -> date:
    try:
        return date.fromisoformat(str(v))
    except ValueError:
        raise HTTPException(status_code=400, detail=f"{name} must be a date (YYYY-MM-DD)")


def _run(db: Session, fn, *args):
    try:
        result = fn(db, *args)
        db.commit()
        return result
    except HTTPException:
        db.rollback()
        raise
    except Exception as e:  # noqa: BLE001 — surfaced to the page
        db.rollback()
        raise HTTPException(status_code=500, detail=f"Problem In Process: {e}")


@router.get("/winsome_atten_shifts")
def winsome_atten_shifts(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Shift lookup (legacy F5: Select ShiftId From Shift)."""
    _check_branch(request.query_params.get("branch_id"))
    rows = db.execute(text("SELECT SHIFTID, DES, StartTime, EndTime, ShiftHrs, Active FROM Shift ORDER BY SHIFTID"))
    return {"data": [{"shift": r.SHIFTID, "main_shift": r.DES, "start": r.StartTime, "end": r.EndTime,
                      "hours": float(r.ShiftHrs or 0), "active": r.Active} for r in rows]}


@router.post("/winsome_atten_process")
def winsome_atten_process(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Attendance Process (ProcessFrm): one date + shift."""
    body = parse_json_body(request)
    _check_branch(body.get("branch_id"))
    wdate, wshift = _date(body.get("wdate"), "Date"), str(body.get("wshift") or "").strip()
    if not wshift:
        raise HTTPException(status_code=400, detail="Shift Can't Be Blank.")
    if not db.execute(text("SELECT 1 FROM Shift WHERE SHIFTID = :s"), {"s": wshift}).first():
        raise HTTPException(status_code=400, detail=f"Unknown shift {wshift}")
    _locked(db, wdate)
    done = _run(db, attn_process, int(body["branch_id"]), wdate, wshift, int(token_data["user_id"]))
    return {"message": "Process Completed.", "data": {"wdate": wdate.isoformat(), "wshift": wshift, **done}}


@router.post("/winsome_atten_process_bulk")
def winsome_atten_process_bulk(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Attendance Process - BULK (FrmProcessBulk): every date + shift in a date range."""
    body = parse_json_body(request)
    _check_branch(body.get("branch_id"))
    from_d, to_d = _date(body.get("from_date"), "From"), _date(body.get("to_date"), "To")
    if from_d > to_d:
        raise HTTPException(status_code=400, detail="Start Date can not be greater than End Date.")
    if to_d - from_d > timedelta(days=31):  # keeps one request and its transaction short
        raise HTTPException(status_code=400, detail="Process at most 31 days at a time.")
    _locked(db, to_d, from_d)
    done = _run(db, atten_process_bulk, int(body["branch_id"]), from_d, to_d, int(token_data["user_id"]))
    return {"message": "Process Completed.",
            "data": {"from_date": from_d.isoformat(), "to_date": to_d.isoformat(), **done}}
