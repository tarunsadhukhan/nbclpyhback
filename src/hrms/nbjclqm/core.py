"""NBJCL Query Manager: query definitions, parameter binding and read-only execution.

The legacy Smart-Eye Query Manager keeps saved T-SQL in OUQR (one row per query, CategoryID -> OQCN) with its
parameters in OUQP; FrmQueryPreview text-replaces each [PName] in the SQL before running it. Here every saved query
is rewritten in MySQL against the legacy tables mirrored in nbjcl and kept in code (cat_*.py), so only developers
change them; the web pages only pick a query, fill its parameters and run it.

Parameter rules (from FrmParam / FrmQueryPreview):
    date    bound as a date (None when left empty and not required)
    string  bound as a trimmed string, '' when empty  (legacy: '[X]' -> '', so queries test  col = :X OR :X = '')
    multi   bound as an expanding list, plus  <name>__all = 1  when nothing was picked
            (legacy replaced  [X])  with  '') OR ''=''  so an empty pick means all)  ->  (:X__all = 1 OR col IN :X)

Every query also gets :CompCode / :Location (the branch's legacy scope, NJB / FACTORY).

Execution runs inside one READ ONLY transaction that is always rolled back (MySQL still allows TEMPORARY tables
there, which multi-step queries use), with a statement time limit. The legacy refused DML the same way.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Callable

from fastapi import HTTPException
from sqlalchemy import bindparam
from sqlalchemy.orm import Session
from sqlalchemy.sql import text

MAX_ROWS = 100_000
MAX_SECONDS = 300
log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Param:
    name: str                    # legacy OUQP.PName without brackets; the bind name
    label: str                   # legacy OUQP.PText
    type: str = "string"         # "date" | "string"
    default: str = ""            # legacy OUQP.PValue (dates as YYYY-MM-DD)
    required: bool = False       # legacy OUQP.Mandatory = 'Y'
    multi: bool = False          # legacy OUQP.PMulti = 'Y'
    options: str | None = None   # MySQL SELECT returning (value, label) for the pick list (legacy OUQP.PQuery)


@dataclass(frozen=True)
class Query:
    id: int                                  # legacy OUQR.DocEntry
    name: str                                # legacy OUQR.QName
    params: tuple[Param, ...] = ()
    sql: str | None = None                   # one SELECT with :binds
    run: Callable[[Session, dict], tuple[list[str], list[list]]] | None = None  # multi-step queries
    note: str = ""                           # shown on the page: how the result differs from legacy

    def __post_init__(self):
        if (self.sql is None) == (self.run is None):
            raise ValueError(f"Query {self.id}: give exactly one of sql / run")


@dataclass
class Category:
    key: str          # URL key
    legacy_id: int    # OQCN.CategoryID
    label: str        # OQCN.CatName
    queries: list[Query] = field(default_factory=list)


# ---------- binding ----------

def _as_date(v, p: Param) -> date | None:
    s = str(v or "").strip()[:10]
    if not s:
        if p.required:
            raise HTTPException(status_code=400, detail=f"Please enter {p.label}")
        return None
    try:
        return date.fromisoformat(s)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"{p.label}: invalid date")


def bind_values(q: Query, raw: dict, ctx: dict) -> dict:
    """User values -> bind values, following the legacy rules in the module doc."""
    raw = raw or {}
    out: dict = {"CompCode": ctx["c"], "Location": ctx["l"], "branch_id": ctx["b"]}
    for p in q.params:
        v = raw.get(p.name)
        if p.type == "date":
            out[p.name] = _as_date(v, p)
        elif p.multi:
            vals = [str(x).strip() for x in (v if isinstance(v, list) else ([v] if v not in (None, "") else []))]
            vals = [x for x in vals if x]
            if p.required and not vals:
                raise HTTPException(status_code=400, detail=f"Please select {p.label}")
            out[p.name] = vals or [""]
            out[f"{p.name}__all"] = 0 if vals else 1
        else:
            s = str(v[0] if isinstance(v, list) and v else (v or "")).strip()
            if p.required and not s:
                raise HTTPException(status_code=400, detail=f"Please enter {p.label}")
            out[p.name] = s
    return out


def sql_text(sql: str, params: tuple[Param, ...]):
    """text() with the multi parameters that appear in the SQL bound as expanding lists."""
    t = text(sql)
    multi = [p.name for p in params if p.multi and f":{p.name}" in sql]
    return t.bindparams(*[bindparam(n, expanding=True) for n in multi]) if multi else t


# ---------- values ----------

def cell(v):
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, datetime):
        return v.isoformat(sep=" ")
    if isinstance(v, (date, time)):
        return v.isoformat()
    if isinstance(v, timedelta):
        s = int(v.total_seconds())
        return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"
    if isinstance(v, (bytes, bytearray)):
        return v.decode("utf-8", "replace")
    return v


def fetch(db: Session, sql: str, values: dict, params: tuple[Param, ...] = ()) -> tuple[list[str], list[list]]:
    """Run one SELECT; (column names, rows as lists). Helper for run() callables too."""
    res = db.execute(sql_text(sql, params), values)
    cols = list(res.keys())
    return cols, [[cell(v) for v in r] for r in res.fetchmany(MAX_ROWS + 1)]


# ---------- execution ----------

def _kill_query(engine, conn_id: int) -> None:
    """Watchdog: stop a query that outlived MAX_SECONDS. max_execution_time alone did not stop a runaway view
    materialization on 2026-12-21 (it stalled the shared production server), so the query is killed from a
    second connection as well."""
    try:
        with engine.connect() as c:
            c.execute(text(f"KILL QUERY {int(conn_id)}"))
        log.warning("NBJCL Query Manager: killed query on connection %s after %ss", conn_id, MAX_SECONDS)
    except Exception:  # the query ended meanwhile, or the server refuses: nothing more to do
        log.exception("NBJCL Query Manager: could not kill connection %s", conn_id)


def execute(db: Session, q: Query, values: dict) -> dict:
    """Run a query read-only; the transaction is always rolled back."""
    db.rollback()
    conn_id = db.execute(text("SELECT CONNECTION_ID()")).scalar()
    watchdog = threading.Timer(MAX_SECONDS + 15, _kill_query, (db.get_bind(), conn_id))
    watchdog.daemon = True
    watchdog.start()
    try:
        db.execute(text("SET TRANSACTION READ ONLY"))  # applies to the transaction the next statement opens
        db.execute(text(f"SET SESSION max_execution_time = {MAX_SECONDS * 1000}"))
        if q.sql is not None:
            cols, rows = fetch(db, q.sql, values, q.params)
        else:
            cols, rows = q.run(db, values)
            rows = [[cell(v) for v in r] for r in rows]
    finally:
        watchdog.cancel()
        db.rollback()
        db.execute(text("SET SESSION max_execution_time = DEFAULT"))
        db.rollback()
    truncated = len(rows) > MAX_ROWS
    return {"columns": cols, "rows": rows[:MAX_ROWS], "total": min(len(rows), MAX_ROWS), "truncated": truncated}


def param_options(db: Session, p: Param, ctx: dict) -> list[dict]:
    if not p.options:
        return []
    db.rollback()
    try:
        db.execute(text("SET TRANSACTION READ ONLY"))
        res = db.execute(text(p.options), {"CompCode": ctx["c"], "Location": ctx["l"], "branch_id": ctx["b"]})
        out = []
        for r in res.fetchall():
            v = cell(r[0])
            out.append({"value": "" if v is None else str(v),
                        "label": "" if len(r) < 2 or r[1] is None else str(cell(r[1]))})
        return out
    finally:
        db.rollback()
