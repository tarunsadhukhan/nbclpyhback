"""
NBJCL Master Data - Work Type Master, Work Type Allocation, Dept. Voucher Rate, Emp. Voucher Rate (legacy
FrmWorkTypeMst, FrmWorkTypeAllocation, FrmDptVchRate_NBJCL, FrmEmpVchRate_Dept_Ocp). Live checks against the nbjcl
tenant DB inside one transaction that is rolled back - nothing is kept.

    python -m pytest src/test/test_hrms_nbjcl_md_voucher.py -q
"""

from datetime import date, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import sessionmaker
from sqlalchemy.sql import text

from src.config.db import get_tenant_engine
from src.hrms import nbjclMasterData as md
from src.hrms.nbjclmd import voucher as vc
from src.hrms.nbjclmd import worktype as wk

USER = "19"
CTX = {"c": "NJB", "l": "FACTORY", "b": 87}
PG = {"lim": 500, "off": 0, "q": None}


def _fails(status, fn, *args, **kw):
    with pytest.raises(HTTPException) as e:
        fn(*args, **kw)
    assert e.value.status_code == status, e.value.detail
    return e.value.detail


def test_voucher_screens_have_no_delete():
    _fails(404, md._screen, "dept_vch", 6)
    _fails(404, md._screen, "emp_vch", 6)


@pytest.fixture()
def db():
    try:
        s = sessionmaker(bind=get_tenant_engine("nbjcl"))()
        s.execute(text("SELECT 1 FROM PayVchRate LIMIT 1"))
    except Exception as e:  # no DB access here
        pytest.skip(f"nbjcl DB not reachable: {e}")
    yield s
    s.rollback()
    s.close()


# ---------- Work Type Master ----------

def test_work_type_is_append_only(db):
    wt = wk.work_type_doc(db, CTX, {}, "")["lines"]
    free = next(n for n in range(1, 1000) if n not in {w["SLNO"] for w in wt})
    new = {"SLNO": free, "WType": "Test Wt"}
    # saved rows not sent are kept, the new one is inserted as typed
    assert wk.work_type_save(db, CTX, {"lines": [new]}, "", USER) == "Data Saved."
    assert wk.work_type_doc(db, CTX, {}, "")["lines"] == sorted(wt + [new], key=lambda r: r["SLNO"])
    # a saved row can't be renamed, a name can't be entered twice
    renamed = [{**wt[0], "WType": wt[0]["WType"] + "X"}]
    assert "already used" in _fails(400, wk.work_type_save, db, CTX, {"lines": renamed}, "", USER)
    other = next(n for n in range(999, 0, -1) if n not in {w["SLNO"] for w in wt} | {free})
    twice = [{"SLNO": other, "WType": wt[0]["WType"].lower()}]
    assert "already entered" in _fails(400, wk.work_type_save, db, CTX, {"lines": twice}, "", USER)
    assert "WTYPE" in _fails(400, wk.work_type_save, db, CTX, {"lines": [{"SLNO": other, "WType": " "}]}, "", USER)


# ---------- Work Type Allocation ----------

def test_work_alloc_grades_include_saved_ones(db):
    wa = wk.work_alloc_doc(db, CTX, {}, "")["lines"]
    db.execute(text("INSERT INTO WType1 (WTypeId, Grade, RestDay, `Leave`) VALUES (:w, 'ZZ OLD GRADE', 'N', 'N')"),
               {"w": int(wa[0]["WTypeId"])})
    grades = [o["value"] for o in wk.work_alloc_setup(db, CTX, {}, "")["Grade"]]
    assert "ZZ OLD GRADE" in grades
    assert set(db.execute(text("SELECT GrdName FROM PayEGrade WHERE Active = 'Y'")).scalars()) <= set(grades)
    lines = wk.work_alloc_doc(db, CTX, {}, "")["lines"]
    assert wk.work_alloc_save(db, CTX, {"lines": lines}, "", USER) == "Data Saved Successfully"
    assert "Grid Can't Empty." == _fails(400, wk.work_alloc_save, db, CTX, {"lines": []}, "", USER)


