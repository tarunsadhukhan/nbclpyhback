"""
NBJCL Master Data - DA Rate Setup, DA Rate Update, Wages Rate Setup (src/hrms/nbjclmd/da.py, wages.py) against the
legacy rules of FrmDARate / FrmDAUpdate / FrmWagesRate. Live checks on the nbjcl tenant DB run inside one
transaction that is rolled back - nothing is kept.

The Revise tool of DA Rate Setup is frontend-only (screensRates.ts reviseDA): New DA = Old DA + DA Amt for lines whose
HR = DA Hours; the backend side it relies on (Old DA of an opened entry = saved DA) is checked here.
"""

from datetime import date, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import sessionmaker
from sqlalchemy.sql import text

from src.config.db import get_tenant_engine
from src.hrms import nbjclMasterData as md
from src.hrms.nbjclmd import da

USER = "19"
CTX = {"c": "NJB", "l": "FACTORY", "b": 87}


def _fails(status, fn, *args, **kw):
    with pytest.raises(HTTPException) as e:
        fn(*args, **kw)
    assert e.value.status_code == status, e.value.detail
    return e.value.detail


# ---------- unit ----------

def test_legacy_line_messages():
    assert da._legacy_ids([{"id": "5"}, {"id": "6"}], "x") == [5, 6]
    assert _fails(400, da._legacy_ids, [], "Kindly Enter atleast ONE Employee DA Amount.") == \
        "Kindly Enter atleast ONE Employee DA Amount."
    assert _fails(400, da._legacy_ids, [{"id": "5"}, {"id": ""}], "x") == \
        "Please Enter Employee Code/Name in Line No - 2"
    assert _fails(400, da._legacy_ids, [{"id": "5"}, {"id": "6"}, {"id": "5"}], "x") == \
        "Employee Already Selected in Line No. - 1"


def test_screens_wired():
    assert md.SCREENS["da_update"][4] is None and md.SCREENS["da_update"][6] is None  # single employee, no delete
    assert md.SCREENS["da_setup"][6] is not None and md.SCREENS["wages"][6] is not None


# ---------- live ----------

@pytest.fixture()
def db():
    try:
        s = sessionmaker(bind=get_tenant_engine("nbjcl"))()
        s.execute(text("SELECT 1 FROM PayODARate LIMIT 1"))
    except Exception as e:  # no DB access here
        pytest.skip(f"nbjcl DB not reachable: {e}")
    yield s
    s.rollback()
    s.close()


def _future_day(db) -> date:
    """A date after every rate in the tables, inside no locked period."""
    last = db.execute(text("""SELECT GREATEST((SELECT MAX(EffDate) FROM PayODARate), (SELECT MAX(EffDate) FROM
        PayOWagesRate), (SELECT MAX(effective_date) FROM worker_rate_mst))""")).scalar()
    d = last + timedelta(days=1)
    assert da._period_locked(db, CTX, d) is None
    return d


def _da_rows(db, eb, d):
    return db.execute(text("""SELECT Category, DA_Amt, DA_HR FROM PayODARate WHERE CompCode = 'NJB' AND eb_id = :e
        AND EffDate = :d"""), {"e": eb, "d": d}).fetchall()


def _wr_da(db, eb, d):
    return db.execute(text("""SELECT da_rate FROM worker_rate_mst WHERE eb_id = :e AND effective_date = :d"""),
                      {"e": eb, "d": d}).scalar()


def _group(db):
    cat = md.da_setup(db, CTX, {}, "setup")["category"][0]["value"]
    return cat


def test_da_setup_earlier_date_zero_da_and_reopen(db):
    d = _future_day(db)
    cat = _group(db)
    fill = md.da_doc(db, CTX, {"eff_date": d.isoformat(), "category": cat}, "setup")["fill"]
    assert fill and {"OrgECode", "OldDA", "DA_Amt", "DA_HR"} <= set(fill[0])
    lines = [{**fill[0], "DA_Amt": 0, "DA_HR": 0}, {**fill[1], "DA_Amt": fill[1]["OldDA"] + 10, "DA_HR": 208}]
    # a DA needs its HR; DA 0 needs none
    assert _fails(400, md.da_save, db, CTX, {"eff_date": d.isoformat(), "category": cat,
                                             "lines": [lines[0], {**lines[1], "DA_HR": 0}]}, "setup", USER) == \
        "Please Enter DA Amt/HR in Line No - 2"
    assert md.da_save(db, CTX, {"eff_date": d.isoformat(), "category": cat, "lines": lines}, "setup",
                      USER) == "Data Saved Successfully"
    assert float(_da_rows(db, int(lines[0]["id"]), d)[0].DA_Amt) == 0
    # opened entry: Old DA = the saved DA (Revise adds to it); same date may be saved again
    doc = md.da_doc(db, CTX, {"eff_date": d.isoformat(), "category": cat}, "setup")
    assert doc["editable"] and [ln["OldDA"] for ln in doc["lines"][:2]] == [0.0, round(lines[1]["DA_Amt"], 2)]
    assert md.da_save(db, CTX, {"eff_date": d.isoformat(), "category": cat, "lines": doc["lines"]}, "setup",
                      USER) == "Data Saved Successfully"
    # earlier than the group's latest date: legacy message, and the entry of the earlier date is view only
    earlier = d - timedelta(days=3)
    assert _fails(400, md.da_save, db, CTX, {"eff_date": earlier.isoformat(), "category": cat, "lines": lines[1:]},
                  "setup", USER) == f"Previous Eff.Date is {d:%d/%m/%Y}\nYou can't make Earlier/Same Day Entry."
    old = md.da_doc(db, CTX, {"eff_date": earlier.isoformat(), "category": cat}, "setup")
    assert not old["editable"] and "Previous Eff.Date" in old["note"]
    # other groups are not held back by this one
    other = md.da_setup(db, CTX, {}, "setup")["category"][1]["value"]
    last_other = da._group_last(db, CTX, other)
    assert last_other is None or last_other < d


