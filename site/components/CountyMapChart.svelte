<script>
	import { onMount, onDestroy } from 'svelte';
	import { base } from '$app/paths';
	import { goto } from '$app/navigation';
	import * as echarts from 'echarts';
	import { TIER_COLORS, TIER_LABELS, TIER_ORDER } from './tierColors.js';

	export let rows = [];
	export let height = 520;

	let el;
	let chart;
	let status = 'Loading map...';
	let mapReady = false; // the county outlines are registered with ECharts
	let resizeObserver;

	const byFips = new Map();

	// Move Alaska, Hawaii and Puerto Rico next to the lower 48 so one view shows everything.
	// This is a drawing shortcut, not a map projection: positions and sizes of the insets are approximate.
	function shift(coords, f) {
		if (typeof coords[0] === 'number') {
			let [x, y] = coords;
			if (x > 0) x -= 360; // Aleutian islands east of the 180th meridian
			return f(x, y);
		}
		return coords.map((c) => shift(c, f));
	}
	const insets = {
		'02': (x, y) => [(x + 150) * 0.22 - 118, (y - 63) * 0.4 + 26.5], // Alaska, shrunk
		'15': (x, y) => [x + 157.5 - 107, y - 20.5 + 25], // Hawaii, moved
		'72': (x, y) => [x + 66.2 - 75, y - 18.2 + 25] // Puerto Rico, moved
	};

	function prepare(geo) {
		for (const feat of geo.features) {
			const fips = feat.properties.county_fips;
			feat.properties.name = fips; // ECharts matches map regions to data by name
			const f = insets[fips.slice(0, 2)];
			feat.geometry.coordinates = shift(feat.geometry.coordinates, f ?? ((x, y) => [x > 0 ? x - 360 : x, y]));
		}
		return geo;
	}

	function render() {
		if (!chart || !mapReady || !rows?.length) return;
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
						zoom: 1.4,
						scaleLimit: { min: 1, max: 40 },
						selectedMode: false,
						aspectScale: 0.78,
						layoutCenter: ['50%', '50%'],
						layoutSize: '100%',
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
		resizeObserver = new ResizeObserver(() => requestAnimationFrame(() => chart?.resize()));
		resizeObserver.observe(el);
		try {
			const res = await fetch(`${base}/counties.geojson`);
			if (!res.ok) throw new Error(String(res.status));
			echarts.registerMap('counties', prepare(await res.json()));
			mapReady = true;
			render();
		} catch (e) {
			status = 'The map could not be loaded.';
		}
	});

	$: if (mapReady && rows) render();

	onDestroy(() => {
		resizeObserver?.disconnect();
		chart?.dispose();
	});
</script>

<div class="county-map">
	<div bind:this={el} class="chart" style="height: {height}px;" />
	{#if status}<p class="status">{status}</p>{/if}
	<ul class="legend" aria-label="Map colors">
		{#each TIER_ORDER as t}
			<li><span class="swatch" style="background: {TIER_COLORS[t]}" />{TIER_LABELS[t] ?? t}</li>
		{/each}
	</ul>
	<p class="hint">Scroll to zoom, drag to pan, click a county for its page. Alaska, Hawaii and Puerto Rico are moved next to the lower 48 and not to scale.</p>
</div>

<style>
	.county-map {
		position: relative;
		margin: 1rem 0;
	}
	.chart {
		width: 100%;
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
