"""
NBJCL Master Data menu (src/hrms/nbjclMasterData.py): unit checks of the helpers, then a live check against the
nbjcl tenant DB. Writes run inside one transaction that is rolled back - nothing is kept.

    python -m pytest src/test/test_hrms_nbjcl_master_data.py -q
"""

from datetime import date, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import sessionmaker
from sqlalchemy.sql import text

from src.config.db import get_tenant_engine
from src.hrms import nbjclMasterData as md
from src.hrms.nbjclmd import common as cm

USER = "19"


def _fails(status, fn, *args, **kw):
    with pytest.raises(HTTPException) as e:
        fn(*args, **kw)
    assert e.value.status_code == status, e.value.detail
    return e.value.detail


# ---------- unit ----------

def test_scope_needs_the_nbjcl_branch():
    assert md._ctx({"branch_id": "87"}) == {"c": "NJB", "l": "FACTORY", "b": 87}
    assert "NBJCL" in _fails(400, md._ctx, {"branch_id": "110"})
    _fails(400, md._ctx, {})


def test_value_checks_range_and_flags():
    num = ("num", 999.99, 2)
    assert cm._value({"x": "12.345"}, "x", num, 1) == 12.35
    assert cm._value({}, "x", num, 1) == 0
    assert "between" in _fails(400, cm._value, {"x": 1000}, "x", num, 1)
    assert "between" in _fails(400, cm._value, {"x": -1}, "x", num, 1)
    assert cm._value({"x": -5}, "x", num, 1, lo=-999.99) == -5
    assert "number" in _fails(400, cm._value, {"x": "abc"}, "x", num, 3)
    assert cm._value({"x": "y"}, "x", ("flag", 1, 0), 1) == "Y"
    assert cm._value({"x": 1}, "x", ("flag", 1, 0), 1) == "N"


def test_ids_refuse_blank_and_repeated_lines():
    assert cm._ids([{"id": "5"}, {"id": "6"}]) == ["5", "6"]
    assert "at least one" in _fails(400, cm._ids, [])
    assert "line 1" in _fails(400, cm._ids, [{"id": "5"}, {"id": "5"}])
    assert "select" in _fails(400, cm._ids, [{"id": ""}])


def test_unknown_screen():
    _fails(404, md._screen, "nope", 1)
    _fails(404, md._screen, "work_type", 4)  # no Add Employee there


# ---------- live ----------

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


CTX = {"c": "NJB", "l": "FACTORY", "b": 87}


def _wr(db, eb):
    return db.execute(text("""SELECT effective_date, fbasic, da_rate, is_active FROM worker_rate_mst WHERE eb_id = :e
        ORDER BY effective_date DESC, worker_rate_id DESC LIMIT 1"""), {"e": eb}).fetchone()


def _future_day(db):
    """A date after every rate in the tables, inside no locked period."""
    last = db.execute(text("""SELECT GREATEST((SELECT MAX(EffDate) FROM PayODARate), (SELECT MAX(EffDate) FROM
        PayOWagesRate), (SELECT MAX(effective_date) FROM worker_rate_mst))""")).scalar()
    return (last + timedelta(days=1)).isoformat()


def test_every_screen_reads(db):
    for name, (mode, setup, lister, doc, *_rest) in md.SCREENS.items():
        assert isinstance(setup(db, CTX, {}, mode), dict)
        total, rows = lister(db, CTX, {"lim": 2, "off": 0, "q": None}, mode)
        assert total >= len(rows)
        if rows and rows[0].get("eff_date", "-"):  # dept_vch lists never-rated dept/shift pairs without a date
            key = {k: rows[0][k] for k in ("eff_date", "category", "group", "grade", "sub_group", "location", "dept", "shift",
                                         "employee")
                   if k in rows[0]}
            d = doc(db, CTX, key, mode)
            assert {"lines", "editable", "note"} <= set(d), name


def test_da_rate_follows_into_worker_rate_and_back(db):
    d = _future_day(db)
    cat = md.da_setup(db, CTX, {}, "setup")["category"][0]["value"]
    fill = md.da_doc(db, CTX, {"eff_date": d, "category": cat}, "setup")["fill"]
    lines = [{**ln, "DA_Amt": ln["DA_Amt"] + 100} for ln in fill[:2]]
    eb = int(lines[0]["id"])
    before = _wr(db, eb)
    assert md.da_save(db, CTX, {"eff_date": d, "category": cat, "lines": lines}, "setup", USER) == "Data Saved Successfully"
    now = _wr(db, eb)
    assert (str(now.effective_date), now.da_rate, now.is_active) == (d, round(lines[0]["DA_Amt"], 2), 1)
    # the same employee can't get a second DA of that date, nor one dated earlier
    assert "already has a DA rate" in _fails(400, md.da_save, db, CTX, {"eff_date": d, "lines": lines[:1]}, "setup",
                                              USER)
    earlier = (date.fromisoformat(d) - timedelta(days=1)).isoformat()
    assert "Previous Eff.Date" in _fails(400, md.da_save, db, CTX, {"eff_date": earlier, "category": cat, "lines": lines[:1]},
                                "setup", USER)
    md.da_save(db, CTX, {"eff_date": d, "category": cat, "lines": []}, "setup", USER)
    assert _wr(db, eb) == before


def test_wages_rate_follows_into_worker_rate_and_back(db):
    d = _future_day(db)
    eb = int(md.da_doc(db, CTX, {"eff_date": d, "category": md.da_setup(db, CTX, {}, "setup")["category"][0]["value"]},
                       "setup")["fill"][0]["id"])
    before = _wr(db, eb)
    line = md.wages_lines(db, CTX, {"eff_date": d, "ids": [eb]}, "")[0]
    line["FBasic"] = float(line["FBasic"] or 100) + 5
    assert "Basic Rate/HR" in _fails(400, md.wages_save, db, CTX, {"eff_date": d, "lines": [{**line, "FBasic": 0}]},
                                     "", USER)
    md.wages_save(db, CTX, {"eff_date": d, "lines": [line]}, "", USER)
    assert _wr(db, eb).fbasic == round(line["FBasic"], 2)
    md.wages_save(db, CTX, {"eff_date": d, "lines": []}, "", USER)
    assert _wr(db, eb) == before


def test_masters_validate(db):
    wt = md.work_type_doc(db, CTX, {}, "")["lines"]
    assert md.work_type_save(db, CTX, {"lines": wt[:1]}, "", USER) == "Data Saved."  # append-only: nothing removed
    assert md.work_type_doc(db, CTX, {}, "")["lines"] == wt
    assert "already used" in _fails(400, md.work_type_save, db, CTX, {"lines": wt + wt[:1]}, "", USER)
    wa = md.work_alloc_doc(db, CTX, {}, "")["lines"]
    assert "already entered" in _fails(400, md.work_alloc_save, db, CTX, {"lines": wa + wa[:1]}, "", USER)
    slabs = [{"FRate": 1, "SRate": 100, "FRate_HR": 0}, {"FRate": 50, "SRate": 200, "FRate_HR": 10}]
    assert "overlap" in _fails(400, md.ptax_save, db, CTX, {"location": "FACTORY", "eff_date": "2099-01-01",
                                                            "lines": slabs}, "", USER)
    future = (date.today() + timedelta(days=1)).isoformat()
    assert "Post Date" in _fails(400, md.emp_save, db, CTX, {"eff_date": future, "lines": [{"ecode": "x"}]}, "emp",
                                 USER)
