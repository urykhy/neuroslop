<script>
  import { onMount, tick } from 'svelte';
  import VideoPlayback from './VideoPlayback.svelte';
  import WatchTime from './WatchTime.svelte';
  import { api, episodeLabel } from './api.js';

  const views = [['all', 'All videos', '▤'], ['movies', 'Movies', '◈'], ['series', 'Series', '▦'],
    ['favorites', 'Starred', '★'], ['resume', 'Resume', '↻']];
  const playbackLabels = { direct: 'Direct', transcoding: 'Transcoding', check: 'Check' };
  const nativePlayer = typeof window.LocalVideoLibrary?.postMessage === 'function';
  let view = $state('all');
  let query = $state('');
  let rows = $state([]);
  let selected = $state(null);
  let autoplay = $state(false);
  let status = $state(null);
  let error = $state('');
  let loading = $state(true);
  let opening = $state(false);
  let now = $state(Date.now());
  let queryTimer, listToken = 0, detailToken = 0, caps;
  let nativeSyncToken = 0;
  let savedToken = 0;
  let saved = $state({ enabled: false, entries: [] });
  let activeSaved = $state('');
  let editingSearch = $state(false);
  let savedName = $state('');
  let savedNameInput = $state(null);
  let saving = $state(false);

  function params(values = {}) {
    return new URLSearchParams(caps === undefined ? values : { ...values, caps });
  }
  const title = $derived(activeSaved || views.find(([id]) => id === view)[1]);
  const totals = $derived(rows.reduce((total, row) => {
    total.bytes += row.disk_size ?? 0;
    if (hasDuration(row.duration)) total.seconds += row.duration;
    else total.unknown++;
    return total;
  }, { bytes: 0, seconds: 0, unknown: 0 }));
  const byteNumber = new Intl.NumberFormat(undefined, { maximumFractionDigits: 1 });

  async function refresh() {
    const token = ++listToken;
    try {
      const data = await api(`videos?${params({ view, q: query })}`);
      if (listToken === token) rows = data;
    } catch (e) {
      if (listToken === token) error = e.message;
    } finally {
      if (listToken === token) loading = false;
    }
  }

  async function fetchStatus() {
    try {
      const old = status;
      status = await api('status');
      if (!nativePlayer && caps === undefined && status.playback_tests) {
        const video = document.createElement('video');
        const supported = Object.entries(status.playback_tests)
          .filter(([, type]) => video.canPlayType(type)).map(([id]) => id);
        if (/\bFirefox\//i.test(navigator.userAgent)) supported.push('firefox');
        caps = supported.join(',');
      }
      now = Date.now();
      if (!old || (old.scan.status === 'running' && status.scan.status !== 'running')) refresh();
    } catch (e) {
      if (!status) error = e.message;
    }
  }

  function audioCodecLabel(codec) {
    return ({ ac3: 'AC-3', eac3: 'E-AC-3', dts: 'DTS', dca: 'DTS' })[codec] ?? codec.toUpperCase();
  }

  function durationLabel(seconds) {
    const total = Math.round(seconds);
    const hours = Math.floor(total / 3600);
    const minutes = Math.floor(total / 60) % 60;
    const remaining = String(total % 60).padStart(2, '0');
    return hours ? `${hours}:${String(minutes).padStart(2, '0')}:${remaining}` : `${minutes}:${remaining}`;
  }

  function hasDuration(seconds) {
    return Number.isFinite(seconds) && seconds > 0;
  }

  function runtimeLabel(seconds) {
    const hours = Math.floor(Math.round(seconds) / 3600);
    return hours < 24 ? durationLabel(seconds) : `${Math.floor(hours / 24)}d ${hours % 24}h`;
  }

  function sizeLabel(bytes) {
    const units = ['B', 'KiB', 'MiB', 'GiB', 'TiB', 'PiB'];
    let unit = 0;
    while (bytes >= 1024 && unit < units.length - 1) { bytes /= 1024; unit++; }
    return `${byteNumber.format(bytes)} ${units[unit]}`;
  }

  async function loadSaved() {
    if (saving) return;
    const token = ++savedToken;
    try {
      const result = await api('saved_searches');
      if (token === savedToken) {
        saved = result;
        if (activeSaved && !saved.entries.some(entry => entry.name === activeSaved && entry.query === query)) activeSaved = '';
      }
    } catch (e) { if (token === savedToken) error = e.message; }
  }

  async function toggleSave() {
    if (editingSearch) {
      editingSearch = false;
      return;
    }
    savedName = (activeSaved || query.trim()).slice(0, 64);
    editingSearch = true;
    await tick();
    savedNameInput?.focus();
    savedNameInput?.select();
  }

  async function changeSaved(action, name, text) {
    if (saving) return;
    ++savedToken;
    saving = true;
    error = '';
    try {
      saved = await api('save_search', { action, name, query: text });
      if (action === 'save') editingSearch = false;
      if (activeSaved === name && action === 'delete') activeSaved = '';
    } catch (e) { error = e.message; }
    finally { saving = false; }
  }

  function selectSaved(entry) {
    clearTimeout(queryTimer);
    activeSaved = entry.name;
    query = entry.query;
    view = 'all';
    editingSearch = false;
    back();
    refresh();
  }

  onMount(() => {
    fetchStatus();
    loadSaved();
    const poll = setInterval(fetchStatus, 2000);
    const sync = () => { refresh(); fetchStatus(); loadSaved(); };
    const syncNative = async () => {
      const request = ++nativeSyncToken;
      sync();
      if (!selected || opening) return;
      const { id } = selected;
      const token = detailToken;
      try {
        const detail = await api(`video/${id}`);
        if (request === nativeSyncToken && token === detailToken && selected?.id === id) {
          watched(id, detail.watched, detail.position, !!detail.finished, false);
        }
      } catch { /* Leave the detail pane intact if the server is temporarily unreachable. */ }
    };
    const nativeBack = event => {
      if (selected || opening) { back(); event.preventDefault(); }
    };
    const nativeOpen = ({ detail: id }) => {
      if (typeof id !== 'string' || !/^[a-f0-9]{32}$/.test(id)) return;
      if (selected?.id === id && !opening) syncNative();
      else { sync(); open(id); }
    };
    window.addEventListener('focus', sync);
    if (nativePlayer) {
      window.addEventListener('videolib:refresh', syncNative);
      window.addEventListener('videolib:back', nativeBack);
      window.addEventListener('videolib:open', nativeOpen);
      window.LocalVideoLibrary.postMessage('catalog-ready');
    }
    return () => {
      clearInterval(poll);
      clearTimeout(queryTimer);
      window.removeEventListener('focus', sync);
      window.removeEventListener('videolib:refresh', syncNative);
      window.removeEventListener('videolib:back', nativeBack);
      window.removeEventListener('videolib:open', nativeOpen);
    };
  });

  function chooseView(next) {
    view = next;
    if (activeSaved) {
      activeSaved = '';
      query = '';
      editingSearch = false;
    }
    clearTimeout(queryTimer);
    refresh();
  }

  function search(event) {
    query = event.currentTarget.value;
    activeSaved = '';
    clearTimeout(queryTimer);
    queryTimer = setTimeout(refresh, 180);
  }

  async function scan() {
    error = '';
    try {
      const job = await api('scan', {});
      if (status) status = { ...status, scan: job };
      await fetchStatus();
      if (job.status !== 'running') refresh();
    } catch (e) { error = e.message; }
  }

  async function favorite(row) {
    try {
      const result = await api(`favorite/${row.id}`, { favorite: !row.favorite });
      if (selected?.id === row.id) selected.favorite = result.favorite;
      const version = selected?.variants.find(entry => entry.id === row.id);
      if (version) version.favorite = result.favorite;
      await refresh();
    } catch (e) { error = e.message; }
  }

  function openRow(event, id) {
    if (event.target.closest('button, a, summary') || window.getSelection()?.type === 'Range') return;
    open(id);
  }

  async function open(id, play = false) {
    if (id === selected?.id && !opening) return;
    const token = ++detailToken;
    opening = true;
    error = '';
    try {
      const result = await api(`video/${id}?${params()}`);
      if (token !== detailToken) return;
      autoplay = play;
      selected = result;
    } catch (e) {
      if (token === detailToken) error = e.message;
    } finally {
      if (token === detailToken) opening = false;
    }
  }

  function back() {
    detailToken++;
    opening = false;
    selected = null;
  }

  function next(id) {
    if (id !== selected?.id || opening || !status?.auto_next) return;
    if (selected.next_id) open(selected.next_id, true);
  }

  function watched(id, time, position, finished, refreshResume = true) {
    if (selected?.id === id) {
      selected.watched = time;
      selected.position = finished ? 0 : position;
      selected.finished = finished;
    }
    if (refreshResume && view === 'resume') refresh();
  }

  function scanLabel(job) {
    if (!job || job.status === 'idle') return '';
    const count = job.status === 'running' && job.probe_total
      ? `inspecting ${job.probed ?? 0} of ${job.probe_total} videos` : `${job.scanned ?? 0} videos found`;
    return `Scan: ${job.status === 'failed' ? job.error : `${count}${job.status === 'done' ? ' · finished' : '…'}`}`;
  }
</script>

<div class="library">
  <aside class="sidebar" aria-label="Library controls">
    <div class="brand"><span aria-hidden="true">▶</span><div>Local Video<small>LIBRARY</small></div></div>
    <div>
      <div class="search-box">
        <input type="search" aria-label="Search videos" placeholder="Search videos…" aria-describedby="search-help" value={query} oninput={search} />
        {#if saved.enabled}
          <button class="save-query" type="button" title="Save search" aria-label="Save search" aria-expanded={editingSearch}
            disabled={saving || (!editingSearch && (!query.trim() || query.trim().length > 300))} onclick={toggleSave}>+</button>
        {/if}
      </div>
      <small class="search-help" id="search-help">Try <code>1080p -dubbed</code>{#if !nativePlayer} or <code>-transcoding</code>{/if}.</small>
      {#if saved.enabled && editingSearch}
        <form class="saved-form" onsubmit={(event) => { event.preventDefault(); changeSaved('save', savedName.trim(), query.trim()); }}>
          <label class="search">Search name <input bind:this={savedNameInput} bind:value={savedName} maxlength="64" required /></label>
          <div>
            <button class="small" type="submit" disabled={saving || !savedName.trim() || !query.trim() || query.trim().length > 300}>Save</button>
            <button class="small" type="button" disabled={saving} onclick={() => { editingSearch = false; }}>Cancel</button>
          </div>
        </form>
      {/if}
    </div>
    <nav aria-label="Library views">
      {#each views as [id, label, icon] (id)}
        <button class:active={view === id && !activeSaved} aria-current={view === id && !activeSaved ? 'page' : undefined} onclick={() => chooseView(id)}>
          <span aria-hidden="true">{icon}</span>{label}
        </button>
      {/each}
    </nav>
    {#if saved.entries.length}
      <section class="saved-section" aria-labelledby="saved-heading">
        <h2 id="saved-heading">Saved searches</h2>
        <nav aria-labelledby="saved-heading">
          {#each saved.entries as entry (entry.name)}
            <div class="saved-entry">
              <button class:active={activeSaved === entry.name} aria-current={activeSaved === entry.name ? 'page' : undefined}
                title={entry.query} onclick={() => selectSaved(entry)}>{entry.name}</button>
              <button class="saved-remove" aria-label={`Remove saved search ${entry.name}`} title="Remove saved search"
                disabled={saving} onclick={() => changeSaved('delete', entry.name)}>×</button>
            </div>
          {/each}
        </nav>
      </section>
    {/if}
    <div class="jobs">
      <button class="primary" disabled={!status || status.scan.status === 'running'} onclick={scan}>Scan library</button>
      <div class="job-notes" role="status">
        {#if scanLabel(status?.scan)}<div>{scanLabel(status.scan)}</div>{/if}
        {#each status?.scan.warnings ?? [] as warning (warning)}<div>{warning}</div>{/each}
      </div>
    </div>
  </aside>

  <main>
    <header class="top">
      <h1>{title}</h1>
      <div class="catalog-totals">
        <span class="badge">{rows.length} {rows.length === 1 ? 'video' : 'videos'}</span>
        <span class="badge" title="Disk space for the listed files">{sizeLabel(totals.bytes)}</span>
        {#if rows.length && totals.unknown === rows.length}
          <span class="badge" title="The listed videos have unknown runtimes">—</span>
        {:else}
          <span class="badge" title={totals.unknown ? `${totals.unknown} ${totals.unknown === 1 ? 'video has' : 'videos have'} an unknown runtime` : 'Total duration of the listed videos'}>
            {runtimeLabel(totals.seconds)}
          </span>
        {/if}
      </div>
    </header>
    {#if error}<div class="banner" role="alert">{error} <button class="small" onclick={() => { error = ''; }}>Dismiss</button></div>{/if}
    <div class="panes" class:show-player={selected || opening}>
      <section class="list" class:native-catalog={nativePlayer} aria-label="Video catalog" aria-busy={loading}>
        <table>
          <thead><tr>
            <th scope="col">Star</th><th scope="col">Title</th>
            {#if !nativePlayer}<th class="duration-column" scope="col">Duration</th>{/if}
            {#if view !== 'movies'}<th class="series-name" scope="col">Series name</th>{/if}
            {#if view === 'resume'}<th class="media-column" scope="col">Progress</th>
            {:else}<th class="quality-column" scope="col">Quality</th>{/if}
            {#if !nativePlayer}<th class="media-column" scope="col">Playback</th>{/if}
          </tr></thead>
          <tbody>
            {#each rows as row (row.id)}
              <!-- svelte-ignore a11y_click_events_have_key_events a11y_no_static_element_interactions (The title button provides keyboard access.) -->
              <tr class:chosen={selected?.id === row.id || selected?.variants.some(version => version.id === row.id)}
                onclick={(event) => openRow(event, row.id)}>
                <td><button class="star" aria-pressed={!!row.favorite} aria-label={row.favorite ? 'Remove favorite' : 'Add favorite'} onclick={() => favorite(row)}>{row.favorite ? '★' : '☆'}</button></td>
                <td>
                  <div class="title-line">
                    <button class="video-title" title={row.filename} onclick={() => open(row.id)}>{row.title}</button>
                    {#if episodeLabel(row)}<small class="badge">{episodeLabel(row)}</small>{/if}
                    {#if row.variant_count > 1}<small class="badge version-count" title={`${row.variant_count} versions`}>{row.variant_count} versions</small>{/if}
                  </div>
                  {#if row.directory}<small class="video-directory" title={row.directory}>{row.directory}</small>{/if}
                  {#if view === 'resume' && row.watched}
                    <WatchTime timestamp={row.watched} {now} />
                  {/if}
                </td>
                {#if !nativePlayer}
                  <td class="duration-column">
                    {#if hasDuration(row.duration)}
                      <time datetime={`PT${row.duration}S`}>{durationLabel(row.duration)}</time>
                    {:else}<span title="Duration unknown">—</span>{/if}
                  </td>
                {/if}
                {#if view !== 'movies'}<td title={row.series ?? ''}>{row.series ?? '—'}</td>{/if}
                {#if view === 'resume'}
                  <td class="resume-position"><time datetime={`PT${Math.round(row.position)}S`}>{durationLabel(row.position)}</time></td>
                {:else}
                  <td class="quality-column" title={row.quality_detail ?? ''}>{row.quality ?? '—'}</td>
                {/if}
                {#if !nativePlayer}<td><span class="playback-tag" data-playback={row.playback} title={row.playback_detail}>{playbackLabels[row.playback]}</span></td>{/if}
              </tr>
            {/each}
          </tbody>
        </table>
        {#if !rows.length}<p class="empty">{loading ? 'Loading catalog…' : query ? 'No matching videos.' : view === 'all' ? 'No videos yet. Start a library scan to add them.' : 'No videos in this view.'}</p>{/if}
      </section>
      <section class="reader" aria-label="Video player and details" aria-busy={opening}>
        {#if selected || opening}
          <div class="actions"><button class="small" onclick={back}>← Back to list</button>{#if opening}<span role="status">Reading media…</span>{/if}</div>
        {/if}
        {#if selected}
          <h2 class:wrap-title={nativePlayer}>{selected.title} {#if episodeLabel(selected)}<span class="badge">{episodeLabel(selected)}</span>{/if}</h2>
          <p class="subtle filename" title={selected.relative_path}>{selected.relative_path}</p>
          <ul class="source-details" aria-label="Source media details">
            <li class="badge" title={selected.quality_detail ?? undefined}>{selected.quality ? `Video: ${selected.quality}` : 'Unknown video quality'}</li>
            {#if hasDuration(selected.media.duration)}
              <li class="badge"><time datetime={`PT${selected.media.duration}S`}>Duration: {durationLabel(selected.media.duration)}</time></li>
            {/if}
            {#each selected.media.audio as track, i (track.index)}
              {#if track.codec}
                <li class="badge" title={track.label || undefined}>Audio {i + 1}: {audioCodecLabel(track.codec)}{track.language && track.language !== 'und' ? ` (${track.language})` : ''}</li>
              {/if}
            {/each}
            {#if !nativePlayer}<li class="playback-tag" data-playback={selected.playback} title={selected.playback_detail}>{playbackLabels[selected.playback]}</li>{/if}
          </ul>
          {#if selected.variants.length > 1}
            <h3>Versions of this episode</h3>
            <ul class="versions" aria-label="Episode versions">
              {#each selected.variants as version (version.id)}
                <li>
                  <button class="star" aria-pressed={!!version.favorite}
                    aria-label={version.favorite ? 'Remove version from favorites' : 'Add version to favorites'}
                    title={version.filename} onclick={() => favorite(version)}>{version.favorite ? '★' : '☆'}</button>
                  <button class="small version" aria-current={version.id === selected.id ? 'true' : undefined}
                    title={version.source} onclick={() => open(version.id)}>{version.source}
                    <span class="version-meta" aria-hidden="true">{version.quality ?? 'Unknown quality'}{#if !nativePlayer} · {playbackLabels[version.playback]}{/if}</span>
                  </button>
                </li>
              {/each}
            </ul>
          {/if}
          {#if nativePlayer}
            <div class="screen native-screen">
              <button class="primary" disabled={opening} onclick={() => window.LocalVideoLibrary.postMessage(selected.id)}>
                <span aria-hidden="true">▶</span> {selected.position > 0 ? 'Resume video' : 'Play video'}
              </button>
              <p>Plays the original file in the Android player.</p>
            </div>
          {:else}
            {#key selected.id}
              <VideoPlayback item={selected} {autoplay} enabled={status?.transcoding_enabled} onended={next} onprogress={watched} />
            {/key}
          {/if}
          {#if selected.watched}
            <div class="subtle last-watched">Last watched <WatchTime timestamp={selected.watched} {now} /></div>
          {/if}
          {#if selected.queue.length > 1}
            <h3>{selected.series} <span class="subtle">· playback order</span></h3>
            <ol class="queue">
              {#each selected.queue as entry (entry.id)}
                <li><button aria-current={entry.id === selected.id ? 'true' : undefined} title={entry.filename} onclick={() => open(entry.id)}>
                  <span class="badge">{episodeLabel(entry)}</span> {entry.filename}</button></li>
              {/each}
            </ol>
          {/if}
        {:else if !opening}
          <div class="empty-reader"><span aria-hidden="true">▷</span><strong>Select a video</strong><p>Play from your library or pick up where you left off.</p></div>
        {/if}
      </section>
    </div>
  </main>
</div>
