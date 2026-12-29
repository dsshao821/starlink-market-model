<script>
	import { AUTHOR, REPO_URL } from './author.js';

	$: links = [
		{ label: 'GitHub', href: AUTHOR.github },
		{ label: 'LinkedIn', href: AUTHOR.linkedin },
		{ label: 'Resume', href: AUTHOR.resume },
		{ label: 'Source code', href: REPO_URL }
	].filter((l) => l.href);
</script>

<footer class="site-footer print:hidden" aria-label="About this site">
	<p class="byline">
		Built by <strong>{AUTHOR.name}</strong>, {AUTHOR.role}.
		{#each links as l, i}<a href={l.href} target="_blank" rel="noreferrer">{l.label}</a
			>{#if i < links.length - 1}<span class="sep" aria-hidden="true">·</span>{/if}{/each}
	</p>
	<p class="fine">
		An independent project on public data. Not affiliated with or endorsed by SpaceX or Starlink.
		Site made with <a href="https://evidence.dev" target="_blank" rel="noreferrer">Evidence</a>.
	</p>
</footer>

<style>
	.site-footer {
		margin-top: 3rem;
		padding-top: 1rem;
		border-top: 1px solid var(--base-300, #cbd5e1);
		font-size: 0.875rem;
		line-height: 1.5;
	}
	.site-footer p {
		margin: 0 0 0.35rem;
	}
	.byline a {
		margin-left: 0.25rem;
	}
	.sep {
		margin-left: 0.25rem;
		color: var(--base-content-muted, #64748b);
	}
	.fine {
		color: var(--base-content-muted, #64748b);
		font-size: 0.8125rem;
	}
	a {
		text-decoration: underline;
	}
	/* small screens: keep the last line clear of the fixed tier key bar (see +layout.svelte) */
	@media (max-width: 767px) {
		.site-footer {
			padding-bottom: 1.5rem;
		}
	}
</style>
