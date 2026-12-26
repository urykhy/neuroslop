<script>
  import { onMount, tick } from 'svelte';
  import { Activity, ArrowDownToLine, ArrowUpToLine, CalendarDays, ChartNoAxesCombined, ChevronRight, ClipboardList, HeartPulse, Plus, Search, Settings2, Trash2, X } from 'lucide-svelte';
  import Chart from './Chart.svelte';
  import ReadingValue from './ReadingValue.svelte';
  import { arms, buildImportPlan, chartReadings, localDateTime, movingAverageReadings, normalizeReading, parseLocalDateTime, readingIdentity } from './model.js';
  import { exportCsv, parseImport } from './formats.js';
  import { android, loadLog, saveCsv, saveLog } from './store.js';
  import { translate, translateError } from './i18n.js';
  import { applySnapshot, cloud, decodeSnapshot, exchange, planSnapshotImport, stampChanges } from './sync.js';

  const views = [{ id: 'overview', name: 'Overview', icon: ChartNoAxesCombined }, { id: 'history', name: 'History', icon: ClipboardList }, { id: 'data', name: 'Data & settings', icon: Settings2 }];
  const pressure = [{ key: 'systolic', label: 'Systolic', unit: 'mmHg', color: '#b75857' }, { key: 'diastolic', label: 'Diastolic', unit: 'mmHg', color: '#507e6d' }];
  const pulse = [{ key: 'pulse', label: 'Pulse', unit: 'bpm', color: '#7360a1' }];
  const metrics = [...pressure, ...pulse];
  let log = $state({ readings: [] });
  let language = $state(navigator.language?.toLowerCase().startsWith('ru') ? 'ru' : 'en');
  const t = $derived((text, vars) => translate(language, text, vars));
  const trError = $derived(text => translateError(language, text));
  const locale = $derived(language === 'ru' ? 'ru-RU' : 'en');
  const timeFormat = $derived(new Intl.DateTimeFormat(locale, { dateStyle: 'medium', timeStyle: 'short' }));
  const dayFormat = $derived(new Intl.DateTimeFormat(locale, { weekday: 'long', month: 'long', day: 'numeric' }));
  let view = $state('overview'), chartRange = $state('3m'), query = $state(''), armFilter = $state('all'), limit = $state(50);
  let showMovingAverage = $state(false);
  let loading = $state(true), ready = $state(false), busy = $state(false), error = $state(''), notice = $state('');
  let editor = $state(), importer = $state(), fileInput = $state();
  let draft = $state(null), limitDraft = $state({ systolic: {}, diastolic: {}, pulse: {} }), editError = $state(''), confirmDelete = $state(false);
  let preview = $state(null), selectedConflicts = $state({}), importError = $state(''), previewLimit = $state(25);
  let connection = $state(null);
  let syncing = $state(false), connectionBusy = $state(false), syncError = $state(''), syncedAt = $state(null);
  let syncTimer, queue = Promise.resolve(), syncAgain = false;
  let measurementFocusTimer;
  let readingBaseline;
  let backdropPointer;
  $effect(() => { document.documentElement.lang = language; document.title = t('Pressure Log'); });

  const ordered = $derived([...log.readings].sort((a, b) => b.timestamp - a.timestamp));
  const latest = $derived(ordered[0]);
  const points = $derived(chartReadings(log.readings, chartRange));
  const movingAverage = $derived(showMovingAverage ? movingAverageReadings(log.readings, points) : undefined);
  let chartPointIndex = $state(null);
  $effect(() => { if (points && view) chartPointIndex = null; });
  const filtered = $derived(ordered.filter(r => (armFilter === 'all' || r.arm === armFilter) &&
    `${r.note} ${t(arms[r.arm])} ${r.tags.join(' ')} ${r.systolic}/${r.diastolic} ${r.pulse ?? ''}`.toLowerCase().includes(query.trim().toLowerCase())));
  const plan = $derived(!preview ? [] : preview.records ? planSnapshotImport(log, preview.records) : buildImportPlan(log.readings, preview.readings));
  const toImport = $derived(plan.filter(row => row.status === 'new' || row.status === 'conflict' && selectedConflicts[row.index]));

  onMount(() => {
    void start();
    const timer = setInterval(() => { if (document.visibilityState === 'visible') void syncNow(); }, 90_000);
    const foreground = () => { if (document.visibilityState === 'visible') void syncNow(); };
    document.addEventListener('visibilitychange', foreground);
    document.addEventListener('click', dismissChartDetails);
    window.addEventListener('pressurelog:back', handleBack);
    return () => {
      clearInterval(timer); clearTimeout(syncTimer); clearTimeout(measurementFocusTimer);
      document.removeEventListener('visibilitychange', foreground);
      document.removeEventListener('click', dismissChartDetails);
      window.removeEventListener('pressurelog:back', handleBack);
    };
  });

  function dismissChartDetails(event) {
    if (chartPointIndex !== null && !event.target.closest?.('.chart-inspect')) chartPointIndex = null;
  }

  function onDialogBackdrop(event) {
    const dialog = event.currentTarget;
    if (event.type === 'pointercancel') {
      if (event.pointerId === backdropPointer) backdropPointer = undefined;
      return;
    }
    const { left, right, top, bottom } = dialog.getBoundingClientRect();
    const outside = event.target === dialog && (event.clientX < left || event.clientX > right || event.clientY < top || event.clientY > bottom);
    if (event.type === 'pointerdown') {
      backdropPointer = outside && event.button === 0 ? event.pointerId : undefined;
    } else if (backdropPointer === event.pointerId) {
      backdropPointer = undefined;
      if (outside && !busy) dialog.close();
    }
  }

  function handleBack(event) {
    if (importer?.open) {
      event.preventDefault();
      if (!busy) importer.close();
      return;
    }
    if (!editor?.open) return;
    event.preventDefault();
    if (busy) return;
    if (confirmDelete) confirmDelete = false;
    else editor.close();
  }

  function cancelMeasurementAdvance() { clearTimeout(measurementFocusTimer); }

  function advanceMeasurement(event, nextName) {
    const input = event.currentTarget;
    const move = () => {
      if (editor?.open && !busy && document.activeElement === input) input.form?.elements.namedItem(nextName)?.focus();
    };
    if (event.type === 'keydown') {
      if (event.key !== 'Enter' || event.isComposing) return;
      event.preventDefault();
      cancelMeasurementAdvance();
      if (input.reportValidity()) move();
      return;
    }
    cancelMeasurementAdvance();
    if (event.isComposing || event.inputType?.startsWith('delete') || !input.validity.valid || !/^\d{2,3}$/u.test(input.value)) return;
    if (input.value.length === 3) move();
    else measurementFocusTimer = setTimeout(move, 1100);
  }

  async function start() {
    try {
      log = await loadLog();
      limitDraft = Object.fromEntries(metrics.map(({ key }) => [key, { ...log.limits?.[key] }]));
      language = log.language ?? language; ready = true;
    }
    catch (e) { error = e.message; }
    finally { loading = false; }
    if (android && ready) {
      try { connection = await cloud.status(); void syncNow(); }
      catch (e) { syncError = e.message; }
    }
  }

  function navigate(id) { view = id; limit = 50; }

  function commit(change, track = false) {
    const operation = queue.then(async () => {
      if (!ready) throw new Error('The local log is not available.');
      const next = change(log);
      const state = track ? stampChanges(log, next) : next;
      await saveLog(state);
      log = state;
    });
    queue = operation.catch(() => {});
    return operation;
  }

  function queueSync() {
    if (!connection?.connected) return;
    clearTimeout(syncTimer);
    syncTimer = setTimeout(() => { if (document.visibilityState === 'visible') void syncNow(); }, 800);
  }

  async function syncNow() {
    if (!ready || !connection?.connected || connectionBusy) return;
    if (syncing) { syncAgain = true; return; }
    syncError = ''; syncing = true;
    try {
      await queue;
      const records = await exchange(cloud, () => log);
      await commit(current => applySnapshot(current, records));
      syncedAt = Date.now();
    } catch (e) { syncError = e.message; }
    finally {
      syncing = false;
      if (syncAgain) { syncAgain = false; queueSync(); }
    }
  }

  async function connectSync() {
    if (connectionBusy || syncing || !ready) return;
    connectionBusy = true; syncError = '';
    try {
      const result = await cloud.connect();
      if (!result.cancelled) connection = result;
    }
    catch (e) { syncError = e.message; }
    finally { connectionBusy = false; }
    if (connection?.connected) void syncNow();
  }

  async function disconnectSync() {
    if (connectionBusy || syncing) return;
    connectionBusy = true; syncError = '';
    try { await cloud.disconnect(); connection = { connected: false }; syncedAt = null; clearTimeout(syncTimer); }
    catch (e) { syncError = e.message; }
    finally { connectionBusy = false; }
  }

  async function setLanguage(next) {
    if (next !== 'en' && next !== 'ru') return;
    language = next;
    if (ready) {
      try { await commit(current => ({ ...current, language: next })); }
      catch (e) { error = e.message; }
    }
  }

  async function openReading(reading = null) {
    if (!ready || busy) return;
    readingBaseline = reading ? readingIdentity(reading) : null;
    draft = reading ? { ...reading, time: localDateTime(reading.timestamp), tagsText: reading.tags.join(', ') } :
      { systolic: '', diastolic: '', pulse: '', arm: '', note: '', tagsText: '', time: localDateTime() };
    editError = ''; confirmDelete = false;
    await tick();
    editor.showModal();
    if (!reading) editor.querySelector('input[name="systolic"]')?.focus();
  }

  async function saveReading(event) {
    event.preventDefault();
    if (busy) return;
    editError = ''; busy = true;
    try {
      const timestamp = draft.id && draft.time === localDateTime(draft.timestamp) ? draft.timestamp : parseLocalDateTime(draft.time);
      const reading = normalizeReading({ ...draft, id: draft.id || crypto.randomUUID(), timestamp,
        tags: draft.id && draft.tagsText === draft.tags.join(', ') ? draft.tags : draft.tagsText });
      const id = draft.id;
      await commit(current => {
        if (id) verifyUnchanged(current, id);
        return { ...current, readings: id ? current.readings.map(r => r.id === reading.id ? reading : r) : [...current.readings, reading] };
      }, true);
      queueSync();
      editor.close();
      notice = 'Reading saved.';
    } catch (e) { editError = e.message; }
    finally { busy = false; }
  }

  async function deleteReading() {
    if (busy || !draft?.id) return;
    busy = true;
    try {
      const id = draft.id;
      await commit(current => {
        verifyUnchanged(current, id);
        return { ...current, readings: current.readings.filter(r => r.id !== id) };
      }, true);
      queueSync();
      editor.close(); notice = 'Reading deleted.';
    } catch (e) { editError = e.message; }
    finally { busy = false; }
  }

  function verifyUnchanged(current, id) {
    const reading = current.readings.find(r => r.id === id);
    if (!reading || readingIdentity(reading) !== readingBaseline) throw new Error('This reading changed on another device. Close and reopen it before editing.');
  }

  async function chooseFile(event) {
    const file = event.currentTarget.files?.[0];
    event.currentTarget.value = '';
    if (!file || busy || !ready) return;
    error = ''; busy = true;
    try {
      if (/\.json$/iu.test(file.name) || file.type === 'application/json') {
        if (file.size > 10 * 1024 * 1024) throw new Error('The sync file is too large.');
        try { preview = { records: decodeSnapshot(await file.text()), warnings: [], errors: [], name: file.name }; }
        catch { throw new Error('Choose a valid Pressure Log Nextcloud sync file.'); }
      } else {
        preview = { ...await parseImport(file), name: file.name };
      }
      selectedConflicts = {}; importError = ''; previewLimit = 25;
      await tick();
      importer.showModal();
    } catch (e) { error = e.message; }
    finally { busy = false; }
  }

  async function saveLimits(event) {
    event.preventDefault();
    if (busy) return;
    error = ''; busy = true;
    try {
      const limits = {};
      for (const { key } of metrics) {
        const { low, high } = limitDraft[key];
        for (const n of [low, high]) {
          if (n != null && (!Number.isInteger(n) || n < 1 || n > 999)) throw new Error('Limits must be whole numbers from 1 to 999.');
        }
        if (low != null && high != null && low >= high) throw new Error('Each lower limit must be less than its upper limit.');
        if (low != null || high != null) limits[key] = { low, high };
      }
      await commit(current => ({ ...current, limits }));
      notice = 'Color limits saved.';
    } catch (e) { error = e.message; }
    finally { busy = false; }
  }

  async function commitImport() {
    if (busy || !toImport.length) return;
    importError = ''; busy = true;
    const selected = toImport;
    try {
      if (preview.records) {
        const { records } = preview;
        await commit(current => {
          const currentPlan = new Map(planSnapshotImport(current, records).map(row => [row.index, row.status]));
          if (selected.some(row => currentPlan.get(row.index) !== row.status)) throw new Error('Readings changed during import. Review the updated preview and try again.');
          return applySnapshot(current, selected.map(row => row.record));
        });
      } else {
        const rows = selected.map(({ reading }) => ({ ...reading, id: crypto.randomUUID() }));
        await commit(current => ({ ...current, readings: [...current.readings, ...rows] }), true);
      }
      queueSync();
      importer.close(); navigate('history'); query = ''; armFilter = 'all';
      notice = { text: selected.length === 1 ? 'Imported {n} reading.' : 'Imported {n} readings.', vars: { n: selected.length } };
    } catch (e) { importError = e.message; }
    finally { busy = false; }
  }

  async function download() {
    if (busy || !ready) return;
    error = ''; busy = true;
    try {
      const saved = await saveCsv(`pressure-log-${localDateTime().slice(0, 10)}.csv`, exportCsv(ordered));
      if (saved) notice = 'CSV exported.';
    } catch (e) { error = e.message; }
    finally { busy = false; }
  }
