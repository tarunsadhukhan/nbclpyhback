"""Excel upload of weaving production: replace every entry of one branch + date."""

from datetime import date

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from src.models.hrms import WeavingProduction
from src.production import weaving

DAY = date(2026, 12, 31)


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    WeavingProduction.__table__.create(engine)
    with Session(engine) as s:
        s.execute(text("CREATE TABLE tbl_nbcl_wages_quality_mst (quality_id INT, quality_rate REAL, active INT)"))
        s.execute(text("INSERT INTO tbl_nbcl_wages_quality_mst VALUES (388, 1.0, 1)"))
        for branch, day in ((87, DAY), (87, DAY), (87, date(2026, 12, 15)), (110, DAY)):
            s.add(WeavingProduction(branch_id=branch, prod_date=day, shift="A", eb_id=1, machine_id=1,
                                    quality_id=388, prod_qty=5, rate=1, active=1))
        s.commit()
        yield s


def row(eb_id, **kw):
    return {"eb_id": eb_id, "shift": "B", "machine_id": 2, "quality_id": 388, "prod_qty": 14.6, "wk_hrs": 32, **kw}


def call(db, monkeypatch, rows, confirmed=0):
    monkeypatch.setattr(weaving, "parse_json_body", lambda _r: {
        "branch_id": 87, "prod_date": "2026-12-31", "confirmed_existing": confirmed, "rows": rows})
    return weaving.weaving_prod_replace_date(None, None, db, {})


def active(db):
    return sorted((r.branch_id, r.prod_date, r.eb_id)
                  for r in db.query(WeavingProduction).filter(WeavingProduction.active == 1))


def test_replaces_only_this_branch_and_date(db, monkeypatch):
    out = call(db, monkeypatch, [row(7), row(8)], confirmed=2)
    assert out["removed"] == 2 and len(out["weaving_prod_ids"]) == 2
    assert active(db) == [(87, date(2026, 12, 15), 1), (87, DAY, 7), (87, DAY, 8), (110, DAY, 1)]
    saved = db.get(WeavingProduction, out["weaving_prod_ids"][0])
    assert (saved.eb_id, saved.rate, saved.amount, saved.payable_amt) == (7, 1.0, 14.6, 11.68)


@pytest.mark.parametrize("confirmed", [0, 1, 3])
def test_unconfirmed_count_changes_nothing(db, monkeypatch, confirmed):
    before = active(db)
    with pytest.raises(HTTPException) as e:
        call(db, monkeypatch, [row(7)], confirmed)
    assert e.value.status_code == 409 and e.value.detail["existing"] == 2
    assert active(db) == before


def test_bad_rows_are_all_reported_and_change_nothing(db, monkeypatch):
    before = active(db)
    with pytest.raises(HTTPException) as e:
        call(db, monkeypatch, [row(7), row(7), row(8, prod_qty=0), row(9, quality_id=5)], confirmed=2)
    assert e.value.status_code == 400
    assert [x["row"] for x in e.value.detail["errors"]] == [2, 3, 4]
    assert active(db) == before
