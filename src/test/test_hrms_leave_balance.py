"""Paid leave balance per leave year (src/hrms/leaveBalance.py) and its use in the leave request endpoints."""
from datetime import date
from types import SimpleNamespace as Row
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

from src.hrms import leaveBalance, leaveRequest
from src.hrms.leaveBalance import allocate_days, get_available_leave, get_year_balances, leave_dates, take_balance


def _years(*pairs):
    return [{"leave_ledger_id": i, "leave_year": y, "balance": b} for i, (y, b) in enumerate(pairs, 1)]


def _result(rows):
    return MagicMock(**{"fetchall.return_value": rows, "fetchone.return_value": rows[0] if rows else None})


def test_oldest_year_is_used_first_and_runs_into_the_next():
    # legacy document 7319: 11 days from 2022 (2) and 2023 (11)
    split = allocate_days(_years((2022, 2), (2023, 11)), 11)
    assert [(s["leave_year"], s["taken"]) for s in split] == [(2022, 2), (2023, 9)]


def test_whole_balance_is_allowed_and_one_day_more_is_not():
    assert allocate_days(_years((2025, 12)), 12)[0]["taken"] == 12
    with pytest.raises(HTTPException) as ex:
        allocate_days(_years((2025, 12)), 13)
    assert ex.value.status_code == 400 and "(13)" in ex.value.detail and "2025: 12" in ex.value.detail


def test_no_balance_and_negative_year():
    with pytest.raises(HTTPException):
        allocate_days([], 1)
    split = allocate_days(_years((2024, -3), (2025, 5)), 5)
    assert [(s["leave_year"], s["taken"]) for s in split] == [(2025, 5)]


def test_year_balances_are_opening_less_taken_without_empty_years():
    db = MagicMock()
    db.execute.side_effect = [
        _result([Row(leave_ledger_id=1, leave_year=2024, entitled=12), Row(leave_ledger_id=2, leave_year=2025, entitled=12)]),
        _result([Row(leave_ledger_id=1, taken=12), Row(leave_ledger_id=2, taken=4)]),
    ]
    assert get_year_balances(db, 1, 53) == [{"leave_ledger_id": 2, "leave_year": 2025, "balance": 8}]


def test_non_working_days_come_off_holidays_first():
    f, t = date(2026, 10, 18), date(2026, 10, 22)
    assert leave_dates(f, t, {date(2026, 10, 20)}, 1) == [date(2026, 10, d) for d in (18, 19, 21, 22)]
    assert leave_dates(f, t, {date(2026, 10, 20)}, 2) == [date(2026, 10, d) for d in (18, 19, 21)]
    assert len(leave_dates(f, t, {date(2026, 10, 20)}, 0)) == 5
    # the day off itself, not the last day; 2026-10-18 is a Sunday
    assert leave_dates(f, t, {date(2026, 10, 20)}, 2, "SUN") == [date(2026, 10, d) for d in (19, 21, 22)]
    assert leave_dates(f, t, {date(2026, 10, 18)}, 1, "SUN") == [date(2026, 10, d) for d in (19, 20, 21, 22)]


FORTNIGHT = Row(name="DEC/26/01", to_date=date(2026, 12, 15))


def _take(clash, days_to=3, non_working=0, period=FORTNIGHT, period_id=161):
    db = MagicMock()
    db.execute.side_effect = lambda sql, *a: _result(
        [period] if "FROM pay_period" in str(sql) and period else [clash] if "leave_from_date" in str(sql) and clash else [])
    with patch.object(leaveBalance, "get_year_balances", return_value=_years((2025, 12))):
        take_balance(db, 9, 87, 1, 53, "2026-12-01", f"2026-12-{days_to:02d}", non_working, period_id)
    return db


def test_take_balance_writes_the_split():
    db = _take(None, days_to=5, non_working=1)
    sql, params = str(db.execute.call_args.args[0]), db.execute.call_args.args[1]
    assert "INSERT INTO leave_ledger_allocation" in sql
    assert params == {"ledger": 1, "id": 9, "balance": 12, "taken": 4, "period": 161}


def test_take_balance_rejects_overlap_and_empty_leave():
    with pytest.raises(HTTPException, match="already has a leave from 02/12/2026"):
        _take(Row(leave_from_date=date(2026, 12, 2), leave_to_date=date(2026, 12, 4)))
    with pytest.raises(HTTPException, match="greater than 0"):
        _take(None, days_to=2, non_working=2)


def test_leave_has_to_end_within_its_fortnight():
    _take(None, days_to=15, non_working=3)
    with pytest.raises(HTTPException, match="cannot be after 15/12/2026, the end of period DEC/26/01"):
        _take(None, days_to=16, non_working=4)
    with pytest.raises(HTTPException, match="Period is required"):
        _take(None, period_id=None)
    with pytest.raises(HTTPException, match="not a pay fortnight"):
        _take(None, period=None)


