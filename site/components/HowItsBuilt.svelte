<script>
	import { REPO_URL } from './author.js';

	// Keep these in step with the README's Data sources, Automation and MCP sections.
	const steps = [
		{ label: 'Sources', text: 'FCC broadband map, Census ACS, Ookla speed tests, CelesTrak orbits, state BEAD awards' },
		{ label: 'Pipeline', text: 'Python and SQL on DuckDB, Parquet between steps, weights in one YAML file' },
		{ label: 'Checks', text: 'pytest and an MCP eval in GitHub Actions on every pull request and push to main, monthly data-freshness check' },
		{ label: 'Outputs', text: 'This site and a read-only MCP server that answers questions from the same files' }
	];
</script>

<section class="how" aria-label="How it's built">
	<p class="how-title">How it's built</p>
	<ol>
		{#each steps as s}
			<li><span class="label">{s.label}</span><span class="text">{s.text}</span></li>
		{/each}
	</ol>
	<p class="how-link"><a href={REPO_URL} target="_blank" rel="noreferrer">Code, tests and build log on GitHub</a></p>
</section>

<style>
	.how {
		margin: 1.25rem 0 1.5rem;
	}
		.how-title {
		font-size: 0.75rem;
		font-weight: 600;
		text-transform: uppercase;
		letter-spacing: 0.05em;
		color: var(--base-content-muted, #64748b);
		margin: 0 0 0.5rem;
	}
	ol {
		list-style: none;
		margin: 0;
		padding: 0;
		display: grid;
		grid-template-columns: 1fr;
		gap: 0.5rem;
	}
	li {
		position: relative;
		border: 1px solid var(--base-300, #cbd5e1);
		border-radius: 0.5rem;
		padding: 0.5rem 0.65rem;
		font-size: 0.8125rem;
		line-height: 1.35;
	}
	.label {
		display: block;
		font-weight: 600;
		color: var(--base-heading, inherit);
	}
	.how-link {
		margin: 0.5rem 0 0;
		font-size: 0.8125rem;
	}
	.how-link a {
		text-decoration: underline;
	}
	/* side by side with arrows once there is room */
	@media (min-width: 1100px) {
		ol {
			grid-template-columns: repeat(4, 1fr);
			gap: 1.25rem;
		}
		li:not(:last-child)::after {
			content: '→';
			position: absolute;
			right: -1rem;
			top: 50%;
			transform: translateY(-50%);
			color: var(--base-content-muted, #64748b);
		}
	}
</style>
