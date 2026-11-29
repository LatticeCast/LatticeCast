"""GET /tables returns every table's columns with one query."""

import asyncio
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from router.api.tables.crud import list_tables


def _result(mappings=None):
    result = MagicMock()
    result.mappings.return_value.all.return_value = mappings or []
    return result


def test_list_tables_reads_all_workspaces_in_one_query():
    workspace_a, workspace_b = uuid4(), uuid4()
    now = datetime.now(UTC)
    table_rows = [
        {
            "workspace_id": workspace_a,
            "table_id": 11,
            "table_name": "first",
            "config": {"columns": [{"column_id": "title"}]},
            "created_at": now,
            "updated_at": now,
        },
        {
            "workspace_id": workspace_b,
            "table_id": 12,
            "table_name": "second",
            "config": {},
            "created_at": now,
            "updated_at": now,
        },
    ]
    session = AsyncMock()
    session.execute.return_value = _result(table_rows)
    with patch("repository._base.reapply_rls_context", new_callable=AsyncMock):
        response = asyncio.run(list_tables(None, session))

    assert session.execute.await_count == 1
    assert [table["table_id"] for table in response] == [11, 12]
    assert response[0]["columns"] == [{"column_id": "title"}]
    assert response[1]["columns"] == []
    assert "views" not in response[0]
