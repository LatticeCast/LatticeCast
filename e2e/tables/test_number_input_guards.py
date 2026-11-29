"""A number that cannot be stored is refused visibly: CSV import creates nothing, a cell keeps its value."""

from __future__ import annotations

from time import time_ns

from playwright.sync_api import expect

from e2e_base import client_api, BASE, api, create_blank_table

TOO_BIG = "9007199254740993"  # above 2^53: JavaScript cannot carry it exactly


def _setup(token, ws_name):
    table_id = create_blank_table(token, f"guard_{time_ns()}", ws_name)
    r = api("POST", f"/api/v1/tables/{table_id}/columns", token, json={"name": "count", "type": "int"})
    assert r.status_code == 201, r.text[:200]
    column = r.json()["columns"][0]["column_id"]
    r = client_api("POST", f"/api/v1/tables/{table_id}/views", token, json={"name": "Grid", "type": "table"})
    assert r.status_code == 201, r.text[:200]
    return table_id, column


def _open(page, ws_name, table_id):
    page.goto(f"{BASE}/{ws_name}/{table_id}", wait_until="domcontentloaded")
    page.get_by_test_id("view-tab-Grid").click()


def _table_state(token, table_id):
    columns = api("GET", f"/api/v1/tables/{table_id}", token).json()["columns"]
    rows = api("GET", f"/api/v1/tables/{table_id}/rows", token).json()
    return [c["name"] for c in columns], rows


def test_csv_with_a_bad_number_creates_nothing(authed_page, workspace, admin_token):
    page, token = authed_page, admin_token
    _, ws_name = workspace
    table_id, _ = _setup(token, ws_name)
    _open(page, ws_name, table_id)

    # Line 3 holds a fraction; the file also names a new column.
    csv = b"count,extra{{text}}\n1,a\n2.5,b\n"
    page.locator('input[type="file"][accept=".csv"]').set_input_files(
        files=[{"name": "bad.csv", "mimeType": "text/csv", "buffer": csv}]
    )
    page.get_by_role("button", name="Import 2 rows").click()
    expect(page.get_by_text('line 3, column "count"')).to_be_visible()

    names, rows = _table_state(token, table_id)
    assert names == ["count"], f"a column was created before the file was rejected: {names}"
    assert rows == [], f"rows were created before the file was rejected: {rows}"


def test_row_panel_saves_a_number_and_refuses_what_it_cannot_carry(authed_page, workspace, admin_token):
    page, token = authed_page, admin_token
    _, ws_name = workspace
    table_id, column = _setup(token, ws_name)
    r = api("POST", f"/api/v1/tables/{table_id}/rows", token, json={"row_data": {column: 7}})
    assert r.status_code == 201, r.text[:200]
    row_id = r.json()["row_id"]
    row_path = f"/api/v1/tables/{table_id}/rows/{row_id}"
    _open(page, ws_name, table_id)
    page.get_by_test_id(f"grid-expand-row-{row_id}-btn").click()
    page.get_by_test_id("row-panel-close-btn").wait_for(state="visible")
    panel_input = page.locator('input[type="number"]')

    def edit(shown: str, typed: str):
        page.get_by_role("button", name=shown, exact=True).last.click()
        panel_input.fill(typed)

    # An ordinary edit is saved.
    edit("7", "8")
    with page.expect_response(lambda resp: resp.request.method == "PATCH" and resp.url.endswith(f"/rows/{row_id}")) as sent:
        panel_input.press("Enter")
    assert sent.value.status == 200, sent.value.status
    assert api("GET", row_path, token).json()["row_data"][column] == 8

    # A number JavaScript would round is refused in the panel and nothing is sent.
    edit("8", TOO_BIG)
    panel_input.press("Enter")
    expect(page.get_by_test_id("row-panel-edit-error")).to_contain_text("too large")
    assert api("GET", row_path, token).json()["row_data"][column] == 8
