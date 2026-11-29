# src/repository/row.py
import json
from typing import Any
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from core.db import reapply_rls_context
from models.row import Row, RowPut, RowUpdate


class RowRepository:
    """Rows are addressed by (table_id, row_id).

    ``workspace_id`` is still the caller's claim — the PostgreSQL functions
    check it against the parent table before touching anything — but it is not
    a column to filter on: the table owns that fact once.
    """

    def __init__(self, session: AsyncSession):
        self.session = session

    async def create(
        self,
        workspace_id: UUID,
        table_id: int,
        row_data: dict[str, Any] | None = None,
        created_by: UUID | None = None,
        updated_by: UUID | None = None,
    ) -> Row:
        await self.session.execute(
            text("SELECT public._validate_row_data_mutation(:ws, :tid, CAST(:data AS jsonb))"),
            {"ws": str(workspace_id), "tid": table_id, "data": json.dumps(row_data or {})},
        )
        # Use raw INSERT + RETURNING because PG trigger sets row_id
        # and SQLAlchemy can't track the PK change from 0 → actual value
        result = await self.session.execute(
            text("""
                INSERT INTO rows (table_id, row_data, created_by, updated_by)
                VALUES (:table_id, CAST(:row_data AS jsonb), :created_by, :updated_by)
                RETURNING table_id, row_id, row_data, created_by, updated_by, created_at, updated_at
            """),
            {
                "table_id": table_id,
                "row_data": json.dumps(row_data or {}),
                "created_by": str(created_by) if created_by else None,
                "updated_by": str(updated_by) if updated_by else None,
            },
        )
        await self.session.commit()
        r = result.mappings().one()
        return Row(
            table_id=r["table_id"],
            row_id=r["row_id"],
            row_data=r["row_data"],
            created_by=r["created_by"],
            updated_by=r["updated_by"],
            created_at=r["created_at"],
            updated_at=r["updated_at"],
        )

    async def get_by_number(self, table_id: int, row_id: int) -> Row | None:
        statement = select(Row).where(Row.table_id == table_id, Row.row_id == row_id)
        result = await self.session.execute(statement.execution_options(populate_existing=True))
        return result.scalar_one_or_none()

    async def lock_for_write(self, table_id: int, row_id: int) -> Row:
        """Lock the parent table before the row, then check UPDATE permission.

        Workspace deletion cascades from tables to rows. Taking a row lock
        first can deadlock with that cascade when a later FK check needs a
        KEY SHARE lock on tables. Keep this order for every row mutation.
        """
        await self.session.execute(
            text("SELECT 1 FROM public.tables WHERE table_id = :tid FOR KEY SHARE"),
            {"tid": table_id},
        )
        # The no-op UPDATE acquires a row lock and applies the write policy;
        # SELECT FOR UPDATE would only check read permission.
        result = await self.session.execute(
            select(Row)
            .from_statement(
                text("""
                UPDATE public.rows SET row_data = row_data
                WHERE table_id = :tid AND row_id = :rid
                RETURNING *
            """)
            )
            .execution_options(populate_existing=True),
            {"tid": table_id, "rid": row_id},
        )
        row = result.scalar_one_or_none()
        if row is None:
            raise HTTPException(status_code=403, detail="Row write permission required")
        return row

    async def list_by_table(
        self, table_id: int, offset: int = 0, limit: int | None = None, sort: str = "desc"
    ) -> list[Row]:
        order = Row.row_id.desc() if sort == "desc" else Row.row_id.asc()
        statement = select(Row).where(Row.table_id == table_id).order_by(order).offset(offset).limit(limit)
        result = await self.session.execute(statement)
        return list(result.scalars().all())

    async def query_rows(
        self,
        table_ids: list[int] | None,
        workspace_ids: list[UUID] | None,
        page: int | None,
        page_size: int | None,
        sort_by: str,
        desc: bool,
        filter_json: dict[str, Any],
        include_total: bool,
    ) -> dict[str, Any]:
        """Call the RLS-scoped PostgreSQL query function without ORM hydration."""
        await reapply_rls_context(self.session)
        result = await self.session.execute(
            text("""
                SELECT public.query_rows(
                    CAST(:table_ids AS BIGINT[]),
                    CAST(:workspace_ids AS UUID[]),
                    CAST(:page AS INTEGER),
                    CAST(:page_size AS INTEGER),
                    CAST(:sort_by AS TEXT),
                    CAST(:desc AS BOOLEAN),
                    CAST(:filter_json AS JSONB),
                    CAST(:include_total AS BOOLEAN)
                )
            """),
            {
                "table_ids": table_ids,
                "workspace_ids": workspace_ids,
                "page": page,
                "page_size": page_size,
                "sort_by": sort_by,
                "desc": desc,
                "filter_json": json.dumps(filter_json),
                "include_total": include_total,
            },
        )
        return result.scalar_one()

    async def patch_row(self, workspace_id: UUID, row: Row, data: RowUpdate, updated_by: UUID | None = None) -> Row:
        """Pass a partial non-blob patch directly to PostgreSQL."""
        result = await self.session.execute(
            text("""
                SELECT *
                FROM public.patch_row_data(
                    :workspace_id,
                    :table_id,
                    :row_id,
                    CAST(:patch AS jsonb)
                )
            """),
            {
                "workspace_id": str(workspace_id),
                "table_id": row.table_id,
                "row_id": row.row_id,
                "patch": json.dumps(data.row_data),
            },
        )
        await self.session.commit()
        updated = result.mappings().one_or_none()
        if updated is None:
            raise RuntimeError("Row disappeared during update")
        return self._row_from_mapping(updated)

    async def put_row(self, workspace_id: UUID, row: Row, data: RowPut, updated_by: UUID | None = None) -> Row:
        """Pass complete non-blob row data directly to PostgreSQL."""
        result = await self.session.execute(
            text("""
                SELECT *
                FROM public.put_row_data(
                    :workspace_id,
                    :table_id,
                    :row_id,
                    CAST(:data AS jsonb)
                )
            """),
            {
                "workspace_id": str(workspace_id),
                "table_id": row.table_id,
                "row_id": row.row_id,
                "data": json.dumps(data.row_data),
            },
        )
        await self.session.commit()
        updated = result.mappings().one_or_none()
        if updated is None:
            raise RuntimeError("Row disappeared during update")
        return self._row_from_mapping(updated)

    async def update_blob(
        self,
        workspace_id: UUID,
        table_id: int,
        row_id: int,
        column_id: str,
        metadata: dict[str, Any],
        updated_by: UUID | None = None,
        *,
        commit: bool = True,
    ) -> Row:
        """Write metadata for exactly one blob cell through PostgreSQL.

        Addresses the row by identity instead of by ORM instance: a caller
        that rolled its session back before talking to storage holds an
        expired object, and reading a column off it reloads the row (sync IO)
        in the middle of an async request.
        """
        result = await self.session.execute(
            text("""
                SELECT *
                FROM public.update_blob_cell(
                    :workspace_id,
                    :table_id,
                    :row_id,
                    :column_id,
                    CAST(:metadata AS jsonb)
                )
            """),
            {
                "workspace_id": str(workspace_id),
                "table_id": table_id,
                "row_id": row_id,
                "column_id": column_id,
                "metadata": json.dumps(metadata),
            },
        )
        if commit:
            await self.session.commit()
        updated = result.mappings().one_or_none()
        if updated is None:
            raise RuntimeError("Row disappeared during blob update")
        return self._row_from_mapping(updated)

    @staticmethod
    def _row_from_mapping(updated: Any) -> Row:
        return Row(
            table_id=updated["table_id"],
            row_id=updated["row_id"],
            row_data=updated["row_data"],
            created_by=updated["created_by"],
            updated_by=updated["updated_by"],
            created_at=updated["created_at"],
            updated_at=updated["updated_at"],
        )

    async def delete(self, row: Row) -> None:
        await self.session.delete(row)
        await self.session.commit()

    async def filter_by_jsonb(
        self, table_id: int, contains: dict[str, Any], offset: int = 0, limit: int | None = None
    ) -> list[Row]:
        """Filter rows where row_data @> contains (JSONB containment query using GIN index)."""
        statement = (
            select(Row)
            .where(Row.table_id == table_id)
            .where(text("row_data @> cast(:contains as jsonb)").bindparams(contains=json.dumps(contains)))
            .order_by(Row.row_id)
            .offset(offset)
            .limit(limit)
        )
        result = await self.session.execute(statement)
        return list(result.scalars().all())