</script>

{#snippet rows(readings)}
  <ul class="readings">
    {#each readings as r (r.id)}
      <li><button class="reading" onclick={() => openReading(r)}>
        <span class="reading-when"><strong>{timeFormat.format(r.timestamp)}</strong><small>{r.arm ? t('{arm} arm', { arm: t(arms[r.arm]) }) : t(arms[r.arm])}{r.note ? ` · ${r.note}` : ''}</small>
          {#if r.tags.length}<span class="tags">{#each r.tags as tag}<span>{tag}</span>{/each}</span>{/if}
        </span>
        <span class="reading-values"><strong><ReadingValue value={r.systolic} limits={log.limits?.systolic} {t} /><span>/</span><ReadingValue value={r.diastolic} limits={log.limits?.diastolic} {t} /></strong><small>{t('mmHg')}</small></span>
        <span class="reading-pulse"><strong><ReadingValue value={r.pulse} limits={log.limits?.pulse} {t} /></strong><small>{t('bpm')}</small></span><ChevronRight size={16} />
      </button></li>
    {/each}
  </ul>
{/snippet}

<div class="layout">
  <main>
    <header class="topbar">
      <button class="brand" onclick={() => navigate('overview')}><span><Activity size={22} /></span><strong>{t('Pressure Log')}<small>{dayFormat.format(new Date())}</small></strong></button>
      <button class="primary" disabled={!ready || busy} onclick={() => openReading()}><Plus size={20} /> {t('Add reading')}</button>
    </header>
    <section class="workspace">
      {#if error}<p class="alert" role="alert">{trError(error)}</p>{/if}
      {#if notice}<div class="notice" role="status">{typeof notice === 'string' ? t(notice) : t(notice.text, notice.vars)}<button class="icon" aria-label={t('Dismiss message')} onclick={() => notice = ''}><X size={15} /></button></div>{/if}
      {#if loading}<p role="status">{t('Loading readings…')}</p>
      {:else if view === 'overview'}
        <p class="eyebrow">{t('Personal health log')}</p>
        <h1>{t('Blood pressure')}<span>.</span></h1>
        <p class="muted">{t('Track your readings and see how they change over time.')}</p>
        <div class="stats">
          <div class="stat"><span><Activity size={17} /> {t('Latest pressure')}</span><strong>{#if latest}<ReadingValue value={latest.systolic} limits={log.limits?.systolic} {t} /> / <ReadingValue value={latest.diastolic} limits={log.limits?.diastolic} {t} />{:else}—{/if}</strong><small>{t('mmHg')}{latest ? ` · ${timeFormat.format(latest.timestamp)}` : ''}</small></div>
          <div class="stat"><span><HeartPulse size={17} /> {t('Latest reading’s pulse')}</span><strong><ReadingValue value={latest?.pulse} limits={log.limits?.pulse} {t} /></strong><small>{t('bpm')}</small></div>
          <div class="stat"><span><CalendarDays size={17} /> {t('Readings')}</span><strong>{ordered.length}</strong><small>{t('All time')}</small></div>
        </div>
        <div class="section-heading trends-heading"><h2>{t('Trends')}</h2><div class="trend-controls">
          <div class="segments chart-ranges" role="group" aria-label={t('Chart time range')}>
            {#each [{ value: 7, label: '7 days' }, { value: 30, label: '30 days' }, { value: '3m', label: '3 months' }, { value: '1y', label: '1 year' }, { value: 0, label: 'All time' }] as range}
              <button aria-pressed={chartRange === range.value} onclick={() => chartRange = range.value}>{t(range.label)}</button>
            {/each}
          </div>
          <label class="toggle"><input type="checkbox" bind:checked={showMovingAverage} /> {t('7-day moving average')}</label>
        </div></div>
        <div class="charts">
          {#each [{ title: 'Blood pressure', unit: 'mmHg', series: pressure }, { title: 'Pulse', unit: 'bpm', series: pulse }] as chart}
            <section class="card chart-card" aria-label={t('{label} chart', { label: t(chart.title) })}>
              <div class="chart-heading"><h3>{t(chart.title)}</h3><span>{t(chart.unit)}</span></div>
              <Chart {points} series={chart.series} average={movingAverage} bind:selected={chartPointIndex} limits={log.limits} unit={t(chart.unit)} label={t(chart.title)} {locale} {t} />
            </section>
          {/each}
        </div>
        <div class="section-heading"><h2>{t('Recent readings')}</h2><button class="secondary" onclick={() => navigate('history')}>{t('View history')} <ChevronRight size={14} /></button></div>
        {#if ordered.length}{@render rows(ordered.slice(0, 5))}{:else}<div class="empty">{t('No readings yet.')} {t('Add one or import your existing log from')} <button class="link" onclick={() => navigate('data')}>{t('Data & settings')}</button>.</div>{/if}
      {:else if view === 'history'}
        <p class="eyebrow">{t('Journal')}</p><h1>{t('History')}<span>.</span></h1><p class="muted">{t('Review details or edit a reading.')}</p>
        <div class="filter-bar">
          <label class="search"><Search size={16} /><input type="search" aria-label={t('Search readings')} placeholder={t('Search readings, tags, or notes…')} bind:value={query} oninput={() => limit = 50} /></label>
          <div class="segments arm-choices" role="group" aria-label={t('Filter by arm')}>
            {#each Object.entries({ all: 'All arms', ...arms }) as [key, name]}
              <button aria-pressed={armFilter === key} onclick={() => { armFilter = key; limit = 50; }}>{t(name)}</button>
            {/each}
          </div>
        </div>
        {#if filtered.length}{@render rows(filtered.slice(0, limit))}{:else}<div class="empty">{t(ordered.length ? 'No readings match your filters.' : 'No readings yet.')}</div>{/if}
        {#if filtered.length > limit}<button class="secondary more" onclick={() => limit += 50}>{t('Show more')}</button>{/if}
      {:else}
        <p class="eyebrow">{t('Your log')}</p><h1>{t('Data & settings')}<span>.</span></h1><p class="muted">{t('Manage your files and personalize your charts.')}</p>
        <div class="settings-grid">
          <section class="card settings-card"><h2>{t('Import and export')}</h2><p class="muted">{t('Import a CSV, MelStudio .xls export, or Nextcloud sync file (.json). Review the rows before anything is written.')}</p>
            <input type="file" accept=".xls,.csv,.json,application/vnd.ms-excel,text/csv,application/json" hidden bind:this={fileInput} onchange={chooseFile} />
            <div class="actions"><button class="primary" disabled={!ready || busy} onclick={() => fileInput.click()}><ArrowUpToLine size={16} /> {t('Import file')}</button>
              <button class="secondary" disabled={!ready || busy || !ordered.length} onclick={download}><ArrowDownToLine size={16} /> {t('Export CSV')}</button></div>
            <p class="fine">{t('Your readings are stored locally. Keep a CSV backup.')}</p>
          </section>
          <section class="card settings-card"><h2>{t('Color limits')}</h2>
            <p class="muted">{t('Values above your upper limit have a red background; values below your lower limit have a blue background. Leave a limit blank to turn off that color.')}</p>
            <form onsubmit={saveLimits}>
              {#each metrics as metric}
                <fieldset class="limit-fields"><legend>{t(metric.label)} · {t(metric.unit)}</legend>
                  <label>{t('Lower limit')}<input type="number" min="1" max="999" step="1" inputmode="numeric" bind:value={limitDraft[metric.key].low} placeholder="—" /></label>
                  <label>{t('Upper limit')}<input type="number" min="1" max="999" step="1" inputmode="numeric" bind:value={limitDraft[metric.key].high} placeholder="—" /></label>
                </fieldset>
              {/each}
              <button class="primary" disabled={!ready || busy}>{t('Save color limits')}</button>
            </form>
          </section>
          <section class="card settings-card">
            <h2>{t('Language')}</h2>
            <div class="segments" aria-label={t('App language')}>
              <button lang="en" aria-pressed={language === 'en'} onclick={() => setLanguage('en')}>English</button>
              <button lang="ru" aria-pressed={language === 'ru'} onclick={() => setLanguage('ru')}>Русский</button>
            </div>
          </section>
          <section class="card settings-card cloud-card">
            <h2>{t('Nextcloud sync')}</h2>
            {#if !android}<p class="muted">{t('Nextcloud sync is available in the Android app only.')}</p>
            {:else}
              <p class="muted">{t('Automatic sync runs while the Android app is open. It includes readings, notes and tags, not color limits or language.')}</p>
              {#if connection?.connected}
                <p class="fine">{t('Connected as {name}', { name: connection.username })} · {connection.server}</p>
                {#if syncedAt}<p class="fine" role="status">{t('Last sync: {time}', { time: timeFormat.format(syncedAt) })}</p>{/if}
                <div class="actions">
                  <button class="primary" disabled={syncing || connectionBusy} onclick={syncNow}>{t(syncing ? 'Syncing…' : 'Sync now')}</button>
                  <button class="secondary" disabled={syncing || connectionBusy} onclick={disconnectSync}>{t('Disconnect')}</button>
                </div>
              {:else}
                <p class="fine">{t('Choose an account already signed in to Nextcloud Files. After you allow access, readings sync to that account.')}</p>
                <button class="primary" disabled={!ready || connectionBusy} onclick={connectSync}>{t('Connect with Nextcloud Files')}</button>
              {/if}
              {#if syncError}<p class="alert" role="alert">{trError(syncError)}</p>{/if}
            {/if}
          </section>
        </div>
      {/if}
    </section>
  </main>
  <nav class="bottom-nav" aria-label={t('Main navigation')}>
    {#each views as item (item.id)}
      <button class:active={view === item.id} aria-current={view === item.id ? 'page' : undefined} onclick={() => navigate(item.id)}><item.icon size={24} /><span>{t(item.name)}</span></button>
    {/each}
  </nav>
</div>

<dialog bind:this={editor} aria-labelledby="reading-heading" onclose={() => { draft = null; backdropPointer = undefined; cancelMeasurementAdvance(); }} oncancel={e => { if (busy) e.preventDefault(); }}
  onpointerdown={onDialogBackdrop} onpointerup={onDialogBackdrop} onpointercancel={onDialogBackdrop}>
  {#if draft}
    <form class="modal" onsubmit={saveReading}>
      <header class="modal-header"><h2 id="reading-heading">{t(draft.id ? 'Edit reading' : 'Add reading')}</h2><button class="icon" type="button" aria-label={t('Close reading')} disabled={busy} onclick={() => editor.close()}><X size={20} /></button></header>
      <div class="modal-body">
        <div class="measure-fields">
          <label>{t('Systolic')} <small>{t('mmHg')}</small><input name="systolic" type="number" min="1" max="999" step="1" inputmode="numeric" enterkeyhint="next" required bind:value={draft.systolic} placeholder="—"
            oninput={event => advanceMeasurement(event, 'diastolic')} onkeydown={event => advanceMeasurement(event, 'diastolic')} onblur={cancelMeasurementAdvance} /></label>
          <label>{t('Diastolic')} <small>{t('mmHg')}</small><input name="diastolic" type="number" min="1" max="999" step="1" inputmode="numeric" enterkeyhint="next" required bind:value={draft.diastolic} placeholder="—"
            oninput={event => advanceMeasurement(event, 'pulse')} onkeydown={event => advanceMeasurement(event, 'pulse')} onblur={cancelMeasurementAdvance} /></label>
          <label>{t('Pulse')} <small>{t('bpm')}</small><input name="pulse" type="number" min="1" max="999" step="1" inputmode="numeric" enterkeyhint="next" bind:value={draft.pulse} placeholder="—"
            oninput={event => advanceMeasurement(event, 'measurement-time')} onkeydown={event => advanceMeasurement(event, 'measurement-time')} onblur={cancelMeasurementAdvance} /></label>
        </div>
        <label>{t('Date and time')} <input name="measurement-time" type="datetime-local" required bind:value={draft.time} /></label>
        <div class="field-label">{t('Arm')} <div class="segments arm-options" aria-label={t('Measurement arm')}>{#each Object.entries(arms) as [key, name]}<button type="button" aria-pressed={draft.arm === key} onclick={() => draft.arm = key}>{t(name)}</button>{/each}</div></div>
        <label>{t('Tags')} <input placeholder={t('Morning, after walk…')} bind:value={draft.tagsText} /></label>
        <label>{t('Notes')} <textarea rows="3" placeholder={t('Anything you want to remember…')} bind:value={draft.note}></textarea></label>
        {#if editError}<p class="alert" role="alert">{trError(editError)}</p>{/if}
        {#if confirmDelete}<p class="alert">{t('Delete this reading from the local log? This cannot be undone.')}</p>{/if}
      </div>
      <footer class="modal-actions">
        {#if draft.id && !confirmDelete}<button type="button" class="secondary icon-action danger" aria-label={t('Delete reading')} title={t('Delete reading')} disabled={busy} onclick={() => confirmDelete = true}><Trash2 size={20} aria-hidden="true" /></button>{/if}
        <div class="actions">
          {#if confirmDelete}<button type="button" class="secondary icon-action" aria-label={t('Keep reading')} title={t('Keep reading')} disabled={busy} onclick={() => confirmDelete = false}><X size={20} aria-hidden="true" /></button><button type="button" class="primary destructive icon-action" aria-label={t('Delete')} title={t('Delete')} disabled={busy} onclick={deleteReading}><Trash2 size={20} aria-hidden="true" /></button>
          {:else}<button type="button" class="secondary icon-action" aria-label={t('Cancel')} title={t('Cancel')} disabled={busy} onclick={() => editor.close()}><X size={20} aria-hidden="true" /></button><button class="primary" disabled={busy}>{t('Save reading')}</button>{/if}
        </div>
      </footer>
    </form>
  {/if}
</dialog>

<style>
  .filter-bar { flex-wrap: wrap; }
  .filter-bar .search { flex: 1 1 220px; min-width: 0; }
  .arm-choices { flex-wrap: wrap; max-width: 100%; }
  .arm-choices button { min-height: 44px; flex: 1; white-space: normal; }
  @media (max-width: 680px) { .arm-choices { width: 100%; } }
</style>

<dialog class="import-dialog" bind:this={importer} aria-labelledby="import-heading" onclose={() => { preview = null; backdropPointer = undefined; }} oncancel={e => { if (busy) e.preventDefault(); }}
  onpointerdown={onDialogBackdrop} onpointerup={onDialogBackdrop} onpointercancel={onDialogBackdrop}>
  {#if preview}
    <div class="modal">
      <header class="modal-header"><h2 id="import-heading">{t('Review import')}</h2><button class="icon" aria-label={t('Close import')} disabled={busy} onclick={() => importer.close()}><X size={20} /></button></header>
      <div class="modal-body">
        <p class="muted filename">{preview.name}</p>
        <div class="summary"><span>{t('{n} new', { n: plan.filter(r => r.status === 'new').length })}</span><span>{t('{n} duplicates', { n: plan.filter(r => r.status === 'duplicate').length })}</span><span>{t('{n} conflicts', { n: plan.filter(r => r.status === 'conflict').length })}</span><span>{t('{n} invalid', { n: preview.errors.length })}</span></div>
        {#each preview.warnings as warning}<p class="alert">{trError(warning)}</p>{/each}
        {#if preview.records}<p class="fine">{t('This adds readings only. Existing reading IDs and deletion records are skipped.')}</p>{/if}
        <p class="fine">{t('Exact duplicates are skipped. For a timestamp conflict, select the rows you want to keep alongside existing readings. Nothing is overwritten.')}</p>
        {#if plan.length}<ul class="preview-rows">
          {#each plan.slice(0, previewLimit) as row (row.index)}
            <li><div><strong>{row.reading.systolic}/{row.reading.diastolic} {t('mmHg')}</strong> {#if row.reading.pulse}· {row.reading.pulse} {t('bpm')}{/if}<small>{timeFormat.format(row.reading.timestamp)}</small></div>
              {#if row.status === 'conflict'}<label><input type="checkbox" bind:checked={selectedConflicts[row.index]} /> {t('Keep conflict')}</label>{:else}<small>{t(row.status === 'new' ? 'New' : 'Duplicate')}</small>{/if}
            </li>
          {/each}
        </ul>{/if}
        {#if plan.length > previewLimit}<button class="secondary" onclick={() => previewLimit += 50}>{t('Show more rows')}</button>{/if}
        {#if preview.errors.length}<details><summary>{t('Invalid rows')}</summary><ul>{#each preview.errors.slice(0, 50) as row}<li>{t('Row {n}: {message}', { n: row.row, message: trError(row.message) })}</li>{/each}</ul>{#if preview.errors.length > 50}<p>{t('Showing the first 50 errors.')}</p>{/if}</details>{/if}
        {#if importError}<p class="alert" role="alert">{trError(importError)}</p>{/if}
      </div>
      <footer class="modal-actions"><div class="actions"><button class="secondary icon-action" aria-label={t('Cancel')} title={t('Cancel')} disabled={busy} onclick={() => importer.close()}><X size={20} aria-hidden="true" /></button><button class="primary" disabled={busy || !toImport.length} onclick={commitImport}>{t(toImport.length === 1 ? 'Import {n} reading' : 'Import {n} readings', { n: toImport.length })}</button></div></footer>
    </div>
  {/if}
</dialog>
