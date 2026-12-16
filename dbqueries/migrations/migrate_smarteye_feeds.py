"""
Bring nbjcl up to date with the legacy Smart-Eye SQL Server: attendance, leave, adjustments, production.

    python dbqueries/migrations/migrate_smarteye_feeds.py 2026-09-01 --to 2026-11-30             # dry run (default)
    python dbqueries/migrations/migrate_smarteye_feeds.py 2026-09-01 --to 2026-11-30 --execute

--to is the last date to load, inclusive; without it everything up to the latest legacy entry is loaded.
Attendance goes by work date, adjustments and production by fortnight end date. A leave document is loaded
whole when its pay period or any of its days falls in the range.

Run from the repo root; needs pymssql + pymysql. Credentials: .env (MySQL), sqlserver.env (SQL Server).
Only inserts what nbjcl lacks; existing rows are never changed, so it is re-runnable. Each feed is its own
transaction. Beaming has its own script: migrate_beaming_production.py.

attendance  Atten (DUTY, shifts A/B/C) -> daily_attendance + daily_ebmc_attendance. Key employee + date + shift.
            working_hours = Work_HR + GatePass_HR, idle_hours = GatePass_HR. Designation by occu_code.
            Held back when the employee has, that day, a tenant shift the legacy does not have (shift corrected on
            one side only: loading it would pay the day twice).
leave       PayJOLeave -> leave_transactions + leave_tran_details. STL -> PAID LEAVE, ESI -> SICK LEAVE, approved.
            The worker's eligible holidays inside an STL document are not leave days. Key: DocEntry in remarks.
adjustments PayM_AdjHR / AdjPF / AdjNPF. Held back when the tenant already has that document (fortnight, dept,
            shift) with other lines, or the same employee and figure in that fortnight under another department.
production  PayOProdWvg / PayOProd / PayOProdPress / PayOProdSwg, whole fortnights the tenant has no rows for.

Rollback: attendance - daily_attendance.client_uuid LIKE 'SE-ATTEN-%' (delete its daily_ebmc_attendance first);
leave - remarks LIKE 'Smart-Eye doc %'; weaving / winding / press - client_uuid PAYOWVG- / PAYOPROD- / PAYOPRS-
of the fortnight; adjustments, payoprodpress, payoprodswg - the fortnight and lines printed by the run.
"""

import argparse
import collections
import sys
from datetime import date, timedelta

import pymssql
import pymysql
from dotenv import dotenv_values

LEGACY_DB, TENANT, BRANCH_ID, COMPANY_ID, USER_ID = "Smart_Eye_Jute_Northbrook_Live", "nbjcl", 87, 106, 19
SPELL = {"A": 109, "B": 110, "C": 108}
WINDING = {("0002", 9.5): (1, 2), ("0005", 18.0): (2, 7)}  # (QCode, grist) -> (wdg_q_id, winding_incentive_id)
LEAVE_TYPE = {"STL Leave": "L", "ESI Leave": "S", "AUTH Leave": "A"}
strip = lambda v: v.strip() if isinstance(v, str) else v  # noqa: E731


