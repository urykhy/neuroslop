<script>
  import ReadingValue from './ReadingValue.svelte';
  import { readingFlag } from './model.js';
  let { points, series, average, selected = $bindable(null), limits, unit, label, locale, t } = $props();
  const averageOnly = $derived(average !== undefined);
  const W = 640, H = 225, L = 40, R = 15, T = 15, B = 27;
  const date = $derived(new Intl.DateTimeFormat(locale, { month: 'short', day: 'numeric' }));
  const detailDate = $derived(new Intl.DateTimeFormat(locale, { dateStyle: 'medium', ...(averageOnly ? {} : { timeStyle: 'short' }) }));
  const number = $derived(new Intl.NumberFormat(locale, { maximumFractionDigits: 1 }));
  const hasData = $derived((average ?? points).some(p => series.some(s => Number.isFinite(p[s.key]))));
  const thresholds = $derived(series.flatMap(metric => ['high', 'low'].flatMap(flag => {
    const value = limits?.[metric.key]?.[flag];
    return Number.isFinite(value) ? [{ metric, flag, value }] : [];
  })));
  const splitThresholds = $derived(new Set(thresholds.filter(({ value, flag }) =>
    thresholds.some(other => other.value === value && other.flag !== flag)).map(({ value }) => value)));
  let pointerId;
  const point = $derived(selected === null ? null : points[selected]);
  const averagePoint = $derived(selected === null ? null : average?.[selected]);
  const averageValue = $derived(!averagePoint ? '' : series.every(({ key }) => !Number.isFinite(averagePoint[key]))
    ? '—' : `${series.map(({ key }) => Number.isFinite(averagePoint[key]) ? number.format(averagePoint[key]) : '—').join(' / ')} ${unit}`);
  const markerPoint = $derived(averageOnly ? averagePoint : point);
  const markers = $derived(markerPoint ? series.filter(metric => Number.isFinite(markerPoint[metric.key])) : []);
  const spokenDetails = $derived(point ? [detailDate.format(point.timestamp), ...(averageOnly ? [] : series.map(({ key, label, unit }) => {
    if (!Number.isFinite(point[key])) return t('No pulse recorded');
    const flag = readingFlag(point[key], limits?.[key]);
    return `${t(label)}: ${number.format(point[key])} ${t(unit)}${flag ? ` (${t(flag === 'high' ? 'Above your limit' : 'Below your limit')})` : ''}`;
  })), ...(averageValue ? [`${t('7-day moving average')}: ${averageValue}`] : [])].join(', ') : undefined);
  const geometry = $derived.by(() => {
    const values = series.flatMap(s => [...(averageOnly ? [] : points.map(p => p[s.key])), ...(average?.map(p => p[s.key]) ?? [])].filter(Number.isFinite));
    let min = Infinity, max = -Infinity;
    for (const v of values) { min = Math.min(min, v); max = Math.max(max, v); }
    if (!values.length) { min = 0; max = 10; }
    for (const { value } of thresholds) { min = Math.min(min, value); max = Math.max(max, value); }
    const spread = Math.max(12, max - min);
    const step = [5, 10, 20, 25, 50, 100, 200].find(n => n >= spread / 5) ?? 250;
    const lower = Math.max(0, Math.floor((min - 2) / step) * step);
    const upper = Math.max(lower + step * 2, Math.ceil((max + 2) / step) * step);
    const first = points[0]?.timestamp ?? 0;
    const last = points.at(-1)?.timestamp ?? first;
    const x = t => first === last ? (L + W - R) / 2 : L + (t - first) / (last - first) * (W - L - R);
    const y = n => T + (upper - n) / (upper - lower) * (H - T - B);
    const ticks = Array.from({ length: Math.floor((upper - lower) / step) + 1 }, (_, i) => lower + i * step);
    const dates = first === last ? [first] : [...new Set([first, Math.round((first + last) / 2), last])];
    return { x, y, ticks, dates };
  });
  const flagBands = $derived.by(() => {
    const paths = { low: [], high: [] };
    const pressure = series.filter(({ key }) => key !== 'pulse');
    if (!pressure.some(({ key }) => limits?.[key])) return { low: '', high: '' };
    const columns = [];
    // Keep out-of-range readings visible even when the plotted lines are smoothed.
    for (const p of points) {
      if (columns.at(-1)?.time !== p.timestamp) columns.push({ time: p.timestamp, x: geometry.x(p.timestamp) });
      const column = columns.at(-1);
      for (const { key } of pressure) {
        const flag = readingFlag(p[key], limits?.[key]);
        if (flag) column[flag] = true;
      }
    }
    const middle = (T + H - B) / 2;
    for (const [i, column] of columns.entries()) {
      if (!column.high && !column.low) continue;
      const { x } = column;
      // Limit width near long gaps, and keep each band out of neighboring readings' space.
      const left = Math.max(L, x - 12, i > 0 ? (columns[i - 1].x + x) / 2 : L);
      const right = Math.min(W - R, x + 12, i + 1 < columns.length ? (x + columns[i + 1].x) / 2 : W - R);
      const rect = (top, bottom) => `M${left},${top}H${right}V${bottom}H${left}Z`;
      if (column.high) paths.high.push(rect(T, column.low ? middle : H - B));
      if (column.low) paths.low.push(rect(column.high ? middle : T, H - B));
    }
    return { low: paths.low.join(''), high: paths.high.join('') };
  });

  function lines(key, g, source = points) {
    const segments = [];
    let path = '';
    for (const p of source) {
      if (!Number.isFinite(p[key])) { if (path) segments.push(path); path = ''; continue; }
      path += `${path ? 'L' : 'M'}${g.x(p.timestamp).toFixed(2)},${g.y(p[key]).toFixed(2)}`;
    }
    if (path) segments.push(path);
    return segments;
  }

  function inspectPointer(event) {
    const bounds = event.currentTarget.getBoundingClientRect();
    const x = (event.clientX - bounds.left) / bounds.width * W;
    let low = 0, high = points.length - 1;
    while (low < high) {
      const mid = Math.floor((low + high) / 2);
      if (geometry.x(points[mid].timestamp) < x) low = mid + 1;
      else high = mid;
    }
    if (low > 0 && x - geometry.x(points[low - 1].timestamp) < geometry.x(points[low].timestamp) - x) low--;
    selected = low;
  }

  function startInspect(event) {
    if (event.button !== 0 || pointerId !== undefined) return;
    pointerId = event.pointerId;
    event.currentTarget.setPointerCapture(pointerId);
    event.currentTarget.focus({ preventScroll: true });
    inspectPointer(event);
  }

  function stopInspect(event) {
    if (event.pointerId !== pointerId) return;
    pointerId = undefined;
    if (event.type === 'pointercancel') selected = null;
  }

  function inspectKey(event) {
    const index = selected ?? points.length - 1;
    switch (event.key) {
      case 'Enter': case ' ': selected = index; break;
      case 'ArrowLeft': case 'ArrowDown': selected = Math.max(0, index - 1); break;
      case 'ArrowRight': case 'ArrowUp': selected = Math.min(points.length - 1, index + 1); break;
      case 'Home': selected = 0; break;
      case 'End': selected = points.length - 1; break;
      case 'Escape': selected = null; break;
      default: return;
    }
    event.preventDefault();
  }
