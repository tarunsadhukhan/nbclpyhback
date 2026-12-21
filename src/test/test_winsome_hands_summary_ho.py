"""Winsome Reports > Attendance Register > Hands Summary Report HO (winsomereports/hands_ho.py), no DB."""
import base64
import io
from datetime import date
from unittest.mock import MagicMock, patch

import openpyxl
import pytest
from fastapi import HTTPException

from src.hrms.winsomereports import REPORTS
from src.hrms.winsomereports import hands_ho as ho


def _r(dept, dname, egroup, wt, work_hr, ocp="10", oname="FITTER"):
    return {"ecode": "1", "ename": "A", "grade": "MILL-WORKMEN", "egroup": egroup, "wdate": date(2026, 12, 19),
            "main_shift": "A", "wshift": "A", "wtime": "07:00", "work_hr": work_hr, "gp_hr": 0, "work_type": wt,
            "dept": dept, "dname": dname, "ocp": ocp, "oname": oname, "mch1": "", "mch2": "", "userid": ""}


ROWS = [
    _r("31", "ENGINEERING", "PERMANENT", "DUTY", 8),
    _r("31", "ENGINEERING", "PERMANENT", "OT", 4),
    _r("31", "ENGINEERING", "CASUAL-1", "VOUCHER", 8),
    _r("33", "WORKSHOP", "FIX RATED", "DUTY", 8),     # category outside CATEGORIES gets its own column
    _r("33", "WORKSHOP", "PERMANENT", "DUTY", 0),     # no work hours: left out
]


def _db():
    db = MagicMock()
    db.execute.return_value = [MagicMock(dept_code="31", dept_desc="ENGINEERING"),
                               MagicMock(dept_code="11", dept_desc="BATCHING")]
    return db


def _run(inputs=None, saved=None):
    db = _db()
    with patch.object(ho, "_atten", return_value=ROWS), patch.object(ho, "_company", return_value="WINSOME"), \
            patch.object(ho, "save_inputs") as save, patch.object(ho, "load_inputs", return_value=saved or {}):
        out = ho.hands_summary_ho(db, 110, date(2026, 12, 19), date(2026, 12, 19), "", inputs=inputs)
    _run.save = save
    return out[:3]


def test_registered_with_inputs():
    spec = REPORTS["attendanceRegister/handsSummaryReportHo"]
    assert spec["title"] == "Hands Summary Report HO" and spec["dates"] == "single"
    assert {"weaving_prod", "loom_run", "staff"} <= {i["name"] for i in spec["inputs"]}


def test_summary_rows():
    cols, rows, dl = _run({"weaving_prod": 10.0, "staff": 5.0, "spg_warp": 2.0, "spg_weft": 1.0})
    by = {r["dept"]: r for r in rows if r.get("dept")}
    assert [r["dept"] for r in rows[:3]] == ["11-BATCHING", "31-ENGINEERING", "33-WORKSHOP"]
    eng = by["31-ENGINEERING"]
    # PERMANENT = c0, CASUAL-1 = c2; OT counts in Duty and there is no OT column
    assert (eng["c0_duty"], eng["c2_vch"]) == (1.5, 1.0) and "c0_ot" not in eng and "t_ot" not in eng
    assert (eng["t_duty"], eng["t_vch"], eng["hands"], eng["per_mt"]) == (1.5, 1.0, 2.5, 0.25)
    assert next(c for c in cols if c["field"] == "per_mt")["decimals"] == 2
    assert not [c for c in cols if c["headerName"] == "OT"]
    fix = next(c for c in cols if c.get("group") == "FIX RATED")
    assert fix["headerName"] == "Duty" and by["33-WORKSHOP"][fix["field"]] == 1.0
    assert by["Total Mill Hands"]["hands"] == 3.5
    assert by["Mill Hands Total Hours"]["hands"] == 28.0
    assert by["Total Hands"]["hands"] == 8.5
    assert by["HANDS PER M.T."]["hands"] == 0.85
    assert by["Total Spg Prod"]["hands"] == 3.0


