"""NBJCL Reports > Attendance Register > Hands Summary Report HO (src/hrms/nbjclreports/hands_ho.py), no DB."""
import base64
import io
from datetime import date
from unittest.mock import MagicMock, patch

import openpyxl

from src.hrms import nbjclAttendanceReports as ar
from src.hrms.nbjclreports import hands_ho as ho


def _r(dept, dname, egroup, wt="DUTY", work_hr=8.0):
    return {"daily_atten_id": 1, "wdate": date(2026, 12, 19), "wshift": "A", "main_shift": "A", "wtime": "07:00",
            "ecode": "1", "ename": "A", "egroup": egroup, "dept": dept, "dname": dname, "ocp": "104",
            "oname": "JUTE MAZDOOR", "work_type": wt, "gp_hr": 0.0, "work_hr": work_hr, "userid": "",
            "mch1": "", "mch2": "", "grade": "MILL-WORKMEN", "hands": work_hr / 8.0}


ROWS = [
    _r("01", "JUTE", "07 - T-1 DAY PF"),
    _r("02", "BATCHING", "01 - PERMANENT"),
    _r("02", "BATCHING", "07 - T-1 DAY PF", "VOUCHER"),
    _r("12", "FINISHING", "13 - LEARNER"),
    _r("12", "FINISHING", "13 - LEARNER", "OT", 4.0),       # OT counts in Duty
    _r("81", "GODOWN - 6 BATCHING", "02 - SPECIAL"),
    _r("90", "JUTE LOADING/UNLOADING", "CONTRACTOR"),     # on no workbook row: a row of its own
    _r("03", "PREPARING", "06 - DEATH- RESIGN- LEFT"),   # fits no column: a column of its own
]
FIGS = {"weaving_prod": 10.0, "gdn5_prod": 5.0, "staff": 2.0, "gdn3_hands": 3.0}


def test_category_columns():
    assert ho.col_of("07 - T-1 DAY PF") == "07 - T-1 DAY PF"
    assert ho.col_of("13 - LEARNER") == ho.col_of("12 - NPF") == "12-NPF+13-LEARNER"
    assert ho.col_of("OUTSIDER") == ho.col_of("CONTRACTOR") == "outsider"
    assert ho.col_of("06 - DEATH- RESIGN- LEFT") == "06 - DEATH- RESIGN- LEFT"


def test_layout_rows():
    cats, cells, extra = ho._layout(ROWS)
    assert cats[:12] == [h for h, _ in ho.CATEGORY_COLS] and cats[12:] == ["06 - DEATH- RESIGN- LEFT"]
    batching = cells["01&02-jute,Batching"]
    assert batching == {("07 - T-1 DAY PF", "duty"): 1.0, ("01-Permanent", "duty"): 1.0, ("07 - T-1 DAY PF", "vch"): 1.0}
    assert cells[ho.FIN_LABEL] == cells["12-Finishing"] == {("12-NPF+13-LEARNER", "duty"): 1.5}
    assert extra == [("90-JUTE LOADING/UNLOADING", ("90",))]
    assert cells["90-JUTE LOADING/UNLOADING"] == {("outsider", "duty"): 1.0}


def test_figures_follow_the_workbook():
    cats, cells, extra = ho._layout(ROWS)
    fig = ho._figures(cells, extra, FIGS)
    # mill = every row but the godown (finishing counted once, through its total row): 6.5 hands
    assert fig["workman"] == 6.5 and fig["mill_hands"] == 8.5
    assert fig["godown_duty"] == 1.0
    assert fig["total"] == 8.5 + 3.0 + 1.0
    assert fig["wvg_total"] == 15.0 and round(fig["per_mt"], 3) == round(12.5 / 15, 3)


def _run(inputs):
    db = MagicMock()
    with patch.object(ho, "_rows", return_value=ROWS), patch.object(ho, "_company", return_value="NORTH BROOK"), \
            patch.object(ho, "save_inputs") as save, patch.object(ho, "load_inputs", return_value=FIGS) as load:
        out = ho.hands_summary_ho(db, 87, date(2026, 12, 19), date(2026, 12, 19), "", inputs=inputs)
    return out, save, load


def test_screen_and_workbook():
    (cols, rows, dl, used), save, _ = _run({"staff": 2.0})
    save.assert_called_once()
    assert used["staff"] == 2.0 and set(used) == set(ho.NAMES)
    by = {r["dept"].strip(): r for r in rows if r.get("dept")}
    assert by["Total Mill Hands"]["hands"] == 6.5 and by["Total GODOWN Hands"]["hands"] == 1.0
    assert not [c for c in cols if c["headerName"] == "OT"]
    assert by["12-Finishing"]["per_mt"] is None          # counted through the TOT-FINISHING row
    wb = openpyxl.load_workbook(io.BytesIO(base64.b64decode(dl["base64"])))
    assert wb.sheetnames == ["sum", "det", "ocp"]
    s = wb["sum"]
    labels = [s.cell(r, 1).value for r in range(7, 40)]
    assert labels[0] == "01&02-jute,Batching" and "Total Mill Hands" in labels and "Total GODOWN Hands" in labels
    assert wb["det"].max_row == 2 + len(ROWS)
    assert [s.cell(6, c).value for c in range(2, 6)] == ["Duty", "VCH", "Duty", "VCH"]
    pc = 2 + 2 * 13 + 2 + 1   # 13 categories x (Duty, VCH), TOTAL (Duty, VCH), Total-Hnds, Hnds/M.T.
    assert s.cell(5, pc - 1).value == "Total-Hnds" or s.cell(4, pc - 1).value == "Total-Hnds"
    assert s.cell(7, pc).value.startswith("=IFERROR(ROUND(") and s.cell(7, pc).number_format == "0.00"


def test_empty_boxes_use_saved_figures():
    (_, rows, _, used), save, load = _run({})
    save.assert_not_called()
    load.assert_called_once()
    assert used["weaving_prod"] == 10.0
    by = {r["dept"].strip(): r for r in rows if r.get("dept")}
    # hands per M.T. rounded to 2 decimals: 12.5 / 15 = 0.8333 -> 0.83
    assert by["Total Hands"]["per_mt"] == 0.83 and by["HANDS PER M.T."]["hands"] == 0.83


def test_registered_on_the_attendance_register():
    spec = ar.REPORTS["handsSummaryReportHo"]
    assert spec["dates"] == "single" and len(ar._inputs_of(spec)) == len(ho.INPUTS)
    request = MagicMock()
    request.query_params = {"staff": "4", "clerk": ""}
    assert ar.read_inputs(request, spec) == {"staff": 4.0}


def test_save_request_figures():
    import pytest
    from fastapi import HTTPException
    spec = ar.REPORTS["handsSummaryReportHo"]
    assert ar.read_figures({"inputs": {"staff": "4", "clerk": "", "gdn3_hands": None, "loom_run": 2}}, spec) == \
        {"staff": 4.0, "clerk": None, "gdn3_hands": None, "loom_run": 2.0}
    with pytest.raises(HTTPException) as e:
        ar.read_figures({"inputs": {"staff": "x"}}, spec)
    assert e.value.status_code == 400 and "Staff" in e.value.detail
    with pytest.raises(HTTPException) as e:
        ar.read_figures({"inputs": {"nope": 1}}, spec)
    assert e.value.status_code == 400
