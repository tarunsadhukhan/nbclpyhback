"""PTax Statement: every slab in force is listed, with 0 when no employee falls in it."""
from datetime import date
from unittest.mock import patch

from sqlalchemy import create_engine, text

from src.hrms.nbjclreports import pf


def test_empty_slabs_are_listed_with_zero():
    engine = create_engine("sqlite://")
    with engine.connect() as db:
        raw = db.connection.driver_connection
        # the report passes year and month as text, which MySQL compares with numbers and SQLite does not
        raw.create_function("YEAR", 1, lambda d: d[:4])
        raw.create_function("MONTH", 1, lambda d: str(int(d[5:7])))
        for sql in (
            "CREATE TABLE PayOMiscRate (Location, All_Type, EffDate, FRate, SRate, FRate_HR)",
            "CREATE TABLE paywages (CompCode, Location, EDate, ECode, PTax_Amt)",
            "INSERT INTO PayOMiscRate VALUES ('L', 'PTAX', '2020-01-01', 1, 20000, 0),"
            " ('L', 'PTAX', '2020-01-01', 20000, 30000, 100), ('L', 'PTAX', '2020-01-01', 30000, 50000, 140)",
            "INSERT INTO paywages VALUES ('C', 'L', '2026-11-15', '1', 0), ('C', 'L', '2026-11-30', '1', 100),"
            " ('C', 'L', '2026-11-30', '2', 0), ('C', 'L', '2026-10-31', '3', 140)",
        ):
            db.execute(text(sql))
        with patch.object(pf, "_scope", return_value=("C", "L")):
            _, rows = pf.ptax_statement(db, 1, date(2026, 11, 1), date(2026, 11, 30), None)
    assert [(r.get("rate"), r["emp"], r["ptax"]) for r in rows] == [
        (0, 1, 0), (100, 1, 100), (140, 0, 0), (None, 2, 100)]
