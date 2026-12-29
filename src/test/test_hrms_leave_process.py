"""Leave Cancellation and Leave Processing (src/hrms/leaveProcess.py) and the leave request changes made for them."""
from datetime import date
from types import SimpleNamespace as NS
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

from src.hrms import leaveBalance, leaveProcess, leaveRequest


class Row(NS):
    @property
    def _mapping(self):
        return vars(self)


PERIODS = [Row(id=5, code="P20260101", name="JAN/26/01", to_date=date(2026, 1, 15), state=None),
           Row(id=1, code="P20260802", name="AUG/26/02", to_date=date(2026, 8, 31), state="LOCKED"),
           Row(id=160, code="P20261102", name="NOV/26/02", to_date=date(2026, 11, 30), state="RUN"),
           Row(id=162, code="P20261202", name="DEC/26/02", to_date=date(2026, 12, 31), state=None)]


def _leave(id, doc_no, paid_codes=None, entry="P20261102", days=5, overpaid=0):
    return Row(id=id, doc_no=doc_no, eb_no=f"0{id}", worker_name="A", department="SPINNING",
               leave_from_date=date(2026, 11, 17), leave_to_date=date(2026, 11, 21), leave_days=days, entry_code=entry,
               period_name=entry, fn_end_date=date(2026, 11, 30), paid_codes=paid_codes,
               overpaid=overpaid)


def _db(leaves, fail_on=None):
    """A session answering by statement; db.sent lists (sql, params) in order."""
    db = MagicMock()
    db.sent = []

    def execute(sql, params=None):
        sql = " ".join(str(sql).split())
        db.sent.append((sql, params))
        if fail_on and sql.startswith(fail_on):
            raise RuntimeError("lost connection")
        rows = []
        if "FROM pay_period p WHERE p.branch_id" in sql:
            rows = PERIODS
        elif "FROM leave_transactions lt" in sql:
            rows = leaves
        elif "FROM pay_period WHERE ID" in sql:
            rows = [Row(ID=p.id, code=p.code, name=p.name, FROM_DATE=date(2026, 12, 16), TO_DATE=date(2026, 12, 31))
                    for p in PERIODS if p.id == params["id"]]
        return MagicMock(**{"fetchall.return_value": rows, "fetchone.return_value": rows[0] if rows else None,
                            "scalar.return_value": 5666})
    db.execute.side_effect = execute
    return db


def _call(fn, db, **body):
    with patch.object(leaveProcess, "parse_json_body", return_value={"branch_id": 87, **body}):
        return fn(None, db, {"user_id": 7})


def _writes(db):
    return [(s, p) for s, p in db.sent if s.startswith(("INSERT", "UPDATE", "DELETE"))]


def _refused(fn, db, status, **body):
    with pytest.raises(HTTPException) as ex:
        _call(fn, db, **body)
    assert ex.value.status_code == status
    db.commit.assert_not_called()
    return ex.value.detail


def test_process_pays_each_leave_in_the_chosen_fortnight():
    db = _db([_leave(6065657, 8945, days=12), _leave(6065700, 6065700)])
    r = _call(leaveProcess.leave_process, db, pay_period_id=162, leave_transaction_ids=[6065657, 6065700, 6065657])
    assert r["count"] == 2
    assert "FROM PayOSTL FOR UPDATE" in db.sent[0][0]
    [(sql, rows)] = _writes(db)
    assert sql.startswith("INSERT INTO PayOSTL")
    assert rows[0] == {"c": "NJB", "l": "FACTORY", "u": "01", "doc": 5667, "pcode": "P20261202",
                       "fne": date(2026, 12, 31), "base_doc": 8945, "base_pcode": "P20261102",
                       "base_fne": date(2026, 11, 30), "ecode": "06065657", "type": "STL LEAVE", "days": 12, "hrs": 96}
    assert (rows[1]["doc"], rows[1]["base_doc"]) == (5668, 6065700)
    db.commit.assert_called_once()


def test_process_refuses_everything_when_one_leave_no_longer_qualifies():
    db = _db([_leave(1, 8001), _leave(2, 8002, paid_codes="P20261102")])
    for ids in ([1, 2], [1, 99]):
        assert "Refresh" in _refused(leaveProcess.leave_process, db, 409, pay_period_id=162, leave_transaction_ids=ids)
    assert not _writes(db)


def test_process_refuses_a_locked_or_unknown_fortnight():
    db = _db([_leave(1, 8001)])
    assert "locked" in _refused(leaveProcess.leave_process, db, 409, pay_period_id=1, leave_transaction_ids=[1])
    _refused(leaveProcess.leave_process, db, 400, pay_period_id=999, leave_transaction_ids=[1])
    _refused(leaveProcess.leave_process, db, 400, leave_transaction_ids=[1])
    assert not _writes(db)


