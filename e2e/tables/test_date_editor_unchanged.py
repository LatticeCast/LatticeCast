"""Opening a date editor and leaving it without a change keeps the stored instant."""

from __future__ import annotations

import re
from time import time_ns

from playwright.sync_api import expect

from e2e_base import BASE, api, column_body, create_blank_table

# Not on a minute boundary: an editor that wrote back what it shows would move it.
INSTANT = 1798718430123


def _setup(token, ws_name):
    name = f"dates_{time_ns()}"
    table_id = create_blank_table(token, name, ws_name)
    for column, reading in (("note", "text"), ("day", "date"), ("moment", "datetime")):
        r = api("POST", f"/api/v1/tables/{table_id}/columns", token, json=column_body(column, reading))
        assert r.status_code == 201, r.text[:200]
    ids = {c["name"]: c["column_id"] for c in r.json()["columns"]}
    r = api("POST", f"/api/v1/tables/{table_id}/rows", token,
            json={"row_data": {ids["note"]: "before", ids["day"]: INSTANT, ids["moment"]: INSTANT}})
    assert r.status_code == 201, r.text[:200]
    return table_id, r.json()["row_id"], ids


def _row(token, table_id, row_id):
    return api("GET", f"/api/v1/tables/{table_id}/rows/{row_id}", token).json()["row_data"]


def _track_writes(page, row_id):
    written: list[str] = []
    page.on("request", lambda req: written.extend(req.post_data_json["row_data"])
            if req.method == "PATCH" and req.url.endswith(f"/rows/{row_id}") else None)
    return written


def test_grid_editor_left_untouched_writes_nothing(authed_page, workspace, admin_token):
    page = authed_page
    table_id, row_id, ids = _setup(admin_token, workspace[1])
    written = _track_writes(page, row_id)
    page.goto(f"{BASE}/{workspace[1]}/{table_id}", wait_until="domcontentloaded")
    row = page.get_by_test_id(f"grid-row-{row_id}")
    for kind, column in (("date", "day"), ("datetime-local", "moment")):
        row.locator("td").filter(has_text="2026-12-31").nth(0 if column == "day" else 1).click()
        editor = row.locator(f'input[type="{kind}"]')
        expect(editor).not_to_have_value("")
        editor.blur()
        expect(editor).to_have_count(0)

    # Writes are sent in order, so once this one answers, an earlier one would have been seen.
    row.locator("td").filter(has_text="before").click()
    note = row.locator('input[type="text"]')
    note.fill("after")
    with page.expect_response(lambda resp: resp.request.method == "PATCH" and resp.url.endswith(f"/rows/{row_id}")):
        note.press("Enter")
    assert written == [ids["note"]], written
    stored = _row(admin_token, table_id, row_id)
    assert (stored[ids["day"]], stored[ids["moment"]]) == (INSTANT, INSTANT)


def test_row_panel_editor_left_untouched_writes_nothing(authed_page, workspace, admin_token):
    page = authed_page
    table_id, row_id, ids = _setup(admin_token, workspace[1])
    written = _track_writes(page, row_id)
    page.goto(f"{BASE}/{workspace[1]}/{table_id}", wait_until="domcontentloaded")
    page.get_by_test_id(f"grid-expand-row-{row_id}-btn").click()
    page.get_by_test_id("row-panel-close-btn").wait_for(state="visible")
    for kind, shown in (("date", r"^2026-12-31$"), ("datetime-local", r"^2026-12-31 \d\d:\d\d$")):
        # The panel is above the grid, so its button is the last with that text.
        page.get_by_role("button", name=re.compile(shown)).last.click()
        editor = page.locator(f'input[type="{kind}"]')
        expect(editor).not_to_have_value("")
        editor.blur()
        expect(editor).to_have_count(0)
    assert written == [], written
    stored = _row(admin_token, table_id, row_id)
    assert (stored[ids["day"]], stored[ids["moment"]]) == (INSTANT, INSTANT)
