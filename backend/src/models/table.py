# src/models/table.py
# A table is its identity here; its columns are held in tables.config.
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import ConfigDict
from sqlalchemy import BigInteger
from sqlmodel import Field, SQLModel

# Storage types only. How a column is read (date, link, checkbox, select) is
# the client's business, kept in the column's options, which the server never reads.
ColumnType = Literal["text", "int", "double", "strings", "blob"]


class ColumnCreate(SQLModel):
    name: str
    type: ColumnType = Field(
        default="text",
        description=(
            "Storage type: `text`, `int` (BIGINT), `double`, `strings` (array of strings) or `blob`. "
            "How a value is read (a link, a date, tags) is the client's business. `text`, `int` and "
            "`strings` can take a per-column index; `double` and `blob` cannot."
        ),
    )
    options: dict[str, Any] = Field(default_factory=dict, description="The client's own; stored as sent.")


class ColumnUpdate(SQLModel):
    """Rename or retype a column. Its options are table config: PATCH /tables/{id}/config."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    type: ColumnType | None = None


class Table(SQLModel, table=True):
    """Table identity — table_id is the database-assigned identity, table_name the
    name humans and LatticeQL use."""

    __tablename__ = "tables"

    table_id: int | None = Field(
        default=None,
        primary_key=True,
        sa_type=BigInteger,
        description="Database-assigned identity (BIGINT)",
    )
    workspace_id: UUID = Field(
        foreign_key="workspaces.workspace_id",
        description="Workspace UUID",
    )
    table_name: str = Field(description="Table name (unique within the workspace)")
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class TableResponse(SQLModel):
    """Table identity and its columns."""

    workspace_id: UUID
    table_id: int
    table_name: str
    columns: list[dict[str, Any]] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class TableCreate(SQLModel):
    """Schema for creating a table."""

    table_name: str = Field(..., description="Table name (unique within the workspace)")
    workspace_id: str | None = Field(default=None, description="Target workspace UUID or workspace_name")
    columns: list[ColumnCreate] = Field(default_factory=list, description="Columns to create with the table.")


class TableUpdate(SQLModel):
    """Rename a table (the identity does not move)."""

    table_name: str = Field(..., description="New table name")
