"""
NBJCL Query Manager: the legacy Smart-Eye Northbrook QueryManager's
saved queries, run-only (the SQL lives in src/hrms/nbjclqm/cat_*.py).

    GET  /{category}/queries        the category's queries with their parameters (no SQL)
    GET  /query/{query_id}          one query (with its category) and its parameters, pick lists filled
    POST /run                       {branch_id, query_id, params: {name: value | [values]}}
                                    -> {columns, rows, total, truncated}

Menu: HRMS > HRMS Reports > NBJCL Query Manager > <category> > <query>, one page per query
(menu section of dbqueries/migrations/nbjcl_query_manager.sql, generated from the registry).
The branch must be the NBJCL mill (LEGACY_SCOPE): the queries read the legacy tables mirrored in nbjcl.
"""

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from src.authorization.utils import get_current_user_with_refresh
from src.common.utils import parse_json_body
from src.config.db import get_tenant_db
from src.hrms.nbjclmd.common import _ctx
from src.hrms.nbjclqm.core import Param, bind_values, execute, param_options
from src.hrms.nbjclqm.registry import CATEGORY_OF, category, query

router = APIRouter()


def _param(p: Param, options: list | None = None) -> dict:
    out = {"name": p.name, "label": p.label, "type": p.type, "default": p.default, "required": p.required,
           "multi": p.multi, "has_options": bool(p.options)}
    if options is not None:
        out["options"] = options
    return out


@router.get("/{category_key}/queries")
def category_queries(category_key: str, request: Request,
                     token_data: dict = Depends(get_current_user_with_refresh)):
    c = category(category_key)
    return {"data": {"category": c.label, "legacy_id": c.legacy_id,
                     "queries": [{"id": q.id, "name": q.name, "note": q.note,
                                  "params": [_param(p) for p in q.params]}
                                 for q in sorted(c.queries, key=lambda q: q.name.upper())]}}


@router.get("/query/{query_id}")
def query_params(query_id: int, request: Request, db: Session = Depends(get_tenant_db),
                 token_data: dict = Depends(get_current_user_with_refresh)):
    q = query(query_id)
    ctx = _ctx(request.query_params)
    try:
        c = CATEGORY_OF[q.id]
        return {"data": {"id": q.id, "name": q.name, "note": q.note, "category": c.key, "category_label": c.label,
                         "params": [_param(p, param_options(db, p, ctx) if p.options else []) for p in q.params]}}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/run")
def run_query(request: Request, db: Session = Depends(get_tenant_db),
              token_data: dict = Depends(get_current_user_with_refresh)):
    body = parse_json_body(request) or {}
    ctx = _ctx(body)
    q = query(body.get("query_id"))
    values = bind_values(q, body.get("params") or {}, ctx)
    try:
        return {"data": execute(db, q, values)}
    except HTTPException:
        raise
    except Exception as e:
        msg = str(getattr(e, "orig", e))
        if "max_execution_time" in msg or "3024" in msg:
            raise HTTPException(status_code=504, detail="The query took too long; narrow the dates or filters")
        raise HTTPException(status_code=500, detail=msg)
