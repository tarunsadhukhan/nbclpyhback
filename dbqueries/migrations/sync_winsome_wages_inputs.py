"""
Bring the winsome wages inputs up to date with the legacy Smart-Eye Winsome SQL Server for a date range, so the
Winsome Wages process (winsome_wages_process.sql) sees what legacy saw.

    python dbqueries/migrations/sync_winsome_wages_inputs.py 2026-09-01 2026-11-30            # dry run (default)
    python dbqueries/migrations/sync_winsome_wages_inputs.py 2026-09-01 2026-11-30 --execute

Run from the repo root; needs pymssql + pymysql. Credentials: .env (MySQL), sqlserver.env (*winsome keys).

Synced: the legacy-owned inputs below, by legacy primary key. A legacy row the tenant lacks is inserted; a row
whose values differ (timestamps CreatedDate/CreateDate/UpdatedDate ignored on their own) is overwritten with the
legacy values. Rows only the tenant has are reported and never touched.

  ATTEN, ATTENDANCE                         by WDate
  PayOProdWVG / WDG / SACK / BMG            by WDate
  PayODARate                                by EffDate
  Atten_LayOff                              by WDate, insert only (Layoff Entry is a web page now)

Not synced on purpose: PayJOLeave (the tenant holds web leave rows legacy lacks; never reload), PayM_Adjustment
(web Wages Adjustment page), PaySalaryPeriod.Locked (would block the web Attendance Process / Layoff Entry),
Shift.Active, and the process outputs PayWages / PayWagesDetails / PayWagesHRALiab (rebuilt by the process).

Execute: per table, the tenant rows of the range are copied to bak_<yyyymmddhhmm>_<table> first, then one
transaction for all tables. Rollback: restore from the bak_ tables.
"""

import argparse
import datetime
import decimal

import pymssql
import pymysql
from dotenv import dotenv_values

TENANT = "winsome"
TS = {"createddate", "createdate", "updateddate"}
# table, legacy primary key, date column of the range, extra index columns for the UPDATE, update changed rows
SPEC = [
    ("ATTEN", ["ID"], "WDate", ["emp_code"], True),
    ("ATTENDANCE", ["ID"], "WDate", ["emp_code"], True),
    *[(t, ["CompCode", "Location", "UnitCode", "DocEntry", "LineID"], "WDate", [], True)
      for t in ("PayOProdWVG", "PayOProdWDG", "PayOProdSACK", "PayOProdBMG")],
    ("PayODARate", ["CompCode", "Location", "UnitCode", "EffDate", "ECode"], "EffDate", [], True),
    ("Atten_LayOff", ["WDate", "WShift", "ECode"], "WDate", [], False),
]


def clean(v):
    return v.rstrip() if isinstance(v, str) else v


def norm(v):
    """Comparable form: legacy CHAR padding, float noise and MySQL's whole-second datetimes."""
    if isinstance(v, str):
        return v.rstrip()
    if isinstance(v, (decimal.Decimal, float)):
        return round(float(v), 3)
    if isinstance(v, datetime.datetime):
        return v.replace(microsecond=0)
    if isinstance(v, datetime.date):
        return datetime.datetime(v.year, v.month, v.day)
    return v


