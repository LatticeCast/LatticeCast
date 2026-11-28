"""LQL over double, int, strings and bucket(): the answers match what the cells hold."""

from __future__ import annotations

from time import time_ns

import pytest

from e2e_base import api, create_blank_table, epoch_ms

# name, price (double), qty (int), tags (strings), at (int, epoch ms)
_ROWS = (
    ("x", 2.5, 1, ["a", "b"], "2026-01-31T23:30:00Z"),
    ("y", 10.0, 2, ["b"], "2026-02-01T00:30:00Z"),
    ("z", -0.5, 10, [], "2026-02-15T12:00:00Z"),
    ("due 10:30", None, None, None, None),  # a colon, and every other cell empty
)


@pytest.fixture(scope="module")
def items(admin_token):
    """A workspace holding one table, queried read-only by every test here."""
    token = admin_token
    created = api("POST", "/api/v1/workspaces", token, json={"workspace_name": f"lql-types-{time_ns()}"})
    assert created.status_code == 201, created.text[:200]
    workspace_id = created.json()["workspace_id"]
    try:
        table_id = create_blank_table(token, "items", workspace_id)
        ids = {}
        for name, kind in (("name", "text"), ("price", "double"), ("qty", "int"), ("tags", "strings"), ("at", "int")):
            r = api("POST", f"/api/v1/tables/{table_id}/columns", token, json={"name": name, "type": kind})
            assert r.status_code == 201, r.text[:200]
            ids[name] = next(c["column_id"] for c in r.json()["columns"] if c["name"] == name)
        for name, price, qty, tags, at in _ROWS:
            values = {"name": name, "price": price, "qty": qty, "tags": tags, "at": at and epoch_ms(at)}
            data = {ids[key]: value for key, value in values.items() if value is not None}
            r = api("POST", f"/api/v1/tables/{table_id}/rows", token, json={"row_data": data})
            assert r.status_code == 201, r.text[:200]

        def run(stages: str):
            return api(
                "POST", f"/api/v1/workspaces/{workspace_id}/lql", token, json={"lql": f'table("items") | {stages}'}
            )

        yield run, ids
    finally:
        api("DELETE", f"/api/v1/workspaces/{workspace_id}", token)


def _rows(run, stages: str) -> list[dict]:
    r = run(stages)
    assert r.status_code == 200, f"{stages}: {r.status_code} {r.text[:200]}"
    return r.json()["rows"]


@pytest.mark.parametrize(
    "condition, matches",
    [
        ("r.price < 10", 2),
        ("r.price > -1", 3),
        ("r.price == 2.5", 1),
        ('r.price == "2.5"', 1),
        ("r.price == -0.5", 1),
        ("r.price != 2.5", 2),  # an empty cell matches no comparison
        ("r.price in @[2.5, 10]", 2),
        ("r.qty == 2", 1),
        ("r.qty in @[1, 10]", 2),
        ('r.qty == 1 && r.name == "x"', 1),
        ('"a" in r.tags', 1),
        ('"b" in r.tags', 2),
        ('"a" in r.tags && "b" in r.tags', 1),
        ('"a" in r.tags || r.qty == 10', 2),
        ('!("b" in r.tags)', 2),
        ('"nope" in r.tags', 0),
        ('r.name == "due 10:30"', 1),
        ('r.name != "due 10:30"', 3),
        (r'r.name == ":x"', 0),
    ],
)
def test_filter_counts(items, condition, matches):
    run, _ = items
    rows = _rows(run, f"filter((r) -> {{ {condition} }}) | aggregate(count())")
    assert rows == [{"measure": matches}], condition


@pytest.mark.parametrize(
    "condition",
    ['r.tags == "a"', 'r.tags != "a"', 'r.tags in @["a"]', '"a" in r.name', 'r.price == "abc"'],
)
def test_a_comparison_that_cannot_be_meant_is_an_error_not_a_wrong_count(items, condition):
    run, _ = items
    r = run(f"filter((r) -> {{ {condition} }}) | aggregate(count())")
    assert r.status_code == 400, f"{condition}: {r.status_code} {r.text[:200]}"


def test_double_aggregates(items):
    run, _ = items
    (row,) = _rows(
        run,
        'aggregate(@{"sum": sum(r.price), "avg": avg(r.price), "min": min(r.price), "max": max(r.price)})',
    )
    # numeric results arrive as strings
    assert {name: float(value) for name, value in row.items()} == {"sum": 12.0, "avg": 4.0, "min": -0.5, "max": 10.0}


@pytest.mark.parametrize("column, ascending", [("price", [-0.5, 2.5, 10]), ("qty", [1, 2, 10])])
def test_number_columns_sort_by_value(items, column, ascending):
    run, ids = items
    found = [row["row_data"].get(ids[column]) for row in _rows(run, f"sort(r.{column})")]
    assert found == [*ascending, None]


def test_number_groups_order_by_value(items):
    run, _ = items
    rows = _rows(run, 'group_by((r) -> { r.qty }) | aggregate(count()) | sort_asc("dim_0")')
    assert [row["dim_0"] and float(row["dim_0"]) for row in rows] == [1, 2, 10, None]


def test_bucket_splits_by_utc_month_and_day(items):
    run, _ = items
    months = _rows(run, 'group_by((r) -> { r.at | bucket("month") }) | aggregate(count()) | sort_asc("dim_0")')
    assert [(row["dim_0"], row["measure"]) for row in months] == [
        ("2026-01-01T00:00:00", 1),
        ("2026-02-01T00:00:00", 2),
        (None, 1),
    ]
    # 23:30 and 00:30 UTC, an hour apart, fall on different days.
    days = _rows(run, 'group_by((r) -> { r.at | bucket("day") }) | aggregate(sum(r.price)) | sort_asc("dim_0")')
    assert [(row["dim_0"], row["measure"] and float(row["measure"])) for row in days] == [
        ("2026-01-31T00:00:00", 2.5),
        ("2026-02-01T00:00:00", 10.0),
        ("2026-02-15T00:00:00", -0.5),
        (None, None),
    ]


def test_bucket_with_having_and_a_virtual_column(items):
    run, _ = items
    busy = _rows(
        run, 'group_by((r) -> { r.at | bucket("month") }) | aggregate(count()) | having((g) -> { g.measure > 1 })'
    )
    assert busy == [{"dim_0": "2026-02-01T00:00:00", "measure": 2}]
    virtual = _rows(
        run,
        'with_column("m", (r) -> { r.at | bucket("month") }) | group_by((r) -> { r.m }) | aggregate(count())',
    )
    assert sorted(row["measure"] for row in virtual) == [1, 1, 2]


def test_bucket_refuses_a_double(items):
    run, _ = items
    r = run('group_by((r) -> { r.price | bucket("month") }) | aggregate(count())')
    assert r.status_code == 400 and "bucket()" in r.text, f"{r.status_code} {r.text[:200]}"
