"""
NBJCL Master Data - Staff Salary Setup, PTAX Rate Setup (src/hrms/nbjclmd/staff.py, ptax.py) and Holiday Master
remarks (src/hrms/holidayMaster.py), checked against the legacy FrmPayOSAL_NJB / FrmPTaxRate / FrmHoliday rules.
Live checks run on the nbjcl tenant DB inside a transaction that is rolled back - nothing is kept.
"""

import calendar
from datetime import date, timedelta

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from sqlalchemy.sql import text

from src.authorization.utils import get_current_user_with_refresh
from src.config.db import get_tenant_db, get_tenant_engine
from src.hrms import holidayMaster as hm
from src.hrms.nbjclmd import ptax, staff

USER = "19"
CTX = {"c": "NJB", "l": "FACTORY", "b": 87}
EARLIER = "\nYou can't make Earlier/Same Day Entry."


def _fails(status, fn, *args, **kw):
    with pytest.raises(HTTPException) as e:
        fn(*args, **kw)
    assert e.value.status_code == status, e.value.detail
    return e.value.detail


# ---------- unit ----------

def test_staff_line_checks_follow_legacy():
    ok = {"id": "A1", "BasicAmt": 100, "BasicHR": 0}
    assert staff._check_lines([ok], "STAFF") == ["A1"]  # Basic/HR may be 0 for grade STAFF only
    assert _fails(400, staff._check_lines, [ok], "OTHER STAFF") == "Please Enter Basic Rate/HR in Line No - 1"
    assert _fails(400, staff._check_lines, [ok, {**ok, "BasicAmt": 0}], "STAFF") == \
        "Please Enter Basic Rate/HR in Line No - 2"
    assert _fails(400, staff._check_lines, [{"id": ""}], "STAFF") == "Please Enter Employee Code/Name in Line No - 1"
    assert _fails(400, staff._check_lines, [ok, ok], "STAFF") == "Employee Already Selected in Line No. - 1"
    assert _fails(400, staff._check_lines, [], "STAFF") == "Kindly Enter atleast ONE Employee Wages Rate."


def test_staff_key_messages_and_default_location():
    assert _fails(400, staff._staff_key, {"sub_group": "X"}, CTX) == "Please Select Grade."
    assert _fails(400, staff._staff_key, {"grade": "STAFF"}, CTX) == "Please Select SubGroup."
    assert _fails(400, staff._staff_key, {"sub_group": "X"}, CTX, True) == "Grade Can't Be BLank."
    assert _fails(400, staff._staff_key, {"grade": "STAFF"}, CTX, True) == "SubGroup Can't Be BLank."
    k = staff._staff_key({"grade": "STAFF", "sub_group": "STAFF", "eff_date": "2099-02-10"}, CTX)
    assert k["sl"] == "FACTORY"
    assert staff._othr_njb_staff(CTX, k) == 28 * 8
    assert staff._othr_njb_staff(CTX, {**k, "sg": "CLERK"}) is None


def test_ptax_checks_follow_legacy():
    lim = {c: ("num", 99999999999.99, 2) for c in ("FRate", "SRate", "FRate_HR")}
    s = lambda f, r, a: {"FRate": f, "SRate": r, "FRate_HR": a}  # noqa: E731
    assert _fails(400, ptax._check, [], lim) == "Kindly Enter atleast ONE Employee DA Amount."
    assert _fails(400, ptax._check, [s(1, 20000, 0), s(20000.01, 0, 100)], lim) == \
        "Please Enter Rate1 and Rate2 in Line No - 2"
    assert _fails(400, ptax._check, [s(0, 20000, 0)], lim) == "Please Enter Rate1 and Rate2 in Line No - 1"
    assert _fails(400, ptax._check, [s(1, 20000, 0), s(20000.01, 30000, 0)], lim) == "Please Enter Amt in Line No - 2"
    # the lowest slab may have Amt 0 wherever it is typed; slabs come back sorted
    assert ptax._check([s(20000.01, 30000, 100), s(1, 20000, 0)], lim)[0] == (1, 20000, 0)
    assert "overlap" in _fails(400, ptax._check, [s(1, 100, 0), s(50, 200, 10)], lim)


