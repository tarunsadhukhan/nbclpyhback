"""
Live check of the gratuity endpoints against the winsome and nbjcl tenant DBs (needs env/database.env).
Writes run inside one transaction that is rolled back — nothing is kept.

    python -m pytest src/test/test_winsome_gratuity.py -q
"""

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import sessionmaker
from sqlalchemy.sql import text
from starlette.requests import Request

from src.config.db import get_tenant_engine
from src.hrms import winsomeGratuity as g

TOKEN = {"user_id": 4}


def _req(**q) -> Request:
    qs = "&".join(f"{k}={v}" for k, v in q.items()).encode()
    return Request({"type": "http", "method": "GET", "path": "/", "query_string": qs, "headers": []})


def _session(tenant):
    try:
        engine = get_tenant_engine(tenant)
        s = sessionmaker(bind=engine)()
        s.execute(text("SELECT 1 FROM PayGratOSTL LIMIT 1"))
    except Exception as e:  # no DB access here
        pytest.skip(f"{tenant} DB not reachable: {e}")
    s.commit = s.flush  # keep every write inside the test transaction
    yield s
    s.rollback()
    s.close()


@pytest.fixture()
def db():
    yield from _session("winsome")


@pytest.fixture()
def njb():
    yield from _session("nbjcl")


def test_reads(db):
    assert "DEATH" in g.grat_setup(db, TOKEN)["data"]["exit_reasons"]
    years = g.grat_years(_req(**{"from": "2001-05-01", "to": "2004-02-01"}), db, TOKEN)["data"]
    assert [y["GYear"] for y in years] == [2001, 2002, 2003, 2004]
    assert next(y for y in years if y["GYear"] == 2003)["StrikeDays"] == 147  # PayOTSW 2003
    lst = g.grat_list("stl", _req(limit=5), db, TOKEN)
    assert lst["total"] > 3000 and len(lst["data"]) == 5
    doc = g.grat_doc("stl", int(lst["data"][0]["DocEntry"]), db, TOKEN)["data"]
    assert doc["lines"] and doc["header"]["ECode"]
    assert g.voucher_list(_req(), db, TOKEN)["data"]
    with pytest.raises(HTTPException):
        g.grat_list("voucher", _req(), db, TOKEN)


def test_calc_from_stl_appends_years(db):
    """A leaver with an STL record: the calculation starts from it and adds the years up to leaving."""
    row = db.execute(text("""SELECT e.ECode, YEAR(e.LeavingDate) FROM PayOEMP e JOIN PayGratOSTL s ON s.ECode = e.ECode
                             WHERE e.LeavingDate > e.DoJ AND e.ECode NOT IN (SELECT ECode FROM PayGratOGratuity)
                               AND YEAR(e.LeavingDate) > 2023 LIMIT 1""")).first()
    if not row:
        pytest.skip("no leaver with an open STL record")
    new = g.grat_new("calc", row[0], db, TOKEN)["data"]
    years = [int(ln["GYear"]) for ln in new["lines"]]
    assert years == sorted(years) and len(set(years)) == len(years) and years[-1] == row[1]
    assert new["header"]["FromSTL"] and new["header"]["DocMode"] == "DRAFT"


def test_stl_save_update_and_voucher_flow(db):
    ecode = db.execute(text("""SELECT ECode FROM PayOEMP WHERE ECode <> '' AND ECode NOT IN
                               (SELECT ECode FROM PayGratOSTL UNION SELECT ECode FROM PayGratOGratuity) LIMIT 1""")).scalar()
    new = g.grat_new("stl", ecode, db, TOKEN)["data"]
    lines = [{"GYear": 2021, "WorkingDays": 250, "TSWAllow": "Y", "STLEarned": 13, "Eligible": "Y", "FinalCount": 1,
              "TotalDays": 250}, {"GYear": 2022, "WorkingDays": 100, "TSWAllow": "Y"}]
    header = new["header"] | {"AvgRatePerDay": 300, "GratuityAmt": 4500, "AdvanceAgainstGrat": 10}
    de = g.grat_save("stl", {"header": header, "lines": lines, "nominees": []}, db, TOKEN)["doc_entry"]
    doc = g.grat_doc("stl", de, db, TOKEN)["data"]
    assert doc["header"]["WagesRate"] == 300 and doc["header"]["Advance"] == 10
    assert doc["header"]["DocMode"] == "DRAFT" and [ln["GYear"] for ln in doc["lines"]] == [2021, 2022]
    with pytest.raises(HTTPException):  # same employee twice
        g.grat_save("stl", {"header": header, "lines": lines}, db, TOKEN)
    doc["header"]["ORemarks"] = "edited"
    g.grat_save("stl", {"header": doc["header"], "lines": doc["lines"][:1], "nominees": []}, db, TOKEN)
    again = g.grat_doc("stl", de, db, TOKEN)["data"]
    assert again["header"]["ORemarks"] == "edited" and len(again["lines"]) == 1

    # Voucher: request -> mismatched update refused -> approve -> locked.
    gcode = db.execute(text(f"SELECT ECode, EName, FinalNetAmt FROM PayGratOGratuity WHERE ECode NOT IN "
                            f"(SELECT ECode FROM {g.VOUCHER}) LIMIT 1")).first()
    if not gcode:
        return
    h = {"ECode": gcode[0], "EName": gcode[1], "DocDate": "2026-11-22", "GratAmount": 1000}
    vde = g.voucher_save({"header": h, "lines": [{"GPAmt": 600, "NomineeName": "A"}, {"GPAmt": 400}]},
                         db, TOKEN)["doc_entry"]
    v = g.voucher_doc(vde, db, TOKEN)["data"]
    assert len(v["lines"]) == 2 and v["header"]["DocMode"] == "DRAFT"
    with pytest.raises(HTTPException):  # total != gratuity amount
        g.voucher_save({"header": v["header"] | {"GratAmount": 999}, "lines": v["lines"]}, db, TOKEN)
    with pytest.raises(HTTPException):  # duplicate cheque
        g.voucher_approve({"DocEntry": vde, "lines": [{"LineID": 1, "ChequeNo": "X1", "ChequeDate": "2026-11-22"},
                                                      {"LineID": 2, "ChequeNo": "X1", "ChequeDate": "2026-11-22"}]},
                          db, TOKEN)
    g.voucher_approve({"DocEntry": vde, "lines": [{"LineID": 1, "ChequeNo": "X1", "ChequeDate": "2026-11-22"},
                                                  {"LineID": 2, "ChequeNo": "X2", "ChequeDate": "2026-11-22"}]},
                      db, TOKEN)
    assert g.voucher_doc(vde, db, TOKEN)["data"]["header"]["DocMode"] == "APPROVED"
    with pytest.raises(HTTPException):
        g.voucher_save({"header": v["header"], "lines": v["lines"]}, db, TOKEN)