def test_leave_paid_before_processing_existed_is_not_paid_twice():
    db = _db([_leave(1, 8001, overpaid=1)])
    assert "already paid" in _refused(leaveProcess.leave_process, db, 400, pay_period_id=162, leave_transaction_ids=[1])
    assert not _writes(db)
    assert _call(leaveProcess.leave_process, db, pay_period_id=160, leave_transaction_ids=[1])["count"] == 1


def test_wages_are_not_run_again_while_a_paid_leave_is_unprocessed():
    november = {"name": "NOV/26/02", "to_date": date(2026, 11, 30)}
    with pytest.raises(HTTPException, match="1 leave.*5 days") as ex:
        leaveProcess.refuse_unprocessed_paid_leaves(_db([_leave(1, 8001, overpaid=1), _leave(2, 8002)]), 87, november)
    assert ex.value.status_code == 409
    leaveProcess.refuse_unprocessed_paid_leaves(_db([_leave(1, 8001, paid_codes="P20261102", overpaid=1)]), 87, november)


def test_locked_fortnights_and_all_before_them_are_not_offered_for_entry():
    db = _db([])
    with patch.object(leaveProcess, "get_fortnights", return_value=[{"pay_period_id": i} for i in (162, 160, 1, 5)]):
        assert [(p["pay_period_id"], p["wages_run"]) for p in leaveProcess.open_fortnights(db, 87)] == [
            (162, False), (160, True)]
    for i in (1, 5, "5"):
        with pytest.raises(HTTPException, match="locked"):
            leaveProcess.refuse_locked_fortnight(db, 87, i)
    leaveProcess.refuse_locked_fortnight(db, 87, 162)


def test_process_refuses_a_fortnight_before_the_entry_one():
    leave = _leave(1, 8001)
    leave.fn_end_date = date(2027, 1, 15)
    db = _db([leave])
    assert "earlier fortnight" in _refused(leaveProcess.leave_process, db, 400, pay_period_id=162, leave_transaction_ids=[1])
    assert not _writes(db)


def test_cancel_updates_the_leave_its_days_and_its_payment():
    db = _db([_leave(1, 8001, paid_codes="P20261102"), _leave(2, 2)])
    assert _call(leaveProcess.leave_cancel, db, leave_transaction_ids=[1, 2])["count"] == 2
    assert "FROM PayOSTL FOR UPDATE" in db.sent[0][0]
    leave, days, paid = _writes(db)
    assert leave[0].startswith("UPDATE leave_transactions SET status = :status")
    assert (leave[1]["status"], leave[1]["user"], leave[1]["ids"]) == (6, 7, [1, 2])
    assert days[0].startswith("UPDATE leave_tran_details SET is_active = 0") and days[1] == {"ids": [1, 2]}
    assert paid[0].startswith("DELETE FROM PayOSTL") and paid[1]["docs"] == [8001, 2]
    db.commit.assert_called_once()


@pytest.mark.parametrize("leave", [
    _leave(1, 8001, entry="P20260802"),
    _leave(1, 8001, paid_codes="P20260802"),
    _leave(1, 8001, paid_codes="P20261102,P20260802"),
])
def test_leave_of_a_locked_fortnight_cannot_be_cancelled(leave):
    db = _db([leave, _leave(2, 8002)])
    _refused(leaveProcess.leave_cancel, db, 409, leave_transaction_ids=[2, 1])
    assert not _writes(db)


@pytest.mark.parametrize("fn, fail_on", [(leaveProcess.leave_cancel, "DELETE"), (leaveProcess.leave_process, "INSERT")])
def test_nothing_is_kept_when_a_statement_fails(fn, fail_on):
    db = _db([_leave(1, 8001)], fail_on)
    _refused(fn, db, 500, pay_period_id=162, leave_transaction_ids=[1])
    db.rollback.assert_called_once()


@pytest.mark.parametrize("ids", [None, [], "1", ["1"], [1.5], [True]])
def test_ids_have_to_be_integers(ids):
    db = _db([_leave(1, 8001)])
    _refused(leaveProcess.leave_cancel, db, 400, leave_transaction_ids=ids)
    _refused(leaveProcess.leave_process, db, 400, pay_period_id=162, leave_transaction_ids=ids)
    db.execute.assert_not_called()


def test_other_branches_are_refused():
    _refused(leaveProcess.leave_cancel, _db([]), 400, branch_id=29, leave_transaction_ids=[1])


def test_lists_tell_the_processed_fortnight_and_whether_its_wages_were_run():
    db = _db([_leave(1, 8001), _leave(2, 8002, paid_codes="P20261202"), _leave(3, 8003, paid_codes="P20260802")])
    request = NS(query_params={"branch_id": "87", "eb_no": "", "from_date": "2026-11-01"})
    rows = leaveProcess.leave_cancel_list(request, db, {})["data"]
    # processed for December, whose wages have not been run: the run of its entry fortnight does not count
    assert [(r["id"], r["processed_period"], r["wages_run"]) for r in rows] == [
        (1, None, False), (2, "DEC/26/02", False)]
    assert set(rows[0]) == set(leaveProcess.ROW_FIELDS)
    with patch.object(leaveProcess, "get_fortnights", return_value=[{"pay_period_id": 162}, {"pay_period_id": 1}]):
        r = leaveProcess.leave_process_list(request, db, {})
    assert [x["id"] for x in r["data"]] == [1] and r["periods"] == [{"pay_period_id": 162, "wages_run": False}]