# ---------- live ----------

@pytest.fixture()
def db():
    try:
        s = Session(bind=get_tenant_engine("nbjcl"))
        s.execute(text("SELECT 1 FROM PayOSAL LIMIT 1"))
    except Exception as e:  # no DB access here
        pytest.skip(f"nbjcl DB not reachable: {e}")
    yield s
    s.rollback()
    s.close()


def _group(db, sub_group):
    return db.execute(text("""SELECT Grade, SubGroup, MAX(EffDate) last FROM PayOSAL WHERE CompCode = 'NJB'
        AND Location = 'FACTORY' AND SubGroup = :sg GROUP BY Grade, SubGroup"""), {"sg": sub_group}).fetchone()


def _key(g, d):
    return {"location": "", "grade": g.Grade, "sub_group": g.SubGroup, "eff_date": d}


def _good(lines, grade):
    return [ln for ln in lines if ln["BasicAmt"] and (ln["BasicHR"] or grade == "STAFF")]


def test_staff_setup_lists_legacy_lookups(db):
    s = staff.staff_setup(db, CTX, {}, "")
    grades = {o["value"] for o in s["grade"]}
    assert {"STAFF", "OTHER STAFF", "MILL-WORKMEN"} <= grades  # every PayEGrade grade, like legacy
    assert "CLERK" in {o["value"] for o in s["sub_group"]}
    assert "FACTORY" in {o["value"] for o in s["location"]}


def test_staff_earlier_date_is_refused(db):
    g = _group(db, "CLERK")
    earlier = (g.last - timedelta(days=1)).isoformat()
    line = {"id": "X1", "BasicAmt": 100, "BasicHR": 208}
    assert _fails(400, staff.staff_save, db, CTX, {**_key(g, earlier), "lines": [line]}, "", USER) == \
        f"Previous Eff.Date is {g.last:%d/%m/%Y}{EARLIER}"
    d = staff.staff_doc(db, CTX, _key(g, earlier), "")
    assert not d["editable"] and f"{g.last:%d/%m/%Y}" in d["note"]
    assert "Previous Eff.Date" in _fails(400, staff.staff_delete, db, CTX, _key(g, earlier), USER, "")


