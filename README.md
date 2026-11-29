# LatticeCast

Self-hosted Airtable-like table engine and unified backend. Flexible JSONB tables, customizable views (Table, Kanban, Timeline, Dashboard, Workflow), first-party SSO, and S3-compatible file storage. Project management and CRM are templates on the same engine, and any Svelte (or other) front end can be built on the same API.

![](layout.webp)

## Features

| Tool | Sidebar Tree | Table Grid | Horizontal Scroll | PM Features | Custom Fields |
|------|-------------|------------|-------------------|-------------|---------------|
| Linear | ✅ | ❌ (cards) | ❌ | ✅ | ❌ |
| Notion | ✅ (page tree) | ✅ | ❌ | Partial | ✅ |
| Airtable | ✅ | ✅ | ✅ | ❌ | ✅ |
| Jira | ✅ | ❌ (list) | ❌ | ✅ | Partial |
| VS Code | ✅ | ❌ | ❌ | ❌ | ❌ |
| **LatticeCast** | ✅ | ✅ | ✅ | ✅ | ✅ |

- **Flexible Schema** — create columns from the ten supported types listed below; cell values are stored as JSONB
- **Workspaces** — multi-user, with `read` / `write` / `owner` access levels enforced by PostgreSQL row-level security
- **Views** — Table (spreadsheet), Kanban (drag-and-drop), Timeline/Gantt (date bars), Dashboard (LatticeQL charts, numbers, lists) and Workflow (node graph), all customizable
- **PM Template** — Jira-like project management with epic/story/task/bug types, Sprint Board (Kanban) and Roadmap (Timeline) views; ticket key is `<type>-<row_id>` (e.g. `story-5`)
- **CRM Template** — Pipeline Kanban plus a Sales Dashboard whose blocks are LatticeQL queries over the same rows
- **JSONB Indexing** — one PostgreSQL GIN over `row_data` supports containment queries across dynamic schemas; per-column B-tree indexes are created only on request (`POST /tables/{id}/columns/{column_id}/index`, date/datetime only) and listed with `GET /tables/{id}/indexes`
- **Blob cells** — a `blob` column holds exactly one file (`file`, `image`, `text`, `table` kinds) in RustFS; PM tickets use a `text` blob for Markdown notes
- **Import** — CSV/JSON import and templates in the table UI
- **Authentication** — LC-local HS256 JWTs, password login with rotating refresh tokens, and a first-party SSO issuer (authorization code + PKCE, native handoff) so static front ends need no auth backend
- **Unified backend** — one generic workspace/table API; different front-end apps differ only in schema and view configuration

## Data Model

```
workspaces        → workspace_id UUID; workspace_name
workspace_members → one row per granted action: read | write | owner (owner = all three)
tables            → table_id BIGINT (global, DB-assigned); table_name unique per workspace;
                    config JSONB = ordered columns
rows              → (table_id, row_id); row_data JSONB keyed by column UUID
RustFS            → one-file blob cells at {workspace_id}/{table_id}/rows/{row_id}/blobs/{column_id}/{object}
```

Rows carry no `workspace_id`; the workspace is the parent table's, and RLS resolves permitted `table_id`s from workspace grants. Every RDS timestamp is a UTC `TIMESTAMPTZ`; dates inside `row_data` are `int` cells of epoch milliseconds. See `llm.root.md` and `llm.core.md`.

## Column Types

A column has a storage type, and the client chooses how to read it. Each cell is stored under its column UUID in `rows.row_data`.

| Type | Cell value | Read as (`options.display`) | Column index on request |
|------|------------|-----------------------------|-------------------------|
| `text` | String | text, `url`, `select` | B-tree |
| `int` | Integer (BIGINT) | integer, `date`, `datetime` (UTC epoch milliseconds) | B-tree |
| `double` | Number | decimal | None |
| `strings` | Array of strings | tags, `checkbox` (`["T"]` / `["F"]`) | GIN |
| `blob` | Object metadata | one file in S3-compatible storage | None |

