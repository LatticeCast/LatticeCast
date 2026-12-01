"""Import Template adds and updates columns; it never deletes one, and a bad file changes nothing."""

from __future__ import annotations

import json
from time import time_ns

from playwright.sync_api import expect

from e2e_base import BASE, api, create_blank_table


def _setup(token, ws_name):
    table_id = create_blank_table(token, f"import_{time_ns()}", ws_name)
    for name, kind in (("Title", "text"), ("count", "int"), ("extra", "text")):
        r = api("POST", f"/api/v1/tables/{table_id}/columns", token, json={"name": name, "type": kind})
        assert r.status_code == 201, r.text[:200]
    ids = {c["name"]: c["column_id"] for c in r.json()["columns"]}
    r = api("POST", f"/api/v1/tables/{table_id}/rows", token,
            json={"row_data": {ids["Title"]: "kept", ids["count"]: 5, ids["extra"]: "also kept"}})
    assert r.status_code == 201, r.text[:200]
    return table_id, ids


def _columns(token, table_id):
    return api("GET", f"/api/v1/tables/{table_id}", token).json()["columns"]


def _choose(page, ws_name, table_id, template):
    page.goto(f"{BASE}/{ws_name}/{table_id}", wait_until="domcontentloaded")
    page.get_by_test_id("toolbar-import-template-btn").click()
    page.locator("#template-file").set_input_files(
        files=[{"name": "template.json", "mimeType": "application/json", "buffer": json.dumps(template).encode()}])


def test_import_keeps_every_column_and_cell(authed_page, workspace, admin_token):
    page = authed_page
    table_id, ids = _setup(admin_token, workspace[1])
    template = [
        {"name": "count", "type": "int", "options": {"note": "how many"}},
        {"name": "title", "type": "text", "options": {}},
        {"name": "added", "type": "strings", "options": {}},
    ]
    _choose(page, workspace[1], table_id, template)
    expect(page.get_by_role("dialog", name="Import template")).to_have_count(0)

    columns = _columns(admin_token, table_id)
    assert [c["name"] for c in columns] == ["count", "Title", "added", "extra"], columns
    assert [c["column_id"] for c in columns if c["name"] != "added"] == [ids["count"], ids["Title"], ids["extra"]]
    assert columns[0]["options"] == {"note": "how many"}
    row = api("GET", f"/api/v1/tables/{table_id}/rows", admin_token).json()[0]["row_data"]
    assert row == {ids["Title"]: "kept", ids["count"]: 5, ids["extra"]: "also kept"}


def test_a_bad_file_changes_nothing(authed_page, workspace, admin_token):
    page = authed_page
    table_id, _ = _setup(admin_token, workspace[1])
    before = _columns(admin_token, table_id)
    _choose(page, workspace[1], table_id, [{"name": "new", "type": "text"}, {"name": "x", "type": "date"}])
    expect(page.get_by_text("column 2 has an unknown type")).to_be_visible()
    assert _columns(admin_token, table_id) == before
