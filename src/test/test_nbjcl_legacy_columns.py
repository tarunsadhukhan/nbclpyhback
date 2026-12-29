"""Columns of the legacy Smart-Eye prints: unit, occupation code, page no, serial numbers."""
from datetime import date, datetime
from unittest.mock import patch

from src.hrms import nbjclAttendanceReports as att
from src.hrms.nbjclreports import registration

DAY = date(2026, 11, 10)
ROW = {"wdate": DAY, "wshift": "A", "main_shift": "A", "ecode": "031551", "ename": "A B", "dept_code": "01",
       "dept_name": "JUTE", "desig": "JUTE MAZDOOR", "ocp_code": "0104", "work_type": "DUTY", "shift_hr": 8.0,
       "gp_hr": 1.0, "work_hr": 7.0, "night_hr": 0.0, "source": "M", "entry_time": None, "egroup": "02 - SPECIAL",
       "eb_id": 1, "device_id": None, "created_by": None, "daily_atten_id": 1, "machine": ""}


def _run(build):
    with patch.object(att, "_attendance", return_value=[dict(ROW)]):
        cols, rows = build(None, 1, DAY, DAY, "")
    return [c["headerName"] for c in cols], rows


def test_unit_column():
    for build in (att.fortnight_wise, att.manual_register, att.gate_pass_register):
        heads, rows = _run(build)
        assert heads[1].upper() == "UNIT" and "Sl No" not in heads
        assert next(r for r in rows if r.get("ecode") == "031551")["unit"] == "01"
    assert "Sl No" in _run(att.fortnight_wise_merge)[0]


def test_unit_in_group_heading():
    for build in (att.work_type_details, att.department_summary):
        assert _run(build)[1][0]["grp"] == "UNIT : 01   DATE : 10/11/2026   SHIFT : A"


def test_occupation_code_page_no_and_serial_first():
    for build, head in ((att.occupation_summary, "CODE"), (att.dept_ocp_hands, "Ocp. CD.")):
        heads, rows = _run(build)
        assert heads[1] == head and rows[1]["ocp_code"] == "0104"
    heads, rows = _run(att.fortnight_shift_wise)
    assert heads[-1] == "Page No" and rows[2]["page_no"] == "1"
    assert _run(att.time_report)[0][1:3] == ["SL No.", "ECode"]


def test_hands_count_night_hours():
    """A full C shift is 7.5 work + 0.5 night hours = 1 hand."""
    row = {**ROW, "wshift": "C", "main_shift": "C", "gp_hr": 0.0, "work_hr": 7.5, "night_hr": 0.5}
    for build in (att.occupation_summary, att.date_dept_hands, att.dept_ocp_hands):
        with patch.object(att, "_attendance", return_value=[dict(row)]):
            assert build(None, 1, DAY, DAY, "")[1][-1]["total"] == 1.0, build.__name__
    with patch.object(att, "_attendance", return_value=[dict(row)]):
        assert att.date_dept_hours(None, 1, DAY, DAY, "")[1][-1]["total"] == 7.5


def test_registered_user_numbers_restart_per_user():
    faces = [{"ecode": e, "ename": e, "created": datetime(2026, 11, d), "userid": u}
             for e, d, u in (("1", 1, "a"), ("2", 2, "a"), ("3", 1, "b"))]
    with patch.object(registration, "_faces", return_value=faces):
        cols, rows = registration.registered_user_date(None, 1, DAY, DAY, "")
    assert [c["headerName"] for c in cols][:2] == ["User", "SL"]
    assert [r["sl"] for r in rows if "sl" in r] == [1, 2, 1]


def test_endpoint_sends_the_keys_the_prints_group_by():
    """The SmartEye PDFs group by values that are no grid column (date, department)."""
    row = {"wdate": DAY, "k_dept": "11 - SEWING", "ecode": "1", "paid": 1.23456, "lines": [1]}
    cols = [{"field": "ecode"}, {"field": "paid"}]
    assert att.data_rows(cols, [row]) == [{"wdate": DAY, "k_dept": "11 - SEWING", "ecode": "1", "paid": 1.235, "id": 0}]
    assert att.data_rows(cols, [row], hidden=False) == [{"ecode": "1", "paid": 1.235, "id": 0}]