# ---------- Dept. Voucher Rate ----------

def _dept_pair(db):
    """An active department and shift that already has rates, its latest date and lines."""
    r = db.execute(text("""SELECT v.DeptCode, v.WShift, MAX(v.EffDate) AS last FROM PayDptVchRate v
        JOIN ODPT o ON o.DeptCode = v.DeptCode AND o.OCPCode = v.OcpCode AND o.Active = 'Y'
        WHERE v.CompCode = 'NJB' AND v.Location = 'FACTORY' AND v.WShift IN ('A', 'B', 'C')
        GROUP BY v.DeptCode, v.WShift ORDER BY COUNT(*) DESC LIMIT 1""")).fetchone()
    return r.DeptCode, r.WShift, r.last


def test_dept_setup_and_list_follow_legacy(db):
    s = vc.vch_setup(db, CTX, {}, "dept")
    assert {o["value"] for o in s["shift"]} == set(db.execute(text(
        "SELECT DISTINCT DES FROM Shift WHERE Active = 'Y' AND DES <> ''")).scalars())
    total, rows = vc.dept_list(db, CTX, PG, "dept")
    depts = db.execute(text("SELECT COUNT(DISTINCT DeptCode) FROM ODPT WHERE Active = 'Y'")).scalar()
    assert total == depts * len(s["shift"])
    dept, sh, last = _dept_pair(db)
    hit = vc.dept_list(db, CTX, {**PG, "q": f"%{dept}%"}, "dept")[1]
    assert {"eff_date": last.isoformat(), "dept": dept, "shift": sh} in [
        {k: r[k] for k in ("eff_date", "dept", "shift")} for r in hit]
    assert all(r["editable"] for r in rows)


def test_dept_save_per_shift_with_legacy_checks(db):
    dept, sh, last = _dept_pair(db)
    d = max(date.today(), last + timedelta(days=1)).isoformat()
    key = {"eff_date": d, "dept": dept, "shift": sh}
    doc = vc.dept_doc(db, CTX, key, "dept")
    assert doc["lines"] == [] and doc["editable"] and doc["fill"]
    assert {ln["WShift"] for ln in doc["fill"]} == {sh}
    prev = vc.dept_doc(db, CTX, {**key, "eff_date": last.isoformat()}, "dept")["lines"]
    assert {ln["OcpCode"] for ln in prev} <= {ln["OcpCode"] for ln in doc["fill"]}
    lines = [{**ln, "Rate": 0} for ln in doc["fill"]]
    assert _fails(400, vc.dept_save, db, CTX, {**key, "lines": lines}, "dept", USER) == \
        "Kindly, Enter Rate in Line No. - 1"
    lines = [{**ln, "Rate": ln["Rate"] or 5, "WShift": "X"} for ln in doc["fill"]]
    assert _fails(400, vc.dept_save, db, CTX, {**key, "lines": []}, "dept", USER) == \
        "Kindly Enter atleast ONE Occupation Rate."
    assert _fails(400, vc.dept_save, db, CTX, {**key, "dept": "", "lines": lines}, "dept", USER) == \
        "Department Can't Be BLank."
    other = {r[0]: r[1] for r in db.execute(text("""SELECT WShift, COUNT(*) FROM PayDptVchRate WHERE CompCode = 'NJB'
        AND Location = 'FACTORY' AND DeptCode = :dept AND WShift <> :sh GROUP BY WShift"""), {"dept": dept, "sh": sh})}
    assert vc.dept_save(db, CTX, {**key, "lines": lines}, "dept", USER) == "Data Saved Successfully."
    saved = vc.dept_doc(db, CTX, key, "dept")
    assert len(saved["lines"]) == len(lines) and {ln["WShift"] for ln in saved["lines"]} == {sh}  # key shift wins
    # same date again = overwrite; the other shifts are untouched
    assert vc.dept_save(db, CTX, {**key, "lines": lines[:1]}, "dept", USER) == "Data Saved Successfully."
    assert len(vc.dept_doc(db, CTX, key, "dept")["lines"]) == 1
    assert other == {r[0]: r[1] for r in db.execute(text("""SELECT WShift, COUNT(*) FROM PayDptVchRate
        WHERE CompCode = 'NJB' AND Location = 'FACTORY' AND DeptCode = :dept AND WShift <> :sh GROUP BY WShift"""),
        {"dept": dept, "sh": sh})}
    # an earlier date is refused and shown view only
    early = {**key, "eff_date": last.isoformat()}
    assert vc.dept_doc(db, CTX, early, "dept")["editable"] is False
    assert _fails(400, vc.dept_save, db, CTX, {**early, "lines": lines}, "dept", USER) == \
        f"Previous Eff.Date is {date.fromisoformat(d):%d/%m/%Y}\nYou can't make Earlier Entry."


