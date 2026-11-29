"""One LQL query over several tables of a workspace, run against the database."""

from __future__ import annotations

from time import time_ns

from e2e_base import api, create_blank_table

_ROW_KEYS = {"table_id", "row_id", "row_data", "created_by", "updated_by", "created_at", "updated_at"}


def test_one_query_over_several_tables(admin_token):
    token = admin_token
    workspaces: list[str] = []

    def workspace() -> str:
        created = api("POST", "/api/v1/workspaces", token, json={"workspace_name": f"lql-multi-{time_ns()}"})
        assert created.status_code == 201, created.text[:200]
        workspaces.append(created.json()["workspace_id"])
        return workspaces[-1]

    def table(ws: str, name: str, columns: dict[str, str], rows: list[dict]) -> tuple[int, dict[str, str]]:
        table_id = int(create_blank_table(token, name, ws))
        ids = {}
        for column, kind in columns.items():
            r = api("POST", f"/api/v1/tables/{table_id}/columns", token, json={"name": column, "type": kind})
            assert r.status_code == 201, r.text[:200]
            ids[column] = next(c["column_id"] for c in r.json()["columns"] if c["name"] == column)
        for row in rows:
            data = {ids[column]: value for column, value in row.items()}
            r = api("POST", f"/api/v1/tables/{table_id}/rows", token, json={"row_data": data})
            assert r.status_code == 201, r.text[:200]
        return table_id, ids

    try:
        ws = workspace()
        tasks, task_cols = table(ws, "tasks", {"status": "text", "points": "int"},
                                 [{"status": "todo", "points": 3}, {"status": "done", "points": 10}])
        bugs, bug_cols = table(ws, "bugs", {"status": "text", "tags": "strings"},
                               [{"status": "todo", "tags": ["ui"]}])
        notes, _ = table(ws, "it's notes", {"body": "text"}, [{"body": "10:30 $1"}])
        # Same table names elsewhere: a selector must never reach them.
        table(workspace(), "tasks", {"status": "text"}, [{"status": "todo"}])

        def run(lql: str) -> list[dict]:
            r = api("POST", f"/api/v1/workspaces/{ws}/lql", token, json={"lql": lql})
            assert r.status_code == 200, f"{lql}: {r.status_code} {r.text[:300]}"
            return r.json()["rows"]

        every = run("table()")
        assert sorted(row["table_id"] for row in every) == sorted([tasks, tasks, bugs, notes])
        assert all(set(row) == _ROW_KEYS for row in every)
        assert all(set(row) == _ROW_KEYS for row in run('table("tasks")'))

        todo = run('table((t)->{"status" in t.columns}) | filter((r)->{r.status == "todo"})')
        assert sorted((row["table_id"], row["row_data"]) for row in todo) == sorted([
            (tasks, {task_cols["status"]: "todo", task_cols["points"]: 3}),
            (bugs, {bug_cols["status"]: "todo", bug_cols["tags"]: ["ui"]}),
        ])

        grouped = run('table() | filter((r)->{r.status == "todo"}) | group_by((r)->{r._table}) | aggregate(count())')
        assert sorted((row["dim_0"], row["count"] if "count" in row else row["measure"]) for row in grouped) == [
            ("bugs", 1), ("tasks", 1)]
        # A numeric result arrives as text, the same as for one table.
        total = run('table() | aggregate(@{"total": sum(r.points)})')[0]["total"]
        assert total == run('table("tasks") | aggregate(@{"total": sum(r.points)})')[0]["total"] == "13"
        assert run('table() | filter((r)->{"ui" in r.tags}) | aggregate(count())')[0]["measure"] == 1
        assert run('table() | filter((r)->{r._table == "it\'s notes"}) | aggregate(count())')[0]["measure"] == 1
        ordered = run('table((t)->{"points" in t.columns}) | sort(r.points)')
        assert [row["row_data"][task_cols["points"]] for row in ordered] == [3, 10]
        assert run('table((t)->{t.name == "absent"})') == []
        assert run('table((t)->{t.name == "absent"}) | aggregate(count())')[0]["measure"] == 0
    finally:
        for ws_id in workspaces:
            api("DELETE", f"/api/v1/workspaces/{ws_id}", token)
