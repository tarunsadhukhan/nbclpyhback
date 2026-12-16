"""
Load the legacy paid leave (STL) balances of Smart-Eye into nbjcl.

    python dbqueries/migrations/migrate_leave_balance.py             # dry run (default)
    python dbqueries/migrations/migrate_leave_balance.py --execute

Run from the repo root; needs pymssql + pymysql. Credentials: .env (MySQL), sqlserver.env (SQL Server).

PayJLeaveOP (less PayJLeaveLapse) -> leave_ledger_tran, one row per employee and leave year.
PayJLeave1 of OPEN documents       -> leave_ledger_allocation, linked to the leave loaded by
                                      migrate_smarteye_feeds.py through "Smart-Eye doc <DocEntry>" in remarks.

Re-runnable: openings are updated in place and legacy allocations are replaced; leaves entered in nbjcl keep
theirs. Run it after every migrate_smarteye_feeds.py run. Nothing is committed unless every employee's balance
equals the legacy Func_GetSTLBalance rule (less what nbjcl leaves have taken).
Rollback: see create_leave_ledger_allocation.sql.
"""

import argparse
import collections
import sys
from datetime import date
from pathlib import Path

import pymssql
import pymysql
from dotenv import dotenv_values

LEGACY_DB, TENANT, BRANCH_ID, COMPANY_ID = "Smart_Eye_Jute_Northbrook_Live", "nbjcl", 87, 106
DDL = Path(__file__).with_name("create_leave_ledger_allocation.sql")


