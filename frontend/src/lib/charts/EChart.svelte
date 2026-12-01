<script lang="ts">
	import * as echarts from 'echarts';
	import { onMount } from 'svelte';
	import { isDark } from '$lib/UI/theme.svelte';
	import { sanitizeOption } from './sanitize';

	let { option }: { option: Record<string, unknown> } = $props();

	let container: HTMLDivElement;
	let chart: echarts.ECharts;

	onMount(() => {
		chart = echarts.init(container, isDark.value ? 'dark' : undefined);
		chart.setOption(sanitizeOption(option) as echarts.EChartsOption);
		const ro = new ResizeObserver(() => chart.resize());
		ro.observe(container);
		return () => {
			ro.disconnect();
			chart.dispose();
		};
	});

	$effect(() => {
		const clean = sanitizeOption(option) as echarts.EChartsOption;
		if (chart) chart.setOption(clean, true);
	});
</script>

<div bind:this={container} class="h-full w-full"></div>
