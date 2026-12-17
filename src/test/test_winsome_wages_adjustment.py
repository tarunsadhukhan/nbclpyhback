"""
Live check of Winsome Entries > Wages Adjustment against the winsome tenant DB (needs DB credentials).
Writes run inside one transaction that is rolled back — nothing is kept.

    python -m pytest src/test/test_winsome_wages_adjustment.py -q
"""

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import sessionmaker
from sqlalchemy.sql import text
from starlette.requests import Request

from src.config.db import get_tenant_engine
from src.hrms import winsomeWagesAdjustment as a

TOKEN = {"user_id": 4}
BRANCH = 110


def _req(**q) -> Request:
    qs = "&".join(f"{k}={v}" for k, v in q.items()).encode()
    return Request({"type": "http", "method": "GET", "path": "/", "query_string": qs, "headers": []})


@pytest.fixture()
def db():
    try:
        s = sessionmaker(bind=get_tenant_engine("winsome"))()
        s.execute(text("SELECT 1 FROM PayM_Adjustment LIMIT 1"))
    except Exception as e:  # no DB access here
        pytest.skip(f"winsome DB not reachable: {e}")
    s.commit = s.flush  # keep every write inside the test transaction
    yield s
    s.rollback()
    s.close()


@pytest.fixture()
def save(db, monkeypatch):
    def _save(**body):
        monkeypatch.setattr(a, "parse_json_body", lambda _r: {"branch_id": BRANCH, **body})
        return a.wages_adj_save(_req(), db, TOKEN)
    # a refused save rolls back; keep the test's earlier writes for the next assertion
    monkeypatch.setattr(db, "rollback", lambda: None)
    yield _save
    monkeypatch.undo()


def _fails(status, fn, *args, **kw):
    with pytest.raises(HTTPException) as e:
        fn(*args, **kw)
    assert e.value.status_code == status, e.value.detail
    return e.value.detail


def _setup(db):
    return a.wages_adj_setup(_req(branch_id=BRANCH), db, TOKEN)["data"]


def test_reads(db):
    s = _setup(db)
    assert s["periods"] and s["depts"] and s["shifts"] and len(s["employees"]) > 500
    assert all(p["value"] >= s["last_fne"] for p in s["periods"])
    lst = a.wages_adj_list(_req(branch_id=BRANCH, limit=500), db, TOKEN)
    assert lst["total"] == len(lst["data"]) > 50
    assert lst["data"][0]["editable"] and not lst["data"][-1]["editable"]
    d = lst["data"][0]
    doc = a.wages_adj_doc(_req(branch_id=BRANCH, fne_date=d["fne_date"], dept_code=d["dept_code"],
                               wshift=d["wshift"]), db, TOKEN)
    assert len(doc["data"]) == d["line_count"]
    assert round(sum(x["pf_amt"] for x in doc["data"]), 2) == round(d["pf_amt"], 2)
    _fails(400, a.wages_adj_list, _req(branch_id=87), db, TOKEN)  # another mill's branch


def test_save_edit_move_delete(db, save):
    s = _setup(db)
    fne, (e1, e2) = s["periods"][0]["value"], [e["value"] for e in s["employees"][:2]]
    key = {"fne_date": fne, "dept_code": "11", "wshift": "B"}
    doc = lambda **k: a.wages_adj_doc(_req(branch_id=BRANCH, **{**key, **k}), db, TOKEN)["data"]  # noqa: E731
    assert doc() == []
    save(**key, lines=[{"ecode": e1, "pf_amt": "190.73"}, {"ecode": e2, "npf_amt": -19.07, "adj_hr": 8}])
    got = doc()
    assert [(r["ecode"], r["pf_amt"], r["npf_amt"], r["adj_hr"]) for r in got] == [(e1, 190.73, 0, 0), (e2, 0, -19.07, 8)]

    line = {"ecode": e1, "pf_amt": 5}
    assert "already exists" in _fails(409, save, **key, lines=[line])  # new entry on top of an existing one
    save(**key, orig=key, lines=[line])  # edit replaces the document
    assert [r["pf_amt"] for r in doc()] == [5]
    save(**{**key, "wshift": "C"}, orig=key, lines=[line])  # move leaves nothing behind
    assert doc() == [] and len(doc(wshift="C")) == 1

    a.wages_adj_delete(_req(branch_id=BRANCH, **{**key, "wshift": "C"}), db, TOKEN)
    assert doc(wshift="C") == []


def test_refusals(db, save):
    s = _setup(db)
    key = {"fne_date": s["periods"][0]["value"], "dept_code": "11", "wshift": "B"}
    e1 = s["employees"][0]["value"]
    ok = [{"ecode": e1, "pf_amt": 1}]
    _fails(400, save, **key, lines=[])
    _fails(400, save, **{**key, "dept_code": ""}, lines=ok)
    _fails(400, save, **{**key, "dept_code": "999"}, lines=ok)
    _fails(400, save, **{**key, "wshift": "Z"}, lines=ok)
    _fails(400, save, **key, lines=[{"pf_amt": 1}])
    assert "line no. 1" in _fails(400, save, **key, lines=ok + ok)
    _fails(400, save, **key, lines=[{"ecode": e1, "pf_amt": "abc"}])
    _fails(400, save, **key, lines=[{"ecode": e1, "pf_amt": "nan"}])
    _fails(400, save, **key, lines=[{"ecode": e1, "pf_amt": 100000}])
    left = db.execute(text("SELECT MIN(ECode) FROM PayOEMP WHERE CompCode = 'WIL' AND Active = 'N'")).scalar()
    _fails(400, save, **key, lines=[{"ecode": left, "pf_amt": 1}])
    assert "Previous FNE date" in _fails(409, save, **{**key, "fne_date": "2022-03-31"}, lines=ok)
    _fails(400, save, **{**key, "fne_date": "2026-12-20"}, lines=ok)  # not a fortnight end
