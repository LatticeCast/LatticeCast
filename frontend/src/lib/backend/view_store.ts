// lib/backend/view_store.ts
//
// A sample of building a feature on LatticeCast's primitives: views.
//
// The server has no views. Each workspace gets an ordinary table `_config` with two
// text columns, and a view is just a row of it:
//
//   type 'view'         data: {table_id, name, type, config}   row_id is the view_id
//   type 'view_orders'  data: {table_id, order, default_view, view_config}
//
// `data` is JSON text, so the rows are read whole and filtered here.

import { get } from 'svelte/store';
import { BackendApiError, authenticatedRequestJson } from './client';
import { tables } from '$lib/stores/table_schemas.store';
import type { Row, RowQueryResponse, Table, ViewConfig, ViewState } from '$lib/types/table';

const CONFIG_TABLE_NAME = '_config';

interface ConfigTable {
	tableId: number;
	type: string; // column_id
	data: string; // column_id
}

interface ViewOrders {
	order: number[];
	default_view: number;
	/** Sort/group/filter/widths for the implicit Schema tab (view_id 0). */
	view_config: Record<string, unknown>;
}

interface Entries {
	views: ViewConfig[];
	orders: ViewOrders;
	ordersRowId: number | null;
}

function describe(table: Table): ConfigTable {
	const columnId = (name: string) => {
		const column = table.columns.find((c) => c.name === name);
		if (!column) throw new Error(`${CONFIG_TABLE_NAME} has no "${name}" column`);
		return column.column_id;
	};
	return { tableId: table.table_id, type: columnId('type'), data: columnId('data') };
}

async function findConfigTable(workspaceId: string): Promise<ConfigTable | null> {
	const match = (t: Table) => t.workspace_id === workspaceId && t.table_name === CONFIG_TABLE_NAME;
	const found =
		get(tables).find(match) ?? (await authenticatedRequestJson<Table[]>('/tables')).find(match);
	return found ? describe(found) : null;
}

/** The workspace's `_config`, created if it has none. Null for someone who may not. */
export async function openWorkspaceConfig(workspaceId: string): Promise<ConfigTable | null> {
	const found = await findConfigTable(workspaceId);
	if (found) return found;
	try {
		const created = await authenticatedRequestJson<Table>('/tables', {
			method: 'POST',
			body: {
				table_name: CONFIG_TABLE_NAME,
				workspace_id: workspaceId,
				columns: [
					{ name: 'type', type: 'text' },
					{ name: 'data', type: 'text' }
				]
			}
		});
		tables.update((list) => [...list, created]);
		return describe(created);
	} catch (error) {
		if (!(error instanceof BackendApiError)) throw error;
		if (error.status === 403) return null;
		// 409: someone else created it first, as table names are unique in a workspace.
		if (error.status === 409) return findConfigTable(workspaceId);
		throw error;
	}
}

async function writableConfig(workspaceId: string): Promise<ConfigTable> {
	const config = await openWorkspaceConfig(workspaceId);
	if (!config) throw new Error('Write access required');
	return config;
}

function parse(text: unknown): Record<string, unknown> {
	try {
		return JSON.parse(String(text)) ?? {};
	} catch {
		return {};
	}
}

/**
 * What was read when each table was opened, including the `_config` row_id behind
 * every view (its view_id) and behind its orders. Writes go straight to that row.
 */
const opened = new Map<number, Entries>();

async function load(config: ConfigTable | null, tableId: number): Promise<Entries> {
	const entries: Entries = {
		views: [],
		orders: { order: [], default_view: 0, view_config: {} },
		ordersRowId: null
	};
	if (!config) return entries;
	opened.set(tableId, entries);
	const ids = encodeURIComponent(JSON.stringify([config.tableId]));
	const { items } = await authenticatedRequestJson<RowQueryResponse>(
		`/rows?table_ids=${ids}&desc=false`
	);
	for (const row of items) {
		const kind = row.row_data[config.type];
		const { table_id, ...data } = parse(row.row_data[config.data]);
		if (table_id !== tableId) continue;
		if (kind === 'view') {
			entries.views.push({ view_id: row.row_id, ...data } as ViewConfig);
		} else if (kind === 'view_orders') {
			entries.ordersRowId = row.row_id;
			entries.orders = { ...entries.orders, ...data } as ViewOrders;
		}
	}
	return entries;
}

/** The remembered entries, read first only if this table has not been opened. */
async function known(config: ConfigTable, tableId: number): Promise<Entries> {
	return opened.get(tableId) ?? load(config, tableId);
}

