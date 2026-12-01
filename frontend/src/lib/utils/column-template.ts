// lib/utils/column-template.ts
//
// The exported column list ("template.json"). Checked in full before anything
// is written, so a bad file changes nothing.

import type { ColumnOptions, ColumnType } from '$lib/types/table';

export interface ColumnTemplate {
	name: string;
	type: ColumnType;
	options: ColumnOptions;
}

const TYPES: ColumnType[] = ['text', 'int', 'double', 'strings', 'blob'];

/** Two names are the same column when the server would call them duplicates. */
export function columnNameKey(name: string): string {
	return name.trim().toLowerCase();
}

export function parseColumnTemplate(text: string): ColumnTemplate[] {
	const parsed: unknown = JSON.parse(text);
	if (!Array.isArray(parsed)) throw new Error('Invalid template: expected an array');
	const seen = new Set<string>();
	return parsed.map((entry, index) => {
		const { name, type, options } = (entry ?? {}) as Record<string, unknown>;
		const where = `Invalid template: column ${index + 1}`;
		if (typeof name !== 'string' || !name.trim()) throw new Error(`${where} has no name`);
		if (!TYPES.includes(type as ColumnType)) throw new Error(`${where} has an unknown type`);
		if (options !== undefined && (typeof options !== 'object' || Array.isArray(options))) {
			throw new Error(`${where} has invalid options`);
		}
		if (seen.has(columnNameKey(name))) throw new Error(`${where} repeats the name "${name}"`);
		seen.add(columnNameKey(name));
		return { name, type: type as ColumnType, options: (options ?? {}) as ColumnOptions };
	});
}
