"""A limit applies only when the caller sets one: otherwise every row comes back."""

from __future__ import annotations

from e2e_base import api

# One more than the old default of 100, so a hidden default would show.
_MORE_THAN_OLD_DEFAULT = 101


def test_row_lists_are_whole_unless_a_limit_is_set(admin_token, pm_table):
    table_id, _ws_id, columns, _views = pm_table
    title = next(c["column_id"] for c in columns if c["name"] == "Title")
    for index in range(_MORE_THAN_OLD_DEFAULT):
        response = api("POST", f"/api/v1/tables/{table_id}/rows", admin_token,
                       json={"row_data": {title: f"row-{index}"}})
        assert response.status_code == 201, response.text[:200]

    def count(path: str) -> int:
        response = api("GET", path, admin_token)
        assert response.status_code == 200, f"{path}: {response.status_code} {response.text[:200]}"
        body = response.json()
        return len(body["items"] if isinstance(body, dict) else body)

    assert count(f"/api/v1/tables/{table_id}/rows") == _MORE_THAN_OLD_DEFAULT
    assert count(f"/api/v1/tables/{table_id}/rows?limit=5") == 5
    filtered = f"/api/v1/tables/{table_id}/rows?filter_json=%7B%7D"
    assert count(filtered) == _MORE_THAN_OLD_DEFAULT
    assert count(f"/api/v1/rows?table_ids=%5B{table_id}%5D") == _MORE_THAN_OLD_DEFAULT
    # No source at all: at least everything in this table is in the answer.
    assert count("/api/v1/rows") >= _MORE_THAN_OLD_DEFAULT
