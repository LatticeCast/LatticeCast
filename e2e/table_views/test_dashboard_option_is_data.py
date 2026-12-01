"""A chart option stored by one member cannot run script in the browser of another."""

from __future__ import annotations

from time import time_ns

from playwright.sync_api import expect

from e2e_base import BASE, api, create_blank_table, create_view

PAYLOAD = "<img src=x onerror=\"window.__ran=true\">"


def test_a_tooltip_formatter_is_drawn_not_executed(authed_page, workspace, admin_token):
    page = authed_page
    name = f"chart_{time_ns()}"
    table_id = create_blank_table(admin_token, name, workspace[1])
    r = api("POST", f"/api/v1/tables/{table_id}/columns", admin_token, json={"name": "stage", "type": "text"})
    column = r.json()["columns"][0]["column_id"]
    api("POST", f"/api/v1/tables/{table_id}/rows", admin_token, json={"row_data": {column: "lead"}})
    option = {
        "dataset": [{"$inject": "rows"}],
        "xAxis": {"type": "category"},
        "yAxis": {"type": "value"},
        "tooltip": {"trigger": "axis", "formatter": PAYLOAD},
        "series": [{"type": "bar", "encode": {"x": "dim_0", "y": "count"}}],
    }
    block = {"kind": "chart", "title": "By stage", "echarts": option,
             "lql": f'table("{name}") | group_by((r)->{{r.stage}}) | aggregate(count())'}
    create_view(admin_token, table_id, "Dash", "dashboard",
                {"layout": [{"id": "b", "x": 0, "y": 0, "w": 12, "h": 4}], "blocks": {"b": block}})

    page.goto(f"{BASE}/{workspace[1]}/{table_id}", wait_until="domcontentloaded")
    page.get_by_test_id("view-tab-Dash").click()
    chart = page.get_by_test_id("block-chart")
    expect(chart).to_have_attribute("data-status", "loaded")
    canvas = chart.locator("canvas").first
    box = canvas.bounding_box()
    for fraction in (0.3, 0.5, 0.7):
        page.mouse.move(box["x"] + box["width"] * fraction, box["y"] + box["height"] * 0.6)
    # An image that fails after the hover reports after any the tooltip could have made.
    page.evaluate("() => new Promise((done) => { const i = new Image(); i.onerror = done; i.src = 'data:,'; })")
    assert page.evaluate("() => window.__ran === true") is False