def test_staff_fill_save_zeroes_flag_off_amounts(db):
    g = _group(db, "CLERK")
    d = "2099-02-01"
    doc = staff.staff_doc(db, CTX, _key(g, d), "")
    fill = _good(doc["fill"], g.Grade)
    assert fill and doc["editable"]
    # legacy inner join: only employees that already have a salary row on or before the date
    codes = [ln["ecode"] for ln in doc["fill"]]
    have = {r[0] for r in db.execute(text("SELECT DISTINCT ECode FROM PayOSAL WHERE EffDate <= :d"), {"d": d})}
    assert set(codes) <= have
    assert all(ln["OldBasic"] == ln["BasicAmt"] for ln in doc["fill"])
    # flag off -> amount cleared on save
    ln = {**fill[0], "HRA": "N", "HRARate": 12, "OTAllow": "N", "OTRate": 50, "OTHR": 200,
          "LIC": "N", "LICAmt": 300, "Coal": "N", "CoalDays": 4, "CoalRate": 9, "Gas": "Y", "GasAmt": 25}
    assert _fails(400, staff.staff_save, db, CTX, {**_key(g, d), "lines": [{**ln, "BasicAmt": 0}]}, "", USER) == \
        "Please Enter Basic Rate/HR in Line No - 1"
    assert staff.staff_save(db, CTX, {**_key(g, d), "lines": [ln]}, "", USER) == "Data Saved Successfully"
    r = db.execute(text("""SELECT * FROM PayOSAL WHERE CompCode = 'NJB' AND Location = 'FACTORY' AND EffDate = :d
        AND Grade = :g AND SubGroup = :sg"""), {"d": d, "g": g.Grade, "sg": g.SubGroup}).fetchall()
    assert len(r) == 1
    row = r[0]
    assert (float(row.HRARate), float(row.OTRate), float(row.OTHR), float(row.LICAmt), float(row.CoalDays),
            float(row.CoalRate)) == (0, 0, 0, 0, 0, 0)
    assert float(row.GasAmt) == 25
    assert row.EGroup == "01 - PERMANENT"
    # opened entry: Old Basic = the saved Basic, no Fill
    opened = staff.staff_doc(db, CTX, _key(g, d), "")
    assert opened["fill"] is None and opened["lines"][0]["OldBasic"] == float(row.BasicAmt)
    # same date replaces and keeps the DocEntry
    staff.staff_save(db, CTX, {**_key(g, d), "lines": [{**ln, "BasicAmt": ln["BasicAmt"] + 1}]}, "", USER)
    again = db.execute(text("""SELECT DocEntry, BasicAmt FROM PayOSAL WHERE EffDate = :d AND Grade = :g
        AND SubGroup = :sg"""), {"d": d, "g": g.Grade, "sg": g.SubGroup}).fetchall()
    assert len(again) == 1 and again[0].DocEntry == row.DocEntry
    assert staff.staff_delete(db, CTX, _key(g, d), USER, "") == "Entry deleted"


def test_staff_othr_fill_for_njb_staff(db):
    g = _group(db, "STAFF")
    d = date(2099, 2, 1)
    fill = staff.staff_doc(db, CTX, _key(g, d.isoformat()), "")["fill"]
    assert fill, "no STAFF employees with a salary row"
    assert all(ln["OTHR"] == calendar.monthrange(d.year, d.month)[1] * 8 for ln in fill)
    # other sub groups copy OTHR from the rate in force
    c = _group(db, "CLERK")
    prev = staff._staff_prev(db, [ln["ecode"] for ln in staff.staff_doc(db, CTX, _key(c, d.isoformat()), "")["fill"]],
                             d)
    clerk = staff.staff_doc(db, CTX, _key(c, d.isoformat()), "")["fill"]
    assert all(float(ln["OTHR"]) == float(prev[ln["ecode"]]["OTHR"]) for ln in clerk)


def test_ptax_save_rules(db):
    last = db.execute(text("""SELECT MAX(EffDate) FROM PayOMiscRate WHERE CompCode = 'NJB' AND Location = 'FACTORY'
        AND All_Type = 'PTAX'""")).scalar()
    slabs = [{"FRate": 20000.01, "SRate": 99999999, "FRate_HR": 200}, {"FRate": 1, "SRate": 20000, "FRate_HR": 0}]
    earlier = (last - timedelta(days=1)).isoformat()
    assert _fails(400, ptax.ptax_save, db, CTX, {"location": "", "eff_date": earlier, "lines": slabs}, "", USER) == \
        f"Previous Eff.Date is {last:%d/%m/%Y}{EARLIER}"
    assert _fails(400, ptax.ptax_save, db, CTX, {"location": "", "eff_date": "2099-01-01",
                                                 "lines": [slabs[1], {**slabs[0], "FRate_HR": 0}]}, "", USER) == \
        "Please Enter Amt in Line No - 2"
    assert _fails(400, ptax.ptax_save, db, CTX, {"location": "", "eff_date": "2099-01-01",
                                                 "lines": [{**slabs[1], "SRate": 0}]}, "", USER) == \
        "Please Enter Rate1 and Rate2 in Line No - 1"
    assert ptax.ptax_save(db, CTX, {"location": "", "eff_date": "2099-01-01", "lines": slabs}, "", USER) == \
        "Data Saved Successfully"
    doc = ptax.ptax_doc(db, CTX, {"location": "FACTORY", "eff_date": "2099-01-01"}, "")
    assert [ln["FRate"] for ln in doc["lines"]] == [1, 20000.01] and doc["editable"]
    assert not ptax.ptax_doc(db, CTX, {"location": "", "eff_date": earlier}, "")["editable"]
    assert ptax.ptax_delete(db, CTX, {"location": "", "eff_date": "2099-01-01"}, USER, "") == "Entry deleted"