def test_no_production_leaves_per_mt_empty():
    _, rows, _ = _run({})
    assert next(r for r in rows if r.get("dept") == "Total Mill Hands")["per_mt"] is None


def test_workbook_has_three_sheets():
    _, _, dl = _run({"weaving_prod": 10.0})
    assert dl["filename"].endswith(".xlsx") and dl["mime"] == ho.XLSX
    wb = openpyxl.load_workbook(io.BytesIO(base64.b64decode(dl["base64"])))
    assert wb.sheetnames == ["sum", "det", "ocp"]
    s = wb["sum"]
    assert s["A3"].value == "HANDS SUMMARY REPORT" and s["A5"].value == "Department"
    det = wb["det"]
    assert det["B2"].value == "ECODE" and det.max_row == 2 + 4   # 4 rows with hours
    assert det["N3"].value == 31                                  # DEPT_CODE as a number
    ocp = wb["ocp"]
    assert ocp["A3"].value == "DEPT : ENGINEERING"
    assert ocp["C5"].value == "=12/8"                             # PERMANENT 8 + 4 hours


def test_bad_input_is_refused():
    from src.hrms.nbjclreports import mount_reports  # noqa: F401 — validation lives there
    from fastapi.testclient import TestClient
    from src.main import app
    from src.config.db import get_tenant_db
    from src.authorization.utils import get_current_user_with_refresh
    app.dependency_overrides[get_tenant_db] = lambda: MagicMock()
    app.dependency_overrides[get_current_user_with_refresh] = lambda: {"user_id": 1}
    try:
        r = TestClient(app).get("/api/hrmsReports/winsome/reports/attendanceRegister/handsSummaryReportHo",
                                params={"branch_id": 110, "date_to": "2026-12-19", "staff": "abc"})
    finally:
        app.dependency_overrides.clear()
    assert r.status_code == 400 and "Staff" in r.json()["detail"]


def test_typed_figures_are_saved_and_returned():
    db = _db()
    with patch.object(ho, "_atten", return_value=ROWS), patch.object(ho, "_company", return_value="W"), \
            patch.object(ho, "save_inputs") as save, patch.object(ho, "load_inputs") as load:
        out = ho.hands_summary_ho(db, 110, date(2026, 12, 19), date(2026, 12, 19), "", inputs={"staff": 5.0})
    save.assert_called_once_with(db, 110, date(2026, 12, 19), {"staff": 5.0})
    load.assert_not_called()
    assert out[3]["staff"] == 5.0 and out[3]["clerk"] is None


def test_empty_boxes_use_the_saved_figures():
    db = _db()
    saved = {"weaving_prod": 10.0, "staff": 5.0}
    with patch.object(ho, "_atten", return_value=ROWS), patch.object(ho, "_company", return_value="W"), \
            patch.object(ho, "save_inputs") as save, patch.object(ho, "load_inputs", return_value=saved):
        cols, rows, dl, used = ho.hands_summary_ho(db, 110, date(2026, 12, 19), date(2026, 12, 19), "", inputs={})
    save.assert_not_called()
    assert used["weaving_prod"] == 10.0
    assert next(r for r in rows if r.get("dept") == "Total Hands")["hands"] == 8.5


def test_save_and_load_sql():
    db = MagicMock()
    ho.save_inputs(db, 110, date(2026, 12, 19), {"staff": 5.0})
    sql, args = str(db.execute.call_args.args[0]), db.execute.call_args.args[1]
    assert "ON DUPLICATE KEY UPDATE" in sql and args["staff"] == 5.0 and args["clerk"] is None
    db.commit.assert_called_once()
    db.execute.return_value.mappings.return_value.first.return_value = None
    assert ho.load_inputs(db, 110, date(2026, 12, 19)) == {}
