"""
NBJCL "Master Data" menu: legacy tables and rows the web pages need (src/hrms/nbjclMasterData.py).

    python dbqueries/migrations/nbjcl_master_data_tables.py            # dry run (default)
    python dbqueries/migrations/nbjcl_master_data_tables.py --execute

Run from the repo root with pymssql + pymysql + python-dotenv (the project venv lacks pymssql:
`uv run --with pymssql --with pymysql --with python-dotenv python ...`). Credentials: .env (MySQL),
sqlserver.env keys *nbcl (legacy Smart-Eye Northbrook SQL Server).

1. Creates the legacy tables nbjcl does not have yet - PayDptVchRate, PayVchRate, WType, WType1, PayEGrade,
   PayPTaxSlab - with the legacy columns (utf8mb4_0900_ai_ci, the default, like PayOEMP and ODPT they are read with) and copies every row.
   PayVchRate also gets eb_id / branch_id, filled where ECode is an emp_code of branch 87.
   A table that already exists is left alone.
2. Catches up PayOSAL and PayOWagesRate: legacy rows nbjcl does not have yet (same ECode / eb_id, EffDate and
   DocEntry; PayOWagesRate only after its latest EffDate) are added. For each new PayOWagesRate row worker_rate_mst gets the revised basic and flags the same
   way migrate_worker_rates.py does it (a copy of the rate in force, the newest row active).

Rollback: DROP the six tables; DELETE the PayOSAL / PayOWagesRate rows the run lists (UserID 19 is not used for
them: PCName = 'VOWERP SYNC'); worker_rate_mst is copied to bak_<stamp>_worker_rate_mst first.
"""

import sys
from datetime import datetime

import pymssql
import pymysql
from dotenv import dotenv_values

TENANT, BRANCH_ID = "nbjcl", 87
NEW_TABLES = {
    # table: (extra DDL lines, primary key / index lines)
    "PayDptVchRate": ([], ["KEY idx_dptvch (CompCode, Location, EffDate, DeptCode)"]),
    "PayVchRate": (["eb_id BIGINT NULL", "branch_id INT NULL"],
                   ["KEY idx_vch (CompCode, Location, EffDate)", "KEY idx_vch_eb (eb_id)"]),
    "WType": ([], ["PRIMARY KEY (SLNO)"]),
    "WType1": ([], ["PRIMARY KEY (WTypeId, Grade)"]),
    "PayEGrade": ([], ["PRIMARY KEY (GrdCode)"]),
    "PayPTaxSlab": ([], ["PRIMARY KEY (CompCode, Location, State, EDate, LineID)"]),
}
FIELDS = ("fbasic", "fbasic_hr", "da_all", "da_rate", "hra", "hrd", "quarter", "pf", "esi", "ptax")
BASIC = ("fbasic", "fbasic_hr", "da_all", "hra", "hrd", "quarter", "pf", "esi", "ptax")


def mysql_type(dtype: str, length, prec, scale) -> str:
    if dtype in ("nvarchar", "varchar", "nchar", "char"):
        return f"VARCHAR({length if length and length > 0 else 255})"
    if dtype in ("numeric", "decimal"):
        return f"DECIMAL({prec},{scale})"
    return {"int": "INT", "bigint": "BIGINT", "date": "DATE", "datetime": "DATETIME", "smallint": "SMALLINT",
            "float": "DOUBLE", "bit": "TINYINT(1)"}[dtype]


