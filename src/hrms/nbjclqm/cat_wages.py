"""NBJCL Query Manager > Wages (legacy OQCN 5): the queries of cat_wages_a.py and cat_wages_b.py."""

from src.hrms.nbjclqm import cat_wages_a, cat_wages_b

QUERIES = cat_wages_a.QUERIES + cat_wages_b.QUERIES