# ---------- Emp. Voucher Rate ----------

def test_emp_save_follows_legacy(db):
    s = vc.vch_setup(db, CTX, {}, "emp")
    assert s["WShift"][0]["value"] == "" and "shift" not in s
    code = s["ecode"][0]["value"]
    last = vc._emp_last(db, CTX)
    today = date.today().isoformat()
    future = (date.today() + timedelta(days=1)).isoformat()
    line = {"ecode": code, "DeptCode": "", "OcpCode": "", "WShift": "", "SpRate": 12.5, "RestDayRate": 3,
            "Rate": 99}
    assert _fails(400, vc.emp_save, db, CTX, {"eff_date": today, "lines": []}, "emp", USER) == \
        "Kindly Enter atleast ONE Occupation Rate."
    assert _fails(400, vc.emp_save, db, CTX, {"eff_date": future, "lines": [line]}, "emp", USER) == \
        "Post Date Entry Not Allowed."
    assert _fails(400, vc.emp_save, db, CTX, {"eff_date": today, "lines": [{"ecode": " "}]}, "emp", USER) == \
        "Kindly Enter atleast ONE Occupation Rate."
    # a blank-employee line is skipped; SlNo keeps the grid line; Rate is always 0, Final Rate = Sp.Rate
    assert vc.emp_save(db, CTX, {"eff_date": today, "lines": [{"ecode": ""}, line]}, "emp", USER) == \
        "Data Saved Successfully."
    r = db.execute(text("""SELECT SlNo, Rate, SpRate, FinalRate, WShift FROM PayVchRate WHERE CompCode = 'NJB'
        AND Location = 'FACTORY' AND EffDate = :d"""), {"d": today}).fetchall()
    assert [(int(x.SlNo), float(x.Rate), float(x.SpRate), float(x.FinalRate), x.WShift) for x in r] == \
        [(2, 0.0, 12.5, 12.5, "")]
    assert vc.emp_doc(db, CTX, {"eff_date": today}, "emp")["editable"]
    # company-wide: any date earlier than the latest one is refused and view only (same day is allowed above)
    early = (last if last and last < date.today() else date.today() - timedelta(days=30)) - timedelta(days=1)
    assert _fails(400, vc.emp_save, db, CTX, {"eff_date": early.isoformat(), "lines": [line]}, "emp", USER) == \
        f"Previous Eff.Date is {date.today():%d/%m/%Y}\nYou can't make Earlier/Same Day Entry."
    assert vc.emp_doc(db, CTX, {"eff_date": early.isoformat()}, "emp")["editable"] is False
    rows = vc.emp_list(db, CTX, {"lim": 3, "off": 0, "q": None}, "emp")[1]
    assert rows[0]["eff_date"] == today and rows[0]["editable"]
    assert not any(x["editable"] for x in rows[1:])
