// lib/charts/sanitize.ts
//
// A chart option is data: it comes from a `_config` row that any member with
// write access can edit, and every other member renders it. ECharts has a few
// places that hand an option string to the DOM or to window.open, so none of
// them survive here.

// Settings that make an HTML tooltip do more than draw, and the data view,
// which builds its panel with innerHTML.
const DROPPED = new Set([
	'extraCssText',
	'className',
	'appendTo',
	'appendToBody',
	'renderMode',
	'dataView'
]);

// Opened with window.open on click, `javascript:` included. A non-string `link`
// is axisPointer's axis linking and is kept.
const LINKS = new Set(['link', 'sublink']);

function isObject(value: unknown): value is Record<string, unknown> {
	return value !== null && typeof value === 'object' && !Array.isArray(value);
}

/** Draw the tooltip on the canvas, where a formatter string is only text. */
function plainTooltip(value: unknown): unknown {
	if (Array.isArray(value)) return value.map(plainTooltip);
	return isObject(value) ? { ...value, renderMode: 'richText' } : value;
}

export function sanitizeOption(value: unknown): unknown {
	if (Array.isArray(value)) return value.map(sanitizeOption);
	if (!isObject(value)) return value;
	const out: [string, unknown][] = [];
	for (const [key, child] of Object.entries(value)) {
		if (DROPPED.has(key)) continue;
		if (LINKS.has(key) && typeof child === 'string') continue;
		// A dataset's rows are only values; a column named `link` is not a setting.
		if (key === 'source' && Array.isArray(child)) {
			out.push([key, child]);
			continue;
		}
		const clean = sanitizeOption(child);
		out.push([key, key === 'tooltip' ? plainTooltip(clean) : clean]);
	}
	return Object.fromEntries(out);
}
