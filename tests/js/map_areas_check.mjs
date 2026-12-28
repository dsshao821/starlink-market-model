// Checks site/components/mapAreas.js against the committed county outlines. Run by tests/test_map_areas.py
// (node tests/js/map_areas_check.mjs <repo root>); prints one JSON line with what it found.
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';

const root = process.argv[2];
const m = await import(pathToFileURL(join(root, 'site/components/mapAreas.js')).href);
const geo = m.prepare(JSON.parse(readFileSync(join(root, 'site/static/counties.geojson'), 'utf8')));
const options = m.areaOptions();
const bounds = {};
for (const o of options) bounds[o.value] = m.areaBounds(geo, o.value);
const framings = [];
for (const [width, height] of [[900, 520], [360, 520]])
	for (const [value, box] of Object.entries(bounds))
		if (box) framings.push({ value, width, height, ...m.areaFraming(box, width, height) });
const prefixes = [...new Set(geo.features.map((f) => String(f.properties.county_fips).slice(0, 2)))].sort();
console.log(JSON.stringify({ options, bounds, framings, aspectScale: m.ASPECT_SCALE, prefixes, states: m.STATES, regions: m.REGION_ORDER }));
