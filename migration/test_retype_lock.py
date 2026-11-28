"""V85: an insert made while a column's type is changing is checked against the new type.

Two connections: one changes a column from text to int and holds the
transaction open, the other inserts "abc" into that column. The insert blocks
either way (its foreign key waits on the table row), so blocking proves
nothing; what matters is whether it is refused once the change commits.

The same race is then run with the lock removed from the trigger, which must
let the bad value in: without that control the probe could pass while testing
nothing.
"""

import json
import threading
import time

import psycopg2

_WORKSPACE = "55555555-5555-5555-5555-555555555555"
_COLUMN = "66666666-6666-6666-6666-666666666666"
_TRIGGER_FN = "public.trg_check_row_data_fn()"
_LOCK = "FOR KEY SHARE;"
_DEADLINE_SECONDS = 30


def _wait_until_blocked(cur, pid: int) -> None:
    deadline = time.monotonic() + _DEADLINE_SECONDS
    while time.monotonic() < deadline:
        cur.execute("SELECT wait_event_type = 'Lock' FROM pg_stat_activity WHERE pid = %s", (pid,))
        row = cur.fetchone()
        if row and row[0]:
            return
        time.sleep(0.02)
    raise RuntimeError("the concurrent insert never waited for the type change")


def _race(dsn: str, name: str) -> str:
    """Return 'refused' or 'accepted' for the insert that overlapped the type change."""
    config = {"columns": [{"column_id": _COLUMN, "name": "c", "type": "text", "options": {}}]}
    admin, changer, writer = psycopg2.connect(dsn), psycopg2.connect(dsn), psycopg2.connect(dsn)
    admin.autocommit = True
    outcome: list[str] = []
    try:
        with admin.cursor() as cur:
            cur.execute(
                "INSERT INTO public.tables (workspace_id, table_name, config) VALUES (%s, %s, %s) RETURNING table_id",
                (_WORKSPACE, name, json.dumps(config)),
            )
            table_id = cur.fetchone()[0]
        with changer.cursor() as cur:
            cur.execute(
                "SELECT public.update_column(%s::UUID, %s, %s, '{\"type\": \"int\"}'::JSONB, NULL)",
                (_WORKSPACE, table_id, _COLUMN),
            )

        def insert() -> None:
            try:
                with writer.cursor() as cur:
                    cur.execute(
                        "INSERT INTO public.rows (table_id, row_data) VALUES (%s, %s)",
                        (table_id, json.dumps({_COLUMN: "abc"})),
                    )
                writer.commit()
                outcome.append("accepted")
            except psycopg2.errors.InvalidParameterValue:
                outcome.append("refused")
            except Exception as exc:  # surfaced as the outcome so the probe reports it
                outcome.append(f"error: {exc}")

        thread = threading.Thread(target=insert, daemon=True)
        pid = writer.get_backend_pid()
        thread.start()
        with admin.cursor() as cur:
            _wait_until_blocked(cur, pid)
        changer.commit()
        thread.join(_DEADLINE_SECONDS)
        return outcome[0] if outcome else "error: the insert never finished"
    finally:
        changer.close()
        writer.close()
        admin.close()


def verify(psql_fn, dsn: str) -> list[str]:
    errors: list[str] = []
    psql_fn(f"INSERT INTO public.workspaces (workspace_id, workspace_name) VALUES ('{_WORKSPACE}', 'retype-probe');")
    conn = psycopg2.connect(dsn)
    conn.autocommit = True
    try:
        got = _race(dsn, "with_lock")
        if got != "refused":
            errors.append(f"RETYPE RACE: an overlapping insert of 'abc' into a new int column was {got} (V85)")

        with conn.cursor() as cur:
            cur.execute("SELECT pg_get_functiondef(%s::regprocedure)", (_TRIGGER_FN,))
            original = cur.fetchone()[0]
            if _LOCK not in original:
                errors.append(f"RETYPE RACE: {_TRIGGER_FN} no longer reads the column types {_LOCK} (V85)")
                return errors
            cur.execute(original.replace(_LOCK, ";"))
        try:
            control = _race(dsn, "without_lock")
        finally:
            with conn.cursor() as cur:
                cur.execute(original)
        if control != "accepted":
            errors.append(f"RETYPE RACE CONTROL: without the lock the insert was {control}; the probe tests nothing")
    except Exception as exc:  # report like every other probe instead of aborting the run
        errors.append(f"RETYPE RACE PROBE: {exc}")
    finally:
        conn.close()
        psql_fn(f"DELETE FROM public.workspaces WHERE workspace_id = '{_WORKSPACE}';")
    return errors
