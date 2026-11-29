<script>
  import { onMount } from 'svelte';
  import ReaderIcon from './ReaderIcon.svelte';

  let { request, close } = $props();
  let dialog;
  let stats = $state(null);
  let error = $state(false);
  const integer = new Intl.NumberFormat();
  const decimal = new Intl.NumberFormat(undefined, { maximumFractionDigits: 1 });
  const units = ['B', 'KiB', 'MiB', 'GiB', 'TiB', 'PiB'];

  function formatSize(bytes) {
    let unit = 0;
    while (bytes >= 1024 && unit < units.length - 1) {
      bytes /= 1024;
      unit++;
    }
    return `${decimal.format(bytes)} ${units[unit]}`;
  }

  onMount(() => {
    dialog.showModal();
    const abort = new AbortController();
    request('storage_stats', undefined, abort.signal)
      .then(response => response.json())
      .then(result => { if (!abort.signal.aborted) stats = result; })
      .catch(() => { if (!abort.signal.aborted) error = true; });
    return () => abort.abort();
  });
</script>

{#snippet statsRow(label, record)}
  <tr>
    <th scope="row">{label}</th>
    <td>{integer.format(record.message_count)}</td>
    <td title={`${integer.format(record.message_bytes)} bytes`}>{formatSize(record.message_bytes)}</td>
    <td>{integer.format(record.attachment_count)}</td>
    <td title={`${integer.format(record.attachment_bytes)} bytes`}>{formatSize(record.attachment_bytes)}</td>
  </tr>
{/snippet}

<dialog class="modal storage-dialog" aria-labelledby="storage-heading" bind:this={dialog} onclose={close}>
  <header>
    <h2 id="storage-heading">Storage statistics</h2>
    <button class="reader-button" onclick={() => dialog.close()}><ReaderIcon name="close" />Close</button>
  </header>
  {#if stats}
    <p>Message size is the size of the stored email, including encoded attachments. Attachment size is the decoded file size; don’t add the two columns together. These figures exclude search indexes and database overhead.</p>
    <!-- svelte-ignore a11y_no_noninteractive_tabindex (keyboard users need to scroll the wide table) -->
    <div class="storage-table" tabindex="0" role="region" aria-label="Storage breakdown">
      <table>
        <thead>
          <tr><th scope="col">Group</th><th scope="col">Messages</th><th scope="col">Message size</th><th scope="col">Attachments</th><th scope="col">Attachment size</th></tr>
        </thead>
        <tbody>
          {@render statsRow('Total stored', stats.all)}
          {@render statsRow('Starred', stats.starred)}
          {@render statsRow('Unstarred', stats.unstarred)}
          {@render statsRow('Trash', stats.trash)}
        </tbody>
        {#each [['Labels', stats.labels], ['Search folders', stats.search_folders]] as [title, entries] (title)}
          <tbody>
            <tr class="storage-section"><th scope="rowgroup" colspan="5">{title}</th></tr>
            {#each Object.entries(entries) as [name, record] (name)}
              {@render statsRow(name, record)}
            {:else}
              <tr><td colspan="5">None configured.</td></tr>
            {/each}
          </tbody>
        {/each}
      </table>
    </div>
    <p>A message is counted once per row. Labels and search folders can overlap and don’t include Trash.</p>
  {:else if error}
    <p role="alert">Could not load storage statistics. Close this window and try again.</p>
  {:else}
    <p role="status">Calculating storage statistics…</p>
  {/if}
</dialog>

<style>
  .storage-dialog { width: min(730px, calc(100vw - 32px)); border: 1px solid var(--border); color: var(--ink); }
  .storage-dialog::backdrop { background: #1e1b4b66; }
  .storage-dialog p { margin: 12px 0; color: var(--muted); font-size: 12px; }
  .storage-dialog p:last-child { margin-bottom: 0; }
  .storage-table { overflow: auto; border: 1px solid var(--border); border-radius: 8px; }
  .storage-table:focus-visible { outline: 2px solid var(--accent); outline-offset: 1px; }
  table { width: 100%; border-collapse: collapse; font-size: 12px; }
  th, td { padding: 7px 9px; border-block-end: 1px solid var(--border); }
  thead, .storage-section { background: var(--mist); }
  th:first-child { min-width: 8rem; text-align: start; overflow-wrap: anywhere; }
  td, thead th:not(:first-child) { text-align: end; font-variant-numeric: tabular-nums; white-space: nowrap; }
  td[colspan] { text-align: start; color: var(--muted); }
  tbody:last-child tr:last-child > * { border-block-end: 0; }
</style>
