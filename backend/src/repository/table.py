# src/repository/table.py
# Table identity and creation; column changes live in TableSchemaRepository.
# Index management stays here because it touches public.rows.
import json
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select, text

from models.table import Table
from repository._base import RLSRepository


class TableRepository(RLSRepository):
    async def create(
        self,
        workspace_id: UUID,
        table_name: str,
        columns: list[dict[str, Any]],
        created_by: UUID,
    ) -> Table:
        """Create a table and its columns in one transaction: any refusal leaves nothing.

        The identity is the database's to assign; the caller only names the table.
        No index is created: those are made one column at a time, on request.
        """
        result = await self.session.execute(
            text(
                "INSERT INTO public.tables (workspace_id, table_name, config, created_by, updated_by) "
                "VALUES (CAST(:ws AS uuid), :name, jsonb_build_object('columns', '[]'::jsonb), "
                "CAST(:by AS uuid), CAST(:by AS uuid)) "
                "RETURNING workspace_id, table_id, table_name, created_at, updated_at"
            ),
            {"ws": str(workspace_id), "name": table_name.lower(), "by": str(created_by)},
        )
        row = result.mappings().one()
        for column in columns:
            await self.session.execute(
                text(
                    "SELECT add_column(CAST(:ws AS uuid), :tid, :name, :type, CAST(:opts AS jsonb), CAST(:by AS uuid))"
                ),
                {
                    "ws": str(workspace_id),
                    "tid": row["table_id"],
                    "name": column["name"],
                    "type": column["type"],
                    "opts": json.dumps(column["options"]),
                    "by": str(created_by),
                },
            )
        await self.session.commit()
        return Table(**row)

    async def get(self, table_id: int) -> Table | None:
        """Primary-key read. The tables_read policy narrows it to workspaces the
        caller may read, so an unreadable table is indistinguishable from an
        absent one."""
        result = await self._execute(select(Table).where(Table.table_id == table_id))
        return result.scalars().first()

    async def resolve_table_global(self, identifier: str, workspace_ids: list[UUID] | None = None) -> Table | None:
        """Resolve a table by name.

        With `workspace_ids`, the search is scoped to those workspaces. With
        None it spans every workspace the caller may read: the tables_read
        policy is already that filter, so no workspace list has to be
        assembled first just to hand it back as a WHERE clause.

        The name is matched exactly: (workspace_id, table_name) is unique, and
        a case-insensitive match would make two tables named `Log` and `log`
        resolve to whichever row the planner returned first.
        """
        conditions = [Table.table_name == identifier]
        if workspace_ids is not None:
            if not workspace_ids:
                return None
            conditions.append(Table.workspace_id.in_(workspace_ids))
        result = await self._execute(select(Table).where(*conditions).order_by(Table.table_id))
        return result.scalars().first()

    async def list_all_with_config(self) -> list[dict[str, Any]]:
        """Read all RLS-visible tables and their JSONB schemas in one query."""
        result = await self._execute(
            text(
                "SELECT workspace_id, table_id, table_name, config, "
                "created_at, updated_at FROM public.tables "
                "ORDER BY workspace_id, table_name"
            )
        )
        return [dict(row) for row in result.mappings().all()]

    async def list_by_workspace(self, workspace_id: UUID) -> list[Table]:
        result = await self._execute(
            select(Table).where(Table.workspace_id == workspace_id).order_by(Table.table_name)
        )
        return list(result.scalars().all())

    async def update(self, table: Table, table_name: str) -> Table:
        """Rename the table. The identity does not move, so nothing cascades."""
        next_table_name = table_name.lower()
        next_updated_at = datetime.now(UTC)
        result = await self.session.execute(
            text("""
                UPDATE tables
                SET table_name = :next_table_name,
                    updated_at = :updated_at
                WHERE table_id = :table_id
                RETURNING workspace_id, table_id, table_name, created_at, updated_at
            """),
            {
                "table_id": table.table_id,
                "next_table_name": next_table_name,
                "updated_at": next_updated_at,
            },
        )
        await self.session.commit()
        updated = result.mappings().one_or_none()
        if updated is None:
            raise RuntimeError("Table disappeared during update")
        return Table(
            workspace_id=updated["workspace_id"],
            table_id=updated["table_id"],
            table_name=updated["table_name"],
            created_at=updated["created_at"],
            updated_at=updated["updated_at"],
        )

    async def delete(self, table: Table) -> None:
        await self.session.delete(table)
        await self.session.commit()

    # ── Per-column index management (PG-side via SECURITY DEFINER funcs) ──

    @staticmethod
    def _index_name(workspace_id: UUID, table_id: int, column_id: str) -> str:
        """Mirror public._build_rd_idx_name(uuid, bigint, text).

        create_row_data_index rejects a name that does not match the helper's
        answer, so this has to produce exactly the same string:
        idx_rd_<workspace 12 hex>_<table id>_<column 12 hex>.
        """
        ws = str(workspace_id).replace("-", "")[:12]
        cid = column_id.replace("-", "")[:12]
        return f"idx_rd_{ws}_{table_id}_{cid}"

    async def create_column_index(self, workspace_id: UUID, table_id: int, column_id: str, col_type: str) -> None:
        """Ask PostgreSQL for the column's index. It alone decides which types take one
        (text, int, strings) and raises invalid_parameter_value for the rest; app_user has
        no DDL, so create_row_data_index is SECURITY DEFINER, owned by dba."""
        idx_name = self._index_name(workspace_id, table_id, column_id)
        await self.session.execute(
            text("SELECT create_row_data_index(CAST(:ws AS uuid), :idx, CAST(:tid AS bigint), :cid, :ct)").bindparams(
                ws=str(workspace_id), idx=idx_name, tid=table_id, cid=column_id, ct=col_type
            )
        )
        await self.session.commit()

    async def list_column_indexes(self, workspace_id: UUID, table_id: int) -> dict[str, dict]:
        """Per-column indexes of one table, keyed by the index name's column prefix.

        The name carries only the first 12 hex digits of the column id, so the
        caller matches columns with `_index_name`.
        """
        result = await self.session.execute(
            text("SELECT index_name, method, size_bytes FROM list_row_data_indexes(CAST(:ws AS uuid), CAST(:tid AS bigint))").bindparams(
                ws=str(workspace_id), tid=table_id
            )
        )
        return {
            row.index_name: {"name": row.index_name, "method": row.method, "size_bytes": int(row.size_bytes)}
            for row in result
        }

    async def drop_column_index(self, workspace_id: UUID, table_id: int, column_id: str) -> None:
        idx_name = self._index_name(workspace_id, table_id, column_id)
        await self.session.execute(
            text("SELECT drop_row_data_index(CAST(:ws AS uuid), :idx, CAST(:tid AS bigint), :cid)").bindparams(
                ws=str(workspace_id), idx=idx_name, tid=table_id, cid=column_id
            )
        )
        await self.session.commit()
