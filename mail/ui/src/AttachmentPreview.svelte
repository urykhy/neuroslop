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
  img { display: block; width: auto; max-width: 100%; height: auto; margin: 0 auto; }
</style>