# ---------- Holiday Master remarks (through the API, rolled back) ----------

@pytest.fixture()
def holiday_client():
    try:
        conn = get_tenant_engine("nbjcl").connect()
    except Exception as e:
        pytest.skip(f"nbjcl DB not reachable: {e}")
    outer = conn.begin()
    s = Session(bind=conn, join_transaction_mode="create_savepoint")  # the handler's commit stays inside `outer`
    app = FastAPI()
    app.include_router(hm.router, prefix="/api/hrms")
    app.dependency_overrides[get_tenant_db] = lambda: s
    app.dependency_overrides[get_current_user_with_refresh] = lambda: {"user_id": 19}
    yield TestClient(app), s
    s.close()
    outer.rollback()
    conn.close()


def test_holiday_remarks_round_trip(holiday_client):
    client, s = holiday_client
    if not hm._has_remarks(s):
        pytest.skip("holiday_master.remarks not migrated on nbjcl")
    rows = [{"holiday_id": None, "holiday_date": "2099-01-26", "holiday": "Republic Day", "remarks": "Paid"},
            {"holiday_id": None, "holiday_date": "2099-08-15", "holiday": "Independence Day"}]
    r = client.post("/api/hrms/holiday_year_save", json={"branch_id": 87, "year": 2099, "rows": rows})
    assert r.status_code == 200, r.text
    assert r.json()["message"] == "Data Saved Successfully"
    got = client.get("/api/hrms/holiday_year?branch_id=87&year=2099").json()["data"]
    assert [(x["holiday"], x["remarks"]) for x in got] == [("Republic Day", "Paid"), ("Independence Day", "")]
    got[1]["remarks"] = "Flag hoisting"
    r = client.post("/api/hrms/holiday_year_save", json={"branch_id": 87, "year": 2099, "rows": got})
    assert r.status_code == 200, r.text
    got = client.get("/api/hrms/holiday_year?branch_id=87&year=2099").json()["data"]
    assert got[1]["remarks"] == "Flag hoisting"


def test_holiday_legacy_messages(holiday_client):
    client, _ = holiday_client
    post = lambda body: client.post("/api/hrms/holiday_year_save", json={"branch_id": 87, **body})  # noqa: E731
    assert post({"year": "", "rows": []}).json()["detail"] == "Enter Year in Correct Format."
    assert post({"year": 2099, "rows": []}).json()["detail"] == "Kindly Enter atleast ONE Date and Event."
    assert post({"year": 2099, "rows": [{"holiday_date": "x", "holiday": "A"}]}).json()["detail"] == \
        "Please Enter valid Date in Line No - 1"
    assert post({"year": 2099, "rows": [{"holiday_date": "2099-01-01", "holiday": " "}]}).json()["detail"] == \
        "Please Enter Event in Line No - 1"


def test_holiday_works_without_remarks_column(holiday_client, monkeypatch):
    client, _ = holiday_client
    monkeypatch.setattr(hm, "_has_remarks", lambda db: False)  # a tenant not migrated yet
    rows = [{"holiday_id": None, "holiday_date": "2099-05-01", "holiday": "May Day", "remarks": "ignored"}]
    r = client.post("/api/hrms/holiday_year_save", json={"branch_id": 87, "year": 2099, "rows": rows})
    assert r.status_code == 200, r.text
    got = client.get("/api/hrms/holiday_year?branch_id=87&year=2099").json()["data"]
    assert got and got[0]["remarks"] == ""