def main() -> None:
    ap = argparse.ArgumentParser(description="Load legacy STL balances into nbjcl")
    ap.add_argument("--execute", action="store_true", help="write; default is a dry run")
    execute = ap.parse_args().execute
    env, legacy = dotenv_values(".env"), dotenv_values("sqlserver.env")
    ms = pymssql.connect(server=legacy["host"], user=legacy["username"], password=legacy["password"],
                         database=LEGACY_DB, login_timeout=20, timeout=180).cursor()
    db = pymysql.connect(host=env["DATABASE_HOST"], user=env["DATABASE_USER"], password=env["DATABASE_PASSWORD"],
                         database=TENANT, autocommit=False)
    cur = db.cursor()

    def old(sql):
        ms.execute(sql)
        return [tuple(v.strip() if isinstance(v, str) else v for v in r) for r in ms.fetchall()]

    def new(sql, *args):
        cur.execute(sql, args or None)
        return cur.fetchall()

    openings = old("SELECT o.OrgECode, o.STLYear, o.STLDays - ISNULL((SELECT SUM(l.STLDaysLapse) FROM PayJLeaveLapse l "
                   "WHERE l.OrgECode = o.OrgECode AND l.STLYear = o.STLYear), 0) "
                   "FROM PayJLeaveOP o WHERE o.LeaveType = 'STL' AND o.OrgECode <> ''")
    years = {(e, y) for e, y, _ in openings}
    # Documents of years without an opening (2017-2019) never count in the legacy balance.
    taken = [r for r in old("SELECT a.OrgECode, a.STLYear, a.DocEntry, a.STLDaysBal, a.STLDaysTaken, h.PCode FROM PayJLeave1 a "
                            "JOIN PayJOLeave h ON h.DocEntry = a.DocEntry AND h.ECode = a.ECode "
                            "WHERE h.DocStatus = 'OPEN' ORDER BY a.DocEntry, a.STLYear") if r[:2] in years]
    legacy_balance = collections.Counter()
    for e, y, days in openings:
        legacy_balance[(e, y)] += int(days)
    for e, y, _, _, days, _ in taken:
        legacy_balance[(e, y)] -= int(days)

    emp = {c.strip(): i for c, i in new("SELECT emp_code, eb_id FROM hrms_ed_official_details "
                                        "WHERE branch_id = %s AND emp_code IS NOT NULL", BRANCH_ID)}
    unknown = sorted({e for e, _ in years if e not in emp})
    lost = {k: legacy_balance[k] for k in legacy_balance if k[0] in unknown and legacy_balance[k]}
    print(f"legacy: {len(openings)} openings, {len(taken)} documents taken; not in nbjcl: {unknown}, balances left out: {lost}")
    openings = [r for r in openings if r[0] in emp]
    taken = [r for r in taken if r[0] in emp]
    by_year = collections.Counter()
    for (_, y), days in legacy_balance.items():
        by_year[y] += days
    print("balance by leave year:", dict(sorted(by_year.items())))
    if not execute:
        print(f"would load {len(openings)} openings and {len(taken)} allocations")
        return

    for stmt in "\n".join(x for x in DDL.read_text().splitlines() if not x.startswith("--")).split(";"):
        if stmt.strip():
            try:
                cur.execute(stmt)
            except pymysql.err.OperationalError as ex:
                if ex.args[0] not in (1060, 1061):  # the column / key is already there
                    raise

    leave_type = new("SELECT leave_type_id FROM hrms_leave_types_mst WHERE company_id = %s AND leave_type_code = 'L' "
                     "AND payable = 'Y' AND is_active = 1", COMPANY_ID)[0][0]
    cur.executemany("INSERT INTO leave_ledger_tran (eb_id, leave_type_id, entitled_from_date, entitled_to_date, "
                    "no_of_leaves_entitled) VALUES (%s, %s, %s, %s, %s) AS n "
                    "ON DUPLICATE KEY UPDATE no_of_leaves_entitled = n.no_of_leaves_entitled",
                    [(emp[e], leave_type, date(int(y), 1, 1), date(int(y), 12, 31), int(d)) for e, y, d in openings])
    ledger = {(eb, d.year): i for i, eb, d in new("SELECT leave_ledger_id, eb_id, entitled_from_date FROM leave_ledger_tran "
                                                 "WHERE leave_type_id = %s", leave_type)}
    docs = {int(r.split(" ")[2]): i for i, r in new("SELECT leave_transaction_id, remarks FROM leave_transactions "
                                                  "WHERE branch_id = %s AND remarks LIKE 'Smart-Eye doc %%'", BRANCH_ID)}
    period = dict(new("SELECT code, ID FROM pay_period WHERE branch_id = %s AND code LIKE 'P%%'", BRANCH_ID))
    cur.execute("DELETE FROM leave_ledger_allocation WHERE legacy_doc_entry IS NOT NULL")
    cur.executemany("INSERT INTO leave_ledger_allocation (leave_ledger_id, leave_transaction_id, days_balance, days_taken, "
                    "legacy_doc_entry, pay_period_id) VALUES (%s, %s, %s, %s, %s, %s)",
                    [(ledger[(emp[e], int(y))], docs.get(int(doc)), int(bal), int(days), int(doc),
                      period.get(p)) for e, y, doc, bal, days, p in taken])

    mine = {(eb, y): int(b) for eb, y, b in new(
        "SELECT l.eb_id, YEAR(l.entitled_from_date), l.no_of_leaves_entitled - COALESCE((SELECT SUM(a.days_taken) "
        "FROM leave_ledger_allocation a WHERE a.leave_ledger_id = l.leave_ledger_id AND a.legacy_doc_entry IS NOT NULL), 0) "
        "FROM leave_ledger_tran l WHERE l.leave_type_id = %s", leave_type)}
    wrong = [(e, y, mine.get((emp[e], int(y))), legacy_balance[(e, y)]) for e, y, _ in openings
             if mine.get((emp[e], int(y))) != legacy_balance[(e, y)]]
    if wrong:
        db.rollback()
        sys.exit(f"{len(wrong)} balances differ from the legacy, nothing written: {wrong[:10]}")
    db.commit()
    print(f"COMMITTED {len(openings)} openings, {len(taken)} allocations "
          f"({sum(int(r[2]) in docs for r in taken)} linked to a leave); every balance equals the legacy")


if __name__ == "__main__":
    main()
