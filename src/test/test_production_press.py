"""Press Production: one document per fortnight + shift, as on the legacy screen."""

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
from src.models.hrms import PressProduction
from src.production.press import _doc_key, _parse_lines

KEY = {"branch_id": 87, "prod_date": "2026-11-15", "shift": "A"}
PM1 = {"machine_id": 3980, "quality_id": 365, "wk_hrs": 64, "div_hrs": 256, "lost_hrs": 0, "prod_qty": 577}
PM2 = {"machine_id": 3981, "quality_id": 365, "wk_hrs": 16, "div_hrs": "", "lost_hrs": "", "prod_qty": 160}


def test_doc_key_normalises():
    assert _doc_key({**KEY, "shift": " a "}) == {
        "branch_id": 87, "prod_date": date(2026, 11, 15), "shift": "A"}


@pytest.mark.parametrize("bad", [{"branch_id": ""}, {"prod_date": ""}, {"prod_date": "15-11-2026"}, {"shift": ""}])
def test_doc_key_rejects_bad_input(bad):
    with pytest.raises(HTTPException):
        _doc_key({**KEY, **bad})


@pytest.mark.parametrize("lines, detail", [
    ([], "At least one line"),
    ([{**PM1, "machine_id": ""}], "Line 1: machine_id"),
    ([PM1, {**PM2, "wk_hrs": 0}], "Line 2: Prod_HR"),
    ([{**PM1, "prod_qty": ""}], "Line 1: Prod_KG"),
    ([{**PM1, "lost_hrs": 256}], "Line 1: LHR"),
    ([{**PM1, "div_hrs": -1}], "Line 1: div_hrs"),
    ([PM1, dict(PM1)], "Line 2: machine + quality"),
])
def test_parse_lines_rejects(lines, detail):
    with pytest.raises(HTTPException) as exc:
        _parse_lines(lines)
    assert exc.value.detail.startswith(detail)


@pytest.fixture
def api():
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    PressProduction.__table__.create(engine)
    with Session(engine) as db:
        db.execute(text("CREATE TABLE tbl_nbcl_wages_quality_mst "
                        "(quality_id INT, quality_code TEXT, quality_desc TEXT, quality_rate REAL, active INT)"))
        db.execute(text("INSERT INTO tbl_nbcl_wages_quality_mst VALUES "
                        "(365,'0001','B.T. BAG',0.2669,1),(366,'0002','H.BAG',0.305,1)"))
        db.execute(text("CREATE TABLE machine_mst (machine_id INT, machine_name TEXT)"))
        db.execute(text("INSERT INTO machine_mst VALUES (3980,'PM0001'),(3981,'PM0002')"))
        db.commit()
        app.dependency_overrides[get_tenant_db] = lambda: db
        app.dependency_overrides[get_current_user_with_refresh] = lambda: {"user_id": 1}
        try:
            yield TestClient(app), db
        finally:
            app.dependency_overrides.pop(get_tenant_db)
            app.dependency_overrides.pop(get_current_user_with_refresh)


def save(client, lines=(PM1, PM2), **changes):
    return client.post("/api/production/press_prod_doc_save", json={**KEY, "lines": list(lines), **changes})


def load(client, **changes):
    return client.get("/api/production/press_prod_doc", params={**KEY, **changes}).json()["data"]["lines"]


def test_save_then_load_document(api):
    client, _ = api
    assert save(client).status_code == 200
    assert [(ln["machine_name"], ln["quality_code"], ln["wk_hrs"], ln["div_hrs"], ln["lost_hrs"], ln["prod_qty"],
             ln["rate"]) for ln in load(client)] == [
        ("PM0001", "0001", 64, 256, 0, 577, 0.2669), ("PM0002", "0001", 16, 64, 0, 160, 0.2669)]
    assert load(client, shift="B") == []


def test_keyed_divisible_hours_are_kept(api):
    """Legacy 15/09/2026 PM0002: 64 hours, 336 divisible hours."""
    client, db = api
    save(client, [{**PM2, "wk_hrs": 64, "div_hrs": 336, "prod_qty": 627}])
    assert load(client)[0]["div_hrs"] == 336
    assert db.execute(text("SELECT rate_per_hrs FROM press_production")).scalar() == 0.5


def test_edit_keeps_snapshot_rate_and_replaces_lines(api):
    client, db = api
    save(client)
    ids = [ln["press_prod_id"] for ln in load(client)]
    db.execute(text("UPDATE tbl_nbcl_wages_quality_mst SET quality_rate = 0.5 WHERE quality_id = 365"))
    res = save(client, [{**PM1, "prod_qty": 600}, {**PM2, "quality_id": 366}], line_ids=ids)
    assert res.status_code == 200, res.text
    lines = load(client)
    assert [(ln["machine_id"], ln["quality_id"], ln["prod_qty"], ln["rate"]) for ln in lines] == [
        (3980, 365, 600, 0.2669), (3981, 366, 160, 0.305)]
    assert lines[0]["press_prod_id"] == ids[0]


def test_save_refuses_existing_or_changed_document(api):
    client, _ = api
    save(client)
    res = save(client)
    assert res.status_code == 409 and "already exists" in res.json()["detail"]
    res = save(client, line_ids=[999])
    assert res.status_code == 409 and "changed" in res.json()["detail"]


def test_unknown_quality_saves_nothing(api):
    client, _ = api
    assert save(client, [PM1, {**PM2, "quality_id": 777}]).status_code == 400
    assert load(client) == []


def test_delete_document(api):
    client, _ = api
    save(client)
    save(client, shift="B")
    assert client.delete("/api/production/press_prod_doc_delete", params=KEY).status_code == 200
    assert load(client) == []
    assert len(load(client, shift="B")) == 2
    assert client.delete("/api/production/press_prod_doc_delete", params=KEY).status_code == 404


def test_setup_requires_co_id(api):
    assert api[0].get("/api/production/press_prod_setup").status_code == 400
