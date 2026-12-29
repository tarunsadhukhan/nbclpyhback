"""NBJCL Reports > Daily Shift Wise Hands (DLY HAND.xlsx sheet FINAL): layout of the builder."""
from datetime import date
from types import SimpleNamespace as Row
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from src.hrms.nbjclAttendanceReports import REPORTS, daily_shift_wise_hands

DAY = date(2026, 12, 14)

# hands_complement_section_mst x hands_complement_row_mst, in print order (section_id, total, row_id, name, default)
LAYOUT = [
    Row(section_id=1, total_label="TOTAL :", row_id=101, row_name="101 - JUTE", is_default=0),
    Row(section_id=1, total_label="TOTAL :", row_id=102, row_name="102 - BATCHING", is_default=0),
    Row(section_id=1, total_label="TOTAL :", row_id=107, row_name="107 - WEAVING", is_default=0),
    Row(section_id=2, total_label="Sub Total :", row_id=201, row_name="201 - CLERK", is_default=0),
    Row(section_id=2, total_label="Sub Total :", row_id=204, row_name="204 - Others", is_default=1),
    Row(section_id=3, total_label=None, row_id=303, row_name="303 - Cont.Labour (P/Rated)", is_default=0),
]
DEPT_MAP = [Row(dept_id=1, row_id=101), Row(dept_id=2, row_id=102), Row(dept_id=81, row_id=102),
            Row(dept_id=30, row_id=107), Row(dept_id=32, row_id=107), Row(dept_id=125, row_id=201)]
CATA_MAP = [Row(cata_id=84, abbr="PR.", col_order=10, row_id=None), Row(cata_id=86, abbr="PF", col_order=20, row_id=None),
            Row(cata_id=90, abbr="T", col_order=30, row_id=None), Row(cata_id=99, abbr="K", col_order=90, row_id=None),
            Row(cata_id=91, abbr="PF", col_order=20, row_id=None),          # two categories, one column
            Row(cata_id=100, abbr=None, col_order=None, row_id=303)]        # CONTRACTOR -> 303


def _db(hands, layout=LAYOUT, manual=(), manual_cols=()):
    """Mock session answering, in order: layout, department map, category map, attendance hands,
    hands typed on Daily Hands Entry, columns of no category (V)."""
    db = MagicMock()
    results = []
    for data in (layout, DEPT_MAP, CATA_MAP, hands, list(manual), list(manual_cols)):
        res = MagicMock()
        res.fetchall.return_value = data
        results.append(res)
    db.execute.side_effect = results
    return db


def _hand(dept_id, shift, cata_id, hands, cata_desc="01 - PERMANENT", is_cash=0):
    return Row(dept_id=dept_id, cata_id=cata_id, cata_desc=cata_desc, shift=shift, hands=hands, is_cash=is_cash)


def _run(hands, layout=LAYOUT, manual=(), manual_cols=()):
    cols, out = daily_shift_wise_hands(_db(hands, layout, manual, manual_cols), 87, DAY, DAY, "")
    heads = {f'{c["group"][0]} {c["headerName"]}' if c.get("group") else c["headerName"]: c["field"] for c in cols}
    return cols, heads, {r["dept"]: r for r in out}, out


def test_registered_as_single_date_report():
    spec = REPORTS["dailyShiftWiseHands"]
    assert spec["dates"] == "single" and spec["build"] is daily_shift_wise_hands


def test_columns_follow_category_map_order_per_shift():
    cols, _, _, _ = _run([])
    heads = [(c.get("group"), c["headerName"]) for c in cols]
    assert heads[0] == (None, "DEPT")
    assert heads[1:6] == [("A SHIFT", "PR."), ("A SHIFT", "PF"), ("A SHIFT", "T"), ("A SHIFT", "K"), ("A SHIFT", "TOTAL")]
    assert heads[6:11] == [("B SHIFT", "PR."), ("B SHIFT", "PF"), ("B SHIFT", "T"), ("B SHIFT", "K"), ("B SHIFT", "TOTAL")]
    assert heads[-1] == (None, "GRAND TOTAL")
    assert all(c.get("decimals") == 2 for c in cols[1:])
    assert all(c.get("align") == "center" for c in cols[1:])          # every shift and the grand total


def test_rows_follow_layout_and_empty_rows_stay_blank():
    _, heads, d, out = _run([])
    assert [r["dept"] for r in out] == [
        "101 - JUTE", "102 - BATCHING", "107 - WEAVING", "TOTAL :",
        "201 - CLERK", "204 - Others", "Sub Total :",
        "303 - Cont.Labour (P/Rated)", "Grand Total :"]
    values = [f for f in heads.values() if f != "dept"]
    assert not any(f in d["101 - JUTE"] for f in values)          # blank, not 0
    assert d["TOTAL :"]["grand"] == 0 and d["Grand Total :"]["grand"] == 0


