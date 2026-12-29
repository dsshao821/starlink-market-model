<script>
	// The homepage's "Ask it in plain English" section: a few answers the real MCP server gave on the
	// site data this page is built from. mcpExamples.json is git-ignored and written right before each
	// build by `make site-examples` (src/smm/site_examples.py); `make site-dev` and `make site` run it.
	import doc from './mcpExamples.json';

	const README_MCP = 'https://github.com/dsshao821/starlink-market-model#ask-it-questions-mcp-server';
	let open = 0; // the example shown; the first one opens by default
</script>

{#if doc.examples.length}
<section class="mcp" aria-label="Ask it in plain English">
	<p class="intro">
		Each answer below comes from one call to the server's tools on the build of {doc.built_on}, the same data
		as the map. The answers are generated from the tool's output when the site is built, not written by hand.
	</p>

	<div class="tabs" role="tablist" aria-label="Example questions">
		{#each doc.examples as ex, i}
			<button
				role="tab"
				aria-selected={open === i}
				class:active={open === i}
				on:click={() => (open = i)}
			>
				{ex.question}
			</button>
		{/each}
	</div>

	{#each doc.examples as ex, i}
		{#if open === i}
			<article class="answer" role="tabpanel">
				<p class="q">{ex.question}</p>
				<p class="call"><code>{ex.call}</code></p>
				<ul>
					{#each ex.answer as line}
						<li>{line}</li>
					{/each}
				</ul>
				<div class="table-wrap">
					<table>
						<thead>
							<tr>
								{#each ex.table.columns as c}<th>{c}</th>{/each}
							</tr>
						</thead>
						<tbody>
							{#each ex.table.rows as row}
								<tr>
									{#each row as cell}<td>{cell}</td>{/each}
								</tr>
							{/each}
						</tbody>
					</table>
				</div>
				<details>
					<summary>The tool's output (trimmed)</summary>
					<pre>{JSON.stringify(ex.output, null, 1)}</pre>
				</details>
			</article>
		{/if}
	{/each}

	<p class="how-to">
		The server runs on your own computer, not on this site. <a href={README_MCP} target="_blank" rel="noreferrer"
			>How to connect it to Claude Desktop or Claude Code</a
		>.
	</p>
</section>
{/if}

<style>
	.mcp {
		margin: 1rem 0 2rem;
	}
	.how-to {
		font-size: 0.8125rem;
		color: var(--base-content-muted, #64748b);
		margin-top: 0.4rem;
	}
	.how-to a {
		text-decoration: underline;
	}
	.intro {
		margin: 0 0 0.75rem;
	}
	.tabs {
		display: grid;
		grid-template-columns: 1fr;
		gap: 0.5rem;
		margin-bottom: 0.75rem;
	}
	@media (min-width: 900px) {
		.tabs {
			grid-template-columns: repeat(2, 1fr);
		}
	}
	.tabs button {
		text-align: left;
		border: 1px solid var(--base-300, #cbd5e1);
		border-radius: 0.5rem;
		padding: 0.5rem 0.65rem;
		font-size: 0.875rem;
		line-height: 1.35;
		background: transparent;
		color: inherit;
		cursor: pointer;
	}
	.tabs button.active {
		border-color: var(--primary, #3b82f6);
		box-shadow: inset 3px 0 0 var(--primary, #3b82f6);
		font-weight: 600;
	}
	.answer {
		border: 1px solid var(--base-300, #cbd5e1);
		border-radius: 0.5rem;
		padding: 0.75rem 0.9rem;
	}
	.q {
		font-weight: 600;
		margin: 0 0 0.25rem;
	}
	.call {
		margin: 0 0 0.5rem;
		font-size: 0.8125rem;
	}
	ul {
		margin: 0 0 0.75rem;
		padding-left: 1.1rem;
		list-style: disc;
	}
	li {
		margin: 0.25rem 0;
		line-height: 1.45;
	}
	.table-wrap {
		overflow-x: auto;
	}
	table {
		border-collapse: collapse;
		font-size: 0.8125rem;
		width: 100%;
	}
	th,
	td {
		text-align: left;
		padding: 0.3rem 0.5rem;
		border-bottom: 1px solid var(--base-300, #cbd5e1);
		vertical-align: top;
	}
	th {
		font-weight: 600;
	}
	details {
		margin-top: 0.75rem;
		font-size: 0.8125rem;
	}
	summary {
		cursor: pointer;
	}
	pre {
		max-height: 24rem;
		overflow: auto;
		padding: 0.5rem;
		border-radius: 0.375rem;
		background: var(--base-200, rgba(127, 127, 127, 0.1));
		white-space: pre;
	}
</style>
