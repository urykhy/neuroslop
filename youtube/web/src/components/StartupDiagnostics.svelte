<script>
  import { onMount } from 'svelte';
  import Modal from './Modal.svelte';
  import { call } from '../bridge.js';

  let { oncancel, version, benchmark = null } = $props();
  let history = $state([]);
  let index = $state(0);
  let loading = $state(true);
  let failed = $state(false);
  let copy = $state('');
  const report = $derived(benchmark ?? history[index]);
  const ms = value => `${value} ms`;

  async function refresh() {
    loading = true;
    failed = false;
    copy = '';
    try {
      history = await call('startupHistory') ?? [];
      index = 0;
    } catch { failed = true; }
    finally { loading = false; }
  }
  onMount(() => { if (benchmark) loading = false; else refresh(); });

  // Only the fixed event= records come from RequestTiming. Other entries are sanitized stage labels.
  function describe(line) {
    if (!line.startsWith('event=')) return line;
    const f = Object.fromEntries(line.split(' ').map(pair => pair.split('=')));
    switch (f.event) {
      case 'setup_end': return `yt-dlp setup: ${ms(f.duration_ms)}`;
      case 'extract_start': return 'Extraction started';
      case 'extract_end': return `Extraction: ${ms(f.duration_ms)} · ${f.requests} requests · ${f.request_errors} errors · ${f.timeouts} timeouts · ${f.retries} retries`
        + (+f.omitted_requests ? ` · ${f.omitted_requests} requests omitted` : '');
      case 'selection_end': return `Format and subtitle selection: ${ms(f.duration_ms)}`;
      case 'deno_prepare': return `Deno #${f.call} · Prepare input: ${ms(f.duration_ms)}`;
      case 'deno_run': return `Deno #${f.call} · Process: ${ms(f.duration_ms)}${f.outcome === 'failed' ? ' · failed' : ''}`;
      case 'deno_output': return `Deno #${f.call} · Process output: ${ms(f.duration_ms)}`;
      case 'player_cache': return f.result === 'hit'
        ? `Player script cache hit · Download skipped (${f.bytes} decoded bytes)`
        : `Player script cache: ${f.result}`;
      case 'dns_test': return `${f.mode === 'ipv4' ? 'IPv4' : 'Automatic'} DNS (system): ${ms(f.duration_ms)}${f.success === '1' ? '' : ' · failed'}`;
      case 'http_start': return `HTTP #${f.http} · ${f.site}`;
      case 'http_end': return `HTTP #${f.http} · ${f.outcome.replaceAll('_', ' ')} ${f.status || ''} · ${ms(f.open_ms)}`;
      case 'http_phases': {
        const parts = [`HTTP #${f.http} · ${f.backend}`, `TCP attempts: ${f.attempts}`];
        if (f.reused) parts.push(`Reused: ${f.reused}`);
        if (f.dns_hits != null) parts.push(`IPv4 DNS cache: ${f.dns_hits} hits, ${f.dns_misses} misses`);
        for (const [phase, label] of Object.entries({ ssl_setup: 'TLS setup', dns: 'DNS', tcp: 'TCP', proxy: 'Proxy tunnel', tls: 'TLS handshake', send: 'Send', headers: 'Wait for headers', body: 'Body during open', other: 'Other' })) {
          const value = f[`${phase}_ms`];
          if (value != null) parts.push(`${label}: ${ms(value)}`);
        }
        return parts.join('\n');
      }
      case 'http_read': return `HTTP #${f.http} · Read after open: ${ms(f.read_ms)} · ${f.bytes} bytes${f.failed ? ' · failed' : ''}`;
      default: return line;
    }
  }

  const metrics = $derived(benchmark ? (benchmark.successes ? [
    ['Median', benchmark.median], ['Fastest', benchmark.fastest], ['Slowest', benchmark.slowest]
  ] : []) : report ? [
    ['Worker queue', report.queue], ['Resolver total', report.resolve],
    ['Player to ready', report.ready], ['Player to first frame', report.frame],
    ['Request to playback', report.play]
  ].filter(([, value]) => value != null) : []);
  const events = $derived(report?.events.map(([at, line], i, all) => ({
    at, gap: at - (all[i - 1]?.[0] ?? 0), text: describe(line)
  })) ?? []);
  const summary = $derived(benchmark ? `YouTube network test · ${benchmark.successes}/3 succeeded · ${benchmark.ipv4 ? 'IPv4 only' : 'Automatic IP'}`
    : `Daytube startup · request=${report?.request} · ${report?.status || 'In progress'}`);
  const text = $derived([
    `${summary} · yt-dlp ${version || 'unknown'}`,
    ...metrics.map(([label, value]) => `${label}: ${ms(value)}`),
    'Timeline (elapsed, gap since previous event; HTTP open includes any buffered reads)',
    ...events.map(e => `${ms(e.at)} (+${ms(e.gap)}) ${e.text}`)
  ].join('\n'));

  async function copyReport() {
    try { await navigator.clipboard.writeText(text); copy = 'done'; }
    catch { copy = 'manual'; }
  }