def test_hands_land_on_their_rows_and_sections_total():
    hands = [
        _hand(2, "A", 84, 6),                         # batching, PR.
        _hand(81, "A", 91, 1),                        # godown batching -> 102, PF
        _hand(30, "B", 86, 3),                        # weaving, PF
        _hand(32, "C", 90, 2),                        # weaving, T
        _hand(125, "A", 84, 4),                       # clerk
        _hand(6, "A", 89, 1, "06 - DEATH- RESIGN"),   # unmapped dept -> default row; unmapped category -> fallback column
        _hand(4, "A", 100, 2, "CONTRACTOR"),          # contractor -> 303 whatever the department
        _hand(2, "G", 84, 9),                         # not a main shift A/B/C: ignored
    ]
    _, heads, d, _ = _run(hands)
    assert "A 06 - DE" in heads
    bat = d["102 - BATCHING"]
    assert bat[heads["A PR."]] == 6 and bat[heads["A PF"]] == 1 and bat[heads["A TOTAL"]] == 7
    assert bat[heads["B TOTAL"]] == 0 and bat["grand"] == 7          # a row with data keeps its zeros
    assert d["107 - WEAVING"]["grand"] == 5 and d["107 - WEAVING"][heads["C T"]] == 2
    assert d["TOTAL :"]["grand"] == 12
    assert d["204 - Others"][heads["A 06 - DE"]] == 1 and d["Sub Total :"]["grand"] == 5
    assert d["303 - Cont.Labour (P/Rated)"]["grand"] == 2
    grand = d["Grand Total :"]
    assert grand["grand"] == 19
    assert grand[heads["A TOTAL"]] + grand[heads["B TOTAL"]] + grand[heads["C TOTAL"]] == grand["grand"]


def test_branch_without_layout_is_refused():
    with pytest.raises(HTTPException) as e:
        _run([], layout=[])
    assert e.value.status_code == 400


def test_unmapped_department_without_default_row_is_refused():
    layout = [r for r in LAYOUT if not r.is_default]
    with pytest.raises(HTTPException) as e:
        _run([_hand(6, "A", 84, 1)], layout=layout)
    assert e.value.status_code == 400 and "no report row" in e.value.detail


def test_cash_attendance_counts_in_k_whatever_the_category():
    _, heads, d, _ = _run([
        _hand(1, "A", 84, 5),                   # permanent, regular -> PR.
        _hand(1, "A", 84, 2, is_cash=1),        # permanent, cash -> K
        _hand(1, "A", 86, 1, is_cash=1),        # casual (PF), cash -> K
        _hand(2, "B", 90, 3, is_cash=1),        # T, cash -> K
    ])
    jute = d["101 - JUTE"]
    assert jute[heads["A PR."]] == 5
    assert jute[heads["A K"]] == 3
    assert heads["A PF"] not in jute or jute[heads["A PF"]] == 0
    assert jute["a_total"] == 8
    assert d["102 - BATCHING"][heads["B K"]] == 3
    assert d["102 - BATCHING"].get(heads["B T"], 0) == 0


def test_cash_contractor_is_placed_by_department_not_contractor_row():
    # CONTRACTOR (100) sends regular hands to row 303; on cash it counts as K on its department row.
    _, heads, d, _ = _run([_hand(2, "A", 100, 4, cata_desc="CONTRACTOR", is_cash=1)])
    assert d["102 - BATCHING"][heads["A K"]] == 4
    assert heads["A K"] not in d["303 - Cont.Labour (P/Rated)"]


def test_hands_are_work_less_idle_plus_night_hours_over_eight():
    # the query sums (working_hours - idle_hours + night_hours) / 8, so part-hands arrive as fractions
    sql_db = _db([])
    daily_shift_wise_hands(sql_db, 87, DAY, DAY, "")
    sql = str(sql_db.execute.call_args_list[3].args[0])
    assert "SUM(IFNULL(da.working_hours, 0) - IFNULL(da.idle_hours, 0) + IFNULL(da.night_hours, 0)) / 8" in sql
    assert "COUNT(DISTINCT" not in sql
    _, heads, d, _ = _run([
        _hand(1, "A", 84, 2.5),               # e.g. two full shifts + a half day after a gate pass
        _hand(1, "A", 84, 0.75, is_cash=1),   # 6 hours of cash work
        _hand(2, "A", 84, 0.625),             # 5 hours
        _hand(30, "A", 84, 0.625),
    ])
    assert d["101 - JUTE"][heads["A PR."]] == 2.5 and d["101 - JUTE"][heads["A K"]] == 0.75
    assert d["102 - BATCHING"]["grand"] == 0.62          # cells show 2 decimals
    assert d["TOTAL :"]["grand"] == 4.5                  # totals add the unrounded hands (not 4.49)


def _manual(row_id, shift, abbr, hands):
    return Row(row_id=row_id, shift_name=shift, abbr=abbr, hands=hands)


V_COL = [Row(abbr="V", col_order=50)]


def test_v_column_sits_between_its_neighbours_in_every_shift():
    cols, _, _, _ = _run([], manual_cols=V_COL)
    a_heads = [c["headerName"] for c in cols if c.get("group") == "A SHIFT"]
    assert a_heads == ["PR.", "PF", "T", "V", "K", "TOTAL"]       # V (50) after T (30), before K (90)
    assert [c["headerName"] for c in cols if c.get("group") == "C SHIFT"][3] == "V"


def test_entered_hands_add_to_their_rows_and_totals():
    clerk = next(r.row_id for r in LAYOUT if r.row_name == "201 - CLERK")
    cont = next(r.row_id for r in LAYOUT if r.row_name.startswith("303"))
    _, heads, d, _ = _run(
        [_hand(125, "A", 84, 1)],                               # one clerk present by attendance
        manual=[_manual(clerk, "A", "PR.", 2), _manual(clerk, "A", "V", 7.5),
                _manual(clerk, "B", "PF", 1), _manual(cont, "C", "T", 3), _manual(clerk, "G", "PR.", 9)],
        manual_cols=V_COL)
    c = d["201 - CLERK"]
    assert c[heads["A PR."]] == 3 and c[heads["A V"]] == 7.5 and c["a_total"] == 10.5
    assert c[heads["B PF"]] == 1 and c["grand"] == 11.5                 # shift G is not on the report
    assert d["Sub Total :"]["grand"] == 11.5
    assert d["303 - Cont.Labour (P/Rated)"][heads["C T"]] == 3
    assert d["Grand Total :"]["grand"] == 14.5
