"""V90: a column write that overlaps another one does not undo it.

Two connections: the first changes the columns and holds the transaction open,
the second starts its own change and blocks, then the first commits. The second
must work from the committed columns, not from what it could see before.
"""

import json
import threading
import time

import psycopg2

_WORKSPACE = "77777777-7777-7777-7777-777777777777"
_USER = "88888888-8888-8888-8888-888888888888"
_A = "aaaaaaaa-0000-0000-0000-000000000000"
_B = "bbbbbbbb-0000-0000-0000-000000000000"
_DEADLINE_SECONDS = 30

_ADD = "SELECT public.add_column(%(ws)s::UUID, %(table)s, 'added', 'text', '{}'::JSONB, NULL)"
_DELETE_A = "SELECT public.delete_column(%(ws)s::UUID, %(table)s, %(a)s, NULL)"
_DELETE_B = "SELECT public.delete_column(%(ws)s::UUID, %(table)s, %(b)s, NULL)"
_REORDER = "SELECT public.update_col_order(%(ws)s::UUID, %(table)s, jsonb_build_array(%(b)s::TEXT, %(a)s::TEXT), NULL)"

# name, first (held open), second (blocked), column names left, the second is refused
_CASES = [
    ("delete after add", _ADD, _DELETE_A, ["b", "added"], False),
    ("delete after delete", _DELETE_A, _DELETE_B, [], False),
    ("stale reorder after add", _ADD, _REORDER, ["a", "b", "added"], True),
]


def _wait_until_blocked(cur, pid: int) -> None:
    deadline = time.monotonic() + _DEADLINE_SECONDS
    while time.monotonic() < deadline:
        cur.execute("SELECT wait_event_type = 'Lock' FROM pg_stat_activity WHERE pid = %s", (pid,))
        row = cur.fetchone()
        if row and row[0]:
            return
        time.sleep(0.02)
    raise RuntimeError("the second column write never waited for the first")


def _race(dsn: str, name: str, first: str, second: str) -> tuple[list[str], str]:
    """Return the column names left and how the second write ended."""
    config = {"columns": [{"column_id": i, "name": n, "type": "text", "options": {}} for i, n in ((_A, "a"), (_B, "b"))]}
    admin, holder, waiter = psycopg2.connect(dsn), psycopg2.connect(dsn), psycopg2.connect(dsn)
    admin.autocommit = True
    outcome: list[str] = []
    try:
        with admin.cursor() as cur:
            cur.execute(
                "INSERT INTO public.tables (workspace_id, table_name, config) VALUES (%s, %s, %s) RETURNING table_id",
                (_WORKSPACE, name, json.dumps(config)),
            )
            args = {"ws": _WORKSPACE, "table": cur.fetchone()[0], "a": _A, "b": _B}
        # delete_column asks who is deleting before it touches an index.
        for conn in (holder, waiter):
            with conn.cursor() as cur:
                cur.execute("SELECT set_config('app.current_user_id', %s, FALSE)", (_USER,))
            conn.commit()
        with holder.cursor() as cur:
            cur.execute(first, args)

        def run_second() -> None:
            try:
                with waiter.cursor() as cur:
                    cur.execute(second, args)
                waiter.commit()
                outcome.append("done")
            except psycopg2.errors.InvalidParameterValue:
                outcome.append("refused")
            except Exception as exc:  # surfaced as the outcome so the probe reports it
                outcome.append(f"error: {exc}")

        thread = threading.Thread(target=run_second, daemon=True)
        pid = waiter.get_backend_pid()
        thread.start()
        with admin.cursor() as cur:
            _wait_until_blocked(cur, pid)
        holder.commit()
        thread.join(_DEADLINE_SECONDS)
        with admin.cursor() as cur:
            cur.execute("SELECT config -> 'columns' FROM public.tables WHERE table_id = %s", (args["table"],))
            names = [column["name"] for column in cur.fetchone()[0]]
        return names, outcome[0] if outcome else "error: the second write never finished"
    finally:
        holder.close()
        waiter.close()
        admin.close()


def verify(psql_fn, dsn: str) -> list[str]:
    errors: list[str] = []
    psql_fn(f"INSERT INTO auth.users (user_id, role) VALUES ('{_USER}', 'user');")
    psql_fn(f"INSERT INTO public.workspaces (workspace_id, workspace_name) VALUES ('{_WORKSPACE}', 'column-lock-probe');")
    psql_fn(
        "INSERT INTO public.workspace_members (workspace_id, user_id, action) VALUES "
        f"('{_WORKSPACE}', '{_USER}', 'read'), ('{_WORKSPACE}', '{_USER}', 'write');"
    )
    try:
        for index, (name, first, second, left, refused) in enumerate(_CASES):
            names, outcome = _race(dsn, f"column_lock_{index}", first, second)
            if names != left or outcome != ("refused" if refused else "done"):
                errors.append(f"COLUMN LOCK, {name}: columns {names} (want {left}), second write {outcome} (V90)")
    except Exception as exc:  # report like every other probe instead of aborting the run
        errors.append(f"COLUMN LOCK PROBE: {exc}")
    finally:
        psql_fn(f"DELETE FROM public.workspaces WHERE workspace_id = '{_WORKSPACE}';")
        psql_fn(f"DELETE FROM auth.users WHERE user_id = '{_USER}';")
    return errors
