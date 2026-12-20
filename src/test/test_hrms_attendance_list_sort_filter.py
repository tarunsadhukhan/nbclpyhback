"""Server-side sort + Filter-popup column filters for /hrms/daily_attendance_list."""
import pytest
from fastapi import HTTPException

from src.hrms.attendance import (
    build_attendance_list_sort_filter,
    get_daily_attendance_count_query,
    get_daily_attendance_list_query,
)


def test_default_order_is_latest_date_first():
    order_by, where, params = build_attendance_list_sort_filter()
    assert order_by == "da.attendance_date DESC, da.daily_atten_id DESC"
    assert where == "" and params == {}


def test_sort_by_known_column_ascending():
    order_by, _, _ = build_attendance_list_sort_filter("eb_no", "asc")
    assert order_by == "o.emp_code ASC, da.daily_atten_id ASC"


def test_unknown_sort_column_is_ignored():
    order_by, _, _ = build_attendance_list_sort_filter("eb_no; DROP TABLE x", "asc")
    assert "DROP" not in order_by
    assert order_by.startswith("da.attendance_date DESC")


def test_text_filter_uses_bind_param_contains():
    _, where, params = build_attendance_list_sort_filter(
        column_filters={"worked_department": " BATCH ", "worker_name": "x' OR 1=1"})
    assert ":f_worked_department" in where and ":f_worker_name" in where
    assert "OR 1=1" not in where
    assert params["f_worked_department"] == "%BATCH%"


def test_number_filter_exact_and_invalid():
    _, where, params = build_attendance_list_sort_filter(column_filters={"working_hours": "8"})
    assert "= :f_working_hours" in where and params["f_working_hours"] == 8.0
    with pytest.raises(HTTPException) as e:
        build_attendance_list_sort_filter(column_filters={"idle_hours": "abc"})
    assert e.value.status_code == 400


def test_queries_include_filter_and_order():
    order_by, where, _ = build_attendance_list_sort_filter(
        "worker_name", "desc", {"spell": "A"})
    sql = str(get_daily_attendance_list_query(order_by, where))
    assert ":f_spell" in sql and "ORDER BY TRIM(CONCAT" in sql
    assert ":f_spell" in str(get_daily_attendance_count_query(where))
