<script>
	import '@evidence-dev/tailwind/fonts.css';
	import '../app.css';
	import { EvidenceDefaultLayout } from '@evidence-dev/core-components';
	import { base } from '$app/paths';
	import { onMount } from 'svelte';
	import { TIER_COLORS } from '../components/tierColors.js';
	import { AUTHOR, REPO_URL } from '../components/author.js';
	import SiteFooter from '../components/SiteFooter.svelte';
	export let data;

	// open on screens wide enough for the sidebar, collapsed on small ones so it doesn't cover the page
	let open = true;
	onMount(() => {
		open = window.matchMedia('(min-width: 768px)').matches;
	});
</script>

<!-- The header names the site and its author in place of the Evidence logo; the GitHub icon opens the repo. -->
<EvidenceDefaultLayout
	{data}
	title="Starlink market model by {AUTHOR.name}"
	githubRepo={REPO_URL}
	builtWithEvidence={false}
>
	<svelte:fragment slot="content">
		<slot />
		<SiteFooter />
	</svelte:fragment>
</EvidenceDefaultLayout>

<!--
	Tier key: fixed to the viewport so it stays in view while you scroll. On medium screens and up it sits
	at the bottom of the left sidebar; on small screens it collapses to a button at the bottom of the page.
	Wording matches the tier rules in config/weights.yaml and the Methodology page. If the rules change, change this too.
-->
<aside class="tier-key print:hidden" aria-label="What the tiers mean">
	<details bind:open class="tier-key-details">
		<summary>What the tiers mean</summary>
		<dl>
			<dt><span class="swatch" style="background: {TIER_COLORS['Push']}"></span>Push</dt>
			<dd>Strong fit and one of the larger markets.</dd>
			<dt><span class="swatch" style="background: {TIER_COLORS['Grow']}"></span>Grow</dt>
			<dd>Good fit, but a smaller or middling market.</dd>
			<dt><span class="swatch" style="background: {TIER_COLORS['Hold']}"></span>Hold</dt>
			<dd>Strong demand, but the network there is likely full. Only in states with a capacity check, on assumed capacity.</dd>
			<dt><span class="swatch" style="background: {TIER_COLORS['Low priority']}"></span>Low priority</dt>
			<dd>Already well served, weak fit, or median income under $40,000.</dd>
			<dt><span class="swatch" style="background: {TIER_COLORS['Insufficient data']}"></span>Not scored</dt>
			<dd>Too little data.</dd>
		</dl>
		<a href="{base}/methodology">How the score works</a>
	</details>
</aside>

<style>
	.tier-key {
		position: fixed;
		z-index: 30;
		/* small screens: a bar along the bottom */
		left: 0.75rem;
		right: 0.75rem;
		bottom: 0.75rem;
		font-size: 0.8125rem;
		line-height: 1.35;
		background: var(--base-100, #fff);
		color: var(--base-content, inherit);
		border: 1px solid var(--base-300, #cbd5e1);
		border-radius: 0.5rem;
		box-shadow: 0 4px 14px rgb(0 0 0 / 0.25);
		max-height: 70vh;
		overflow-y: auto;
	}
	.tier-key-details > summary {
		cursor: pointer;
		font-weight: 600;
		padding: 0.6rem 0.75rem;
		color: var(--base-heading, inherit);
	}
	dl {
		margin: 0;
		padding: 0 0.75rem 0.25rem;
	}
	.swatch {
		display: inline-block;
		width: 0.7rem;
		height: 0.7rem;
		border-radius: 2px;
		margin-right: 0.4rem;
		vertical-align: -1px;
	}
	dt {
		font-weight: 600;
		margin-top: 0.5rem;
		color: var(--base-heading, inherit);
	}
	dd {
		margin: 0;
	}
	a {
		display: block;
		padding: 0.5rem 0.75rem 0.75rem;
		text-decoration: underline;
	}
	/* from the width where Evidence shows its left sidebar: pin under the navigation, in line with it.
	   The page container is at most 80rem wide, centred, with 3rem side padding at this width. */
	@media (min-width: 768px) {
		.tier-key {
			left: calc(max(0px, (100vw - 80rem) / 2) + 3rem);
			right: auto;
			width: 12rem;
			bottom: 2rem;
		}
	}
	/* very short windows: don't sit on top of the navigation */
	@media (min-width: 768px) and (max-height: 640px) {
		.tier-key-details:not([open]) {
			max-height: 2.5rem;
		}
	}
</style>