BODY = {"branch_id": 87, "eb_id": 1, "leave_type_id": 53, "leave_from_date": "2026-12-01", "leave_to_date": "2026-12-13",
        "leave_purpose": "x"}


def _create(controlled, take=None):
    db = MagicMock()
    db.execute.return_value.fetchone.return_value = Row(next_id=7)
    with patch.object(leaveRequest, "parse_json_body", return_value=BODY), \
            patch.object(leaveRequest, "is_balance_controlled", return_value=controlled), \
            patch.object(leaveRequest, "take_balance", side_effect=take) as taken, \
            patch.object(leaveRequest, "write_leave_days") as days:
        taken.days = days
        try:
            leaveRequest.leave_request_create(None, None, db, {"user_id": 1})
        except HTTPException as ex:
            return db, taken, ex
    return db, taken, None


def test_create_over_balance_is_not_saved():
    db, _, ex = _create(True, HTTPException(status_code=400, detail="exceed"))
    assert ex.status_code == 400
    db.commit.assert_not_called()


@pytest.mark.parametrize("controlled", [True, False])
def test_leave_is_approved_as_it_is_saved(controlled):
    db, taken, ex = _create(controlled)
    assert ex is None
    insert = next(c.args[1] for c in db.execute.call_args_list if "INSERT INTO leave_transactions" in str(c.args[0]))
    assert insert["status"] == 3
    # the paid days are written with the approval
    assert taken.days.called is controlled
    if controlled:
        assert taken.days.call_args.args[1:4] == (7, 87, 1) and isinstance(taken.days.call_args.args[4], date)


def test_create_of_other_leave_types_is_unchanged():
    db, taken, ex = _create(False)
    assert ex is None
    taken.assert_not_called()
    db.commit.assert_called_once()


@pytest.mark.parametrize("status, controlled, written", [(3, True, True), (4, True, False), (3, False, False)])
def test_only_approval_of_controlled_leave_writes_paid_days(status, controlled, written):
    db = MagicMock()
    db.execute.return_value.fetchone.return_value = Row(
        status=20, branch_id=87, eb_id=1, leave_type_id=53, leave_from_date=date(2026, 12, 1),
        leave_to_date=date(2026, 12, 3), non_working_days=0)
    with patch.object(leaveRequest, "is_balance_controlled", return_value=controlled), \
            patch.object(leaveRequest, "get_saved_fortnight", return_value={"pay_period_id": 161}), \
            patch.object(leaveRequest, "take_balance") as take, patch.object(leaveRequest, "write_leave_days") as days:
        leaveRequest._set_status(db, 9, status, 1, "processed")
    assert take.called is written and days.called is written
    db.commit.assert_called_once()


def test_available_list_is_one_row_per_employee_with_usable_years_only():
    def r(eb, year, balance):
        return Row(eb_id=eb, leave_type_id=53, eb_no=f"0{eb}", department="SPINNING", worker_name="A", leave_type="PAID LEAVE",
                   leave_year=year, balance=balance)
    db = MagicMock()
    db.execute.return_value = _result([r(1, 2024, 5), r(1, 2025, 12), r(2, 2024, 0), r(2, 2025, -3)])
    rows = get_available_leave(db, 87)
    assert [(x["eb_no"], x["years"], x["total"]) for x in rows] == [("01", {"2024": 5, "2025": 12}, 17)]


@pytest.mark.parametrize("day, names", [
    (date(2026, 3, 5), ["5", "4", "3", "2", "1"]),   # two before, today's, two after
    (date(2026, 3, 10), ["5", "4", "3", "2", "1"]),  # last day of the fortnight
    (date(2026, 1, 5), ["3", "2", "1"]),
    (date(2026, 6, 1), ["6", "5"]),                  # after the last fortnight there is
])
def test_fortnights_around_a_day(day, names):
    ends = [date(2026, 1, 10), date(2026, 2, 10), date(2026, 3, 10), date(2026, 4, 10), date(2026, 5, 10),
            date(2026, 5, 25)]
    db = MagicMock()
    db.execute.return_value.fetchall.return_value = [
        Row(_mapping={"pay_period_id": i, "name": str(i), "to_date": end}) for i, end in enumerate(ends, 1)]
    assert [p["name"] for p in leaveBalance.get_fortnights_around(db, 87, day)] == names


def test_fortnights_from_the_start():
    ends = [date(2026, m, 10) for m in range(1, 9)]
    db = MagicMock()
    db.execute.return_value.fetchall.return_value = [
        Row(_mapping={"pay_period_id": i, "name": str(i), "to_date": end}) for i, end in enumerate(ends, 1)]
    rows = leaveBalance.get_fortnights_around(db, 87, date(2026, 5, 1), from_start=True)
    assert [p["name"] for p in rows] == ["7", "6", "5", "4", "3", "2", "1"]
