"""
Live check of Winsome Entries > PL / CL against the winsome tenant DB (needs DB credentials).
Writes run inside one transaction that is rolled back — nothing is kept.

    python -m pytest src/test/test_winsome_plcl.py -q
"""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import sessionmaker
from sqlalchemy.sql import text
from starlette.requests import Request

from src.config.db import get_tenant_engine
from src.hrms import winsomePlCl as lv

TOKEN = {"user_id": 4}
BRANCH = 110
SCOPE = ("WIL", "FACTORY")


def _req(**q) -> Request:
    qs = "&".join(f"{k}={v}" for k, v in {"branch_id": BRANCH, **q}.items()).encode()
    return Request({"type": "http", "method": "GET", "path": "/", "query_string": qs, "headers": []})


@pytest.fixture()
def db():
    try:
        s = sessionmaker(bind=get_tenant_engine("winsome"))()
        s.execute(text("SELECT 1 FROM PayJOLeave LIMIT 1"))
        s.rollback()
    except Exception as e:  # no DB access here
        pytest.skip(f"winsome DB not reachable: {e}")
    real_rollback = s.rollback
    s.commit = s.flush  # keep every write inside the test transaction
    s.rollback = lambda: None  # a refused save must not drop the test's earlier writes
    yield s
    real_rollback()
    s.close()


@pytest.fixture()
def save(db, monkeypatch):
    def _save(**body):
        monkeypatch.setattr(lv, "parse_json_body", lambda _r: {"branch_id": BRANCH, "doc_date": "2026-12-16", **body})
        return lv.plcl_save(_req(), db, TOKEN)["data"]
    return _save


def _fails(status, fn, *args, **kw):
    with pytest.raises(HTTPException) as e:
        fn(*args, **kw)
    assert e.value.status_code == status, e.value.detail
    return e.value.detail


def _doc(db, n):
    return lv.plcl_doc(_req(doc_entry=n), db, TOKEN)["data"]


def test_pay_matches_the_lines_legacy_saved(db):
    """Same days, typed rate, increment and DA as a saved line -> the same 15 figures."""
    rows = db.execute(text("""
        SELECT l.*, w.FBasic_HR, w.FBasicInc, w.FBasicInc_HR, w.FBasicInc AS inc0, d.DA_Amt, d.DA_HR
        FROM PayJOLeave l
        JOIN PayOWagesRate w ON w.ECode = l.ECode AND w.EffDate = (SELECT MAX(x.EffDate) FROM PayOWagesRate x
            WHERE x.ECode = l.ECode AND x.EffDate <= DATE(l.CreatedDate))
        JOIN PayODARate d ON d.ECode = l.ECode AND d.EffDate = (SELECT MAX(x.EffDate) FROM PayODARate x
            WHERE x.ECode = l.ECode AND x.EffDate <= DATE(l.CreatedDate)
              AND x.CreateDate <= l.CreatedDate)  -- a DA entered later, backdated, was not known to the line
        WHERE l.LeaveType = 'PL/CL' AND l.FNEDate BETWEEN '2026-10-01' AND '2026-11-30'""")).fetchall()
    assert len(rows) > 2000
    wrong = []
    for r in rows:
        w = {"basic_hr": r.FBasic_HR, "inc": r.inc0, "inc_hr": r.FBasicInc_HR, "da": r.DA_Amt, "da_hr": r.DA_HR,
             "egroup": r.EGroup}
        pay = lv._pay(int(r.LeaveDays), r.FBasicRate_48, w)
        saved = {a: getattr(r, a) for a in lv.AMOUNTS if a != "FBasicInc"}  # that name is the rate table's here
        if any(pay[a] != v for a, v in saved.items()):
            wrong.append((r.ECode, int(r.DocEntry), {a: (pay[a], v) for a, v in saved.items() if pay[a] != v}))
    assert not wrong, (len(wrong), wrong[:3])


def test_reads(db):
    periods = lv.plcl_setup(_req(), db, TOKEN)["data"]["periods"]
    assert periods and all(p["from"] < p["value"] for p in periods)
    lst = lv.plcl_list(_req(limit=500), db, TOKEN)
    assert lst["total"] > 700 and lst["data"][0]["editable"] and not lst["data"][-1]["editable"]
    d = lst["data"][0]
    doc = _doc(db, d["doc_entry"])
    assert len(doc["lines"]) == d["line_count"] and sum(x["net"] for x in doc["lines"]) == d["net"]
    code = doc["lines"][0]["ecode"]
    assert lv.plcl_list(_req(search=code), db, TOKEN)["total"] >= 1
    _fails(404, lv.plcl_doc, _req(doc_entry=99999999), db, TOKEN)