def main() -> None:
    execute = "--execute" in sys.argv
    env, leg = dotenv_values(".env"), dotenv_values("sqlserver.env")
    host, port = leg["hostnbcl"], 1433
    if "," in host:
        host, port = host.split(",")[0], int(host.split(",")[1])
    ms = pymssql.connect(server=host, port=port, user=leg["usernamenbcl"], password=leg["passwordnbcl"],
                         database=leg["databasenbcl"], login_timeout=20, timeout=300).cursor()
    db = pymysql.connect(host=env["DATABASE_HOST"], user=env["DATABASE_USER"], password=env["DATABASE_PASSWORD"],
                         database=TENANT, autocommit=False)
    cur = db.cursor()
    cur.execute("SELECT emp_code, eb_id FROM hrms_ed_official_details WHERE branch_id = %s AND active = 1 "
                "AND emp_code IS NOT NULL", (BRANCH_ID,))
    emp = {c.strip(): e for c, e in cur.fetchall()}

    # ---- 1. new tables
    plans = []
    for table, (extra, keys) in NEW_TABLES.items():
        cur.execute("SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = %s AND table_name = %s",
                    (TENANT, table))
        if cur.fetchone()[0]:
            print(f"{table}: exists, left alone")
            continue
        ms.execute("SELECT COLUMN_NAME, DATA_TYPE, CHARACTER_MAXIMUM_LENGTH, NUMERIC_PRECISION, NUMERIC_SCALE, "
                   "IS_NULLABLE FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME = %s ORDER BY ORDINAL_POSITION",
                   (table,))
        cols = ms.fetchall()
        names = [c[0] for c in cols]
        lines = [f"`{n}` {mysql_type(t, ln, p, s)} {'NULL' if nl == 'YES' else 'NOT NULL'}"
                 for n, t, ln, p, s, nl in cols]
        ddl = (f"CREATE TABLE `{table}` (\n  " + ",\n  ".join(lines + extra + keys) +
               "\n) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci")
        ms.execute(f"SELECT {', '.join(f'[{n}]' for n in names)} FROM [{table}]")
        rows = [tuple(v.strip() if isinstance(v, str) else v for v in r) for r in ms.fetchall()]
        if table == "PayVchRate":
            at = names.index("ECode")
            rows = [r + (emp.get(r[at]), BRANCH_ID if r[at] in emp else None) for r in rows]
            names = names + ["eb_id", "branch_id"]
        print(f"{table}: create, copy {len(rows)} rows")
        plans.append((table, ddl, names, rows))

    # ---- 2. catch-up of PayOSAL (ECode) and PayOWagesRate (eb_id)
    cur.execute("SHOW COLUMNS FROM PayOSAL")
    sal_cols = [c[0] for c in cur.fetchall()]
    cur.execute("SELECT ECode, EffDate, DocEntry FROM PayOSAL")
    have = {(e.strip(), d, int(n)) for e, d, n in cur.fetchall()}
    ms.execute(f"SELECT {', '.join(f'[{c}]' for c in sal_cols)} FROM PayOSAL")
    i_e, i_d, i_n = sal_cols.index("ECode"), sal_cols.index("EffDate"), sal_cols.index("DocEntry")
    sal_new = [tuple(v.strip() if isinstance(v, str) else v for v in r) for r in ms.fetchall()
               if (r[i_e].strip(), r[i_d], int(r[i_n])) not in have]
    print(f"PayOSAL: {len(sal_new)} rows to add", sorted({(str(r[i_d]), int(r[i_n])) for r in sal_new}))

    cur.execute("SHOW COLUMNS FROM PayOWagesRate")
    wr_cols = [c[0] for c in cur.fetchall() if c[0] not in ("eb_id", "branch_id", "UserID")]
    cur.execute("SELECT eb_id, EffDate, DocEntry FROM PayOWagesRate")
    have = {(e, d, int(n)) for e, d, n in cur.fetchall()}
    cur.execute("SELECT MAX(EffDate) FROM PayOWagesRate")
    last = cur.fetchone()[0]  # older legacy rows missing here are employees nbjcl maps differently, not new rates
    ms.execute(f"SELECT ECode, {', '.join(f'[{c}]' for c in wr_cols)} FROM PayOWagesRate WHERE Location = 'FACTORY' "
               "AND EffDate > %s", (last,))
    at, doc = 3 + wr_cols.index("EffDate"), 3 + wr_cols.index("DocEntry")
    wr_all = [(emp.get(r[0].strip()), BRANCH_ID, 19, *(v.strip() if isinstance(v, str) else v for v in r[1:]))
              for r in ms.fetchall()]
    missing_emp = [r for r in wr_all if r[0] is None]
    wr_new = [r for r in wr_all if r[0] is not None and (r[0], r[at], int(r[doc])) not in have]
    print(f"PayOWagesRate: {len(wr_new)} rows to add ({len(missing_emp)} legacy rows have no employee in nbjcl)")

    # worker_rate_mst revisions for the new wages rows
    cur.execute(f"SELECT eb_id, effective_date, {', '.join(FIELDS)} FROM worker_rate_mst "
                "ORDER BY eb_id, effective_date, is_active, worker_rate_id")
    rates: dict = {}
    for r in cur.fetchall():
        rates.setdefault(r[0], []).append((r[1], dict(zip(FIELDS, r[2:]))))
    ix = {c: 3 + wr_cols.index(c) for c in ("FBasic", "FBasic_HR", "DA_All", "HRA", "HRD", "Quarter", "PF", "ESI",
                                            "PTax")}
    wrm = []
    for r in wr_new:
        eb, eff = r[0], r[at]
        hist = rates.get(eb)
        if not hist or any(d == eff for d, _ in hist) or hist[-1][0] > eff:
            print(f"  worker_rate_mst: eb_id {eb} {eff} skipped (no rate row, already there or a later rate)")
            continue
        after = {**hist[-1][1], **dict(zip(BASIC, (float(r[ix["FBasic"]]), float(r[ix["FBasic_HR"]]),
                                                     *((r[ix[k]] or "N") for k in ("DA_All", "HRA", "HRD", "Quarter",
                                                                                  "PF", "ESI", "PTax")))))}
        hist.append((eff, after))
        wrm.append((eb, eff, *(after[f] for f in FIELDS)))
        print(f"  worker_rate_mst: eb_id {eb} from {eff}: basic {after['fbasic']}")

    if not execute:
        print("DRY RUN - nothing changed")
        return

    for table, ddl, names, rows in plans:
        cur.execute(ddl)  # DDL commits implicitly in MySQL
        sql = (f"INSERT INTO `{table}` ({', '.join(f'`{n}`' for n in names)}) "
               f"VALUES ({', '.join(['%s'] * len(names))})")
        for k in range(0, len(rows), 2000):
            cur.executemany(sql, rows[k:k + 2000])
        db.commit()
        print(f"{table}: created, {len(rows)} rows")
    if sal_new:
        cur.executemany(f"INSERT INTO PayOSAL ({', '.join(f'`{c}`' for c in sal_cols)}) "
                        f"VALUES ({', '.join(['%s'] * len(sal_cols))})", sal_new)
    if wr_new:
        cur.executemany(f"INSERT INTO PayOWagesRate (eb_id, branch_id, UserID, {', '.join(f'`{c}`' for c in wr_cols)}) "
                        f"VALUES ({', '.join(['%s'] * (len(wr_cols) + 3))})", wr_new)
    if wrm:
        backup = f"bak_{datetime.now():%Y%m%d_%H%M%S}_worker_rate_mst"
        cur.execute(f"CREATE TABLE {backup} AS SELECT * FROM worker_rate_mst")
        for row in wrm:
            cur.execute(f"INSERT INTO worker_rate_mst (eb_id, effective_date, {', '.join(FIELDS)}, is_active) "
                        f"VALUES ({', '.join(['%s'] * (len(FIELDS) + 2))}, 0)", row)
            cur.execute("UPDATE worker_rate_mst SET is_active = 0 WHERE eb_id = %s", (row[0],))
            cur.execute("UPDATE worker_rate_mst SET is_active = 1 WHERE worker_rate_id = (SELECT id FROM (SELECT "
                        "worker_rate_id id FROM worker_rate_mst WHERE eb_id = %s ORDER BY effective_date DESC, "
                        "worker_rate_id DESC LIMIT 1) x)", (row[0],))
        print(f"worker_rate_mst: {len(wrm)} rows, backup {backup}")
    db.commit()
    print(f"COMMITTED: PayOSAL +{len(sal_new)}, PayOWagesRate +{len(wr_new)}")


if __name__ == "__main__":
    main()
