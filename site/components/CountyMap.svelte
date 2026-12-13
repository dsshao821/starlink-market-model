<script>
	// County map for the home page. Evidence's built-in AreaMap draws every county as its own interactive
	// Leaflet SVG shape, which froze the page with 3,000+ counties. This draws them on one canvas with
	// ECharts instead, so it stays responsive. Usage: <CountyMap data={map_counties} />
	// Needs columns county_fips, county_name, tier, score_rank, market_hh.
	import { QueryLoad } from '@evidence-dev/core-components';
	import { Query } from '@evidence-dev/sdk/usql';
	import CountyMapChart from './CountyMapChart.svelte';

	export let data;
	export let height = 520;
</script>

<QueryLoad {data} let:loaded>
	<CountyMapChart rows={Query.isQuery(loaded) ? Array.from(loaded) : loaded} {height} />
</QueryLoad>
