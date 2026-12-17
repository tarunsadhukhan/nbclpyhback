"""
Live check of the Winsome STAFF menu (Salary Rate Setup, Staff Attendance) against the winsome tenant DB.
Writes run inside one transaction that is rolled back — nothing is kept.

    python -m pytest src/test/test_winsome_staff.py -q
"""

from datetime import date

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import sessionmaker
from sqlalchemy.sql import text
from starlette.requests import Request

from src.config.db import get_tenant_engine
from src.hrms import winsomeStaff as st

TOKEN = {"user_id": 4}
BRANCH = 110
SUB = {"egroup": "PERMANENT", "sub_group": "SUB-STAFF"}


def _req(**q) -> Request:
    qs = "&".join(f"{k}={v}" for k, v in {"branch_id": BRANCH, **q}.items()).encode()
    return Request({"type": "http", "method": "GET", "path": "/", "query_string": qs, "headers": []})


@pytest.fixture()
def db():
    try:
        s = sessionmaker(bind=get_tenant_engine("winsome"))()
        s.execute(text("SELECT 1 FROM PayOSAL LIMIT 1"))
    except Exception as e:  # no DB access here
        pytest.skip(f"winsome DB not reachable: {e}")
    real_rollback = s.rollback
    s.commit = s.flush  # keep every write inside the test transaction
    s.rollback = lambda: None  # a refused save must not drop the test's earlier writes
    yield s
    real_rollback()
    s.close()


@pytest.fixture()
def post(db, monkeypatch):
    def _post(fn, **body):
        monkeypatch.setattr(st, "parse_json_body", lambda _r: {"branch_id": BRANCH, **body})
        return fn(_req(), db, TOKEN)
    return _post


def _fails(status, fn, *args, **kw):
    with pytest.raises(HTTPException) as e:
        fn(*args, **kw)
    assert e.value.status_code == status, e.value.detail
    return e.value.detail


def test_reads(db):
    s = st.staff_setup(_req(), db, TOKEN)["data"]
    assert {"PERMANENT|STAFF", "PERMANENT|SUB-STAFF"} <= {g["value"] for g in s["groups"]} and s["periods"]
    for lst, doc in ((st.rate_list, st.rate_doc), (st.attn_list, st.attn_doc)):
        r = lst(_req(limit=500), db, TOKEN)
        assert r["total"] == len(r["data"]) > 50 and not r["data"][-1]["editable"]
        d = r["data"][0]
        got = doc(_req(edate=d["edate"], egroup=d["egroup"], sub_group=d["sub_group"]), db, TOKEN)["data"]
        assert len(got["lines"]) == d["line_count"] and got["editable"] == d["editable"] and got["staff"]
    _fails(400, st.rate_list, _req(branch_id=87), db, TOKEN)  # another mill's branch


def test_resaving_a_legacy_month_keeps_its_figures(db, post):
    """Every column the form writes comes back the same as legacy saved it."""
    key = {"edate": "2026-10-31", **SUB}
    cols = "ECode, " + ", ".join((*st.DAYS, "AdjDay", "TotalDay", "AbsentDay", "PayableDay", "CalculativeDay", "Holiday",
                                  *st.AMOUNTS)) + ", DeptCode, OcpCode, PCode, WType, FYear, CreateDate"
    sql = text(f"SELECT {cols} FROM PayMAtten WHERE EDate = '2026-10-31' AND SubGroup = 'SUB-STAFF' ORDER BY ECode")
    before = [tuple(r) for r in db.execute(sql)]
    doc = st.attn_doc(_req(**key), db, TOKEN)["data"]
    assert doc["days"] == 31 and len(before) == 21
    post(st.attn_save, **key, edit=True, cal_days=31, lines=doc["lines"])
    after = [tuple(r) for r in db.execute(sql)]
    assert all(a == b for a, b in zip(before, after)) and len(before) == len(after)


