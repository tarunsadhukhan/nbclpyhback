"""
Live check of the Winsome PROVIDENT FUND menu against the winsome tenant DB. Writes run inside one transaction that is
rolled back — nothing is kept. Posting is checked by re-posting months that legacy posted and comparing every figure.

    python -m pytest src/test/test_winsome_pf.py -q
"""

from datetime import date

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import sessionmaker
from sqlalchemy.sql import text
from starlette.requests import Request

from src.config.db import get_tenant_engine
from src.hrms import winsomePf as pf

TOKEN = {"user_id": 4}
BRANCH = 110


def _req(**q) -> Request:
    qs = "&".join(f"{k}={v}" for k, v in {"branch_id": BRANCH, **q}.items()).encode()
    return Request({"type": "http", "method": "GET", "path": "/", "query_string": qs, "headers": []})


@pytest.fixture()
def db():
    try:
        s = sessionmaker(bind=get_tenant_engine("winsome"))()
        s.execute(text("SELECT 1 FROM PayPFFinalOSettlement LIMIT 1"))
    except Exception as e:  # no DB access here
        pytest.skip(f"winsome DB not reachable: {e}")
    real_rollback = s.rollback
    s.commit = s.flush  # keep every write inside the test transaction
    s.rollback = lambda: None
    yield s
    real_rollback()
    s.close()


@pytest.fixture()
def post(db, monkeypatch):
    def _post(fn, **body):
        monkeypatch.setattr(pf, "parse_json_body", lambda _r: {"branch_id": BRANCH, **body})
        return fn(_req(), db, TOKEN)
    return _post


def _fails(status, fn, *args, **kw):
    with pytest.raises(HTTPException) as e:
        fn(*args, **kw)
    assert e.value.status_code == status, e.value.detail
    return e.value.detail


def test_fin_year():
    assert pf.fin_year(date(2026, 4, 1)) == ("2026-27", date(2026, 4, 1), date(2027, 3, 31))
    assert pf.fin_year(date(2027, 3, 31))[0] == "2026-27"
    assert pf.fin_year(date(2099, 5, 1))[0] == "2099-00"
    assert [m[1].day for m in pf._months(date(2027, 4, 1))] == [30, 31, 30, 31, 31, 30, 31, 30, 31, 31, 29, 31]


def test_totals_match_every_saved_settlement(db):
    rows = db.execute(text("SELECT * FROM PayPFFinalOSettlement WHERE Series >= '2025-26'")).fetchall()
    assert len(rows) > 100
    for r in rows:
        lines = [("X", r.EmpPFGrossTotal, r.CompPFGrossTotal, r.VPFGrossTotal)]
        t = pf._totals(lines, r.PFLoanCapBal, r.UnRealLoan, {
            "emp_int": r.EmpPFIntTotal, "vpf_int": r.EmpVPFIntTotal, "comp_int": r.CompPFIntTotal,
            "other_earn": r.OtherEarn, "loan_int": r.PFLoanIntBal, "other_ded": r.OtherDed})
        assert {f: getattr(r, f) for f in t} == t, r.DocEntry


def test_calc_matches_saved_settlements(db):
    """Balances worked out now against what legacy saved this year. Later pay slips may add to a contribution."""
    rows = db.execute(text("SELECT DocEntry, ECode, DocDate, PFBalance, PFLoanCapBal FROM PayPFFinalOSettlement "
                           "WHERE Series = '2026-27'")).fetchall()
    diff = []
    for r in rows:
        c = pf._calc(db, pf._employee(db, r.ECode), r.DocDate)
        got = sum(sum(x[1:]) for x in c["lines"])
        if (got, c["loan"]) != (r.PFBalance, r.PFLoanCapBal):
            diff.append((int(r.DocEntry), r.ECode, float(r.PFBalance), float(got), float(c["loan"])))
    print(len(rows), "settlements, different:", diff)
    assert len(diff) <= 5, diff


def _ledger(db, ptype, f, t):
    cols = [c for c in ("ECode", "EName", "UANNo", "PFNo", "PensionNo", "EGroup", "EmpType", "FYear", "WYear", "WMonth", "FromDate", "ToDate",
                        "Location", "Grade", *pf.LEDGER_NUMS)]
    rows = db.execute(text(f"SELECT {', '.join(cols)} FROM PayPFTranDTL WHERE PType = :p AND ToDate BETWEEN :f AND :t"),
                      {"p": ptype, "f": f, "t": t}).fetchall()
    out = {r.ECode: dict(r._mapping) for r in rows}
    assert len(out) == len(rows)
    return out


