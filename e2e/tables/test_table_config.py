"""PATCH /tables/{id}/config changes column order and options, together or not at all."""

from __future__ import annotations

import time

from e2e_base import api


def _table(token, workspace_id):
    r = api("POST", "/api/v1/tables", token, json={
        "table_name": f"config-{time.time_ns()}", "workspace_id": workspace_id,
        "columns": [{"name": "Title", "type": "text"},
                    {"name": "Status", "type": "text", "options": {"display": "select"}}]})
    assert r.status_code == 201, r.text[:200]
    return r.json()["table_id"], [c["column_id"] for c in r.json()["columns"]]


def _columns(token, table_id):
    return api("GET", f"/api/v1/tables/{table_id}", token).json()["columns"]


def test_order_and_options_change_in_one_request(admin_token, workspace):
    table_id, (title, status) = _table(admin_token, workspace[0])
    options = {"display": "select", "choices": [{"value": "todo"}, {"value": "done"}]}
    r = api("PATCH", f"/api/v1/tables/{table_id}/config", admin_token,
            json={"col_order": [status, title], "columns": {status: {"options": options}}})
    assert r.status_code == 200, r.text[:200]
    first, second = _columns(admin_token, table_id)
    assert (first["column_id"], second["column_id"]) == (status, title)
    assert [c["value"] for c in first["options"]["choices"]] == ["todo", "done"]


def test_an_unknown_column_changes_nothing(admin_token, workspace):
    table_id, (_title, status) = _table(admin_token, workspace[0])
    before = _columns(admin_token, table_id)
    r = api("PATCH", f"/api/v1/tables/{table_id}/config", admin_token, json={"columns": {
        status: {"options": {"note": "x"}},
        "00000000-0000-0000-0000-000000000000": {"options": {"note": "y"}}}})
    assert r.status_code == 404, f"{r.status_code} {r.text[:200]}"
    assert _columns(admin_token, table_id) == before


def test_the_column_route_no_longer_takes_options(admin_token, workspace):
    table_id, (_title, status) = _table(admin_token, workspace[0])
    r = api("PATCH", f"/api/v1/tables/{table_id}/columns/{status}", admin_token, json={"options": {"note": "x"}})
    assert r.status_code == 422, f"{r.status_code} {r.text[:200]}"


def test_options_are_the_clients_own_and_stored_as_sent(admin_token, workspace):
    table_id, (title, _status) = _table(admin_token, workspace[0])
    options = {"anything": {"a client": [1, "two"]}, "display": "stars"}
    r = api("PATCH", f"/api/v1/tables/{table_id}/config", admin_token, json={"columns": {title: {"options": options}}})
    assert r.status_code == 200, r.text[:200]
    assert _columns(admin_token, table_id)[0]["options"] == options