</script>

{#if hasData}
  <div class="chart-inspect">
  <svg class="trend-chart" role="img" aria-label={t('{label} trend in {unit}', { label, unit })} viewBox={`0 0 ${W} ${H}`}>
    {#each ['high', 'low'] as flag}
      {#if flagBands[flag]}<path class={`chart-band ${flag}`} d={flagBands[flag]} />{/if}
    {/each}
    {#each geometry.ticks as tick (tick)}
      <line class="gridline" x1={L} x2={W - R} y1={geometry.y(tick)} y2={geometry.y(tick)} />
      <text x={L - 8} y={geometry.y(tick) + 4} text-anchor="end">{tick}</text>
    {/each}
    {#each thresholds as { metric, flag, value } (`${metric.key}-${flag}`)}
      {@const middle = (L + W - R) / 2}
      {@const split = splitThresholds.has(value)}
      <line class={`threshold-line ${flag}`} x1={split && flag === 'high' ? middle : L} x2={split && flag === 'low' ? middle : W - R}
        y1={geometry.y(value)} y2={geometry.y(value)} vector-effect="non-scaling-stroke" />
    {/each}
    {#each geometry.dates as timestamp, i (timestamp)}
      <text x={geometry.x(timestamp)} y={H - 5} text-anchor={geometry.dates.length === 1 ? 'middle' : i === 0 ? 'start' : i === geometry.dates.length - 1 ? 'end' : 'middle'}>{date.format(timestamp)}</text>
    {/each}
    {#if !averageOnly}{#each series as metric (metric.key)}
      {#each lines(metric.key, geometry) as path}
        <path class="reading-line" d={path} fill="none" stroke={metric.color} stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" vector-effect="non-scaling-stroke" />
      {/each}
      {#if points.length <= 100}
        {#each points as point}
          {#if Number.isFinite(point[metric.key])}
            <circle cx={geometry.x(point.timestamp)} cy={geometry.y(point[metric.key])} r="3" fill={metric.color}>
              <title>{date.format(point.timestamp)}: {Math.round(point[metric.key] * 10) / 10} {unit}</title>
            </circle>
          {/if}
        {/each}
      {/if}
    {/each}{/if}
    {#if average?.length}
      {#each series as metric (metric.key)}
        {#each lines(metric.key, geometry, average) as path}
          <path class="average-line" d={path} fill="none" stroke={metric.color} stroke-width="2" stroke-dasharray="5 4" vector-effect="non-scaling-stroke" />
        {/each}
        {#if average.length === 1 && Number.isFinite(average[0][metric.key])}
          <circle cx={geometry.x(average[0].timestamp)} cy={geometry.y(average[0][metric.key])} r="6" fill="none" stroke={metric.color} stroke-dasharray="3 2" vector-effect="non-scaling-stroke" />
        {/if}
      {/each}
    {/if}
    {#if point}
      <line class="chart-crosshair" x1={geometry.x(point.timestamp)} x2={geometry.x(point.timestamp)} y1={T} y2={H - B} vector-effect="non-scaling-stroke" />
      {#each markers as metric (metric.key)}
        <circle cx={geometry.x(markerPoint.timestamp)} cy={geometry.y(markerPoint[metric.key])} r="5" fill={metric.color} stroke="white" vector-effect="non-scaling-stroke" />
      {/each}
    {/if}
  </svg>
  <div class="chart-input" role="slider" tabindex="0" aria-label={t('{label} chart readings', { label })}
    aria-valuemin="1" aria-valuemax={points.length} aria-valuenow={(selected ?? points.length - 1) + 1}
    aria-valuetext={spokenDetails}
    onpointerdown={startInspect} onpointermove={event => { if (event.pointerId === pointerId) inspectPointer(event); }}
    onpointerup={stopInspect} onpointercancel={stopInspect} onlostpointercapture={stopInspect}
    onkeydown={inspectKey}></div>
  {#if point}
    <div class="chart-popup" style:--point-x={`${geometry.x(point.timestamp) / W * 100}%`}>
      <strong>{detailDate.format(point.timestamp)}</strong>
      {#if !averageOnly}{#each series as metric (metric.key)}
        <div class="chart-detail"><span>{t(metric.label)}</span>
          {#if Number.isFinite(point[metric.key])}<strong><ReadingValue value={point[metric.key]} display={`${number.format(point[metric.key])} ${t(metric.unit)}`} limits={limits?.[metric.key]} {t} /></strong>
          {:else}<span>—</span>{/if}
        </div>
      {/each}{/if}
      {#if averageValue}<div class="average-detail"><span>{t('7-day moving average')}</span> <strong>{averageValue}</strong></div>{/if}
    </div>
  {/if}
  </div>
{:else}
  <div class="chart-empty">{t('No {label} readings in this range.', { label: label.toLowerCase() })}</div>
{/if}

<style>
  .chart-inspect { position: relative; }
  .chart-input { position: absolute; inset: 0; border-radius: 6px; touch-action: pan-y pinch-zoom; cursor: crosshair; }
  .chart-crosshair { stroke: var(--muted); stroke-dasharray: 4 3; }
  .chart-band.high { fill: #fcecec; }
  .chart-band.low { fill: #ebf3ff; }
  .threshold-line.high { stroke: #b95852; }
  .threshold-line.low { stroke: #507bb5; }
  .threshold-line { stroke-width: 1.25px; }
  .chart-popup {
    --popup-width: min(220px, 100%);
    position: absolute; z-index: 1; bottom: calc(100% + 3px); left: clamp(0px, calc(var(--point-x) - var(--popup-width) / 2), calc(100% - var(--popup-width)));
    width: var(--popup-width); pointer-events: none; display: grid; gap: 2px; padding: 6px 9px;
    background: white; border: 1px solid var(--line); border-radius: 8px; box-shadow: 0 2px 9px #253c3026; font-size: 12px;
  }
  .chart-detail { display: flex; align-items: baseline; justify-content: space-between; gap: 5px; }
  .average-detail { display: grid; grid-template-columns: 1fr auto; gap: 5px; border-top: 1px solid var(--line); margin-top: 2px; padding-top: 3px; }
  .average-detail strong { white-space: nowrap; }
</style>
