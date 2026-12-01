// lib/backend/tables.ts
//
// Controller: API calls + store updates.
// Every mutation calls BE, gets response, writes to SSOT stores.
// .svelte View just calls these functions — stores auto-update → UI re-renders.

import { get } from 'svelte/store';
import { BackendApiError, authenticatedRequestBlob, authenticatedRequestJson } from './client';
import { applySchema, columns } from '$lib/stores/table_schema.store';
import { rows } from '$lib/stores/table_rows.store';
import { tables, currentTableId } from '$lib/stores/table_schemas.store';
import { addView, forgetTable, writeViewOrders } from './view_store';
import { columnIdByName, TEMPLATES, type TemplateKind } from '$lib/templates';
import { columnNameKey, type ColumnTemplate } from '$lib/utils/column-template';
import type {
	Table,
	TableSchema,
	Row,
	RowQueryResponse,
	BlobCellMetadata,
	CreateTable,
	ColumnOptions,
	CreateColumn,
	CreateRow,
	UpdateTable,
	UpdateColumn,
	UpdateRow
} from '$lib/types/table';

// ─── Table CRUD ───────────────────────────────────────────────────────────────

export async function fetchTables(): Promise<Table[]> {
	const result = await authenticatedRequestJson<Table[]>('/tables');
	tables.set(result);
	return result;
}

export async function fetchTable(tableId: number, workspaceId?: string): Promise<Table> {
	const qs = workspaceId ? `?workspace_id=${encodeURIComponent(workspaceId)}` : '';
	const table = await authenticatedRequestJson<Table>(`/tables/${tableId}${qs}`);
	currentTableId.set(table.table_id);
	tables.update((list) => {
		const idx = list.findIndex((t) => t.table_id === table.table_id);
		// The server knows nothing of views: keep the ones already read.
		if (idx >= 0) return list.map((t) => (t.table_id === table.table_id ? { ...t, ...table } : t));
		return [...list, table];
	});
	return table;
}

export async function createTable(data: CreateTable): Promise<Table> {
	const table = await authenticatedRequestJson<Table>('/tables', {
		method: 'POST',
		body: data
	});
	tables.update((list) => [...list, table]);
	return table;
}

export async function updateTable(tableId: number, data: UpdateTable): Promise<Table> {
	const table = await authenticatedRequestJson<Table>(`/tables/${tableId}`, {
		method: 'PUT',
		body: data
	});
	tables.update((list) => list.map((t) => (t.table_id === tableId ? { ...t, ...table } : t)));
	return table;
}

export async function deleteTable(tableId: number): Promise<void> {
	const table = get(tables).find((t) => t.table_id === tableId);
	if (table) await forgetTable(table.workspace_id, tableId);
	await authenticatedRequestJson<void>(`/tables/${tableId}`, { method: 'DELETE' });
	tables.update((list) => list.filter((t) => t.table_id !== tableId));
	if (get(currentTableId) === tableId) currentTableId.set(null);
}

// ─── Columns — mutations return full TableSchema → applySchema ────────────────

export async function createColumn(tableId: number, data: CreateColumn): Promise<TableSchema> {
	const schema = await authenticatedRequestJson<TableSchema>(`/tables/${tableId}/columns`, {
		method: 'POST',
		body: data
	});
	applySchema(schema);
	return schema;
}

export async function updateColumn(
	tableId: number,
	columnId: string,
	data: UpdateColumn
): Promise<TableSchema> {
	const schema = await authenticatedRequestJson<TableSchema>(
		`/tables/${tableId}/columns/${columnId}`,
		{
			method: 'PATCH',
			body: data
		}
	);
	applySchema(schema);
	return schema;
}

export async function deleteColumn(tableId: number, columnId: string): Promise<TableSchema> {
	const schema = await authenticatedRequestJson<TableSchema>(
		`/tables/${tableId}/columns/${columnId}`,
		{
			method: 'DELETE'
		}
	);
	applySchema(schema);
	return schema;
}

