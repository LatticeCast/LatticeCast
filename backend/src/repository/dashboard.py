from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

# How LatticeQL writes its one parameter.
_WORKSPACE = "CAST(:workspace_id AS uuid)"


class DashboardRepository:
    @staticmethod
    async def execute(
        session: AsyncSession,
        sql: str,
        params: dict[str, Any],
    ) -> list[dict[str, Any]]:
        """Execute a pre-compiled LatticeQL query and return rows as dicts.

        The SQL carries the caller's values as literals (``{"qty":2}``,
        ``'10:30'``), so it goes to the driver unparsed: SQLAlchemy's text()
        reads a colon inside a literal as a bind parameter.
        """
        connection = await session.connection()
        result = await connection.exec_driver_sql(
            sql.replace(_WORKSPACE, "CAST($1 AS uuid)"),
            (params["workspace_id"],) if _WORKSPACE in sql else (),
        )
        return [dict(row) for row in result.mappings().all()]