def test_da_locked_period_message(db):
    p = db.execute(text("""SELECT Name, FromDate FROM PaySalaryPeriod WHERE CompCode = 'NJB' AND Locked = 'Y'
        ORDER BY ToDate DESC LIMIT 1""")).fetchone()
    if not p:
        pytest.skip("no locked period")
    cat = _group(db)
    line = md.da_doc(db, CTX, {"eff_date": p.FromDate.isoformat(), "category": cat}, "setup")["fill"][0]
    detail = _fails(400, md.da_save, db, CTX, {"eff_date": p.FromDate.isoformat(), "category": cat, "lines": [line]},
                    "setup", USER)
    assert detail.startswith("Period ") and detail.endswith(" is Locked,\nModification NOT Allowed")


def test_da_update_replaces_and_shows_previous(db):
    d = _future_day(db)
    cat = _group(db)
    fill = md.da_doc(db, CTX, {"eff_date": d.isoformat(), "category": cat}, "setup")["fill"]
    eb = int(fill[0]["id"])
    md.da_save(db, CTX, {"eff_date": d.isoformat(), "category": cat, "lines": fill[:2]}, "setup", USER)
    key = {"eff_date": d.isoformat(), "employee": str(eb)}
    doc = md.da_doc(db, CTX, key, "update")
    assert [ln["DA_Amt"] for ln in doc["lines"]] == [fill[0]["DA_Amt"]] and doc["editable"]
    info = {i["label"]: i["value"] for i in doc["info"]}
    assert {"Prev Eff Date", "Prev DA Amt", "Prev DA Hour"} <= set(info)
    # save replaces the DA Setup row of that employee and date
    assert md.da_save(db, CTX, {**key, "lines": [{"DA_Amt": 123.45, "DA_HR": 200}]}, "update", USER) == \
        "Data Updated Successfully."
    rows = _da_rows(db, eb, d)
    assert len(rows) == 1 and (float(rows[0].DA_Amt), float(rows[0].DA_HR)) == (123.45, 200.0)
    assert rows[0].Category == cat  # = the employee's category
    assert _wr_da(db, eb, d) == pytest.approx(123.45)
    # a new employee/date: saved, DA Hour 0 takes the previous DA hour, back-dating allowed
    eb2 = int(fill[2]["id"])
    back = d - timedelta(days=1)
    prev = da._da_old(db, [eb2], back, before_only=True).get(eb2)
    assert md.da_save(db, CTX, {"eff_date": back.isoformat(), "employee": str(eb2),
                                "lines": [{"DA_Amt": 0, "DA_HR": 0}]}, "update", USER) == "Data Saved Successfully."
    r2 = _da_rows(db, eb2, back)
    assert len(r2) == 1 and float(r2[0].DA_Amt) == 0 and float(r2[0].DA_HR) == (prev[1] if prev else 0)
    # the list is every PayODARate row, newest first, keyed by date + employee
    total, lst = md.da_list(db, CTX, {"lim": 5, "off": 0, "q": None}, "update")
    assert total >= 95000 and lst[0]["eff_date"] == d.isoformat()
    assert {"employee", "ecode", "ename", "da_amt"} <= set(lst[0])
    assert [r["eff_date"] for r in lst] == sorted((r["eff_date"] for r in lst), reverse=True)


def _wages_line(db, d, eb):
    return md.wages_lines(db, CTX, {"eff_date": d.isoformat(), "ids": [eb]}, "")[0]