/** Column order and column options are the table's config. */
export async function patchTableConfig(
	tableId: number,
	data: { col_order?: string[]; columns?: Record<string, { options: ColumnOptions }> }
): Promise<TableSchema> {
	const schema = await authenticatedRequestJson<TableSchema>(`/tables/${tableId}/config`, {
		method: 'PATCH',
		body: data
	});
	applySchema(schema, tableId);
	return schema;
}

/**
 * Save a column order. The server refuses a list that does not name every
 * column, which means this client's copy is stale: read the table again.
 */
export async function reorderColumns(tableId: number, columnIds: string[]): Promise<void> {
	try {
		await patchTableConfig(tableId, { col_order: columnIds });
	} catch (e) {
		await fetchTable(tableId);
		throw e;
	}
}

/**
 * Apply an exported column list to a table. Columns are matched by name the way
 * the server compares names, so their ids and cells stay. Missing ones are
 * added; nothing is ever deleted.
 */
export async function importColumnTemplate(
	tableId: number,
	template: ColumnTemplate[]
): Promise<void> {
	const { columns: existing } = await fetchTable(tableId);
	const byName = new Map(existing.map((c) => [columnNameKey(c.name), c]));
	// Type changes first: they are what the server can refuse over stored values.
	for (const wanted of template) {
		const found = byName.get(columnNameKey(wanted.name));
		if (found && found.type !== wanted.type) {
			await updateColumn(tableId, found.column_id, { type: wanted.type });
		}
	}
	const options: Record<string, { options: ColumnOptions }> = {};
	const order: string[] = [];
	for (const wanted of template) {
		const found = byName.get(columnNameKey(wanted.name));
		if (found) {
			options[found.column_id] = { options: wanted.options };
			order.push(found.column_id);
		} else {
			const schema = await createColumn(tableId, wanted);
			const added = schema.columns.find(
				(c) => columnNameKey(c.name) === columnNameKey(wanted.name)
			);
			if (added) order.push(added.column_id);
		}
	}
	const { columns: current } = await fetchTable(tableId);
	const rest = current.map((c) => c.column_id).filter((id) => !order.includes(id));
	await patchTableConfig(tableId, { col_order: [...order, ...rest], columns: options });
	await fetchTable(tableId);
}

export async function updateColumnOptions(
	tableId: number,
	columnId: string,
	options: ColumnOptions
): Promise<TableSchema> {
	return patchTableConfig(tableId, { columns: { [columnId]: { options } } });
}

// ─── Rows — mutations update rows store ───────────────────────────────────────

/** Blob descriptors can only be changed through the addressed blob API. */
function nonBlobRowData(data: Record<string, unknown>): Record<string, unknown> {
	const blobColumns = new Set(
		get(columns)
			.filter((column) => column.type === 'blob')
			.map((column) => column.column_id)
	);
	return Object.fromEntries(
		Object.entries(data).filter(([columnId]) => !blobColumns.has(columnId))
	);
}

export const ROW_PAGE_SIZE = 100;
let latestRowsRequest = 0;

export async function fetchRows(
	tableId: number,
	page = 1,
	pageSize = ROW_PAGE_SIZE
): Promise<RowQueryResponse> {
	const requestId = ++latestRowsRequest;
	const tableIds = encodeURIComponent(JSON.stringify([tableId]));
	const result = await authenticatedRequestJson<RowQueryResponse>(
		`/rows?table_ids=${tableIds}&page=${page}&page_size=${pageSize}`
	);
	if (requestId === latestRowsRequest) rows.set(result.items);
	return result;
}

/** Read an addressed row without scanning a list page. */
export async function fetchRow(tableId: number, rowId: number): Promise<Row> {
	return authenticatedRequestJson<Row>(`/tables/${tableId}/rows/${rowId}`);
}

/** Read all rows for exports without replacing the current table page. */
export async function queryAllRows(tableId: number): Promise<Row[]> {
	const tableIds = encodeURIComponent(JSON.stringify([tableId]));
	const result = await authenticatedRequestJson<RowQueryResponse>(`/rows?table_ids=${tableIds}`);
	return result.items;
}

/** Load every row into the shared store for views that need the full table. */
export async function fetchAllRows(tableId: number): Promise<Row[]> {
	const requestId = ++latestRowsRequest;
	const result = await queryAllRows(tableId);
	if (requestId === latestRowsRequest) rows.set(result);
	return result;
}