@pytest.mark.parametrize("ptype,month", [("WAGES", date(2026, 10, 31)), ("SALARY", date(2026, 10, 31)), ("WAGES", date(2026, 9, 30))])
def test_reposting_gives_the_legacy_rows(db, post, ptype, month):
    first = month.replace(day=1)
    before = _ledger(db, ptype, first, month)
    post(pf.post_data, type=ptype, month=month.isoformat())
    after = _ledger(db, ptype, first, month)
    names = ("EName", "UANNo", "PFNo", "PensionNo", "EGroup", "Location", "Grade")  # master data, may have changed since
    diff = [(e, c, before[e][c], after[e][c]) for e in before if e in after for c in before[e]
            if before[e][c] != after[e][c] and c not in names]
    print(ptype, month, len(before), len(after), "only before", sorted(set(before) - set(after))[:9],
          "only after", sorted(set(after) - set(before))[:9], "diff", len(diff), diff[:12])
    assert not set(before) - set(after)
    assert len(set(after) - set(before)) <= 10
    assert not diff


def test_settlement_create_edit_pay_post(db, post):
    s = pf.settle_setup(_req(), db, TOKEN)["data"]
    assert len(s["banks"]) == 2 and s["authorisers"]
    e = next(x["value"] for x in pf.settle_employees(_req(search="09"), db, TOKEN)["data"]
             if pf.settle_calc(_req(ecode=x["value"], sett_date="2026-11-30"), db, TOKEN)["data"]["lines"][0]["emp"] > 1000)
    c = pf.settle_calc(_req(ecode=e, sett_date="2026-11-30"), db, TOKEN)["data"]
    bal = sum(x["emp"] + x["comp"] + x["vpf"] for x in c["lines"]) - c["loan"]
    body = {"ecode": e, "sett_date": "2026-11-30", "emp_int": 100.4, "remarks": c["remarks"], "net_pay": round(bal + 100.4)}
    assert "changed" in _fails(409, post, pf.settle_save, **{**body, "net_pay": body["net_pay"] + 1})
    _fails(400, post, pf.settle_save, **{**body, "emp_int": "nan"})
    _fails(400, post, pf.settle_save, **{**body, "emp_int": -1})
    _fails(400, post, pf.settle_save, **{**body, "sett_date": "2030-01-01"})
    _fails(400, post, pf.settle_save, **{**body, "other_ded": bal + 500, "net_pay": 0})
    doc = post(pf.settle_save, **body)["data"]["doc_entry"]
    saved = pf.settle_doc(_req(doc_entry=doc), db, TOKEN)["data"]
    assert saved["editable"] and saved["net_pay"] == body["net_pay"] and len(saved["lines"]) == len(c["lines"])
    assert str(db.execute(text("SELECT PFSettlementDate FROM PayOEMP WHERE ECode = :e"), {"e": e}).scalar())[:10] == "2026-11-30"
    assert "already settled" in _fails(409, post, pf.settle_save, **body)
    _fails(409, pf.settle_calc, _req(ecode=e, sett_date="2026-11-30"), db, TOKEN)

    edit = {**body, "doc_entry": doc, "emp_int": 200.4, "net_pay": round(bal + 200.4)}
    assert post(pf.settle_save, **edit)["data"]["doc_entry"] == doc
    _fails(400, post, pf.settle_save, **{**edit, "sett_date": "2026-03-01"})
    assert pf.settle_doc(_req(doc_entry=doc), db, TOKEN)["data"]["sett_no"] == saved["sett_no"]

    pay = {"doc_entry": doc, "cheque_no": "123456", "cheque_date": "2026-12-01", "ifsc": s["banks"][0]["value"],
           "auth_code": s["authorisers"][0]["value"]}
    for f in ("cheque_no", "cheque_date", "ifsc", "auth_code"):
        _fails(400, post, pf.settle_pay, **{**pay, f: ""})
    post(pf.settle_pay, **pay)
    paid = pf.settle_doc(_req(doc_entry=doc), db, TOKEN)["data"]
    assert paid["status"] == "APPROVED" and not paid["editable"] and paid["auth_name"] and paid["bank"]
    _fails(409, post, pf.settle_pay, **pay)
    _fails(409, post, pf.settle_save, **edit)
    assert pf.settle_list(_req(search=e, status="APPROVED"), db, TOKEN)["total"] == 1

    for _ in range(2):  # posting twice must not double anything
        post(pf.post_data, type="SETTLEMENT")
        st = pf.post_status(_req(), db, TOKEN)["data"]["settlement"]
        assert st["rows"] == st["entered"] and abs(st["amt"] - st["entered_amt"]) < 0.01
    _fails(400, post, pf.post_data, type="WAGES", month="2026-03-31")
    _fails(400, post, pf.post_data, type="WAGES", month="2027-01-31")
    _fails(400, post, pf.post_data, type="OPENING", month="2026-11-30")
    assert post(pf.post_data, type="NRLOAN", month="2026-10-31")["data"]["rows"] == 0
    assert post(pf.post_data, type="PFLOAN", month="2026-10-31")["data"]["rows"] == 0
