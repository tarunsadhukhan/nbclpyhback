"""
Load new Smart-Eye pay rates (PayODARate, PayOWagesRate) into worker_rate_mst of nbjcl.

    python dbqueries/migrations/migrate_worker_rates.py 2026-11-01             # dry run (default)
    python dbqueries/migrations/migrate_worker_rates.py 2026-11-01 --execute

The same legacy rows are added to the PayODARate / PayOWagesRate copies in nbjcl: wages_data_collection.sql takes
the basic from PayOWagesRate and the DA and flags from worker_rate_mst.

Loads every legacy revision effective on or after the given date. Run from the repo root; needs pymssql + pymysql.
Credentials: .env (MySQL), sqlserver.env (SQL Server).

Each worker gets one row per legacy effective date, a copy of the rate in force just before with the revised DA
and / or basic and flags. The newest row becomes the active one and the older ones stay as history, so fortnights
that ended before the revision keep their rate. Workers without a rate row in nbjcl are listed and skipped.
Re-runnable: an effective date a worker already has a row for is skipped.

Rollback: the run copies the table to bak_<stamp>_worker_rate_mst first and prints the first new worker_rate_id;
delete the rows from that id on, then set is_active back from the copy. Delete the PayODARate / PayOWagesRate rows
with EffDate >= the date given.
"""

import argparse
import collections
from datetime import date, datetime

import pymssql
import pymysql
from dotenv import dotenv_values

LEGACY_DB, TENANT, BRANCH_ID, USER_ID = "Smart_Eye_Jute_Northbrook_Live", "nbjcl", 87, 19
FIELDS = ("fbasic", "fbasic_hr", "da_all", "da_rate", "hra", "hrd", "quarter", "pf", "esi", "ptax")
BASIC = ("fbasic", "fbasic_hr", "da_all", "hra", "hrd", "quarter", "pf", "esi", "ptax")


