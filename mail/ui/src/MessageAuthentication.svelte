<script>
  import { onMount } from 'svelte';

  let { messageId, request } = $props();
  let report = $state(null);
  let error = $state(false);
  let hovering = $state(false);
  let focused = $state(false);
  let pinned = $state(false);
  let dismissed = $state(false);
  const names = { spf: 'SPF', dkim: 'DKIM', dmarc: 'DMARC', arc: 'ARC' };
  const failures = new Set(['fail', 'softfail', 'hardfail', 'temperror', 'permerror', 'policy']);
  const visible = $derived(!dismissed && (hovering || focused || pinned));
  const marks = {
    pass: { symbol: '✓', label: 'DMARC pass reported' },
    caution: { symbol: '!', label: 'Review authentication details' },
    unknown: { symbol: '?', label: 'Authentication not confirmed' },
    none: { symbol: '—', label: 'No authentication results reported' },
    loading: { symbol: '…', label: 'Loading authentication' },
    error: { symbol: '?', label: 'Authentication details unavailable' }
  };
  const summary = $derived.by(() => {
    if (!report) return error ? 'error' : 'loading';
    const results = Object.values(report.results).flat();
    if (report.reply_to_mismatch || (report.trusted && results.some(value => failures.has(value)))) return 'caution';
    if (report.trusted && report.results.dmarc?.includes('pass')) return 'pass';
    return results.length || report.received_spf || report.dkim_signature_present ? 'unknown' : 'none';
  });

  function tone(values) {
    if (!report.trusted || !values.length) return '';
    if (values.every(value => value === 'pass')) return 'pass';
    if (values.some(value => failures.has(value))) return 'caution';
    return '';
  }

  function hide() {
    pinned = false;
    dismissed = true;
  }

  function toggle() {
    if (pinned) hide();
    else {
      pinned = true;
      dismissed = false;
    }
  }

  onMount(() => {
    const abort = new AbortController();
    const params = new URLSearchParams({ id: messageId, mode: 'authentication' });
    request(`data?${params}`, undefined, abort.signal)
      .then(response => response.json())
      .then(result => { if (!abort.signal.aborted) report = result; })
      .catch(() => { if (!abort.signal.aborted) error = true; });
    return () => abort.abort();
  });
</script>

<svelte:window onkeydown={(event) => { if (event.key === 'Escape' && visible) hide(); }} />

<div class="auth-status" role="group" aria-label="Sender authentication" onpointerenter={(event) => {
    if (event.pointerType !== 'touch') { hovering = true; dismissed = false; }
  }} onpointerleave={() => { hovering = false; }}>
  <button class="auth-mark" class:pass={summary === 'pass'} class:caution={summary === 'caution'}
    type="button" aria-label={marks[summary].label} aria-expanded={visible}
    aria-describedby={visible ? 'authentication-details' : undefined}
    onfocus={() => { focused = true; dismissed = false; }} onblur={() => { focused = false; pinned = false; }}
    onclick={toggle}>{marks[summary].symbol}</button>
  {#if visible}
    <div id="authentication-details" class="auth-popover" role="tooltip">
      <div class="auth-card">
        {#if report}
          <dl>
            {#each Object.entries(names) as [id, name] (id)}
              {@const values = report.results[id] || []}
              {#if id !== 'arc' || values.length}
                <div class="result" class:pass={tone(values) === 'pass'} class:caution={tone(values) === 'caution'} data-method={id}>
                  <dt>{name}</dt>
                  <dd>{values.length ? values.join(' / ') + (report.trusted ? '' : ' · unverified')
                    : id === 'dkim' && report.dkim_signature_present ? 'signature only' : 'not reported'}</dd>
                </div>
              {/if}
            {/each}
            {#if report.received_spf}
              <div class="result" data-method="received-spf"><dt>Received-SPF</dt><dd>{report.received_spf} · unverified</dd></div>
            {/if}
          </dl>
          {#if report.reply_to_mismatch}
            <p class="reply-warning caution" data-method="reply-to">Different Reply-To domain</p>
          {/if}
          {#if report.authserv_id}
            <small>{report.trusted ? 'Reported by your mail server:' : 'Unverified header claims from:'} {report.authserv_id}</small>
          {/if}
          <small>Passing checks do not rule out phishing.</small>
        {:else}
          <small>{marks[summary].label}.</small>
        {/if}
      </div>
    </div>
  {/if}
</div>

<style>
  .auth-status { display: flex; flex: none; }
  .auth-mark {
    display: grid;
    place-items: center;
    inline-size: 26px;
    block-size: 26px;
    padding: 0;
    border: 1px solid var(--border);
    border-radius: 50%;
    background: var(--mist);
    color: var(--ink);
    font-size: 14px;
    font-weight: 750;
    line-height: 1;
  }
  .auth-popover {
    position: absolute;
    z-index: 2;
    inset-inline-start: 0;
    inset-block-start: 25px;
    inline-size: min(270px, 100%);
    padding-block-start: 5px;
  }
  .auth-card {
    padding: 8px;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: var(--surface);
    color: var(--ink);
    box-shadow: 0 6px 18px #1e1b4b24;
    font-size: 12px;
  }
  dl { margin: 0; }
  .result { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1.4fr); gap: 4px; padding: 2px 5px; border-radius: 4px; }
  dt { font-weight: 650; }
  dd { margin: 0; }
  .pass { background: #ecfdf5; border-color: #a7f3d0; color: #065f46; }
  .caution { background: #fff5eb; border-color: #fed7aa; color: #9a3412; }
  .reply-warning { margin: 5px 0 0; padding: 3px 5px; border-radius: 4px; }
  small { display: block; margin-top: 5px; color: var(--muted); font-size: 11px; }
</style>