def test_attendance_entry(db, post):
    key = {"edate": "2026-12-31", **SUB}
    staff = st.attn_doc(_req(**key), db, TOKEN)["data"]["staff"]
    assert len(staff) > 10
    a, b = staff[0]["ecode"], staff[1]["ecode"]
    body = {**key, "cal_days": 31}
    post(st.attn_save, **body, lines=[{"ecode": a, "PresentDay": "25.5", "RestDay": 2, "CLDay": 1, "AdjDay": 1, "OT_Hrs": 8},
                                      {"ecode": b, "PresentDay": 31}])
    r = db.execute(text("SELECT * FROM PayMAtten WHERE EDate = '2026-12-31' AND ECode = :e"), {"e": a}).first()
    assert (float(r.AbsentDay), float(r.PayableDay), r.FYear, r.PCode) == (2.5, 29.5, "2026-27", "S20261202")
    assert "already entered" in _fails(409, post, st.attn_save, **body, lines=[{"ecode": a, "PresentDay": 1}])
    body["edit"] = True
    for bad in ([], [{"ecode": "NOBODY"}], [{"ecode": a}, {"ecode": a}], [{"ecode": a, "PresentDay": 30, "CLDay": 2}],
                [{"ecode": a, "PresentDay": "nan"}], [{"ecode": a, "PresentDay": -1}], [{"ecode": a, "AdjDay": -5}],
                [{"ecode": a, "OT_Hrs": 1000}]):
        _fails(400, post, st.attn_save, **body, lines=bad)
    _fails(400, post, st.attn_save, **{**body, "cal_days": 0}, lines=[{"ecode": a, "PresentDay": 1}])
    _fails(400, post, st.attn_save, **{**body, "edate": "2026-12-30"}, lines=[{"ecode": a}])  # not a month end
    _fails(409, post, st.attn_save, **{**body, "edate": "2026-09-30"}, lines=[{"ecode": a}])  # locked
    st.attn_delete(_req(**key), db, TOKEN)
    _fails(404, st.attn_delete, _req(**key), db, TOKEN)
    _fails(409, st.attn_delete, _req(**{**key, "edate": "2026-09-30"}), db, TOKEN)


def test_rate_entry(db, post):
    key = {"edate": "2026-12-31", **SUB}
    doc = st.rate_doc(_req(**key), db, TOKEN)["data"]
    w = next(x for x in doc["staff"] if x["BasicAmt"] > 0)
    assert doc["lines"] == [] and doc["editable"]
    post(st.rate_save, **key, lines=[{**w, "BasicAmt": 12345.67, "HRD": 10, "PF": "Y", "TDS": "x"}])
    got = st.rate_doc(_req(**key), db, TOKEN)["data"]
    assert [(x["ecode"], x["BasicAmt"], x["HRD"], x["PF"], x["TDS"]) for x in got["lines"]] == [
        (w["ecode"], 12345.67, 10, "Y", "N")]
    assert next(x for x in got["staff"] if x["ecode"] == w["ecode"])["BasicAmt"] == 12345.67  # now in force
    assert db.execute(text("SELECT FromDate FROM PayOSAL WHERE EDate = '2026-12-31'")).scalar() == date(2026, 12, 1)
    _fails(409, post, st.rate_save, **key, lines=[w])
    for bad in ([], [{**w, "BasicAmt": 0}], [{**w, "ecode": "NOBODY"}], [w, w], [{**w, "DAAmt": "x"}], [{**w, "HRAPer": 101}]):
        _fails(400, post, st.rate_save, **key, edit=True, lines=bad)
    assert "earlier date" in _fails(409, post, st.rate_save, **{**key, "edate": "2026-12-30"}, lines=[w])
    _fails(409, st.rate_delete, _req(**{**key, "edate": "2026-08-31"}), db, TOKEN)
    st.rate_delete(_req(**key), db, TOKEN)
    _fails(404, st.rate_delete, _req(**key), db, TOKEN)
