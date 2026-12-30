"""Filter popup column filters of the list pages."""

import pytest
from fastapi import HTTPException

from src.common.list_filters import filter_rows

ROWS = [
    {"id": 1, "emp_name": "RAM  DAS", "shift": "A", "machine_id": 5, "machine_id2": 6, "wk_hrs": 32.0},
    {"id": 2, "emp_name": "SUJAN KR DAS", "shift": "A1", "machine_id": 6, "machine_id2": None, "wk_hrs": None},
]
SPEC = {
    "contains": ("emp_name",),
    "exact": {"shift": ("shift",), "machine_id": ("machine_id", "machine_id2")},
    "numbers": ("wk_hrs",),
}


@pytest.mark.parametrize("params,ids", [
    ({}, [1, 2]),
    ({"emp_name": " ", "shift": ""}, [1, 2]),
    ({"emp_name": "ram das"}, [1]),
    ({"emp_name": "das"}, [1, 2]),
    ({"shift": "a"}, [1]),               # not A1
    ({"machine_id": "6"}, [1, 2]),       # either loom of the pair
    ({"machine_id": "6", "shift": "A1"}, [2]),
    ({"wk_hrs": "32"}, [1]),
    ({"wk_hrs": "0"}, [2]),
])
def test_filter_rows(params, ids):
    assert [r["id"] for r in filter_rows(ROWS, params, **SPEC)] == ids


def test_bad_number_is_rejected():
    with pytest.raises(HTTPException) as e:
        filter_rows(ROWS, {"wk_hrs": "abc"}, **SPEC)
    assert e.value.status_code == 400
