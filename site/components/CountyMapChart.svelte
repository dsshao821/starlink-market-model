<script>
	import { onMount, onDestroy } from 'svelte';
	import { base } from '$app/paths';
	import { goto } from '$app/navigation';
	import * as echarts from 'echarts';
	import { TIER_COLORS, TIER_LABELS, TIER_ORDER } from './tierColors.js';
	import { areaOptions, areaBounds, areaFraming, prepare, ASPECT_SCALE, REGION_ORDER } from './mapAreas.js';

	export let rows = [];
	export let height = 520;

	let el;
	let chart;
	let status = 'Loading map...';
	let mapReady = false; // the county outlines are registered with ECharts
	let resizeObserver;
	let geo = null; // the county outlines, with the insets already moved
	let area = 'all'; // what the zoom picker shows: 'all', 'region:West' or 'state:53'

	// The picker: the whole US, then each region with its states under it, then Puerto Rico.
	const options = areaOptions();
	const groups = REGION_ORDER.map((g) => ({ name: g === 'Territory' ? 'Territory' : g, options: options.filter((o) => o.group === g) }));

	const byFips = new Map();

	function render() {
		if (!chart || !mapReady || !rows?.length) return;
		// A picked region or state is scaled to fit the chart in its own shape; the whole US keeps the
		// original framing. Scrolling and dragging still work from either view.
		const bounds = area === 'all' ? null : areaBounds(geo, area);
		const framing = bounds
			? areaFraming(bounds, chart.getWidth(), chart.getHeight())
			: { layoutCenter: ['50%', '50%'], layoutSize: '100%', zoom: 1.4 };
		byFips.clear();
		for (const r of rows) byFips.set(String(r.county_fips), r);
		chart.setOption(
			{
				animation: false,
				tooltip: {
					trigger: 'item',
					confine: true,
					formatter: (p) => {
						const r = byFips.get(p.name);
						if (!r) return '';
						const tier = TIER_LABELS[r.tier] ?? r.tier;
						const rank = r.score_rank == null ? 'not ranked' : `#${Number(r.score_rank).toLocaleString()}`;
						const mh = r.market_hh == null ? '' : `<br/>Unserved households (weighted): ${Math.round(r.market_hh).toLocaleString()}`;
						return `<b>${r.county_name}</b><br/>${tier} · rank ${rank}${mh}`;
					}
				},
				series: [
					{
						type: 'map',
						map: 'counties',
						roam: true,
						...framing,
						scaleLimit: { min: 1, max: 40 },
						selectedMode: false,
						aspectScale: ASPECT_SCALE,
						itemStyle: { borderColor: 'rgba(148,163,184,0.35)', borderWidth: 0.3 },
						emphasis: { label: { show: false }, itemStyle: { borderColor: '#ffffff', borderWidth: 1.2 } },
						label: { show: false },
						data: rows.map((r) => ({
							name: String(r.county_fips),
							itemStyle: { areaColor: TIER_COLORS[r.tier] ?? TIER_COLORS['Insufficient data'] }
						}))
					}
				]
			},
			true
		);
		status = '';
	}

	onMount(async () => {
		chart = echarts.init(el, null, { renderer: 'canvas' });
		chart.on('click', (e) => {
			if (byFips.has(e.name)) goto(`${base}/county/${e.name}`);
		});
		resizeObserver = new ResizeObserver(() =>
			requestAnimationFrame(() => {
				if (!chart) return;
				const [width, height] = [chart.getWidth(), chart.getHeight()];
				chart.resize();
				// a picked area's size is in pixels, so work it out again (this also resets any dragging)
				if (area !== 'all' && (chart.getWidth() !== width || chart.getHeight() !== height)) render();
			})
		);
		resizeObserver.observe(el);
		try {
			const res = await fetch(`${base}/counties.geojson`);
			if (!res.ok) throw new Error(String(res.status));
			geo = prepare(await res.json());
			echarts.registerMap('counties', geo);
			mapReady = true;
			render();
		} catch (e) {
			status = 'The map could not be loaded.';
		}
	});

	$: if (mapReady && rows && area) render();

	onDestroy(() => {
		resizeObserver?.disconnect();
		chart?.dispose();
	});
</script>

<div class="county-map">
	<label class="zoom">
		<span>Zoom to</span>
		<select bind:value={area} aria-label="Zoom to a region or state">
			<option value="all">All of the US</option>
			{#each groups as g}
				<optgroup label={g.name}>
					{#each g.options as o}
						<option value={o.value}>{o.label}</option>
					{/each}
				</optgroup>
			{/each}
		</select>
	</label>
	<div bind:this={el} class="chart" style="height: {height}px;" />
	{#if status}<p class="status">{status}</p>{/if}
	<ul class="legend" aria-label="Map colors">
		{#each TIER_ORDER as t}
			<li><span class="swatch" style="background: {TIER_COLORS[t]}" />{TIER_LABELS[t] ?? t}</li>
		{/each}
	</ul>
	<p class="hint">Pick a region or state to zoom to it, or scroll to zoom and drag to pan. Click a county for its page. Alaska, Hawaii and Puerto Rico are moved next to the lower 48 and not to scale.</p>
</div>

<style>
	.county-map {
		position: relative;
		margin: 1rem 0;
	}
	.chart {
		width: 100%;
	}
	.zoom {
		display: inline-flex;
		align-items: center;
		gap: 0.5rem;
		margin: 0 0 0.5rem;
		font-size: 0.875rem;
	}
	.zoom select {
		font: inherit;
		padding: 0.2rem 0.4rem;
		border: 1px solid rgba(148, 163, 184, 0.6);
		border-radius: 4px;
		background: transparent;
		color: inherit;
	}
	.zoom select option,
	.zoom select optgroup {
		color: initial;
	}
	.status {
		position: absolute;
		top: 45%;
		width: 100%;
		text-align: center;
		margin: 0;
		opacity: 0.7;
	}
	.legend {
		display: flex;
		flex-wrap: wrap;
		gap: 0.25rem 1.25rem;
		list-style: none;
		margin: 0.5rem 0 0;
		padding: 0;
		font-size: 0.875rem;
	}
	.swatch {
		display: inline-block;
		width: 0.8rem;
		height: 0.8rem;
		border-radius: 2px;
		margin-right: 0.4rem;
		vertical-align: -1px;
	}
	.hint {
		font-size: 0.75rem;
		opacity: 0.7;
		margin: 0.4rem 0 0;
	}
</style>