def test_wages_rules(db):
    d = _future_day(db)
    fill = md.da_doc(db, CTX, {"eff_date": d.isoformat(), "category": _group(db)}, "setup")["fill"]
    eb, eb2 = int(fill[0]["id"]), int(fill[1]["id"])
    line = _wages_line(db, d, eb)
    assert "OldBasic" not in line
    base = db.execute(text("""SELECT Basic, Basic_HR FROM PayOWagesRate WHERE eb_id = :e ORDER BY EffDate DESC,
        DocEntry DESC LIMIT 1"""), {"e": eb}).fetchone()
    if base is None or float(base.Basic or 0) == 0:
        assert _fails(400, md.wages_save, db, CTX, {"eff_date": d.isoformat(), "lines": [{**line, "FBasic": 0}]},
                      "", USER) == "Please Enter Basic Rate/HR in Line No - 1"
    if base is None or float(base.Basic_HR or 0) == 0:
        assert _fails(400, md.wages_save, db, CTX, {"eff_date": d.isoformat(),
                                                    "lines": [{**line, "FBasic": 100, "FBasic_HR": 0}]},
                      "", USER) == "Please Enter Basic Rate/HR in Line No - 1"
    assert _fails(400, md.wages_save, db, CTX, {"eff_date": d.isoformat(), "lines": [line, line]}, "", USER) == \
        "Employee Already Selected in Line No. - 1"
    line = {**line, "FBasic": float(line["FBasic"] or 100) or 100, "FBasic_HR": float(line["FBasic_HR"] or 208) or 208}
    assert md.wages_save(db, CTX, {"eff_date": d.isoformat(), "lines": [line]}, "", USER) == "Data Saved Successfully"
    rt = "SELECT RateType FROM PayOWagesRate WHERE eb_id = :e AND EffDate = :d"
    assert db.execute(text(rt), {"e": eb, "d": d}).scalar() == "T"  # '' or odd values become T
    db.execute(text("UPDATE PayOWagesRate SET RateType = 'P' WHERE eb_id = :e AND EffDate = :d"), {"e": eb, "d": d})
    md.wages_save(db, CTX, {"eff_date": d.isoformat(), "lines": [line]}, "", USER)
    assert db.execute(text(rt), {"e": eb, "d": d}).scalar() == "P"  # P is kept
    # earlier than the location's latest wages date, even for an employee without a later rate
    earlier = d - timedelta(days=1)
    other = _wages_line(db, earlier, eb2)
    other = {**other, "FBasic": float(other["FBasic"] or 100) or 100}
    assert _fails(400, md.wages_save, db, CTX, {"eff_date": earlier.isoformat(), "lines": [other]}, "", USER) == \
        f"Previous Eff.Date is {d:%d/%m/%Y}\nYou can't make Earlier/Same Day Entry."
    assert not md.wages_doc(db, CTX, {"eff_date": earlier.isoformat()}, "")["editable"]


def test_worker_rate_change_is_carried_into_later_copies(db):
    """A DA saved on d reaches the worker's later worker_rate_mst rows that still hold the old DA (copies made by a
    wages save), up to the next PayODARate date; a later row with a different DA is left alone."""
    from src.hrms.nbjclmd.common import _wr_set
    eb = db.execute(text("""SELECT w.eb_id FROM worker_rate_mst w JOIN hrms_ed_official_details o ON o.eb_id = w.eb_id
        GROUP BY w.eb_id HAVING COUNT(*) >= 1 ORDER BY w.eb_id LIMIT 1""")).scalar()
    far = date(2099, 1, 1)
    d, later, other = far, far + timedelta(days=10), far + timedelta(days=20)
    base = dict(db.execute(text("""SELECT fbasic, fbasic_hr, da_all, da_rate, hra, hrd, quarter, pf, esi, ptax
        FROM worker_rate_mst WHERE eb_id = :e ORDER BY effective_date DESC, worker_rate_id DESC LIMIT 1"""),
        {"e": eb}).fetchone()._mapping)
    old = float(base["da_rate"] or 0)
    cols = ", ".join(base)
    for dt, da_rate in ((later, old), (other, old + 7)):
        db.execute(text(f"INSERT INTO worker_rate_mst (eb_id, effective_date, {cols}, is_active) VALUES "
                        f"(:e, :dt, {', '.join(':' + c for c in base)}, 0)"),
                   {**base, "da_rate": da_rate, "e": eb, "dt": dt})
    _wr_set(db, eb, d, {"da_rate": old + 1})
    got = dict(db.execute(text("""SELECT effective_date, da_rate FROM worker_rate_mst WHERE eb_id = :e
        AND effective_date >= :d"""), {"e": eb, "d": d}).fetchall())
    assert float(got[d]) == old + 1
    assert float(got[later]) == old + 1          # the copy follows
    assert float(got[other]) == old + 7          # a different DA stays
    active = db.execute(text("""SELECT effective_date FROM worker_rate_mst WHERE eb_id = :e AND is_active = 1"""),
                        {"e": eb}).fetchall()
    assert [r[0] for r in active] == [other]