export async function createRow(tableId: number, data: CreateRow): Promise<Row> {
	const row = await authenticatedRequestJson<Row>(`/tables/${tableId}/rows`, {
		method: 'POST',
		body: { ...data, row_data: nonBlobRowData(data.row_data ?? {}) }
	});
	rows.update((r) => [...r, row]);
	return row;
}

export async function updateRow(tableId: number, rowNumber: number, data: UpdateRow): Promise<Row> {
	const row = await authenticatedRequestJson<Row>(`/tables/${tableId}/rows/${rowNumber}`, {
		method: 'PATCH',
		body: { ...data, row_data: nonBlobRowData(data.row_data) }
	});
	rows.update((r) => r.map((existing) => (existing.row_id === rowNumber ? row : existing)));
	return row;
}

export async function deleteRow(tableId: number, rowNumber: number): Promise<void> {
	await authenticatedRequestJson<void>(`/tables/${tableId}/rows/${rowNumber}`, {
		method: 'DELETE'
	});
	rows.update((r) => r.filter((row) => row.row_id !== rowNumber));
}

// ─── Blob cells ───────────────────────────────────────────────────────────────

/** Fetch the original bytes from one explicitly selected blob cell. */
export async function fetchBlobCell(
	tableId: number,
	rowNumber: number,
	columnId: string
): Promise<Blob | null> {
	try {
		return await authenticatedRequestBlob(`/tables/${tableId}/rows/${rowNumber}/blob/${columnId}`);
	} catch (error) {
		if (error instanceof BackendApiError && error.status === 404) return null;
		throw error;
	}
}

/** Upload one arbitrary file into an explicitly selected blob cell. */
export async function uploadBlobCell(
	tableId: number,
	rowNumber: number,
	columnId: string,
	file: Blob,
	fileName = file instanceof File ? file.name : 'blob'
): Promise<BlobCellMetadata> {
	const formData = new FormData();
	formData.append('file', file, fileName);
	const metadata = await authenticatedRequestJson<BlobCellMetadata>(
		`/tables/${tableId}/rows/${rowNumber}/blob/${columnId}`,
		{ method: 'PUT', body: formData }
	);
	rows.update((list) =>
		list.map((row) =>
			row.row_id === rowNumber
				? { ...row, row_data: { ...row.row_data, [columnId]: metadata } }
				: row
		)
	);
	return metadata;
}

/** Download an explicitly selected blob cell using the current authenticated session. */
export async function downloadBlobCell(
	tableId: number,
	rowNumber: number,
	columnId: string,
	filename: string
): Promise<void> {
	const blob = await authenticatedRequestBlob(
		`/tables/${tableId}/rows/${rowNumber}/blob/${columnId}`
	);

	const url = URL.createObjectURL(blob);
	const link = document.createElement('a');
	link.href = url;
	link.download = filename;
	link.style.display = 'none';
	document.body.appendChild(link);
	link.click();
	link.remove();
	window.setTimeout(() => URL.revokeObjectURL(url), 0);
}

// ─── Templates ────────────────────────────────────────────────────────────────

/** Seed a table the way any client could: columns with the table, then its views. */
export async function createFromTemplate(
	kind: TemplateKind,
	tableName: string,
	workspaceId: string
): Promise<Table> {
	const template = TEMPLATES[kind];
	const table = await authenticatedRequestJson<Table>('/tables', {
		method: 'POST',
		body: { table_name: tableName, workspace_id: workspaceId, columns: template.columns }
	});
	const views = template.views(columnIdByName(table.columns), table.table_name);
	const ids: number[] = [];
	for (const view of views) {
		ids.push((await addView(table.workspace_id, table.table_id, view)).viewId);
	}
	if (ids.length > 0) {
		await writeViewOrders(table.workspace_id, table.table_id, {
			order: ids,
			default_view: ids[0]
		});
	}
	tables.update((list) => [...list, table]);
	return table;
}

export async function createPmTemplate(tableName: string, workspaceId: string): Promise<Table> {
	return createFromTemplate('pm', tableName, workspaceId);
}
