"""Admin access to the fixed announcement workspace."""

from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from core.db import get_login_session
from middleware.auth import get_current_user, get_rls_session
from models.user import User
from repository.row import RowRepository
from repository.table import TableRepository
from repository.table_schema import TableSchemaRepository

ANNOUNCEMENT_WORKSPACE_ID = "00000000-0000-0000-0000-100000000001"
ANNOUNCEMENT_TABLE_NAME = "announcement"

router = APIRouter(prefix="/announcements", tags=["admin-announcements"])


class AnnouncementCreateRequest(BaseModel):
    type: Literal["server", "app"]
    title: str
    description: str


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_announcement(
    body: AnnouncementCreateRequest,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_rls_session),
    login: AsyncSession = Depends(get_login_session),
) -> dict[str, int]:
    """Create one announcement row in the fixed lattice-cast announcement table.

    The caller's grant on the announcement workspace is materialized first.
    Without it RLS hides the table from this session entirely, so the schema
    read below comes back empty and every required column reads as missing --
    which is how a freshly migrated database behaved, since nothing else ever
    performs the grant. grant_announcement_admin is idempotent, re-checks
    role = 'admin' itself, and cannot target another workspace; it needs the
    mgr engine because only mgr holds EXECUTE on it (V37).
    """
    await login.execute(
        text("SELECT public.grant_announcement_admin(CAST(:user_id AS uuid))").bindparams(user_id=str(user.user_id))
    )
    await login.commit()

    announcement = await TableRepository(session).resolve_table_global(
        ANNOUNCEMENT_TABLE_NAME, [UUID(ANNOUNCEMENT_WORKSPACE_ID)]
    )
    if announcement is None or announcement.table_id is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Announcement table is missing",
        )

    schema = await TableSchemaRepository(session).get_tables_schema(
        ANNOUNCEMENT_WORKSPACE_ID, announcement.table_id
    )
    columns = {column["name"]: column["column_id"] for column in schema.get("columns", [])}
    required = ("Type", "Title", "Description", "updated_at", "updated_by", "created_at", "created_by")
    missing = [name for name in required if name not in columns]
    if missing:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Announcement table missing columns: {', '.join(sorted(set(missing)))}",
        )

    now_ms = int(datetime.now(UTC).timestamp() * 1000)
    row_data = {
        columns["Type"]: body.type,
        columns["Title"]: body.title,
        columns["Description"]: body.description,
        columns["updated_at"]: now_ms,
        columns["updated_by"]: str(user.user_id),
        columns["created_at"]: now_ms,
        columns["created_by"]: str(user.user_id),
    }

    row = await RowRepository(session).create(
        workspace_id=ANNOUNCEMENT_WORKSPACE_ID,
        table_id=announcement.table_id,
        row_data=row_data,
        created_by=user.user_id,
        updated_by=user.user_id,
    )
    return {"row_id": row.row_id}
