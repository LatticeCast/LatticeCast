import { describe, expect, it } from 'vitest';
import { sanitizeOption } from './sanitize';

const html = '<img src=x onerror=alert(1)>';

describe('sanitizeOption', () => {
	it('forces every tooltip onto the canvas, wherever it is nested', () => {
		const clean = sanitizeOption({
			tooltip: { formatter: html, renderMode: 'html', extraCssText: 'x' },
			series: [{ type: 'bar', tooltip: { formatter: html } }],
			media: [{ option: { tooltip: [{ formatter: html }] } }]
		});
		expect(clean).toEqual({
			tooltip: { formatter: html, renderMode: 'richText' },
			series: [{ type: 'bar', tooltip: { formatter: html, renderMode: 'richText' } }],
			media: [{ option: { tooltip: [{ formatter: html, renderMode: 'richText' }] } }]
		});
	});

	it('drops string links and the data view, keeps axis linking', () => {
		const clean = sanitizeOption({
			title: { text: 't', link: 'javascript:alert(1)', sublink: 'javascript:alert(1)' },
			toolbox: { feature: { dataView: { lang: [html] }, saveAsImage: {} } },
			axisPointer: { link: [{ xAxisIndex: 'all' }] }
		});
		expect(clean).toEqual({
			title: { text: 't' },
			toolbox: { feature: { saveAsImage: {} } },
			axisPointer: { link: [{ xAxisIndex: 'all' }] }
		});
	});

	it('leaves the rows of a dataset alone', () => {
		const option = { dataset: [{ source: [{ link: 'https://example.com', tooltip: 'a' }] }] };
		expect(sanitizeOption(option)).toEqual(option);
	});
});
