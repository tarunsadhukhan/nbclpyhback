"""Beaming Production: one document per fortnight + shift + machine."""

from datetime import date

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from src.authorization.utils import get_current_user_with_refresh
from src.config.db import get_tenant_db
from src.main import app
from src.models.hrms import BeamingProduction
from src.production.beaming import _doc_key, _parse_hours, _parse_lines

KEY = {"branch_id": 87, "prod_date": "2026-10-15", "shift": "A", "machine_id": 3894}
KATTA, LOADING, GBT = 19, 4, 20
# The legacy screen's document 1467.
DOC = {**KEY, "wk_hrs": 48, "lost_hrs": 6, "line_ids": [],
       "lines": [{"quality_id": KATTA, "prod_qty": 72590}, {"quality_id": LOADING, "prod_qty": 85}]}


def test_doc_key_normalises():
    assert _doc_key({**KEY, "branch_id": "87", "shift": " a "}) == {
        "branch_id": 87, "prod_date": date(2026, 10, 15), "shift": "A", "machine_id": 3894}


@pytest.mark.parametrize("bad", [
    {"branch_id": ""}, {"prod_date": ""}, {"prod_date": "15-10-2026"}, {"shift": ""}, {"machine_id": None},
])
def test_doc_key_rejects_bad_input(bad):
    with pytest.raises(HTTPException):
        _doc_key({**KEY, **bad})


def test_parse_hours():
    assert _parse_hours({"wk_hrs": "48", "lost_hrs": ""}) == (48.0, 0.0)


@pytest.mark.parametrize("wk,lost", [("", 0), (0, 0), (-8, 0), ("x", 0), (48, -1), (48, 48), (96, 605)])
def test_parse_hours_rejects(wk, lost):
    with pytest.raises(HTTPException):
        _parse_hours({"wk_hrs": wk, "lost_hrs": lost})


@pytest.mark.parametrize("lines,detail", [
    ([], "At least one"), (None, "At least one"),
    ([{"quality_id": 1, "prod_qty": 5}, {"quality_id": 2, "prod_qty": 0}], "Line 2: prod_qty"),
    ([{"quality_id": 1, "prod_qty": 5}, {"quality_id": 1, "prod_qty": 6}], "Line 2: quality already"),
    ([{"prod_qty": 5}], "Line 1: quality_id"),
])
def test_parse_lines_rejects(lines, detail):
    with pytest.raises(HTTPException) as exc:
        _parse_lines(lines)
    assert exc.value.detail.startswith(detail)


@pytest.fixture
def api():
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    BeamingProduction.__table__.create(engine)
    with Session(engine) as db:
        db.execute(text("CREATE TABLE tbl_nbcl_wages_quality_mst "
                        "(quality_id INT, quality_code TEXT, quality_desc TEXT, quality_rate REAL, active INT)"))
        db.execute(text("INSERT INTO tbl_nbcl_wages_quality_mst VALUES (19,'0035','Katta (YDS)',0.000757,1),"
                        "(4,'0015','Sacking Empty Beam Loading',0.3,1),(20,'0036','G.B.T.',0.00082,1)"))
        db.commit()
        app.dependency_overrides[get_tenant_db] = lambda: db
        app.dependency_overrides[get_current_user_with_refresh] = lambda: {"user_id": 1}
        try:
            yield TestClient(app), db
        finally:
            app.dependency_overrides.pop(get_tenant_db)
            app.dependency_overrides.pop(get_current_user_with_refresh)


def save(client, **changes):
    return client.post("/api/production/beaming_prod_doc_save", json={**DOC, **changes})


def load(client, **changes):
    return client.get("/api/production/beaming_prod_doc", params={**KEY, **changes}).json()["data"]


def test_save_then_load_document(api):
    client, db = api
    assert save(client).status_code == 200
    doc = load(client)
    assert (doc["wk_hrs"], doc["lost_hrs"]) == (48, 6)
    assert [(ln["quality_code"], ln["prod_qty"], ln["rate"]) for ln in doc["lines"]] == [
        ("0035", 72590, 0.000757), ("0015", 85, 0.3)]
    # wages SUM the hours per machine + shift: they must sit on one line only
    assert db.execute(text("SELECT wk_hrs, lost_hrs, divisible_hrs, amount FROM beaming_production "
                           "ORDER BY beaming_prod_id")).fetchall() == [(48, 6, 144, 54.95), (0, 0, 0, 25.5)]
    assert load(client, shift="B")["lines"] == []


def test_edit_keeps_snapshot_rate_and_moves_hours_off_a_removed_line(api):
    client, db = api
    save(client)
    ids = [ln["beaming_prod_id"] for ln in load(client)["lines"]]
    db.execute(text("UPDATE tbl_nbcl_wages_quality_mst SET quality_rate = 0.5 WHERE quality_id = 4"))
    res = save(client, line_ids=ids, wk_hrs=40, lost_hrs=5,
               lines=[{"quality_id": GBT, "prod_qty": 100}, {"quality_id": LOADING, "prod_qty": 90}])
    assert res.status_code == 200, res.text
    doc = load(client)
    assert (doc["wk_hrs"], doc["lost_hrs"]) == (40, 5)
    assert [(ln["quality_id"], ln["prod_qty"], ln["rate"]) for ln in doc["lines"]] == [
        (LOADING, 90, 0.3), (GBT, 100, 0.00082)]
    assert doc["lines"][0]["beaming_prod_id"] == ids[1]


def test_save_refuses_existing_or_changed_document(api):
    client, _ = api
    save(client)
    res = save(client)
    assert res.status_code == 409 and "already exists" in res.json()["detail"]
    res = save(client, line_ids=[999])
    assert res.status_code == 409 and "changed" in res.json()["detail"]


def test_unknown_quality_saves_nothing(api):
    client, _ = api
    res = save(client, lines=[DOC["lines"][0], {"quality_id": 777, "prod_qty": 1}])
    assert res.status_code == 400
    assert load(client)["lines"] == []


def test_delete_document(api):
    client, _ = api
    save(client)
    save(client, shift="B")
    assert client.delete("/api/production/beaming_prod_doc_delete", params=KEY).status_code == 200
    assert load(client)["lines"] == []
    assert len(load(client, shift="B")["lines"]) == 2
    assert client.delete("/api/production/beaming_prod_doc_delete", params=KEY).status_code == 404


def test_setup_requires_co_id(api):
    assert api[0].get("/api/production/beaming_prod_setup").status_code == 400
