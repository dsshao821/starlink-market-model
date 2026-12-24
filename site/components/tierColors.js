// One place for the tier colors, so the map and the tier key can't drift apart.
export const TIER_COLORS = {
	Push: '#f59e0b',
	Hold: '#e11d48',
	Grow: '#38bdf8',
	'Low priority': '#64748b',
	'Insufficient data': '#334155'
};
// What the site calls each tier in text
export const TIER_LABELS = { 'Insufficient data': 'Not scored' };
export const TIER_ORDER = ['Push', 'Grow', 'Hold', 'Low priority', 'Insufficient data'];