def test_tsw_round_trip(db):
    rows = g.tsw_list(db, TOKEN)["data"]
    n = len(rows)
    rows[-1]["TSW"] = 5
    rows[-1]["LockOut"] = 2
    g.tsw_save({"rows": rows}, db, TOKEN)
    after = g.tsw_list(db, TOKEN)["data"]
    assert len(after) == n and any(r["Total"] == 7 for r in after)


# ─── NBJCL (NJB): same forms, leaving date typed on the calculation ───────


def test_njb_setup_and_tsw(njb):
    assert g.grat_setup(njb, TOKEN)["data"]["ask_leaving_date"] is True
    rows = g.tsw_list(njb, TOKEN)["data"]
    assert rows and {r["CompCode"] for r in rows} == {"NJB"}
    g.tsw_save({"rows": rows}, njb, TOKEN)
    assert len(g.tsw_list(njb, TOKEN)["data"]) == len(rows)  # replaced, not doubled


def test_njb_calc_needs_leaving_date_and_closes_stl(njb):
    ecode = njb.execute(text("""SELECT s.ECode FROM PayGratOSTL s JOIN PayOEMP e ON e.ECode = s.ECode
                                WHERE e.LeavingDate <= e.DoJ AND s.ECode NOT IN (SELECT ECode FROM PayGratOGratuity)
                                LIMIT 1""")).scalar()
    for dol in ("", "1950-01-01", "xx"):
        with pytest.raises(HTTPException) as e:
            g.grat_new("calc", ecode, njb, TOKEN, dol=dol)
        assert e.value.status_code == 400
    doc = g.grat_new("calc", ecode, njb, TOKEN, dol="2026-12-15")["data"]
    assert doc["header"]["DoL"] == "2026-12-15" and doc["lines"][-1]["GYear"] == 2026
    g.grat_save("calc", doc, njb, TOKEN)
    assert njb.execute(text("SELECT DocMode FROM PayGratOSTL WHERE ECode = :e"), {"e": ecode}).scalar() == "APPROVED"


def test_njb_old_advance_is_kept_on_edit(njb):
    row = njb.execute(text("""SELECT DocEntry, Advance FROM PayGratOGratuity WHERE Advance > 0 AND AdvanceAgainstGrat = 0
                              AND ECode NOT IN (SELECT ECode FROM PayGrat_Voucher)
                              AND DocEntry IN (SELECT DocEntry FROM PayGratGratuity1) LIMIT 1""")).first()
    doc = g.grat_doc("calc", int(row[0]), njb, TOKEN)["data"]
    assert doc["header"]["AdvanceAgainstGrat"] == float(row[1])
    g.grat_save("calc", doc, njb, TOKEN)
    assert g.grat_doc("calc", int(row[0]), njb, TOKEN)["data"]["header"]["Advance"] == float(row[1])


def test_njb_edit_keeps_other_employees_lines(njb):
    """Legacy left lines of other employees under some DocEntries; saving a document must not delete them."""
    row = njb.execute(text("""SELECT h.DocEntry, h.ECode FROM PayGratOGratuity h
                              JOIN PayGratGratuity1 l ON l.DocEntry = h.DocEntry
                              WHERE h.ECode NOT IN (SELECT ECode FROM PayGrat_Voucher)
                              GROUP BY h.DocEntry, h.ECode
                              HAVING SUM(l.ECode <> h.ECode) > 0 AND SUM(l.ECode = h.ECode) > 0 LIMIT 1""")).first()
    if not row:
        pytest.skip("no shared DocEntry")
    n = text("SELECT COUNT(*) FROM PayGratGratuity1")
    before = njb.execute(n).scalar()
    g.grat_save("calc", g.grat_doc("calc", int(row[0]), njb, TOKEN)["data"], njb, TOKEN)
    assert njb.execute(n).scalar() == before
