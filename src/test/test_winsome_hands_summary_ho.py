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


def _run(inputs=None):
    db = _db()
    with patch.object(ho, "_atten", return_value=ROWS), patch.object(ho, "_company", return_value="WINSOME"):
        return ho.hands_summary_ho(db, 110, date(2026, 12, 19), date(2026, 12, 19), "", inputs=inputs)


def test_registered_with_inputs():
    spec = REPORTS["attendanceRegister/handsSummaryReportHo"]
    assert spec["title"] == "Hands Summary Report HO" and spec["dates"] == "single"
    assert {"weaving_prod", "loom_run", "staff"} <= {i["name"] for i in spec["inputs"]}


def test_summary_rows():
    cols, rows, dl = _run({"weaving_prod": 10.0, "staff": 5.0, "spg_warp": 2.0, "spg_weft": 1.0})
    by = {r["dept"]: r for r in rows if r.get("dept")}
    assert [r["dept"] for r in rows[:3]] == ["11-BATCHING", "31-ENGINEERING", "33-WORKSHOP"]
    eng = by["31-ENGINEERING"]
    # PERMANENT = c0, CASUAL-1 = c2; OT is not in Total-Hnds
    assert (eng["c0_duty"], eng["c0_ot"], eng["c2_vch"]) == (1.0, 0.5, 1.0)
    assert (eng["t_duty"], eng["t_ot"], eng["t_vch"], eng["hands"], eng["per_mt"]) == (1.0, 0.5, 1.0, 2.0, 0.2)
    fix = next(c for c in cols if c.get("group") == "FIX RATED")
    assert fix["headerName"] == "Duty" and by["33-WORKSHOP"][fix["field"]] == 1.0
    assert by["Total Mill Hands"]["hands"] == 3.0
    assert by["Mill Hands Total Hours"]["hands"] == 24.0
    assert by["Total Hands"]["hands"] == 8.0
    assert by["HANDS PER M.T."]["hands"] == 0.8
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
