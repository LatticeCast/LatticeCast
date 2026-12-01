"""A stale or partial column order is refused rather than deleting what it leaves out.

The concurrent-write half is migration/test_column_lock.py, which can order the two transactions."""

from __future__ import annotations

from time import time_ns

from e2e_base import api, create_blank_table


def _table(token, workspace_name, names):
    table_id = create_blank_table(token, f"writers_{time_ns()}", workspace_name)
    for name in names:
        r = api("POST", f"/api/v1/tables/{table_id}/columns", token, json={"name": name, "type": "text"})
        assert r.status_code == 201, r.text[:200]
    return table_id, {c["name"]: c["column_id"] for c in _columns(token, table_id)}


def _columns(token, table_id):
    return api("GET", f"/api/v1/tables/{table_id}", token).json()["columns"]


def _names(token, table_id):
    return [c["name"] for c in _columns(token, table_id)]


def test_a_column_order_must_name_every_column(admin_token, workspace):
    table_id, ids = _table(admin_token, workspace[1], ["a", "b", "c"])
    a, b, c = ids["a"], ids["b"], ids["c"]
    unknown = "00000000-0000-0000-0000-000000000000"
    for order in ([], [a], [a, b], [a, b, b], [a, b, unknown], [a, b, c, c]):
        r = api("PATCH", f"/api/v1/tables/{table_id}/config", admin_token, json={"col_order": order})
        assert r.status_code == 422, f"{order}: {r.status_code} {r.text[:200]}"
        assert _names(admin_token, table_id) == ["a", "b", "c"], order
    r = api("PATCH", f"/api/v1/tables/{table_id}/config", admin_token, json={"col_order": [c, a, b]})
    assert r.status_code == 200, r.text[:200]
    assert _names(admin_token, table_id) == ["c", "a", "b"]

