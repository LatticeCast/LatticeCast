// lib/backend/views.ts
//
// Controller: view CRUD. Views are the frontend's data (see view_store.ts);
// each mutation re-reads them and updates the table cache.

import { get } from 'svelte/store';
import { addView, changeView, readViewState, removeView, writeViewOrders } from './view_store';
import { patchTableCache, tables } from '$lib/stores/table_schemas.store';
import type { UpdateView, ViewState } from '$lib/types/table';

function workspaceOf(tableId: number): string {
	const table = get(tables).find((t) => t.table_id === tableId);
	if (!table) throw new Error('Table not found');
	return table.workspace_id;
}

// ── Reads ──────────────────────────────────────────────────────────────

/** Read a table's views, order, default and Schema tab settings into the cache. */
export async function fetchViews(tableId: number, workspaceId?: string): Promise<ViewState> {
	const state = await readViewState(workspaceId ?? workspaceOf(tableId), tableId);
	patchTableCache(tableId, state);
	return state;
}

// ── Mutations ──────────────────────────────────────────────────────────

function apply(tableId: number, state: ViewState): ViewState {
	patchTableCache(tableId, state);
	return state;
}

export async function createView(
	tableId: number,
	data: { name: string; type: string; config?: Record<string, unknown> }
): Promise<number> {
	const { viewId, state } = await addView(workspaceOf(tableId), tableId, data);
	apply(tableId, state);
	return viewId;
}

export async function updateView(
	tableId: number,
	viewId: number,
	updates: UpdateView
): Promise<ViewState> {
	return apply(tableId, await changeView(workspaceOf(tableId), tableId, viewId, updates));
}

export async function deleteView(tableId: number, viewId: number): Promise<ViewState> {
	return apply(tableId, await removeView(workspaceOf(tableId), tableId, viewId));
}

export async function updateViewSettings(
	tableId: number,
	patch: {
		view_order?: number[];
		default_view?: number;
		view_config?: Record<string, unknown>;
	}
): Promise<ViewState> {
	const { view_order, ...rest } = patch;
	const orders = view_order ? { ...rest, order: view_order } : rest;
	return apply(tableId, await writeViewOrders(workspaceOf(tableId), tableId, orders));
}