def main() -> None:
    ap = argparse.ArgumentParser(description="Load new Smart-Eye pay rates into nbjcl")
    ap.add_argument("from_date", type=date.fromisoformat, help="first effective date, YYYY-MM-DD")
    ap.add_argument("--execute", action="store_true", help="write; default is a dry run")
    args = ap.parse_args()
    env, legacy = dotenv_values(".env"), dotenv_values("sqlserver.env")
    ms = pymssql.connect(server=legacy["host"], user=legacy["username"], password=legacy["password"],
                         database=LEGACY_DB, login_timeout=20, timeout=180).cursor()
    db = pymysql.connect(host=env["DATABASE_HOST"], user=env["DATABASE_USER"], password=env["DATABASE_PASSWORD"],
                         database=TENANT, autocommit=False)
    cur = db.cursor()

    changes = collections.defaultdict(lambda: collections.defaultdict(dict))  # ecode -> date -> fields
    ms.execute("SELECT ECode, EffDate, DA_Amt, DA_HR FROM PayODARate WHERE EffDate >= %s AND Location = 'FACTORY' "
               "ORDER BY EffDate, DocEntry", (args.from_date,))
    for code, eff, da, hours in ms.fetchall():
        assert hours == 208, f"{code}: DA hours {hours}"  # worker_rate_mst has one hours column, the basic's
        changes[code.strip()][eff]["da_rate"] = float(da)
    ms.execute("SELECT ECode, EffDate, FBasic, FBasic_HR, DA_All, HRA, HRD, Quarter, PF, ESI, PTax FROM PayOWagesRate "
               "WHERE EffDate >= %s AND Location = 'FACTORY' ORDER BY EffDate, DocEntry", (args.from_date,))
    for code, eff, fbasic, hours, *flags in ms.fetchall():
        changes[code.strip()][eff].update(zip(BASIC, (float(fbasic), float(hours), *(f.strip() or "N" for f in flags))))

    cur.execute("SELECT emp_code, eb_id FROM hrms_ed_official_details WHERE branch_id = %s AND emp_code IS NOT NULL", (BRANCH_ID,))
    emp = {c.strip(): e for c, e in cur.fetchall()}
    cur.execute(f"SELECT eb_id, effective_date, {', '.join(FIELDS)} FROM worker_rate_mst "
                "ORDER BY eb_id, effective_date, is_active, worker_rate_id")
    rates = collections.defaultdict(list)  # oldest first; the last row of a date is the one in force
    for r in cur.fetchall():
        rates[r[0]].append((r[1], dict(zip(FIELDS, r[2:]))))

    rows, skipped, moves, special = [], collections.defaultdict(list), collections.Counter(), []
    for code in sorted(changes):
        eb = emp.get(code)
        if eb not in rates:
            skipped["no rate row in nbjcl"].append(code)
            continue
        for eff in sorted(changes[code]):
            if any(d == eff for d, _ in rates[eb]):
                skipped["already loaded"].append(code)
                continue
            if rates[eb][-1][0] > eff:
                skipped["nbjcl has a later rate"].append(code)
                continue
            before = rates[eb][-1][1]
            after = {**before, **changes[code][eff]}
            rates[eb].append((eff, after))
            rows.append((eb, eff, *(after[f] for f in FIELDS)))
            if "fbasic" in changes[code][eff]:
                special.append((code, str(eff), {f: (before[f], after[f]) for f in FIELDS if before[f] != after[f]}))
            else:
                moves[(str(eff), round(after["da_rate"] - (before["da_rate"] or 0), 2))] += 1

    print(f"{len(rows)} rate rows for {len({r[0] for r in rows})} workers")
    for (eff, diff), n in sorted(moves.items(), key=lambda x: (x[0][0], -x[1])):
        print(f"  DA {eff}: {diff:+.2f} for {n} workers")
    for s in special:
        print("  basic / flags:", *s)
    for why, codes in skipped.items():
        print(f"  skipped, {why}: {len(codes)} {codes[:20]}")

    copies = {}
    for table in ("PayODARate", "PayOWagesRate"):
        cur.execute(f"SHOW COLUMNS FROM {table}")
        cols = [c[0] for c in cur.fetchall() if c[0] not in ("eb_id", "branch_id", "UserID")]
        cur.execute(f"SELECT eb_id, EffDate, DocEntry FROM {table} WHERE EffDate >= %s", (args.from_date,))
        have = {(e, d, int(n)) for e, d, n in cur.fetchall()}
        ms.execute(f"SELECT ECode, {', '.join(cols)} FROM {table} WHERE EffDate >= %s AND Location = 'FACTORY' "
                   "ORDER BY EffDate, DocEntry, ECode", (args.from_date,))
        new = [(emp[c.strip()], BRANCH_ID, USER_ID, *v) for c, *v in ms.fetchall() if c.strip() in emp]
        at, doc = 3 + cols.index("EffDate"), 3 + cols.index("DocEntry")
        copies[table] = (cols, [v for v in new if (v[0], v[at], int(v[doc])) not in have])
        print(f"{table} copy: {len(copies[table][1])} rows to add")
    rows_copied = sum(len(v) for _, v in copies.values())
    if not args.execute or not (rows or rows_copied):
        print("nothing changed" if args.execute else "DRY RUN - nothing changed")
        return

    backup = f"bak_{datetime.now():%Y%m%d_%H%M%S}_worker_rate_mst"
    cur.execute(f"CREATE TABLE {backup} AS SELECT * FROM worker_rate_mst")
    cur.execute("SELECT MAX(worker_rate_id) FROM worker_rate_mst")
    last = cur.fetchone()[0]
    if rows:
        cur.executemany(f"INSERT INTO worker_rate_mst (eb_id, effective_date, {', '.join(FIELDS)}, is_active) "
                        f"VALUES ({', '.join(['%s'] * (len(FIELDS) + 2))}, 0)", rows)
        ids = sorted({r[0] for r in rows})
        cur.execute("UPDATE worker_rate_mst SET is_active = 0 WHERE eb_id IN %s AND is_active = 1", (ids,))
        cur.execute("UPDATE worker_rate_mst w JOIN (SELECT eb_id, MAX(worker_rate_id) id FROM worker_rate_mst "
                    "WHERE worker_rate_id > %s GROUP BY eb_id) n ON n.id = w.worker_rate_id SET w.is_active = 1", (last,))
    for table, (cols, new) in copies.items():
        if new:
            cur.executemany(f"INSERT INTO {table} (eb_id, branch_id, UserID, {', '.join(f'`{c}`' for c in cols)}) "
                            f"VALUES ({', '.join(['%s'] * (len(cols) + 3))})", new)
    cur.execute("SELECT COUNT(*), COUNT(DISTINCT eb_id) FROM worker_rate_mst WHERE is_active = 1")
    active, workers = cur.fetchone()
    cur.execute(f"SELECT COUNT(*) FROM {backup} WHERE is_active = 1")
    assert active == workers == cur.fetchone()[0], f"{active} active rows for {workers} workers"
    db.commit()
    print(f"COMMITTED {len(rows)} rate rows and {rows_copied} copied rows, worker_rate_id > {last}; backup {backup}")


if __name__ == "__main__":
    main()
