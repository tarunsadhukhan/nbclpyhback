"""
Copy the legacy Smart-Eye gratuity tables (CompCode NJB) into nbjcl, same names and columns, for the
"Gratuity" menu (src/hrms/winsomeGratuity.py, menu in nbjcl_gratuity_menu.sql).

    uv run --no-project --offline --python .venv/bin/python --with pymssql==2.4.7 --with python-dotenv \
        --with pymysql python dbqueries/migrations/migrate_gratuity_nbjcl.py              # dry run
    ... migrate_gratuity_nbjcl.py --execute                                               # create + load
    ... migrate_gratuity_nbjcl.py --execute --replace                                     # reload from legacy

Only CompCode NJB is read: PayGrat_Voucher also holds rows of another company. --replace stops when the
tables already hold documents entered in the new screens (PCName VOWERP), so it can't wipe them. Every row is
read back and compared with legacy before the commit.

Env (from the repo root): MySQL from .env, SQL Server from sqlserver.env (host, username, password).

Rollback: DROP TABLE PayOTSW, PayGratEReason, PayGratOGratuity, PayGratGratuity1, PayGratOSTL, PayGratSTL1,
          PayGratNominee, PayGrat_Voucher, PayEmpNominee;
"""

import os
import sys
from collections import Counter

import pymssql
import pymysql
from dotenv import dotenv_values, load_dotenv

TENANT, COMP = "nbjcl", "NJB"
# table -> indexes
TABLES = {
    "PayOTSW": ["TYear"],
    "PayGratEReason": [],
    "PayGratOGratuity": ["DocEntry", "ECode"],
    "PayGratGratuity1": ["DocEntry", "ECode"],
    "PayGratOSTL": ["DocEntry", "ECode"],
    "PayGratSTL1": ["DocEntry", "ECode"],
    "PayGratNominee": ["ECode"],
    "PayGrat_Voucher": ["DocEntry", "ECode"],
    "PayEmpNominee": ["ECode"],
}
TYPES = {"int": "INT", "bigint": "BIGINT", "smallint": "SMALLINT", "tinyint": "TINYINT", "date": "DATE",
         "datetime": "DATETIME(3)", "float": "DOUBLE", "text": "LONGTEXT", "ntext": "LONGTEXT"}


def my_type(t: str, size, prec, scale) -> str:
    if t in ("char", "varchar", "nchar", "nvarchar"):
        return "LONGTEXT" if size == -1 or size > 4000 else f"VARCHAR({size})"
    if t in ("decimal", "numeric"):
        return f"DECIMAL({prec},{scale})"
    return TYPES[t]  # an unknown type should stop the run


def clean(row) -> tuple:
    return tuple(v.rstrip() if isinstance(v, str) else v for v in row)


def main() -> None:
    execute, replace = "--execute" in sys.argv, "--replace" in sys.argv
    load_dotenv(".env")
    src = dotenv_values("sqlserver.env")
    ms = pymssql.connect(server=src["host"], user=src["username"], password=src["password"],
                         database="Smart_Eye_Jute_Northbrook_Live", login_timeout=20, timeout=300).cursor()
    my = pymysql.connect(host=os.environ["DATABASE_HOST"], port=int(os.environ.get("DATABASE_PORT") or 3306),
                         user=os.environ["DATABASE_USER"], password=os.environ["DATABASE_PASSWORD"],
                         database=TENANT, autocommit=False)
    cur = my.cursor()
    # ECode is compared with PayOEMP.ECode, so the copies need its collation.
    cur.execute("SELECT COLLATION_NAME FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = DATABASE() "
                "AND TABLE_NAME = 'PayOEMP' AND COLUMN_NAME = 'ECode'")
    collation = cur.fetchone()[0]

    plan = []
    for table, indexes in TABLES.items():
        ms.execute("SELECT COLUMN_NAME, DATA_TYPE, CHARACTER_MAXIMUM_LENGTH, NUMERIC_PRECISION, NUMERIC_SCALE, "
                   "IS_NULLABLE FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME = %s ORDER BY ORDINAL_POSITION",
                   (table,))
        meta = ms.fetchall()
        cols = [m[0] for m in meta]
        defs = [f"`{m[0]}` {my_type(*m[1:5])} {'NOT NULL' if m[5] == 'NO' else 'NULL'}" for m in meta]
        defs += [f"KEY `ix_{c}` (`{c}`)" for c in indexes]
        ddl = (f"CREATE TABLE IF NOT EXISTS `{table}` (\n  " + ",\n  ".join(defs)
               + f"\n) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE={collation}")
        ms.execute(f"SELECT {', '.join(f'[{c}]' for c in cols)} FROM {table} WHERE CompCode = %s", (COMP,))
        rows = [clean(r) for r in ms.fetchall()]
        cur.execute("SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_SCHEMA = DATABASE() "
                    "AND TABLE_NAME = %s", (table,))
        have = 0
        if cur.fetchone()[0]:
            cur.execute(f"SELECT COUNT(*) FROM `{table}`")
            have = cur.fetchone()[0]
            if have and "PCName" in cols:
                cur.execute(f"SELECT COUNT(*) FROM `{table}` WHERE PCName = 'VOWERP'")
                if (own := cur.fetchone()[0]):
                    sys.exit(f"{table}: {own} rows were entered in the new screens - not reloading")
        print(f"{table:18} legacy {len(rows):6}   {TENANT} {have:6}   columns {len(cols)}")
        if have and not replace and execute:
            sys.exit(f"{table} already holds rows - use --replace to reload")
        plan.append((table, cols, ddl, rows))
    if not execute:
        print("DRY RUN - nothing changed. Re-run with --execute.")
        return

    for _, _, ddl, _ in plan:  # DDL commits by itself, so it goes before the load
        cur.execute(ddl)
    try:
        for table, cols, _, rows in plan:
            names = ", ".join(f"`{c}`" for c in cols)
            cur.execute(f"DELETE FROM `{table}`")
            for i in range(0, len(rows), 2000):
                cur.executemany(f"INSERT INTO `{table}` ({names}) VALUES ({', '.join(['%s'] * len(cols))})",
                                rows[i:i + 2000])
            cur.execute(f"SELECT {names} FROM `{table}`")
            diff = Counter(rows) - Counter(cur.fetchall())
            if diff:
                raise RuntimeError(f"{table}: {sum(diff.values())} rows differ from legacy, "
                                   f"columns {[c for c, v in zip(cols, next(iter(diff))) if v is not None][:5]}")
            print(f"{table:18} loaded {len(rows):6}   identical to legacy")
        my.commit()
        print("COMMITTED")
    except Exception:
        my.rollback()
        print("FAILED - rolled back")
        raise


if __name__ == "__main__":
    main()