def test_balance_leaves_out_the_entry_itself(db):
    """The opening balance legacy stored on the newest entry is what we work out for it."""
    last = db.execute(text("SELECT MAX(DocEntry) FROM PayJOLeave WHERE LeaveType = 'PL/CL' AND FNEDate = '2026-11-30'")).scalar()
    w = lv._workers(db, SCOPE, date(2026, 11, 30), int(last) - 1)
    # a worker with two entries in the fortnight may have had the other one changed after this one was stored
    lines = db.execute(text("""SELECT ECode, OP_PL, OP_CL FROM PayJOLeave l WHERE DocEntry = :n AND NOT EXISTS
        (SELECT 1 FROM PayJOLeave x WHERE x.ECode = l.ECode AND x.FNEDate = l.FNEDate AND x.DocEntry <> l.DocEntry)"""),
                       {"n": int(last) - 1}).fetchall()
    assert len(lines) > 100
    assert [(r.ECode, r.OP_PL, r.OP_CL) for r in lines] == [(r.ECode, w[r.ECode]["pl"], w[r.ECode]["cl"]) for r in lines]


def test_create_edit_refuse_delete(db, save):
    p = lv.plcl_setup(_req(), db, TOKEN)["data"]["periods"][-1]
    f, fne = date.fromisoformat(p["from"]), date.fromisoformat(p["value"])
    ws = [w for w in lv._workers(db, SCOPE, fne, 0).values() if 3 <= w["pl"] < 14 and w["cl"] >= 2][:3]
    a, b, c = ws
    day = lambda n: (f + timedelta(days=n)).isoformat()  # noqa: E731

    def line(w, leave="PL", frm=0, to=1, **kw):
        return {"ecode": w["ecode"], "from_date": day(frm), "to_date": day(to), "leave": leave,
                "rate": str(w["basic"]), **kw}

    key = {"fne_date": p["value"]}
    before = db.execute(text("SELECT COUNT(*), MAX(DocEntry) FROM PayJOLeave")).first()
    n = save(**key, lines=[line(a), line(b, "CL", 2, 3)])["doc_entry"]
    assert n == int(before[1]) + 1
    doc = _doc(db, n)
    assert [(x["ecode"], x["leave"], x["days"], x["op_pl"]) for x in doc["lines"]] == [
        (a["ecode"], "PL", 2, float(a["pl"])), (b["ecode"], "CL", 2, float(b["pl"]))]
    assert Decimal(str(doc["lines"][0]["net"])) == lv._pay(2, a["basic"], a)["NETPayable"]
    # the leave counts against the next entry's balance, not against its own
    assert lv._workers(db, SCOPE, fne, 0)[a["ecode"]]["pl"] == a["pl"] - 2
    assert lv._workers(db, SCOPE, fne, n)[a["ecode"]]["pl"] == a["pl"]

    _fails(400, save, **key, lines=[])
    assert "already has leave" in _fails(400, save, **key, lines=[line(a, "CL", 1, 1)])
    assert "balance PL" in _fails(400, save, **key, lines=[line(c, to=int(c["pl"]))])
    _fails(400, save, **key, lines=[line(c), line(c, "CL", 5, 5)])
    _fails(400, save, **key, lines=[line(c, ecode="NOBODY")])
    _fails(400, save, **key, lines=[line(c, "ML")])
    _fails(400, save, **key, lines=[line(c, frm=-1)])
    _fails(400, save, **key, lines=[line(c, frm=2, to=1)])
    for bad in ("x", "nan", 0, -5, None):
        _fails(400, save, **key, lines=[line(c, rate=bad)])
    _fails(409, save, fne_date="2026-10-31", lines=[line(c)])  # locked

    # edit: b untouched, a moved to another rate, c added
    created = db.execute(text("SELECT CreatedDate FROM PayJOLeave WHERE DocEntry = :n AND DocLineID = 2"), {"n": n}).scalar()
    save(**key, doc_entry=n, lines=[line(b, "CL", 2, 3), line(a, rate="90"), line(c)])
    rows = db.execute(text("SELECT * FROM PayJOLeave WHERE DocEntry = :n ORDER BY DocLineID"), {"n": n}).fetchall()
    assert [r.ECode for r in rows] == [b["ecode"], a["ecode"], c["ecode"]]
    assert rows[0].CreatedDate == created and rows[1].FBasicRate_48 == 90
    _fails(404, save, **key, doc_entry=99999999, lines=[line(c)])

    lv.plcl_delete(_req(doc_entry=n), db, TOKEN)
    assert db.execute(text("SELECT COUNT(*), MAX(DocEntry) FROM PayJOLeave")).first() == before
    _fails(404, lv.plcl_delete, _req(doc_entry=n), db, TOKEN)
    locked = db.execute(text("SELECT MAX(DocEntry) FROM PayJOLeave WHERE FNEDate = '2026-10-31' AND LeaveType='PL/CL'")).scalar()
    _fails(409, lv.plcl_delete, _req(doc_entry=int(locked)), db, TOKEN)
