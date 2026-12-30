"""Column filters of the list pages' Filter popup, applied to rows already read for the page."""

from fastapi import HTTPException


def _norm(value) -> str:
    """Lower case with single spaces, so "RAM  DAS" (no middle name) matches "ram das"."""
    return " ".join(str(value if value is not None else "").lower().split())


def filter_rows(rows: list[dict], params, contains=(), exact=None, numbers=()) -> list[dict]:
    """Keep the rows matching every filter present in `params` (the request's query params).

    contains: fields matched on part of the text; the parameter has the field's name.
    exact:    {parameter: (field, ...)}; one of the fields has to equal the value.
    numbers:  fields matched on the number; an empty field counts as 0.
    """
    checks = []
    for field in contains:
        if wanted := _norm(params.get(field)):
            checks.append(lambda r, f=field, w=wanted: w in _norm(r.get(f)))
    for param, fields in (exact or {}).items():
        if wanted := _norm(params.get(param)):
            checks.append(lambda r, fs=fields, w=wanted: any(_norm(r.get(f)) == w for f in fs))
    for field in numbers:
        raw = (params.get(field) or "").strip()
        if raw:
            try:
                number = float(raw)
            except ValueError:
                raise HTTPException(status_code=400, detail=f"{field} must be a number")
            checks.append(lambda r, f=field, n=number: abs(float(r.get(f) or 0) - n) < 0.005)
    return [r for r in rows if all(check(r) for check in checks)] if checks else rows
