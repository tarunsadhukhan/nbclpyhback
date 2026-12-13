"""Holiday Process eligibility SQL (src/hrms/holidayProcess.py, legacy SP_HolidayProcessing)."""

from datetime import date
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

from src.hrms import holidayProcess as hp


def run(body):
    """Run holiday_process on a mocked session; returns (response, insert sql, insert params)."""
    db = MagicMock()
    db.execute.return_value.rowcount = 3
    holiday = SimpleNamespace(holiday_id=113, holiday_date=date(2026, 10, 2), holiday="GANDHIJI")
    period = SimpleNamespace(from_date=date(2026, 10, 1), to_date=date(2026, 10, 15))
    with patch.object(hp, "parse_json_body", return_value={"branch_id": 87, "holiday_id": 113, **body}), \
            patch.object(hp, "_holiday", return_value=holiday), \
            patch.object(hp, "_wages_period", return_value=period):
        res = hp.holiday_process(MagicMock(), db, {"user_id": 1})
    sql, params = db.execute.call_args_list[-1].args
    return res["data"], str(sql), params


def test_next_date_defaults_to_previous_date():
    data, _, params = run({"attendance_date": "2026-10-01"})
    assert data == {"attendance_date": "2026-10-01", "next_date": "2026-10-01", "eligible": 3}
    assert params["next_date"] == params["attendance_date"] == date(2026, 10, 1)


def test_rest_day_uses_day_before_previous_and_day_after_next():
    _, sql, params = run({"attendance_date": "2026-10-01", "next_date": "2026-10-03"})
    assert params["next_date"] == date(2026, 10, 3)
    for day, shift in (("attendance_date", -1), ("next_date", 1)):
        assert f"r.off_day = DAYOFWEEK(:{day})" in sql
        assert f"DATE_ADD(:{day}, INTERVAL {shift} DAY), :{day})" in sql


def test_holiday_itself_is_rejected_as_attendance_date():
    with pytest.raises(HTTPException) as e:
        run({"attendance_date": "2026-10-02"})
    assert e.value.status_code == 400