def main() -> None:
    ap = argparse.ArgumentParser(description="Sync winsome wages inputs from legacy Smart-Eye Winsome")
    ap.add_argument("from_date", type=datetime.date.fromisoformat)
    ap.add_argument("to_date", type=datetime.date.fromisoformat)
    ap.add_argument("--execute", action="store_true", help="write; default is a dry run")
    args = ap.parse_args()
    if args.to_date < args.from_date:
        ap.error("to_date is before from_date")
    env = dotenv_values(".env")
    lg = {k.strip(): (v or "").strip() for k, v in dotenv_values("sqlserver.env").items()}
    ms = pymssql.connect(server=lg["hostwinsome"], user=lg["usernamewinsome"], password=lg["passwordwinsome"],
                         database=lg["databasewinsome"], login_timeout=20, timeout=600).cursor()
    db = pymysql.connect(host=env["DATABASE_HOST"], port=int(env.get("DATABASE_PORT") or 3306),
                         user=env["DATABASE_USER"], password=env["DATABASE_PASSWORD"], database=TENANT,
                         autocommit=False)
    cur = db.cursor()
    rng = (args.from_date, args.to_date)
    print(f"legacy {lg['databasewinsome']} -> {TENANT}, {rng[0]} .. {rng[1]}")

    plan = []
    for table, key, dcol, extra, update in SPEC:
        ms.execute("SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME = %s ORDER BY ORDINAL_POSITION",
                   (table,))
        src_cols = [r[0] for r in ms.fetchall()]
        cur.execute("SELECT column_name FROM information_schema.columns WHERE table_schema = %s AND table_name = %s",
                    (TENANT, table))
        mine = {r[0].lower(): r[0] for r in cur.fetchall()}
        cols = [c for c in src_cols if c.lower() in mine]
        missing = [c for c in src_cols if c.lower() not in mine]
        assert not missing, f"{table}: tenant lacks legacy columns {missing}"
        ms.execute("SELECT %s FROM [%s] WHERE [%s] BETWEEN %%s AND %%s" % (
            ",".join(f"[{c}]" for c in cols), table, dcol), rng)
        src = [tuple(clean(v) for v in r) for r in ms.fetchall()]
        cur.execute("SELECT %s FROM `%s` WHERE `%s` BETWEEN %%s AND %%s" % (
            ",".join(f"`{mine[c.lower()]}`" for c in cols), table, dcol), rng)
        dst = cur.fetchall()

        ki = [cols.index(k) for k in key]
        cmp = [i for i, c in enumerate(cols) if c.lower() not in TS]

        def kf(r):
            return tuple(norm(r[i]).upper() if isinstance(r[i], str) else norm(r[i]) for i in ki)

        have = {kf(r): r for r in dst}
        assert len(have) == len(dst), f"{table}: duplicate keys in the tenant"
        seen = set()
        inserts, updates = [], []
        for r in src:
            k = kf(r)
            seen.add(k)
            if k not in have:
                inserts.append(r)
            elif update and any(norm(r[i]) != norm(have[k][i]) for i in cmp):
                updates.append(r)
        tenant_only = len(set(have) - seen)
        print(f"{table:14} legacy {len(src):>6}  tenant {len(dst):>6}  insert {len(inserts):>5}  "
              f"update {len(updates):>5}  tenant-only (kept) {tenant_only}")
        if inserts:
            days = sorted({norm(r[cols.index(dcol)]).date() for r in inserts})
            print(f"{'':14} insert dates {days[0]} .. {days[-1]} ({len(days)} days)")
        plan.append((table, cols, mine, key, dcol, extra, inserts, updates))

    if not args.execute:
        print("DRY RUN - nothing changed. Re-run with --execute.")
        return

    stamp = f"{datetime.datetime.now():%Y%m%d%H%M}"
    for table, cols, mine, key, dcol, extra, inserts, updates in plan:
        if inserts or updates:
            bak = f"bak_{stamp}_{table}"
            cur.execute(f"CREATE TABLE `{bak}` AS SELECT * FROM `{table}` WHERE `{dcol}` BETWEEN %s AND %s", rng)
            print("backup", bak, cur.rowcount, "rows")
    db.commit()
    try:
        for table, cols, mine, key, dcol, extra, inserts, updates in plan:
            names = [mine[c.lower()] for c in cols]
            if inserts:
                cur.executemany("INSERT INTO `%s` (%s) VALUES (%s)" % (
                    table, ",".join(f"`{c}`" for c in names), ",".join(["%s"] * len(names))), inserts)
            if updates:
                where = list(dict.fromkeys(key + [dcol] + extra))  # date / extra columns let MySQL use an index
                wi = [cols.index(c) for c in where]
                cur.executemany("UPDATE `%s` SET %s WHERE %s" % (
                    table, ",".join(f"`{c}` = %s" for c in names),
                    " AND ".join(f"`{mine[c.lower()]}` = %s" for c in where)),
                    [tuple(r) + tuple(r[i] for i in wi) for r in updates])
            print(f"{table}: inserted {len(inserts)}, updated {len(updates)}")
        db.commit()
        print("COMMITTED")
    except Exception:
        db.rollback()
        print("ROLLED BACK")
        raise


if __name__ == "__main__":
    main()
