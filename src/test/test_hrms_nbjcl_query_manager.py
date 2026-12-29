"""
NBJCL Query Manager (src/hrms/nbjclQueryManager.py, src/hrms/nbjclqm/): unit checks of the parameter binding and
of the query registry, then a live run of every query on the nbjcl tenant DB (read-only, rolled back).

    python -m pytest src/test/test_hrms_nbjcl_query_manager.py -q
"""

import re
from datetime import date

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import sessionmaker
from sqlalchemy.sql import text

from src.hrms.nbjclqm import core
from src.hrms.nbjclqm.core import Param, Query, bind_values, execute
from src.hrms.nbjclqm.registry import CATEGORIES, QUERIES, category, query

CTX = {"c": "NJB", "l": "FACTORY", "b": 87}


def _fails(status, fn, *args, **kw):
    with pytest.raises(HTTPException) as e:
        fn(*args, **kw)
    assert e.value.status_code == status, e.value.detail
    return e.value.detail


# ---------- unit ----------

Q = Query(999, "t", (Param("FromDate", "From", "date", required=True), Param("ToDate", "To", "date"),
                     Param("Shift", "Shift", multi=True), Param("ECode", "ECode"),
                     Param("Grade", "Grade", required=True)), sql="SELECT 1")


def test_binding_follows_the_legacy_rules():
    v = bind_values(Q, {"FromDate": "2026-03-01", "Shift": [], "ECode": " 0123 ", "Grade": "STAFF"}, CTX)
    assert v["FromDate"] == date(2026, 3, 1) and v["ToDate"] is None
    assert v["Shift"] == [""] and v["Shift__all"] == 1          # empty multi = all (legacy '') OR ''='')
    assert v["ECode"] == "0123"
    assert (v["CompCode"], v["Location"], v["branch_id"]) == ("NJB", "FACTORY", 87)
    v = bind_values(Q, {"FromDate": "2026-03-01", "Shift": ["A", " ", "B"], "Grade": "X"}, CTX)
    assert v["Shift"] == ["A", "B"] and v["Shift__all"] == 0
    assert v["ECode"] == ""                                       # empty single = '' (legacy '[X]' -> '')


def test_binding_refuses_missing_and_bad_values():
    assert "From" in _fails(400, bind_values, Q, {"Grade": "X"}, CTX)
    assert "invalid date" in _fails(400, bind_values, Q, {"FromDate": "31/03/2026", "Grade": "X"}, CTX)
    assert "Grade" in _fails(400, bind_values, Q, {"FromDate": "2026-03-01"}, CTX)


def test_multi_params_bind_as_expanding_lists():
    t = core.sql_text("SELECT 1 WHERE (:Shift__all = 1 OR x IN :Shift)", Q.params)
    assert t._bindparams["Shift"].expanding
    assert not core.sql_text("SELECT :ECode", Q.params)._bindparams["ECode"].expanding


def test_query_needs_sql_or_run():
    with pytest.raises(ValueError):
        Query(1, "x")
    with pytest.raises(ValueError):
        Query(1, "x", sql="SELECT 1", run=lambda db, v: ([], []))


def test_registry_is_consistent():
    assert set(CATEGORIES) == {"attendance", "exception", "gratuity", "loan", "masterData", "registration",
                               "salary", "wages"}
    ids = [q.id for c in CATEGORIES.values() for q in c.queries]
    assert len(ids) == len(set(ids)), "a legacy DocEntry is ported twice"
    for q in QUERIES.values():
        names = [p.name for p in q.params]
        assert len(names) == len(set(names)), q.id
        for p in q.params:
            assert p.type in ("date", "string"), (q.id, p.name)
            if p.type == "date" and p.default:
                date.fromisoformat(p.default)
            if q.sql is not None:  # every parameter of a plain query is used, and nothing else is bound
                assert re.search(rf":{p.name}\b", q.sql), (q.id, p.name)
        if q.sql is not None:
            used = set(re.findall(r"(?<![:\w]):([A-Za-z_]\w*)", q.sql))
            allowed = set(names) | {f"{n}__all" for n in names} | {"CompCode", "Location", "branch_id"}
            assert used <= allowed, (q.id, used - allowed)
            assert not re.search(r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|TRUNCATE)\b", q.sql, re.I), q.id


def test_unknown_category_and_query():
    _fails(404, category, "nope")
    _fails(404, query, 0)
    _fails(404, query, "abc")


# ---------- live (nbjcl) ----------

@pytest.fixture(scope="module")
def db():
    try:
        from src.config.db import get_tenant_engine
        s = sessionmaker(bind=get_tenant_engine("nbjcl"))()
        s.execute(text("SELECT 1"))
    except Exception as e:  # no DB here
        pytest.skip(f"nbjcl not reachable: {e}")
    yield s
    s.rollback()
    s.close()


SAMPLES = {"Year": "2025"}  # required values without a legacy default


def _sample(p: Param):
    if p.name in SAMPLES and not p.default:
        return SAMPLES[p.name]
    if p.type == "date":
        return p.default or ("2026-11-30" if "to" in p.name.lower() or "end" in p.name.lower() else "2026-11-16")
    return [] if p.multi else p.default


@pytest.mark.parametrize("qid", sorted(QUERIES))
def test_every_query_runs_on_nbjcl(db, qid):
    q = QUERIES[qid]
    out = execute(db, q, bind_values(q, {p.name: _sample(p) for p in q.params}, CTX))
    assert out["columns"], f"{qid} returned no columns"
    assert out["total"] == len(out["rows"])


def test_execution_is_read_only(db):
    q = Query(998, "write", sql="UPDATE PayOEMP SET EName = EName WHERE 1 = 0")
    with pytest.raises(Exception) as e:
        execute(db, q, bind_values(q, {}, CTX))
    assert "READ ONLY" in str(e.value).upper()
    # the session is usable again and no longer read-only for other code
    db.execute(text("SELECT 1"))
    db.rollback()


VIEW = re.compile(r"\b(FROM|JOIN)\s+(ATTEN|AttendanceReport)\b", re.I)
# a bound date filter: <alias.>WDate >= :x / BETWEEN :x / = :x
DATE_FILTER = re.compile(r"\bWDate\s*(>=|>|=|BETWEEN)\s*:", re.I)


def test_every_attendance_view_reference_is_date_filtered():
    """ATTEN holds ~2M rows; an unfiltered reference (e.g. the second side of a
    self-join) makes MySQL materialize all of it. That stalled the production server on 2026-12-21."""
    import pathlib
    for path in sorted(pathlib.Path("src/hrms/nbjclqm").glob("cat_*.py")):
        src = path.read_text()
        for lit in re.findall(r'"""(.*?)"""', src, re.S):
            refs = len(VIEW.findall(lit)) if "SELECT" in lit else 0  # SQL only, not docstrings
            if refs and "a.emp_code IN (" not in lit:  # a few workers through the emp_code index is fine
                assert len(DATE_FILTER.findall(lit)) >= refs, f"{path.name}: {refs} view reference(s), " \
                    f"fewer date filters:\n{lit[:300]}"
