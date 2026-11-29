"""CRUD on the tables collection + per-table identity + schema PATCH.

- POST  /tables                       — create a table, with its columns
- GET   /tables                       — list all tables across user's workspaces
- GET   /tables/{table_id}            — single table (full schema snapshot)
- PUT   /tables/{table_id}            — rename (changes table_name, never the id)
- DELETE /tables/{table_id}           — drop table
- PATCH /tables/{table_id}/config     — column order and options; returns the new TableSchema
"""

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from config.lattice_ql import invalidate_schema_cache
from middleware.auth import get_current_user, get_rls_session
from models.table import TableCreate, TableResponse, TableUpdate
from models.user import User
from repository.table import TableRepository
from repository.table_schema import TableSchemaRepository, schema_from_config
from repository.workspace import WorkspaceRepository
from util.pg_errors import http_error_for

from ._shared import _build_table_response, _get_table_for_member, table_response_data

router = APIRouter(prefix="/tables", tags=["tables"])


async def _require_write(workspace_id: UUID, user_id: UUID, repo: WorkspaceRepository) -> None:
    if not await repo.can_write(workspace_id, user_id):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Write access required")


@router.post("", response_model=TableResponse, status_code=status.HTTP_201_CREATED)
async def create_table(
    data: TableCreate,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_rls_session),
):
    """Create a table, with the given columns or none. All of it happens or none of it."""
    ws_repo = WorkspaceRepository(session)
    if data.workspace_id:
        workspace = await ws_repo.resolve_workspace(data.workspace_id)
        if not workspace:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found")
        await _require_write(workspace.workspace_id, user.user_id, ws_repo)
        workspace_id = workspace.workspace_id
    else:
        workspace = await ws_repo.get_first_owned_workspace(user.user_id)
        if not workspace:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail="No workspace found — create a workspace first"
            )
        workspace_id = workspace.workspace_id

    table_repo = TableRepository(session)
    try:
        table = await table_repo.create(
            workspace_id=workspace_id,
            table_name=data.table_name,
            columns=[
                {"name": c.name, "type": c.type, "options": c.options} for c in data.columns
            ],
            created_by=user.user_id,
        )
    except DBAPIError as exc:
        await session.rollback()
        # A taken table name or a repeated column name is a 409, a refused type a 422.
        raise http_error_for(exc) or exc from exc
    await invalidate_schema_cache(str(workspace_id))
    return await _build_table_response(table, session)


@router.get("", response_model=list[TableResponse])
async def list_tables(
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_rls_session),
):
    """List RLS-visible tables and their schemas with one data query."""
    table_rows = await TableRepository(session).list_all_with_config()
    return [
        table_response_data(
            row["workspace_id"],
            row["table_id"],
            row["table_name"],
            row["created_at"],
            row["updated_at"],
            schema_from_config(row["config"] or {}),
        )
        for row in table_rows
    ]


@router.get("/{table_id}", response_model=TableResponse)
async def get_table(
    table_id: int,
    workspace_id: UUID | None = None,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_rls_session),
):
    """Read a table's full schema. `workspace_id` query param disambiguates
    when the user belongs to multiple workspaces that each have a table
    with this `table_id` (the URL `/{ws}/{tid}` collision case)."""
    table = await _get_table_for_member(table_id, user, session, workspace_id=workspace_id)
    return await _build_table_response(table, session)


@router.put("/{table_id}", response_model=TableResponse)
async def update_table(
    table_id: int,
    data: TableUpdate,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_rls_session),
):
    table = await _get_table_for_member(table_id, user, session)
    await _require_write(table.workspace_id, user.user_id, WorkspaceRepository(session))
    table_repo = TableRepository(session)
    existing = await table_repo.list_by_workspace(table.workspace_id)
    clash = any(t.table_name == data.table_name and t.table_id != table.table_id for t in existing)
    if clash:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="A table with that name already exists in this workspace"
        )
    table = await table_repo.update(table, data.table_name)
    # The LQL schema dict is keyed by table_name, so a rename changes what
    # queries can resolve. Without this the old name keeps working for a TTL.
    await invalidate_schema_cache(str(table.workspace_id))
    return await _build_table_response(table, session)


@router.delete("/{table_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_table(
    table_id: int,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_rls_session),
):
    table = await _get_table_for_member(table_id, user, session)
    await _require_write(table.workspace_id, user.user_id, WorkspaceRepository(session))
    table_repo = TableRepository(session)
    await table_repo.delete(table)
    await invalidate_schema_cache(str(table.workspace_id))


# ── PATCH /tables/{table_id} ───────────────────────────────────────────
# The table's config: column order and column options. The options are the
# client's own and are stored as sent. Name and type are changed on the column.
# Returns the new TableSchema so the client replaces its cache from the response.


class ColumnConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    options: dict[str, Any]


class TableConfigPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    col_order: list[str] | None = None
    columns: dict[str, ColumnConfig] = Field(default_factory=dict, description="Keyed by column_id.")


@router.patch("/{table_id}/config")
async def patch_config(
    table_id: int,
    data: TableConfigPatch,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_rls_session),
) -> dict[str, Any]:
    table = await _get_table_for_member(table_id, user, session)
    await _require_write(table.workspace_id, user.user_id, WorkspaceRepository(session))
    try:
        schema = await TableSchemaRepository(session).update_config(
            table.workspace_id,
            table.table_id,
            data.col_order,
            {column_id: column.options for column_id, column in data.columns.items()},
            updated_by=user.user_id,
        )
    except DBAPIError as exc:
        await session.rollback()
        mapped = http_error_for(exc)
        if mapped is not None:
            raise mapped from exc
        if "not found" in str(exc).lower():
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Column not found") from exc
        raise
    await invalidate_schema_cache(str(table.workspace_id))
    return schema