The server stores `display` and `note` and never interprets them. Blob cells are written through their dedicated blob endpoints.
`POST /tables` creates a table, with the `columns` you give it or none, in one transaction. Column order and options (a select's choices, `display`, `note`) change through `PATCH /tables/{id}/config`; a column's name and type through its own route. Adding a column never creates an index. One GIN over `row_data` serves containment queries. A per-column index is not a proven speed-up yet: LatticeQL and the grid's row query do not use it, and creating or dropping one blocks writes to the shared `rows` table while it runs.

A column's type changes only when every stored value already fits it.

## Querying rows

`GET /api/v1/rows` takes `table_ids` or `workspace_ids` (JSON arrays), or neither for every row you may read. `POST /api/v1/workspaces/{id}/lql` runs LatticeQL over one table or several:

```
table("tasks")                                     # one table
table()                                            # every table of the workspace
table((t)->{"status" in t.columns}) | filter((r)->{r.status == "todo"})
```

A row query returns whole rows; `table_id` tells the tables apart. A limit or page size applies only when you give one.

Upgrading is not finished until columns created before 0.94.0 are converted with `migration/convert_column_type.py`: until then LatticeQL omits them, and an old checkbox column shows as unchecked.

## Tech Stack

| Layer | Technology |
|-------|------------|
| Frontend | SvelteKit 2, Svelte 5, Tailwind CSS 4, TypeScript, Vite 7 |
| Backend | FastAPI, Python 3.12, Uvicorn |
| Database | PostgreSQL 18, JSONB + composite GIN + RLS |
| Cache | PostgreSQL UNLOGGED table (`private.cache`) |
| Query language | LatticeQL (`.lattice-ql`) — compiles dashboard queries to PostgreSQL JSONB SQL |
| Storage | RustFS (S3-compatible) — blob cells and per-user files |
| Auth | LC-local JWT, password login, first-party SSO |

## Quick Start

```bash
docker compose up -d
# Frontend: http://localhost:13491
# Backend:  http://localhost:13491/api/v1/
# API docs: http://localhost:13491/api/v1/docs
```

## URL Pattern

```
/<workspace>/<table>          — table detail; <workspace> is a name or UUID, <table> is a table_name
                                (a numeric <table> still resolves as a table_id bookmark)
/<workspace>/<table>?view=X   — specific view
/tables                       — tables list
```

Browser URLs use names; backend requests always use the numeric `table_id`. If a name matches several tables, the first-created one wins.

## PM Workflow

```
1. Create PM project from template (epic/story/task/bug + Kanban + Timeline views)
2. Create tickets → keys derive from type and row id (e.g. `story-1`, `bug-2`)
3. Developer picks ticket → branch → implement → test → merge
4. Status moves through todo → in_progress → testing → review → done → merged (a select column; transitions are made by people or the agent tooling in `.agent-skills`, not by the backend)
5. Ticket text blobs in RustFS track specs/notes per ticket
```

## Views and templates are the client's

The server has tables, columns, rows, blobs, indexes and LatticeQL. It has no views and no templates: the web client is a sample of building them on those primitives.

- A view is a row of the workspace's `_config` table, an ordinary table with two `text` columns, `type` and `data` (JSON): `view` holds `{table_id, name, type, config}` and the row id is the view id; `view_orders` holds `{table_id, order, default_view, view_config}`. See `frontend/src/lib/backend/view_store.ts`.
- A template (PM, CRM, Workflow) is a table created with its columns, followed by its view rows. See `frontend/src/lib/templates/`.

`_config` is visible like any table, and whoever may write to the workspace may change or delete it.

Upgrading to 0.95.0 drops `public.table_views`. **Export before upgrading**, import after:

```bash
LC_URL=https://host LC_TOKEN=... bash scripts/export_views.sh views.json   # still on 0.94.x
# upgrade and run the migrations
LC_URL=https://host LC_TOKEN=... bash scripts/import_views.sh views.json
```

Each run covers the workspaces its token can reach.

## Views

All views render the same JSONB data — just different presentations:

| View | Description |
|------|-------------|
| **Table** | Spreadsheet grid with sort/group/filter/search |
| **Kanban** | Cards grouped by any select column, drag-and-drop |
| **Timeline** | Horizontal date bars, configurable start/end/color/group |
| **Dashboard** | Grafana-like blocks (`chart`, `number`, `list`); each block runs a LatticeQL query server-side under the caller's RLS |
| **Workflow** | Node graph over rows (name, type, nexts, position) |