def main() -> None:
    ap = argparse.ArgumentParser(description="Load missing Smart-Eye rows into nbjcl")
    ap.add_argument("from_date", type=date.fromisoformat, help="first date, YYYY-MM-DD")
    ap.add_argument("--to", type=date.fromisoformat, default=date.max, help="last date, inclusive")
    ap.add_argument("--execute", action="store_true", help="write; default is a dry run")
    args = ap.parse_args()
    from_date, to_date, execute = args.from_date, args.to, args.execute
    if to_date < from_date:
        ap.error("--to is before the start date")
    print(f"range {from_date} .. {'latest' if to_date == date.max else to_date}")
    env, legacy = dotenv_values(".env"), dotenv_values("sqlserver.env")
    ms = pymssql.connect(server=legacy["host"], user=legacy["username"], password=legacy["password"],
                         database=LEGACY_DB, login_timeout=20, timeout=180).cursor()
    db = pymysql.connect(host=env["DATABASE_HOST"], user=env["DATABASE_USER"], password=env["DATABASE_PASSWORD"],
                         database=TENANT, autocommit=False)
    cur = db.cursor()

    def old(sql, *args):
        ms.execute(sql, args or None)
        return [tuple(strip(v) for v in r) for r in ms.fetchall()]

    def new(sql, *args):
        cur.execute(sql, args or None)
        return cur.fetchall()

    def insert(table, cols, rows):
        """Placeholders only, so pymysql batches the rows."""
        if rows:
            cur.executemany(f"INSERT INTO {table} ({cols}) VALUES ({','.join(['%s'] * len(rows[0]))})", rows)

    def commit(feed, counts):
        if execute:
            db.commit()
        print(f"{'COMMITTED' if execute else 'would insert'} {feed}: {counts}")

    emp = {c.strip(): e for c, e in new("SELECT emp_code, eb_id FROM hrms_ed_official_details "
                                        "WHERE branch_id = %s AND emp_code IS NOT NULL", BRANCH_ID)}
    subdept = dict(new("SELECT d.dept_code, s.sub_dept_id FROM sub_dept_mst s JOIN dept_mst d ON d.dept_id = s.dept_id "
                       "WHERE d.branch_id = %s", BRANCH_ID))
    desig = {c.strip(): i for c, i in new("SELECT occu_code, designation_id FROM designation_mst "
                                          "WHERE branch_id = %s AND active = 1 AND occu_code IS NOT NULL", BRANCH_ID)}
    mach = {c.strip(): i for c, i in new("SELECT mech_code, machine_id FROM machine_mst WHERE active = 1")}
    qual = {(c.strip(), d): i for c, d, i in new(
        "SELECT q.quality_code, d.dept_code, q.quality_id FROM tbl_nbcl_wages_quality_mst q "
        "JOIN dept_mst d ON d.dept_id = q.dept_id WHERE q.active = 1 AND d.branch_id = %s", BRANCH_ID)}

    # ── attendance ─────────────────────────────────────────────────────
    tenant = collections.defaultdict(set)
    for e, d, s in new("SELECT eb_id, attendance_date, spell_id FROM daily_attendance "
                       "WHERE branch_id = %s AND attendance_date BETWEEN %s AND %s", BRANCH_ID, from_date, to_date):
        tenant[(e, d)].add(s)
    atten = old("SELECT ID, emp_code, dept_code, ocp_code, mch1_code, mch2_code, work_type, WDate, WTime, WShift, "
                "Shift_HR, GatePass_HR, Work_HR FROM Atten WHERE WDate BETWEEN %s AND %s ORDER BY ID", from_date, to_date)
    worked = collections.defaultdict(set)
    for r in atten:
        worked[(emp.get(r[1]), r[7])].add(SPELL.get(r[9]))
    rows, machines, skipped, held = [], {}, collections.Counter(), []
    for lid, e, dpt, ocp, m1, m2, wt, wdate, wtime, shift, shr, gp, whr in atten:
        if wt.upper() != "DUTY":
            skipped[f"work type {wt}"] += 1
        elif shift not in SPELL:
            skipped[f"shift {shift}"] += 1
        elif e not in emp or dpt not in subdept or ocp not in desig:
            skipped[f"unmapped employee {e} / dept {dpt} / occupation {ocp}"] += 1
        elif SPELL[shift] in tenant[(emp[e], wdate)]:
            skipped["already in nbjcl"] += 1
        elif tenant[(emp[e], wdate)] - worked[(emp[e], wdate)]:
            held.append((e, str(wdate), shift))
        else:
            key = f"SE-ATTEN-{lid}"
            rows.append((emp[e], wdate, "M", "R", "P", 1, BRANCH_ID, SPELL[shift], shr, subdept[dpt], desig[ocp], "3",
                         whr + gp, gp, f"{wdate} {wtime or '00:00:00'}", key))
            machines[key] = {mach[m] for m in (m1, m2) if m in mach}
    print("attendance skipped:", dict(skipped), "| held back:", held)
    print("  by month:", dict(collections.Counter(f"{r[1]:%Y-%m}" for r in rows)), "net hours", sum(r[12] - r[13] for r in rows))
    links = sum(map(len, machines.values()))
    if execute:
        insert("daily_attendance", "eb_id, attendance_date, attendance_source, attendance_type, attendance_mark, is_active, "
               "branch_id, spell_id, spell_hours, worked_department_id, worked_designation_id, status_id, working_hours, "
               "idle_hours, entry_time, client_uuid", rows)
        mc = [(i, e, m, b, s, d, g, 1) for i, e, b, s, d, g, u in new(
            "SELECT daily_atten_id, eb_id, branch_id, spell_id, attendance_date, worked_designation_id, client_uuid "
            "FROM daily_attendance WHERE branch_id = %s AND attendance_date BETWEEN %s AND %s AND client_uuid LIKE 'SE-ATTEN-%%'",
            BRANCH_ID, from_date, to_date) for m in machines.get(u, ())]
        assert len(mc) == links, f"machine links {len(mc)} / {links}"
        insert("daily_ebmc_attendance",
               "daily_atten_id, eb_id, mc_id, branch_id, spell_id, attendace_date, designation_id, is_active", mc)
    commit("attendance", {"daily_attendance": len(rows), "daily_ebmc_attendance": links})

    # ── leave ──────────────────────────────────────────────────────────
    types = dict(new("SELECT leave_type_code, leave_type_id FROM hrms_leave_types_mst WHERE company_id = %s", COMPANY_ID))
    have = {r[0].split(" ")[2] for r in new("SELECT remarks FROM leave_transactions WHERE branch_id = %s "
                                           "AND remarks LIKE 'Smart-Eye doc %%'", BRANCH_ID)}
    docs = old("SELECT DocEntry, LeaveType, DocNum, ECode, FromDate, ToDate, LeaveDays, RestDays, Holidays, PName, Reason "
               "FROM PayJOLeave WHERE DocStatus = 'OPEN' AND DocMode = 'APPROVED' AND Location = 'FACTORY' "
               "AND (FNEDate BETWEEN %s AND %s OR (ToDate >= %s AND FromDate <= %s)) ORDER BY DocEntry",
               from_date, to_date, from_date, to_date)
    holidays = collections.defaultdict(set)
    if docs:
        for e, d in old("SELECT ECode, HolidayDate FROM PayWHoliday WHERE Eligible = 'Y' AND HolidayDate >= %s",
                        min(r[4] for r in docs)):
            holidays[e].add(d)
    # ids are not AUTO_INCREMENT; the app also takes MAX + 1
    next_tran = new("SELECT COALESCE(MAX(leave_transaction_id), 0) + 1 FROM leave_transactions")[0][0]
    next_dtl = new("SELECT COALESCE(MAX(lvd_tran_id), 0) + 1 FROM leave_tran_details")[0][0]
    heads, days, summary = [], [], collections.Counter()
    for doc, ltype, num, e, d0, d1, ldays, rest, hol, pname, reason in docs:
        if str(int(doc)) in have:
            summary["already in nbjcl"] += 1
            continue
        dates = [d0 + timedelta(i) for i in range((d1 - d0).days + 1)]
        if hol:
            dates = [d for d in dates if d not in holidays[e]]
        if e not in emp or rest or len(dates) != ldays:
            sys.exit(f"Leave document {doc}: employee {e} unknown or {len(dates)} dates for {ldays} days - stopped.")
        heads.append((next_tran, BRANCH_ID, emp[e], types[LEAVE_TYPE[ltype]], d0, d1, int(hol), reason or ltype,
                      f"Smart-Eye doc {int(doc)} {ltype} {num}, period {pname}", "3", USER_ID))
        days += [(next_dtl + i, d, next_tran, BRANCH_ID, 1) for i, d in enumerate(dates)]
        next_tran, next_dtl = next_tran + 1, next_dtl + len(dates)
        summary[ltype] += 1
    print("leave documents:", dict(summary))
    if execute:
        insert("leave_transactions", "leave_transaction_id, branch_id, eb_id, leave_type_id, leave_from_date, leave_to_date, "
               "non_working_days, leave_purpose, remarks, status, updated_by", heads)
        insert("leave_tran_details", "lvd_tran_id, leave_date, ltran_id, company_id, is_active", days)
    commit("leave", {"leave_transactions": len(heads), "leave_tran_details": len(days)})

    # ── adjustments ────────────────────────────────────────────────────
    period = dict(new("SELECT TO_DATE, ID FROM pay_period WHERE branch_id = %s AND code LIKE 'P%%'", BRANCH_ID))
    counts = {}
    for table, fig in (("PayM_AdjHR", "Adj_HR"), ("PayM_AdjPF", "Adj_Amt"), ("PayM_AdjNPF", "Adj_Amt")):
        hr = table == "PayM_AdjHR"
        mine = collections.defaultdict(set)
        for f, d, s, e, v in new(f"SELECT FNEDate, DeptCode, WShift, eb_id, {fig} FROM {table} "
                                 "WHERE branch_id = %s AND FNEDate BETWEEN %s AND %s", BRANCH_ID, from_date, to_date):
            mine[(f, d, s)].add((e, v))
        same = {(f, e, v) for (f, _, _), lines in mine.items() for e, v in lines}
        extra = "ShiftHR, Adj_HR, Adj_Day, Adj_BSAmt, Adj_DAAmt" if hr else "UnitCode, Adj_HR, Adj_Amt"
        rows = []
        for r in old(f"SELECT FNEDate, DeptCode, WShift, ECode, {fig}, CompCode, Location, DeptName, LineID, EName, EffDate, "
                     f"CreateDate, UpdatedDate, PCName, UserID, {extra} FROM {table} WHERE FNEDate BETWEEN %s AND %s "
                     "ORDER BY FNEDate, DeptCode, WShift, LineID", from_date, to_date):
            f, d, s, e, v = r[:5]
            if (emp.get(e), v) in mine.get((f, d, s), ()):
                continue
            if e not in emp or (f, d, s) in mine or (f, emp[e], v) in same:
                print(f"  {table} held back: {f} dept {d} shift {s} employee {e} {v}")
                continue
            print(f"  {table} insert: {f} dept {d} shift {s} employee {e} {v}")
            rows.append((emp[e], BRANCH_ID, f, d, s, *r[5:14], USER_ID if hr else r[14], *r[15:],
                         period[f] if hr else e))
        if execute:
            insert(table, "eb_id, branch_id, FNEDate, DeptCode, WShift, CompCode, Location, DeptName, LineID, EName, EffDate, "
                   f"CreateDate, UpdatedDate, PCName, UserID, {extra}, {'period_id' if hr else 'ECode'}", rows)
        counts[table] = len(rows)
    commit("adjustments", counts)

    # ── production ─────────────────────────────────────────────────────
    def missing(table, col):
        """Legacy fortnights the tenant table has no row for (deleted rows count as present)."""
        done = {r[0] for r in new(f"SELECT DISTINCT {col} FROM {table} WHERE branch_id = %s AND {col} >= %s", BRANCH_ID, from_date)}
        return lambda rows, at=0: [r for r in rows if r[at] not in done]

    plans = {}
    plans["weaving_production"] = (
        "branch_id, prod_date, shift, eb_id, machine_id, machine_id2, line_no, quality_id, wk_hrs, prod_qty, rate, active, client_uuid",
        [(BRANCH_ID, f, s, emp[e], mach[m1], mach.get(m2), int(ln), qual[(q, "30")], hr, kg, rate, 1,
          f"PAYOWVG-{f:%Y%m%d}-{s}-{loom}-{int(lid)}")
         for f, s, e, m1, m2, ln, q, hr, kg, rate, loom, lid in missing("weaving_production", "prod_date")(old(
             "SELECT FNEDate, WShift, ECode, MCH1, MCH2, Line_No, QCode, Prod_HR, Prod_KG, Rate, LoomType, LineID "
             "FROM PayOProdWvg WHERE FNEDate BETWEEN %s AND %s ORDER BY FNEDate, WShift, LineID", from_date, to_date))])
    plans["winding_production"] = (
        "branch_id, prod_date, shift, eb_id, wdg_q_id, winding_incentive_id, grist, prod_hrs, prod_kg, unit, rate, active, client_uuid",
        [(BRANCH_ID, f, s, emp[e], *WINDING[(q, float(g))], g, hr, kg, "KG", rate, 1, f"PAYOPROD-{f:%Y%m%d}-{s}-{int(lid)}")
         for f, s, e, q, g, hr, kg, rate, lid in missing("winding_production", "prod_date")(old(
             "SELECT FNEDate, WShift, ECode, QCode, Grist, Prod_HR, Prod_KG, Inc_Rate, LineID "
             "FROM PayOProd WHERE FNEDate BETWEEN %s AND %s ORDER BY FNEDate, WShift, LineID", from_date, to_date))])
    press_cols = ("FNEDate, LineID, WShift, DeptCode, DeptName, MachCode, QCode, QName, Prod_HR, Prod_DivHR, Prod_LHR, Prod_KG, "
                  "Rate, Amount, Rate1, Rate2, Rate3, Rate4, CreateDate, UpdatedDate, PCName, CompCode, Location")
    press = old(f"SELECT {press_cols} FROM PayOProdPress WHERE FNEDate BETWEEN %s AND %s "
                "ORDER BY FNEDate, WShift, MachCode", from_date, to_date)
    plans["press_production"] = (
        "branch_id, prod_date, shift, machine_id, quality_id, prod_qty, rate, wk_hrs, div_hrs, lost_hrs, active, client_uuid",
        [(BRANCH_ID, r[0], r[2], mach[r[5]], qual[(r[6], "12")], r[11], r[12], r[8], r[9], r[10], 1,
          f"PAYOPRS-{r[0]:%Y%m%d}-{r[2]}-{r[5]}") for r in missing("press_production", "prod_date")(press)])
    plans["payoprodpress"] = (f"{press_cols}, branch_id, UserID",
                              [(*r, BRANCH_ID, USER_ID) for r in missing("payoprodpress", "FNEDate")(press)])
    swg_cols = ("FNEDate, LineID, WShift, DeptCode, DeptName, OccpCode, OccpName, EName, MachCode, QCode, QName, Prod_HR, Prod_KG, "
                "Rate, Amount, CreateDate, UpdatedDate, PCName, CompCode, Location")
    plans["payoprodswg"] = (f"{swg_cols}, eb_id, branch_id, UserID", [
        (*r[:-1], emp[r[-1]], BRANCH_ID, USER_ID) for r in missing("payoprodswg", "FNEDate")(old(
            f"SELECT {swg_cols}, ECode FROM PayOProdSwg WHERE FNEDate BETWEEN %s AND %s ORDER BY FNEDate, LineID", from_date, to_date))])
    for table, (cols, rows) in plans.items():
        at = 1 if cols.startswith("branch_id") else 0
        print(f"  {table}:", dict(collections.Counter(str(r[at]) for r in rows)))
        if execute:
            insert(table, cols, rows)
    commit("production", {t: len(r) for t, (_, r) in plans.items()})
    if not execute:
        print("DRY RUN - nothing changed. Re-run with --execute.")


if __name__ == "__main__":
    main()
