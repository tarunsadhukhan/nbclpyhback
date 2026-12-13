"""
Copy beaming production from the legacy Smart-Eye SQL Server into nbjcl.beaming_production, line by line.

    python dbqueries/migrations/migrate_beaming_production.py 2026-09-01 --to 2026-11-30             # dry run (default)
    python dbqueries/migrations/migrate_beaming_production.py 2026-09-01 --to 2026-11-30 --execute

--to is the last fortnight end date to load, inclusive; without it everything up to the latest is loaded.

Run from the repo root; needs pymssql + pymysql. Credentials: .env (MySQL), sqlserver.env (SQL Server).

Header PayOProdBmg (fortnight, shift, machine, hours) + lines PayProdBmg1 (quality, production, rate)
-> one tenant row per line. Quality is matched by code in the BEAMING quality master.
Machine / lost hours belong to the document and the wages SQL SUMs them per machine + shift, so they go on
the first line only; the other lines carry 0.

An earlier load stored one summary row per document (header total under quality 0041). Where such a row is
still unedited it is soft-deleted (active = 0) and replaced by the lines. Any other fortnight + shift +
machine that already has rows is left alone, so the script is re-runnable.
Rollback: set active = 0 on the '...-L<n>' client_uuid rows and active = 1 on the summary ids printed by the run.
"""

import argparse
import collections
import sys
from datetime import date

import pymssql
import pymysql
from dotenv import dotenv_values

LEGACY_DB, TENANT, BRANCH_ID = "Smart_Eye_Jute_Northbrook_Live", "nbjcl", 87
SUMMARY_QUALITY_CODE = "0041"


def main() -> None:
    ap = argparse.ArgumentParser(description="Load legacy beaming production into nbjcl")
    ap.add_argument("from_date", type=date.fromisoformat, help="first fortnight end date, YYYY-MM-DD")
    ap.add_argument("--to", type=date.fromisoformat, default=date.max, help="last fortnight end date, inclusive")
    ap.add_argument("--execute", action="store_true", help="write; default is a dry run")
    args = ap.parse_args()
    from_date, to_date, execute = args.from_date, args.to, args.execute
    if to_date < from_date:
        ap.error("--to is before the start date")
    print(f"range {from_date} .. {'latest' if to_date == date.max else to_date}")
    env, legacy = dotenv_values(".env"), dotenv_values("sqlserver.env")
    ms = pymssql.connect(server=legacy["host"], user=legacy["username"], password=legacy["password"],
                         database=LEGACY_DB, login_timeout=20, timeout=90).cursor()
    my = pymysql.connect(host=env["DATABASE_HOST"], user=env["DATABASE_USER"], password=env["DATABASE_PASSWORD"],
                         database=TENANT, autocommit=False)
    cur = my.cursor()

    dept = "JOIN dept_mst d ON d.dept_id = t.dept_id WHERE t.active = 1 AND d.branch_id = %s AND d.dept_desc = 'BEAMING'"
    cur.execute(f"SELECT t.mech_code, t.machine_id FROM machine_mst t {dept}", (BRANCH_ID,))
    machines = {code.strip(): mid for code, mid in cur.fetchall()}
    cur.execute(f"SELECT t.quality_code, t.quality_id FROM tbl_nbcl_wages_quality_mst t {dept}", (BRANCH_ID,))
    qualities = {code.strip(): qid for code, qid in cur.fetchall()}
    cur.execute("SELECT prod_date, shift, machine_id, beaming_prod_id, quality_id, prod_qty, wk_hrs, lost_hrs, active "
                "FROM beaming_production WHERE branch_id = %s AND prod_date BETWEEN %s AND %s", (BRANCH_ID, from_date, to_date))
    existing = collections.defaultdict(list)
    for r in cur.fetchall():
        existing[r[:3]].append(r[3:])

    ms.execute("SELECT h.FNEDate, h.WShift, h.MachCode, h.DocEntry, h.ProdWT, h.Mach_HR, h.Lost_HR, "
               "d.QCode, d.Prod, d.Rate FROM PayOProdBmg h JOIN PayProdBmg1 d ON d.CompCode = h.CompCode "
               "AND d.Location = h.Location AND d.UnitCode = h.UnitCode AND d.DocEntry = h.DocEntry "
               "WHERE h.FNEDate BETWEEN %s AND %s ORDER BY h.FNEDate, h.DocEntry, d.LineID", (from_date, to_date))
    docs = collections.defaultdict(list)
    for r in ms.fetchall():
        docs[r[:7]].append(r[7:])

    rows, retire, kept = [], [], 0
    for (fne, shift, mach, doc, wt, mach_hr, lost_hr), lines in docs.items():
        shift, mach = shift.strip(), mach.strip()
        unknown = [q for q, _, _ in lines if q.strip() not in qualities]
        if mach not in machines or unknown:
            sys.exit(f"Document {doc}: machine {mach} or quality {unknown} is not in the masters - nothing loaded.")
        if sum(p for _, p, _ in lines) != wt:
            sys.exit(f"Document {doc}: lines do not add up to the header quantity - nothing loaded.")

        have = existing.get((fne, shift, machines[mach]), [])
        active = [h for h in have if h[5]]
        if have:
            summary = (len(active) == 1 and active[0][1] == qualities[SUMMARY_QUALITY_CODE]
                       and active[0][2:5] == (float(wt), float(mach_hr), float(lost_hr)))
            if not summary:
                kept += 1
                continue
            retire.append(active[0][0])
        for n, (qcode, prod, rate) in enumerate(lines, 1):
            rows.append((BRANCH_ID, fne, shift, machines[mach], qualities[qcode.strip()], float(prod), float(rate),
                         float(mach_hr) if n == 1 else 0, float(lost_hr) if n == 1 else 0, 1,
                         f"PAYOBMG-{fne:%Y%m%d}-{shift}-{mach}-{int(doc)}-L{n}"))

    print(f"documents: {len(docs)}; left alone: {kept}; summary rows to replace: {len(retire)}; lines to insert: {len(rows)}")
    print("summary ids:", retire)
    if not execute:
        print("DRY RUN - nothing changed. Re-run with --execute.")
        return
    try:
        if retire:
            cur.executemany("UPDATE beaming_production SET active = 0 WHERE beaming_prod_id = %s", [(i,) for i in retire])
        if rows:
            cur.executemany(
                "INSERT INTO beaming_production (branch_id, prod_date, shift, machine_id, quality_id, prod_qty, rate, "
                "wk_hrs, lost_hrs, active, client_uuid) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)", rows)
        my.commit()
    except Exception:
        my.rollback()
        raise
    print(f"COMMITTED: {len(retire)} summary rows replaced, {len(rows)} lines inserted")


if __name__ == "__main__":
    main()
