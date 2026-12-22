"""
Live check of Winsome Entries > Layoff Entry against the winsome tenant DB (needs DB credentials).
Writes run inside one transaction that is rolled back — nothing is kept.

    python -m pytest src/test/test_winsome_layoff.py -q
"""
from datetime import date

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import sessionmaker
from sqlalchemy.sql import text
from starlette.requests import Request

from src.config.db import get_tenant_engine
from src.hrms import winsomeLayoff as lo
from src.hrms import winsomeWagesProcess as ww

TOKEN = {"user_id": 4}
BRANCH = 110


def _req(**q) -> Request:
    qs = "&".join(f"{k}={v}" for k, v in {"branch_id": BRANCH, **q}.items()).encode()
    return Request({"type": "http", "method": "GET", "path": "/", "query_string": qs, "headers": []})


@pytest.fixture()
def db(monkeypatch):
    try:
        s = sessionmaker(bind=get_tenant_engine("winsome"))()
        s.execute(text("SELECT 1 FROM Atten_LayOff LIMIT 1"))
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
        monkeypatch.setattr(lo, "parse_json_body", lambda _r: {"branch_id": BRANCH, **body})
        return lo.layoff_save(_req(), db, TOKEN)
    return _save


@pytest.fixture()
def key(db):
    """An attendance group of an open period with several workers and no layoff entry yet."""
    ids = """SELECT MAX(x.daily_atten_id) AS id FROM daily_attendance x WHERE x.branch_id = 110 AND x.is_active = 1
             AND CAST(x.status_id AS UNSIGNED) = 3 AND x.attendance_date BETWEEN '2026-11-01' AND '2026-12-31'
             GROUP BY x.eb_id, x.attendance_date, x.spell_id"""
    # with every fortnight of the data locked, unlock them inside the test transaction (rolled back)
    db.execute(text("UPDATE PaySalaryPeriod SET Locked = 'N' WHERE Code LIKE 'P%' AND FromDate >= '2026-11-01'"))
    r = db.execute(text(f"""
        SELECT a.WDate, a.WShift, a.dept_code, a.ocp_code FROM ({lo.web_atten_sql(ids)}) a
        JOIN ODPT o ON o.DeptCode = a.dept_code AND o.OCPCode = a.ocp_code
        WHERE NOT EXISTS (SELECT 1 FROM Atten_LayOff l WHERE l.WDate = a.WDate AND l.WShift = a.WShift
                          AND l.DeptCode = a.dept_code AND l.OcpCode = a.ocp_code)
        GROUP BY 1, 2, 3, 4 HAVING COUNT(*) > 5 AND MIN(a.Work_HR) >= 2 ORDER BY 1 DESC LIMIT 1""")).first()
    if not r:
        pytest.skip("no open attendance group without layoff")
    return {"wdate": r[0].isoformat(), "wshift": r[1], "dept_code": r[2], "ocp_code": r[3]}


def _fails(status, fn, *args, **kw):
    with pytest.raises(HTTPException) as e:
        fn(*args, **kw)
    assert e.value.status_code == status, e.value.detail
    return e.value.detail


def test_reads(db):
    s = lo.layoff_setup(_req(), db, TOKEN)["data"]
    assert s["shifts"] and {o["dept_code"] for o in s["ocps"]} == {d["value"] for d in s["depts"]}
    lst = lo.layoff_list(_req(limit=500), db, TOKEN)
    assert lst["total"] > 100 and lst["data"][0]["editable"]
    assert not lst["data"][-1]["editable"]  # a locked fortnight
    d = lst["data"][0]
    doc = lo.layoff_doc(_req(**{f: d[f] for f in ("wdate", "wshift", "dept_code", "ocp_code")}), db, TOKEN)
    assert doc["editable"] and len(doc["data"]) == d["line_count"]
    assert sum(x["layoff_hr"] for x in doc["data"]) == d["layoff_hr"]
    _fails(400, lo.layoff_list, _req(branch_id=87), db, TOKEN)  # another mill's branch


def test_fill_save_edit_delete_and_wages_join(db, save, key):
    att = lo.layoff_fill(_req(**key), db, TOKEN)["data"]
    assert len(att) > 5
    save(**key, lines=[{"ecode": w["ecode"], "layoff_hr": 1} for w in att])
    doc = lambda: lo.layoff_doc(_req(**key), db, TOKEN)["data"]  # noqa: E731
    assert [(x["ecode"], x["layoff_hr"], x["entry_id"]) for x in doc()] == [(w["ecode"], 1, w["entry_id"]) for w in att]
    # the join the wages process uses finds every line
    day = date.fromisoformat(key["wdate"])
    ww._load_attendance(db.connection(), BRANCH, day, day)
    n = db.execute(text("""SELECT COUNT(*) FROM _wa a JOIN Atten_LayOff l ON a.WDate = l.WDate AND a.WShift = l.WShift
        AND a.emp_code = l.ECode WHERE l.WDate = :d AND l.WShift = :s AND l.DeptCode = :p
        AND l.OcpCode = :o"""), {"d": key["wdate"], "s": key["wshift"], "p": key["dept_code"], "o": key["ocp_code"]}).scalar()
    assert n == len(att)

    one = [{"ecode": att[0]["ecode"], "layoff_hr": "0.5"}]
    assert "already exists" in _fails(409, save, **key, lines=one)
    save(**key, edit=True, lines=one)
    assert [x["layoff_hr"] for x in doc()] == [0.5]
    lo.layoff_delete(_req(**key), db, TOKEN)
    assert doc() == []
    _fails(404, lo.layoff_delete, _req(**key), db, TOKEN)


def test_refusals(db, save, key):
    w = lo.layoff_fill(_req(**key), db, TOKEN)["data"][0]
    ok = {"ecode": w["ecode"], "layoff_hr": 1}
    _fails(400, save, **key, lines=[])
    _fails(400, save, **{**key, "ocp_code": ""}, lines=[ok])
    _fails(400, save, **key, lines=[ok, ok])
    _fails(400, save, **key, lines=[{**ok, "ecode": "NOBODY"}])
    for bad in (w["work_hr"] + 0.01, -1, "x", "nan"):
        _fails(400, save, **key, lines=[{**ok, "layoff_hr": bad}])
    _fails(409, save, **{**key, "wdate": "2026-10-14"}, lines=[ok])  # locked fortnight
    _fails(409, lo.layoff_delete, _req(**{**key, "wdate": "2026-10-14"}), db, TOKEN)