function toState({ views, orders }: Entries): ViewState {
	// A view not yet in `order` goes last.
	const position = (id: number) => orders.order.indexOf(id) + 1 || Number.MAX_SAFE_INTEGER;
	const sorted = [...views].sort(
		(a, b) => position(a.view_id) - position(b.view_id) || a.view_id - b.view_id
	);
	return {
		views: sorted,
		view_order: sorted.map((v) => v.view_id),
		default_view: orders.default_view,
		view_config: orders.view_config
	};
}

/** Insert a row, or replace the data of the row `rowId`. Returns the row as stored. */
async function save(
	config: ConfigTable,
	rowId: number | null,
	type: 'view' | 'view_orders',
	data: object
): Promise<{ rowId: number; data: Record<string, unknown> }> {
	const row = await authenticatedRequestJson<Row>(
		`/tables/${config.tableId}/rows${rowId === null ? '' : `/${rowId}`}`,
		{
			method: rowId === null ? 'POST' : 'PATCH',
			body: { row_data: { [config.type]: type, [config.data]: JSON.stringify(data) } }
		}
	);
	// What the screen shows comes from the response, not from what was sent.
	const stored = parse(row.row_data[config.data]);
	delete stored.table_id;
	return { rowId: row.row_id, data: stored };
}

async function remove(config: ConfigTable, rowId: number): Promise<void> {
	await authenticatedRequestJson<void>(`/tables/${config.tableId}/rows/${rowId}`, {
		method: 'DELETE'
	});
}

async function saveView(
	config: ConfigTable,
	tableId: number,
	view: ViewConfig,
	isNew = false
): Promise<ViewConfig> {
	const { view_id, ...body } = view;
	if (!body.name.trim()) throw new Error('A view needs a name');
	const stored = await save(config, isNew ? null : view_id, 'view', { table_id: tableId, ...body });
	return { view_id: stored.rowId, ...stored.data } as ViewConfig;
}

async function saveOrders(
	config: ConfigTable,
	tableId: number,
	entries: Entries,
	patch: Partial<ViewOrders>
) {
	const orders = { ...entries.orders, ...patch };
	const data = { table_id: tableId, ...orders };
	const stored = await save(config, entries.ordersRowId, 'view_orders', data);
	entries.ordersRowId = stored.rowId;
	entries.orders = stored.data as unknown as ViewOrders;
}

export async function readViewState(workspaceId: string, tableId: number): Promise<ViewState> {
	return toState(await load(await openWorkspaceConfig(workspaceId), tableId));
}

// Every change returns the state it produced, so the screen updates on the write
// itself without reading again.

export async function addView(
	workspaceId: string,
	tableId: number,
	view: { name: string; type: string; config?: Record<string, unknown> }
): Promise<{ viewId: number; state: ViewState }> {
	const config = await writableConfig(workspaceId);
	const entries = await known(config, tableId);
	const draft = { view_id: 0, config: {}, ...view } as ViewConfig;
	const added = await saveView(config, tableId, draft, true);
	entries.views = [...entries.views, added];
	return { viewId: added.view_id, state: toState(entries) };
}

export async function changeView(
	workspaceId: string,
	tableId: number,
	viewId: number,
	updates: Partial<Omit<ViewConfig, 'view_id'>>
): Promise<ViewState> {
	const config = await writableConfig(workspaceId);
	const entries = await known(config, tableId);
	const view = entries.views.find((v) => v.view_id === viewId);
	if (!view) throw new Error('View not found');
	const next = { ...view, ...updates };
	const stored = await saveView(config, tableId, next);
	// A new object, never an edit in place: the screen holds the old one.
	entries.views = entries.views.map((v) => (v === view ? stored : v));
	return toState(entries);
}

export async function writeViewOrders(
	workspaceId: string,
	tableId: number,
	patch: Partial<ViewOrders>
): Promise<ViewState> {
	const config = await writableConfig(workspaceId);
	const entries = await known(config, tableId);
	await saveOrders(config, tableId, entries, patch);
	return toState(entries);
}

export async function removeView(
	workspaceId: string,
	tableId: number,
	viewId: number
): Promise<ViewState> {
	const config = await writableConfig(workspaceId);
	const entries = await known(config, tableId);
	// The default goes first, so the view's removal is the last write.
	if (entries.orders.default_view === viewId) {
		await saveOrders(config, tableId, entries, { default_view: 0 });
	}
	await remove(config, viewId);
	entries.views = entries.views.filter((v) => v.view_id !== viewId);
	return toState(entries);
}

/** Drop what is kept for a table that is being deleted. */
export async function forgetTable(workspaceId: string, tableId: number): Promise<void> {
	const config = await findConfigTable(workspaceId);
	if (!config) return;
	const { views, ordersRowId } = await load(config, tableId);
	for (const view of views) await remove(config, view.view_id);
	if (ordersRowId !== null) await remove(config, ordersRowId);
	opened.delete(tableId);
}
