"""
Tests for the workspace LQL endpoint and DashboardRepository.

  POST /api/v1/workspaces/{workspace_id}/lql

Unit tests:  mock AsyncSession; verify execute() behavior.
Integration: requires live stack (INTEGRATION_TESTS=1).

Run inside Docker:
    docker compose exec -T backend python -m pytest tests/test_dashboard.py -v
"""

from __future__ import annotations

import asyncio
import json
import os
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from repository.dashboard import DashboardRepository


def _run(coro):
    return asyncio.run(coro)


# ---------------------------------------------------------------------------
# Unit tests — no live services
# ---------------------------------------------------------------------------


class TestExecute:
    """DashboardRepository.execute() hands the compiled SQL to the driver unparsed."""

    def _make_session(self, rows: list[dict]) -> tuple[AsyncMock, AsyncMock]:
        result_mock = MagicMock()
        result_mock.mappings.return_value.all.return_value = rows
        connection = AsyncMock()
        connection.exec_driver_sql = AsyncMock(return_value=result_mock)
        session = AsyncMock()
        session.connection = AsyncMock(return_value=connection)
        return session, connection

    def test_execute_converts_mappings_to_dicts(self):
        async def _run_test():
            session, _ = self._make_session([{"measure": 5}, {"measure": 3}])
            rows = await DashboardRepository.execute(session, "SELECT 1", {})
            assert rows == [{"measure": 5}, {"measure": 3}]

        _run(_run_test())

    def test_only_the_workspace_is_bound_and_literals_keep_their_colons(self):
        async def _run_test():
            session, connection = self._make_session([])
            sql = """SELECT 1 WHERE w = CAST(:workspace_id AS uuid) AND d @> '{"q":2}' AND n = ':x'"""
            await DashboardRepository.execute(session, sql, {"workspace_id": "ws"})
            connection.exec_driver_sql.assert_awaited_once_with(
                """SELECT 1 WHERE w = CAST($1 AS uuid) AND d @> '{"q":2}' AND n = ':x'""",
                ("ws",),
            )

        _run(_run_test())


# ---------------------------------------------------------------------------
# Integration tests — require live backend stack (DB)
# ---------------------------------------------------------------------------

BACKEND_URL = os.environ.get("BASE_URL", "http://localhost:13491")
BACKEND_LIVE = os.environ.get("INTEGRATION_TESTS", "0") == "1"

_skip_integration = pytest.mark.skipif(
    not BACKEND_LIVE,
    reason="Set INTEGRATION_TESTS=1 to run against a live stack",
)


async def _lattice_auth_headers(client) -> dict:
    """Password login as the dev seed user, return Bearer headers with a signed JWT."""
    resp = await client.post(
        "/api/v1/login/password",
        json={"user_name": os.environ.get("E2E_USER", "lattice"), "password": os.environ.get("E2E_PASS", "")},
    )
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


@_skip_integration
class TestWorkspaceLQLEndpoint:
    """Integration tests for the workspace-scoped HTTP API."""

    def test_unreadable_workspace_returns_404(self):
        async def _run_test():
            async with httpx.AsyncClient(base_url=BACKEND_URL) as client:
                headers = await _lattice_auth_headers(client)
                response = await client.post(
                    "/api/v1/workspaces/00000000-0000-0000-0000-000000000123/lql",
                    json={"lql": 'table("Tasks")'},
                    headers=headers,
                )
                assert response.status_code == 404

        _run(_run_test())

    def test_invalid_lql_returns_400(self):
        async def _run_test():
            async with httpx.AsyncClient(base_url=BACKEND_URL) as client:
                headers = await _lattice_auth_headers(client)
                workspaces = await client.get("/api/v1/workspaces", headers=headers)
                assert workspaces.status_code == 200
                workspace_id = workspaces.json()[0]["workspace_id"]

                response = await client.post(
                    f"/api/v1/workspaces/{workspace_id}/lql",
                    json={"lql": "this is not valid lql !!!!"},
                    headers=headers,
                )
                assert response.status_code == 400

        _run(_run_test())

    def test_query_can_name_any_table_in_workspace(self):
        async def _run_test():
            async with httpx.AsyncClient(base_url=BACKEND_URL) as client:
                headers = await _lattice_auth_headers(client)
                tables = await client.get("/api/v1/tables", headers=headers)
                assert tables.status_code == 200
                assert tables.json(), "Seed data must provide a readable table"
                table = tables.json()[0]
                workspace_id = table["workspace_id"]
                lql = f"table({json.dumps(table['table_name'])}) | aggregate(count())"

                response = await client.post(
                    f"/api/v1/workspaces/{workspace_id}/lql",
                    json={"lql": lql},
                    headers=headers,
                )
                assert response.status_code == 200, response.text
                assert isinstance(response.json()["rows"], list)

        _run(_run_test())