</script>

<Modal title={benchmark ? 'Network report' : 'Startup diagnostics'} {oncancel}>
  {#snippet children()}
    {#if loading}<p role="status">Loading startup history…</p>
    {:else if failed}<p role="alert">Couldn’t load startup history.</p>
    {:else if !report}<p>No recordings yet. Enable yt-dlp debug messages and open a new video.</p>
    {:else}
      {#if benchmark}
        <strong>{summary}</strong>
        <p>Only empty HTTP 204 responses count as successful.</p>
      {:else}
        <p id="attempts-heading">Recent attempts · last 10 this session</p>
        <div class="attempts" role="group" aria-labelledby="attempts-heading">
          {#each history as item, i}
            <button aria-pressed={i === index} onclick={() => { index = i; copy = ''; }}>
              #{item.request} · {new Date(item.time).toLocaleTimeString()} · {item.status || 'Resolving…'}
              {#if i === index}<b aria-hidden="true">✓</b>{/if}
            </button>
          {/each}
        </div>
      {/if}
      <dl>
        {#each metrics as [label, value]}
          <div class={{ slow: value >= 1000 }}><dt>{label}</dt><dd>{ms(value)}</dd></div>
        {/each}
      </dl>
      {#if copy === 'manual'}
        <label>Copy manually<textarea readonly value={text} onfocus={e => e.currentTarget.select()}></textarea></label>
      {/if}
      <strong>{benchmark ? 'Test timeline' : 'Startup timeline'}</strong>
      <p>Gaps of 1 second or more are highlighted. HTTP open times include any body reads before the transport returns. Unobserved phases are omitted.</p>
      <ol>
        {#each events as event}
          <li><span>{ms(event.at)}</span><div>{event.text}
            {#if event.gap >= 1000}<b class="slow">+{ms(event.gap)} since previous event</b>{/if}
          </div></li>
        {/each}
      </ol>
    {/if}
  {/snippet}
  {#snippet actions()}
    <button data-dialog-focus onclick={oncancel}>Close</button>
    {#if !benchmark}<button disabled={loading} onclick={refresh}>Refresh</button>{/if}
    {#if report && !loading && !failed}<button class="primary" aria-live="polite" onclick={copyReport}>{copy === 'done' ? 'Copied' : 'Copy report'}</button>{/if}
  {/snippet}
</Modal>

<style>
  button,textarea{font:inherit;font-size:14px;min-height:var(--touch-target);background:white;color:inherit;padding:8px;border:1px solid var(--control-border);border-radius:var(--control-radius)}
  .primary{background:var(--accent);color:white}
  .attempts{max-height:160px;overflow:auto;border:1px solid var(--control-border);border-radius:var(--control-radius)}
  .attempts button{display:flex;align-items:center;justify-content:space-between;gap:6px;width:100%;text-align:left;border:0;border-radius:0;outline-offset:-3px}
  .attempts button+button{border-top:1px solid var(--border)}
  .attempts button[aria-pressed=true]{background:#e6eee2;color:var(--accent)}
  textarea{display:block;width:100%;margin-top:5px}
  textarea{height:100px;margin-bottom:12px}
  label,p,ol{font-size:13px;color:#52604f}
  p{margin:4px 0 10px}
  dl,ol{font-variant-numeric:tabular-nums;padding:0}
  dl div,li{display:flex;gap:12px;justify-content:space-between;border-top:1px solid #e6ebe3;padding:6px 0}
  dd{margin:0}
  li div{flex:1;overflow-wrap:anywhere;color:#252c23;white-space:pre-line}
  span{width:76px;text-align:right}
  .slow{display:block;color:#894511;font-weight:650}
</style>
