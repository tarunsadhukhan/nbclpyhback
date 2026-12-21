"""NBJCL Query Manager categories (legacy OQCN, tree order) and their queries (one module per category)."""

from fastapi import HTTPException

from src.hrms.nbjclqm import (cat_attendance, cat_exception, cat_gratuity, cat_loan, cat_master_data,
                              cat_registration, cat_salary, cat_wages)
from src.hrms.nbjclqm.core import Category, Query

CATEGORIES: dict[str, Category] = {c.key: c for c in (
    Category("attendance", 2, "Attendance", cat_attendance.QUERIES),
    Category("exception", 3, "Exception", cat_exception.QUERIES),      # legacy name "Exeption"
    Category("gratuity", 8, "Gratuity", cat_gratuity.QUERIES),
    Category("loan", 7, "Loan", cat_loan.QUERIES),
    Category("masterData", 4, "Master Data", cat_master_data.QUERIES),
    Category("registration", 1, "Registration", cat_registration.QUERIES),
    Category("salary", 6, "Salary", cat_salary.QUERIES),
    Category("wages", 5, "Wages", cat_wages.QUERIES),
)}

QUERIES: dict[int, Query] = {q.id: q for c in CATEGORIES.values() for q in c.queries}
CATEGORY_OF: dict[int, Category] = {q.id: c for c in CATEGORIES.values() for q in c.queries}


def category(key: str) -> Category:
    c = CATEGORIES.get(key)
    if not c:
        raise HTTPException(status_code=404, detail="Unknown category")
    return c


def query(qid) -> Query:
    try:
        q = QUERIES.get(int(qid))
    except (TypeError, ValueError):
        q = None
    if not q:
        raise HTTPException(status_code=404, detail="Unknown query")
    return q
