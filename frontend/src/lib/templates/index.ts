// lib/templates/index.ts
//
// A template is the frontend's way of seeding a table: columns for the server,
// then views of our own. The server knows nothing about PM, CRM or workflows.

import type { Column, ColumnOptions, ColumnType } from '$lib/types/table';

export interface SeedColumn {
	name: string;
	type: ColumnType;
	options?: ColumnOptions;
}

export interface SeedView {
	name: string;
	type: string;
	config: Record<string, unknown>;
}

export interface Template {
	columns: SeedColumn[];
	/** Built after the table exists, because views refer to column ids. The first is the default. */
	views: (columnId: (name: string) => string, tableName: string) => SeedView[];
}

export type TemplateKind = 'pm' | 'crm' | 'workflow';

function select(name: string, choices: [string, string][]): SeedColumn {
	return {
		name,
		type: 'text',
		options: { display: 'select', choices: choices.map(([value, color]) => ({ value, color })) }
	};
}

const doc: SeedColumn = { name: 'Doc', type: 'blob', options: { kind: 'text' } };
const text = (name: string): SeedColumn => ({ name, type: 'text' });
const date = (name: string): SeedColumn => ({ name, type: 'int', options: { display: 'date' } });

const pm: Template = {
	columns: [
		text('Title'),
		doc,
		select('Type', [
			['epic', '#a78bfa'],
			['story', '#60a5fa'],
			['task', '#4ade80'],
			['bug', '#f87171']
		]),
		select('Status', [
			['todo', '#9ca3af'],
			['in_progress', '#60a5fa'],
			['testing', '#a78bfa'],
			['debugging', '#f87171'],
			['review', '#facc15'],
			['done', '#4ade80'],
			['merged', '#34d399']
		]),
		select('Priority', [
			['critical', '#ef4444'],
			['high', '#f97316'],
			['medium', '#facc15'],
			['low', '#9ca3af']
		]),
		text('Assignee'),
		date('Start Date'),
		date('Due Date'),
		{ name: 'Estimate', type: 'int' },
		{ name: 'Tags', type: 'strings' },
		text('Description'),
		text('Parent')
	],
	views: (columnId) => [
		{
			name: 'Sprint Board',
			type: 'kanban',
			config: {
				group_by: columnId('Status'),
				card_fields: [columnId('Title'), columnId('Priority'), columnId('Assignee')]
			}
		},
		{
			name: 'Roadmap',
			type: 'timeline',
			config: {
				start_col: columnId('Start Date'),
				end_col: columnId('Due Date'),
				color_by: columnId('Status'),
				group_by: columnId('Type')
			}
		}
	]
};

function barChart(title: string, lql: string, y: string) {
	return {
		kind: 'chart',
		title,
		lql,
		echarts: {
			dataset: [{ $inject: 'rows' }],
			xAxis: { type: 'category' },
			yAxis: { type: 'value' },
			series: [{ type: 'bar', encode: { x: 'dim_0', y } }]
		}
	};
}

const crm: Template = {
	columns: [
		text('Title'),
		doc,
		select('Stage', [
			['lead', '#9ca3af'],
			['qualified', '#60a5fa'],
			['proposal', '#facc15'],
			['won', '#4ade80'],
			['lost', '#f87171']
		]),
		{ name: 'Value', type: 'double' },
		text('Owner'),
		date('Close Date'),
		{ name: 'Tags', type: 'strings' },
		text('Description')
	],
	views: (columnId, tableName) => {
		const from = `table(${JSON.stringify(tableName)})`;
		return [
			{
				name: 'Pipeline',
				type: 'kanban',
				config: {
					group_by: columnId('Stage'),
					card_fields: [columnId('Title'), columnId('Value'), columnId('Owner')]
				}
			},
			{
				name: 'Sales Dashboard',
				type: 'dashboard',
				config: {
					layout: [
						{ id: 'pipeline_value', x: 0, y: 0, w: 3, h: 2 },
						{ id: 'by_stage', x: 3, y: 0, w: 6, h: 4 },
						{ id: 'by_owner', x: 9, y: 0, w: 3, h: 4 },
						{ id: 'won_value', x: 0, y: 2, w: 3, h: 2 },
						{ id: 'recent', x: 0, y: 4, w: 12, h: 4 }
					],
					blocks: {
						pipeline_value: {
							kind: 'number',
							title: 'Pipeline Value',
							lql: `${from} | filter((r)->{r.stage in @["lead","qualified","proposal"]}) | aggregate(@{"value": sum(r.value)})`,
							field: 'value',
							format: '$,.0f'
						},
						by_stage: barChart(
							'Value by Stage',
							`${from} | group_by((r)->{r.stage}) | aggregate(@{"value": sum(r.value)})`,
							'value'
						),
						by_owner: barChart(
							'Deals by Owner',
							`${from} | group_by((r)->{r.owner}) | aggregate(count())`,
							'count'
						),
						won_value: {
							kind: 'number',
							title: 'Won Value',
							lql: `${from} | filter((r)->{r.stage=="won"}) | aggregate(@{"value": sum(r.value)})`,
							field: 'value',
							format: '$,.0f'
						},
						recent: { kind: 'list', title: 'Recent Deals', lql: `${from} | limit(10)`, columns: [] }
					}
				}
			}
		];
	}
};

const workflow: Template = {
	columns: [
		text('name'),
		select('type', [
			['START', '#15a74b'],
			['STEP', '#246ac0'],
			['TOOL', '#dbb726'],
			['CONDITION', '#744de7'],
			['INFO', '#9ca3af'],
			['SUBGRAPH', '#f97316']
		]),
		text('description'),
		select('graph_name', [['root', '#9ca3af']]),
		text('nexts'),
		text('true_next'),
		text('false_next'),
		{ name: 'pos_x', type: 'double' },
		{ name: 'pos_y', type: 'double' }
	],
	views: () => [{ name: 'Workflow', type: 'workflow', config: {} }]
};

export const TEMPLATES: Record<TemplateKind, Template> = { pm, crm, workflow };

export function columnIdByName(columns: Column[]): (name: string) => string {
	return (name) => {
		const column = columns.find((c) => c.name === name);
		if (!column) throw new Error(`Template column "${name}" was not created`);
		return column.column_id;
	};
}
