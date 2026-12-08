<script>
  import { onMount } from 'svelte';

  let { attachment, messageId, request } = $props();
  let page = $state(1);
  let total = $state(1);
  let actualTotal = $state(1);
  let loading = $state(true);
  let error = $state('');
  let text = $state('');
  let url = $state('');
  let sheets = $state([]);
  let rows = $state([]);
  let sheetLimited = $state(false);
  let columns = $derived(Math.max(0, ...rows.map(row => row.length)));
  let controller;

  function clearImage() {
    if (url) URL.revokeObjectURL(url);
    url = '';
  }

  async function show(number) {
    controller?.abort();
    const active = new AbortController();
    controller = active;
    const params = new URLSearchParams({ id: messageId, ordinal: attachment.ordinal, page: number });
    clearImage();
    text = '';
    error = '';
    loading = true;
    page = number;
    try {
      const response = await request(`preview?${params}`, undefined, active.signal);
      if (attachment.preview === 'text' || attachment.preview === 'html') {
        const content = await response.text();
        if (!active.signal.aborted) text = content;
      } else if (attachment.preview === 'xlsx') {
        const workbook = await response.json();
        if (active.signal.aborted) return;
        sheets = workbook.sheets;
        rows = workbook.rows;
        sheetLimited = workbook.limited;
      } else {
        const blob = await response.blob();
        if (active.signal.aborted) return;
        total = Number(response.headers.get('X-Preview-Pages') || 1);
        actualTotal = Number(response.headers.get('X-PDF-Pages') || 1);
        url = URL.createObjectURL(blob);
      }
    } catch (problem) {
      if (!active.signal.aborted) error = problem.message;
    } finally {
      if (!active.signal.aborted) loading = false;
    }
  }

  onMount(() => {
    show(1);
    return () => { controller?.abort(); clearImage(); };
  });
</script>

<section class="attachment-preview" aria-label={`Preview ${attachment.name}`}>
  {#if attachment.preview === 'pdf' && total > 1}
    <div class="preview-pages">
      <button class="reader-button" disabled={loading || page <= 1} onclick={() => show(page - 1)}>Previous page</button>
      <span>Page {page} of {total}{actualTotal > total ? ` (${actualTotal} in PDF)` : ''}</span>
      <button class="reader-button" disabled={loading || page >= total} onclick={() => show(page + 1)}>Next page</button>
    </div>
  {:else if attachment.preview === 'xlsx' && sheets.length}
    <div class="preview-pages">
      <label>Worksheet
        <select value={page} disabled={loading} onchange={(event) => show(Number(event.currentTarget.value))}>
          {#each sheets as name, index}
            <option value={index + 1}>{name}</option>
          {/each}
        </select>
      </label>
    </div>
  {/if}
  {#if loading}
    <p role="status">Loading preview…</p>
  {:else if error}
    <p role="alert">{error}</p>
  {:else if url}
    <img src={url} alt={attachment.preview === 'pdf' ? `${attachment.name}, page ${page}` : attachment.name} />
  {:else if attachment.preview === 'html' && text}
    <!-- The preview endpoint returns only the same allowlisted markup as email bodies. -->
    <div class="email-html html-preview">{@html text}</div>
  {:else if attachment.preview === 'xlsx'}
    {#if sheetLimited}
      <p class="sheet-limit">Preview is limited to the first 100 rows and 20 columns. Long cell values may be shortened.</p>
    {/if}
    {#if rows.length}
      <!-- svelte-ignore a11y_no_noninteractive_tabindex (keyboard users need to scroll the worksheet) -->
      <div class="sheet-preview" role="region" aria-label="Worksheet cells" tabindex="0">
        <table>
          <thead><tr><th></th>{#each { length: columns } as _, index}<th scope="col">{String.fromCharCode(65 + index)}</th>{/each}</tr></thead>
          <tbody>
            {#each rows as row, index}
              <tr><th scope="row">{index + 1}</th>{#each { length: columns } as _, column}<td>{row[column] ?? ''}</td>{/each}</tr>
            {/each}
          </tbody>
        </table>
      </div>
    {:else}
      <p>No cell values in this preview.</p>
    {/if}
  {:else}
    <pre>{text || '(Empty file)'}</pre>
  {/if}
</section>

<style>
  .attachment-preview { border-top: 1px solid var(--border); border-radius: 0 0 8px 8px; background: var(--surface); overflow: hidden; }
  .preview-pages { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 5px; padding: 6px 10px; border-bottom: 1px solid var(--border); background: var(--mist); }
  p, pre { margin: 0; padding: 12px; }
  pre { white-space: pre-wrap; overflow-wrap: anywhere; max-height: 55vh; overflow: auto; }
  .html-preview { padding: 0 12px; margin: 0; max-height: 55vh; overflow: auto; }
  .preview-pages select { max-width: 100%; font: inherit; }
  .sheet-limit { color: var(--muted); font-size: .9em; }
  .sheet-preview { max-height: 55vh; overflow: auto; }
  .sheet-preview table { border-collapse: separate; border-spacing: 0; width: max-content; min-width: 100%; }
  .sheet-preview :is(th, td) { border-bottom: 1px solid var(--border); border-right: 1px solid var(--border); padding: 4px 8px; }
  .sheet-preview th { background: var(--mist); text-align: center; }
  .sheet-preview thead th { position: sticky; top: 0; }
  .sheet-preview td { min-width: 4rem; max-width: 18rem; white-space: pre-wrap; overflow-wrap: anywhere; }
  img { display: block; width: auto; max-width: 100%; height: auto; margin: 0 auto; }
</style>
