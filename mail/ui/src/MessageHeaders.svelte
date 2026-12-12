<script>
  import { onMount } from 'svelte';

  let { messageId, request, sectionId = 'message-headers' } = $props();
  let headers = $state(null);
  let error = $state('');

  onMount(() => {
    const abort = new AbortController();
    const params = new URLSearchParams({ id: messageId, mode: 'headers' });
    request(`data?${params}`, undefined, abort.signal)
      .then(response => response.json())
      .then(result => { if (!abort.signal.aborted) headers = result.headers; })
      .catch(problem => { if (!abort.signal.aborted) error = problem.message; });
    return () => abort.abort();
  });
</script>

<section id={sectionId} aria-label="Original message headers">
  <h3>Original message headers</h3>
  {#if error}
    <p role="alert">{error}</p>
  {:else if headers === null}
    <p>Loading headers…</p>
  {:else}
    <pre>{headers || '(No headers)'}</pre>
  {/if}
</section>

<style>
  section { margin: 12px 0; }
  h3 { font-size: 14px; margin: 0 0 6px; }
  pre {
    max-height: 48vh;
    margin: 0;
    padding: 10px;
    overflow: auto;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: var(--mist);
    white-space: pre-wrap;
    overflow-wrap: anywhere;
    font-size: 12px;
  }
</style>
