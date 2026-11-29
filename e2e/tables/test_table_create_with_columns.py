"""POST /tables creates a table and its columns together, or nothing."""

from __future__ import annotations

import time

import pytest

from e2e_base import api

_COLUMNS = [{"name": "Title", "type": "text"}, {"name": "Doc", "type": "blob", "options": {"kind": "text"}}]


def _create(token, workspace_id, name, **extra):
    return api("POST", "/api/v1/tables", token, json={"table_name": name, "workspace_id": workspace_id, **extra})


def test_blank_table_has_no_columns(admin_token, workspace):
    workspace_id, _ = workspace
    response = _create(admin_token, workspace_id, f"blank-empty-{time.time_ns()}")
    assert response.status_code == 201, response.text[:200]
    assert response.json()["columns"] == []


def test_columns_are_created_with_the_table(admin_token, workspace):
    workspace_id, _ = workspace
    response = _create(admin_token, workspace_id, f"cols-{time.time_ns()}", columns=_COLUMNS)
    assert response.status_code == 201, response.text[:200]
    columns = response.json()["columns"]
    assert [(c["name"], c["type"]) for c in columns] == [("Title", "text"), ("Doc", "blob")]
    assert columns[1]["options"]["kind"] == "text"
    indexes = api("GET", f"/api/v1/tables/{response.json()['table_id']}/indexes", admin_token).json()["columns"]
    assert all(entry["index"] is None for entry in indexes), f"creating a table made an index: {indexes}"


@pytest.mark.parametrize(
    ("bad", "status"),
    (({"name": "title", "type": "text"}, 409), ({"name": "When", "type": "date"}, 422)),
    ids=("repeated name", "retired type"),
)
def test_a_refused_column_leaves_no_table(admin_token, workspace, bad, status):
    workspace_id, _ = workspace
    name = f"atomic-{time.time_ns()}"
    response = _create(admin_token, workspace_id, name, columns=[*_COLUMNS, bad])
    assert response.status_code == status, f"{response.status_code} {response.text[:200]}"
    tables = api("GET", "/api/v1/tables", admin_token).json()
    assert not [t for t in tables if t["table_name"] == name], "a table was left behind"
