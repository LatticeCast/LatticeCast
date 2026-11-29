# src/repository/table_schema.py
#
# A table's schema is its columns, held in tables.config. PG functions own the
# atomic writes; this repo is a thin pass-through.

import json
from typing import Any
from uuid import UUID

from sqlalchemy import text as sa_text

from repository._base import RLSRepository


def schema_from_config(config: dict[str, Any]) -> dict[str, Any]:
    """The same schema shape for a single table or a list of them."""
    return {"columns": config.get("columns", []) or []}


class TableSchemaRepository(RLSRepository):
    async def get_tables_schema(self, workspace_id: UUID, table_id: int) -> dict[str, Any]:
        """Return {columns}, as every column mutation does (server is SSOT)."""
        result = await self._execute(
            sa_text("SELECT config FROM public.tables WHERE workspace_id = CAST(:ws AS uuid) AND table_id = :tid"),
            {"ws": str(workspace_id), "tid": table_id},
        )
        row = result.first()
        cfg: dict[str, Any] = {}
        if row and isinstance(row[0], dict):
            cfg = row[0]
        return schema_from_config(cfg)

    async def update_config(
        self,
        workspace_id: UUID,
        table_id: int,
        col_order: list[str] | None,
        column_options: dict[str, dict[str, Any]],
        updated_by: UUID,
    ) -> dict[str, Any]:
        """Change how the columns are arranged and described, in one transaction."""
        common = {"ws": str(workspace_id), "tid": table_id, "by": str(updated_by)}
        for column_id, options in column_options.items():
            await self.session.execute(
                sa_text("SELECT update_column(CAST(:ws AS uuid), :tid, :cid, CAST(:patch AS jsonb), CAST(:by AS uuid))"),
                {**common, "cid": column_id, "patch": json.dumps({"options": options})},
            )
        if col_order is not None:
            await self.session.execute(
                sa_text("SELECT update_col_order(CAST(:ws AS uuid), :tid, CAST(:order AS jsonb), CAST(:by AS uuid))"),
                {**common, "order": json.dumps(col_order)},
            )
        await self.session.commit()
        return await self.get_tables_schema(workspace_id, table_id)

    async def add_column(
        self,
        workspace_id: UUID,
        table_id: int,
        name: str,
        col_type: str,
        options: dict[str, Any],
        created_by: UUID,
    ) -> dict[str, Any]:
        await self.session.execute(
            sa_text(
                "SELECT add_column(CAST(:ws AS uuid), :tid, :name, :type, CAST(:opts AS jsonb), CAST(:by AS uuid))"
            ),
            {
                "ws": str(workspace_id),
                "tid": table_id,
                "name": name,
                "type": col_type,
                "opts": json.dumps(options),
                "by": str(created_by),
            },
        )
        await self.session.commit()
        return await self.get_tables_schema(workspace_id, table_id)

    async def update_column(
        self,
        workspace_id: UUID,
        table_id: int,
        column_id: str,
        patch: dict[str, Any],
        updated_by: UUID,
    ) -> dict[str, Any]:
        # V13 update_column takes column_id as TEXT (not UUID) — it indexes
        # into the columns JSONB array by string match on column_id.
        await self.session.execute(
            sa_text("SELECT update_column(CAST(:ws AS uuid), :tid, :cid, CAST(:patch AS jsonb), CAST(:by AS uuid))"),
            {
                "ws": str(workspace_id),
                "tid": table_id,
                "cid": column_id,
                "patch": json.dumps(patch),
                "by": str(updated_by),
            },
        )
        await self.session.commit()
        return await self.get_tables_schema(workspace_id, table_id)

    async def delete_column(
        self,
        workspace_id: UUID,
        table_id: int,
        column_id: str,
        deleted_by: UUID,
    ) -> dict[str, Any]:
        await self.session.execute(
            sa_text("SELECT delete_column(CAST(:ws AS uuid), :tid, :cid, CAST(:by AS uuid))"),
            {
                "ws": str(workspace_id),
                "tid": table_id,
                "cid": column_id,
                "by": str(deleted_by),
            },
        )
        await self.session.commit()
        return await self.get_tables_schema(workspace_id, table_id)
