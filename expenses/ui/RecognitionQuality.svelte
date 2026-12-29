<script>
  let { quality, t, locale } = $props();
  let period = $state('');
  const key = row => `${row.month}/${row.version}`;
  let counts = $derived(quality.periods.find(row => key(row) === period) || quality.total);
  const fields = [
    ['name','Product names'], ['category','Categories'], ['quantity','Quantities'], ['unit','Selling units'],
    ['unit_price','Unit prices'], ['total','Line amounts'], ['package_size','Pack sizes','packs'],
    ['receipt_total','Receipt totals','receipts'], ['kept','Suggestions kept','offered']
  ];
  const rate = (n, total) => total ? new Intl.NumberFormat(locale, {style:'percent', maximumFractionDigits:1}).format(n / total) : '—';
</script>

<details class="card quality">
  <summary>{t('Recognition quality')}</summary>
  {#if quality.total.receipts}
    <select aria-label={t('Review period and OCR version')} bind:value={period}>
      <option value="">{t('All recorded reviews')}</option>
      {#each quality.periods as row}
        <option value={key(row)}>{row.month} · OCR {row.version}</option>
      {/each}
    </select>
    <p>{t('Receipts: {n} · Items added: {added} · Removed: {removed}', {n:counts.receipts, added:counts.added, removed:counts.removed})}</p>
    <p>{t('Fields kept as read, excluding removed rows. Name edits can also be personal preferences.')}</p>
    <dl>
      {#each fields as [field, label, base]}
        {@const total = counts[base || 'items'] || 0}
        {@const n = counts[field] || 0}
        <div><dt>{t(label)}</dt><dd>{#if total}<small>{n}/{total}</small>{/if} {rate(n,total)}</dd></div>
      {/each}
    </dl>
  {:else}
    <p>{t('Review a new receipt to start tracking recognition quality.')}</p>
  {/if}
</details>

<style>
  .quality {padding:0 16px; margin-bottom:16px; font-size:14px}
  summary {cursor:pointer; padding:15px 0; color:var(--green); font-weight:650}
  p {color:var(--muted); font-size:13px; margin-bottom:10px}
  select {width:100%; max-width:320px; min-height:44px; margin-bottom:12px}
  dl {display:grid; grid-template-columns:repeat(auto-fit,minmax(min(100%,280px),1fr)); gap:0 24px}
  dl div {display:flex; justify-content:space-between; gap:8px; padding:9px 0; border-top:1px solid var(--border)}
  dd {margin:0; font-weight:650; font-variant-numeric:tabular-nums; white-space:nowrap}
  small {font-weight:400; margin-right:4px}
</style>
