// The areas the county map can zoom to: the four Census regions, then each state inside its region,
// then Puerto Rico. One list feeds the map's zoom picker, so a region and its states sit together.
// Regions follow the Census Bureau (the same ones the MCP server's territory export uses).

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

export function prepare(geo) {
	for (const feat of geo.features) {
		const fips = feat.properties.county_fips;
		feat.properties.name = fips; // ECharts matches map regions to data by name
		const f = insets[fips.slice(0, 2)];
		feat.geometry.coordinates = shift(feat.geometry.coordinates, f ?? ((x, y) => [x > 0 ? x - 360 : x, y]));
	}
	return geo;
}

export const REGION_ORDER = ['Northeast', 'Midwest', 'South', 'West', 'Territory'];

// [state FIPS, code, name, region]
export const STATES = [
	['09', 'CT', 'Connecticut', 'Northeast'],
	['23', 'ME', 'Maine', 'Northeast'],
	['25', 'MA', 'Massachusetts', 'Northeast'],
	['33', 'NH', 'New Hampshire', 'Northeast'],
	['34', 'NJ', 'New Jersey', 'Northeast'],
	['36', 'NY', 'New York', 'Northeast'],
	['42', 'PA', 'Pennsylvania', 'Northeast'],
	['44', 'RI', 'Rhode Island', 'Northeast'],
	['50', 'VT', 'Vermont', 'Northeast'],
	['17', 'IL', 'Illinois', 'Midwest'],
	['18', 'IN', 'Indiana', 'Midwest'],
	['19', 'IA', 'Iowa', 'Midwest'],
	['20', 'KS', 'Kansas', 'Midwest'],
	['26', 'MI', 'Michigan', 'Midwest'],
	['27', 'MN', 'Minnesota', 'Midwest'],
	['29', 'MO', 'Missouri', 'Midwest'],
	['31', 'NE', 'Nebraska', 'Midwest'],
	['38', 'ND', 'North Dakota', 'Midwest'],
	['39', 'OH', 'Ohio', 'Midwest'],
	['46', 'SD', 'South Dakota', 'Midwest'],
	['55', 'WI', 'Wisconsin', 'Midwest'],
	['01', 'AL', 'Alabama', 'South'],
	['05', 'AR', 'Arkansas', 'South'],
	['10', 'DE', 'Delaware', 'South'],
	['11', 'DC', 'District of Columbia', 'South'],
	['12', 'FL', 'Florida', 'South'],
	['13', 'GA', 'Georgia', 'South'],
	['21', 'KY', 'Kentucky', 'South'],
	['22', 'LA', 'Louisiana', 'South'],
	['24', 'MD', 'Maryland', 'South'],
	['28', 'MS', 'Mississippi', 'South'],
	['37', 'NC', 'North Carolina', 'South'],
	['40', 'OK', 'Oklahoma', 'South'],
	['45', 'SC', 'South Carolina', 'South'],
	['47', 'TN', 'Tennessee', 'South'],
	['48', 'TX', 'Texas', 'South'],
	['51', 'VA', 'Virginia', 'South'],
	['54', 'WV', 'West Virginia', 'South'],
	['02', 'AK', 'Alaska', 'West'],
	['04', 'AZ', 'Arizona', 'West'],
	['06', 'CA', 'California', 'West'],
	['08', 'CO', 'Colorado', 'West'],
	['15', 'HI', 'Hawaii', 'West'],
	['16', 'ID', 'Idaho', 'West'],
	['30', 'MT', 'Montana', 'West'],
	['32', 'NV', 'Nevada', 'West'],
	['35', 'NM', 'New Mexico', 'West'],
	['41', 'OR', 'Oregon', 'West'],
	['49', 'UT', 'Utah', 'West'],
	['53', 'WA', 'Washington', 'West'],
	['56', 'WY', 'Wyoming', 'West'],
	['72', 'PR', 'Puerto Rico', 'Territory']
];

// Alaska and Hawaii are drawn as insets away from their real place, so a region view leaves them out
// (each can still be picked on its own).
const INSET_STATES = new Set(['02', '15']);

// The zoom picker's choices, in order: { value, label, group } where group is the region heading.
export function areaOptions() {
	const out = [{ value: 'all', label: 'All of the US', group: null }];
	for (const region of REGION_ORDER) {
		const states = STATES.filter((s) => s[3] === region);
		if (region !== 'Territory') out.push({ value: `region:${region}`, label: `All of the ${region}`, group: region });
		for (const [fips, , name] of states) {
			out.push({ value: `state:${fips}`, label: name, group: region === 'Territory' ? 'Territory' : region });
		}
	}
	return out;
}

// The state FIPS codes an area covers ('all' covers everything and returns null).
export function areaStates(value) {
	if (!value || value === 'all') return null;
	const [kind, key] = value.split(':');
	if (kind === 'state') return new Set([key]);
	if (kind === 'region') return new Set(STATES.filter((s) => s[3] === key && !INSET_STATES.has(s[0])).map((s) => s[0]));
	return null;
}

function walk(coords, visit) {
	if (typeof coords[0] === 'number') visit(coords[0], coords[1]);
	else for (const c of coords) walk(c, visit);
}

// The box around an area's counties in the (already shifted) map coordinates, padded by `pad` of its size,
// as ECharts' boundingCoords wants it: [[west, north], [east, south]]. null when no county matches.
export function areaBounds(geo, value, pad = 0.06) {
	const states = areaStates(value);
	if (!states) return null;
	let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
	for (const feat of geo.features) {
		if (!states.has(String(feat.properties.county_fips).slice(0, 2))) continue;
		walk(feat.geometry.coordinates, (x, y) => {
			if (x < x0) x0 = x;
			if (x > x1) x1 = x;
			if (y < y0) y0 = y;
			if (y > y1) y1 = y;
		});
	}
	if (!isFinite(x0)) return null;
	// a small state (DC) still gets some surroundings
	const px = Math.max((x1 - x0) * pad, 0.15);
	const py = Math.max((y1 - y0) * pad, 0.15);
	return [[x0 - px, y1 + py], [x1 + px, y0 - py]];
}

// How much ECharts squeezes longitude against latitude. The map series and areaFraming must agree on it.
export const ASPECT_SCALE = 0.78;

// ECharts series options that frame a box from areaBounds on a width x height chart without stretching it.
// (Giving top, bottom, left and right together would fill the chart and ignore the map's shape.) layoutSize
// is the longer side of the drawn area in pixels, so it depends on the chart's size: recompute on resize.
export function areaFraming(bounds, width, height, margin = 8) {
	const [[west, north], [east, south]] = bounds;
	const aspect = ((east - west) / (north - south)) * ASPECT_SCALE;
	const w = width - 2 * margin;
	const h = height - 2 * margin;
	const layoutSize = aspect > 1 ? Math.min(w, h * aspect) : Math.min(h, w / aspect);
	return { boundingCoords: bounds, layoutCenter: ['50%', '50%'], layoutSize, zoom: 1 };
}