def _take(**kw):
    fortnight = Row(name="DEC/26/01", to_date=date(2026, 12, 15))
    db = MagicMock()
    db.execute.side_effect = lambda sql, *a: MagicMock(
        **{"fetchone.return_value": fortnight if "FROM pay_period" in str(sql) else None})
    with patch.object(leaveBalance, "get_year_balances",
                      return_value=[{"leave_ledger_id": 1, "leave_year": 2025, "balance": 12}]):
        leaveBalance.take_balance(db, 9, 87, 1, 2, "2026-12-14", "2026-12-18", 0, 161, **kw)


def test_continued_leave_may_end_after_its_fortnight():
    _take(continue_leave=True)
    with pytest.raises(HTTPException, match="cannot be after 15/12/2026"):
        _take()
    with pytest.raises(HTTPException, match="Period is required"):
        leaveBalance.check_fortnight(MagicMock(), 87, None, None)


@pytest.mark.parametrize("sent, used", [({"continue_leave": True}, True), ({"continue_leave": False}, False), ({}, False)])
def test_create_and_edit_pass_continue_leave_on(sent, used):
    body = {"branch_id": 87, "eb_id": 1, "leave_type_id": 2, "leave_from_date": "2026-12-14",
            "leave_to_date": "2026-12-18", "pay_period_id": 161, **sent}
    db = MagicMock()
    db.execute.return_value.fetchone.return_value = Row(next_id=9, status=20, branch_id=87, leave_type_id=2)
    with patch.object(leaveRequest, "parse_json_body", return_value=body), \
            patch.object(leaveRequest, "is_balance_controlled", return_value=True), \
            patch.object(leaveRequest, "write_leave_days"), patch.object(leaveRequest, "take_balance") as take:
        leaveRequest.leave_request_create(None, None, db, {"user_id": 1})
        leaveRequest.leave_request_edit(9, None, None, db, {"user_id": 1})
    assert [c.kwargs["continue_leave"] for c in take.call_args_list] == [used, used]


def test_approval_leaves_the_end_of_the_fortnight_to_the_entry():
    db = MagicMock()
    db.execute.return_value.fetchone.return_value = Row(
        status=20, branch_id=87, eb_id=1, leave_type_id=2, leave_from_date=date(2026, 12, 14),
        leave_to_date=date(2026, 12, 18), non_working_days=0)
    with patch.object(leaveRequest, "is_balance_controlled", return_value=True), \
            patch.object(leaveRequest, "get_saved_fortnight", return_value={"pay_period_id": 161}), \
            patch.object(leaveRequest, "take_balance") as take, patch.object(leaveRequest, "write_leave_days"):
        leaveRequest._set_status(db, 9, 3, 1, "processed")
    assert take.call_args.kwargs == {"continue_leave": True}


def test_cancelled_leave_cannot_be_edited_or_approved():
    db = MagicMock()
    db.execute.return_value.fetchone.return_value = Row(status=6, branch_id=87, leave_type_id=2)
    with patch.object(leaveRequest, "parse_json_body", return_value={}), \
            pytest.raises(HTTPException, match="cancelled leave request cannot be edited"):
        leaveRequest.leave_request_edit(9, None, None, db, {})
    with pytest.raises(HTTPException) as ex:
        leaveRequest._set_status(db, 9, 3, 1, "processed")
    assert ex.value.status_code == 400
    db.commit.assert_not_called()


@pytest.mark.parametrize("has_column, day_off, saved", [
    (1, "SUN", [{"day_off": "SUN", "id": 9}]), (1, "", [{"day_off": None, "id": 9}]), (0, "SUN", [])])
def test_day_off_is_saved_when_the_tenant_has_the_column(has_column, day_off, saved):
    db = MagicMock()
    db.execute.return_value.scalar.return_value = has_column
    leaveRequest._save_day_off(db, 9, day_off)
    assert [c.args[1] for c in db.execute.call_args_list if "UPDATE" in str(c.args[0])] == saved


def test_day_off_has_to_be_a_day_of_the_week():
    with pytest.raises(HTTPException, match="day of the week"):
        leaveRequest._save_day_off(MagicMock(), 9, "XXX")


def test_leave_list_works_for_a_tenant_without_period_and_day_off():
    full, plain = (str(leaveRequest.get_leave_request_list_query(has, has)) for has in (True, False))
    assert "leave_ledger_allocation" in full and "lt.day_off" in full
    assert "leave_ledger_allocation" not in plain and "pp." not in plain and "lt.day_off" not in plain
