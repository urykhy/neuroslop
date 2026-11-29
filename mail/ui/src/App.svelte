<script>
  import { onMount } from 'svelte';
  import AttachmentPreview from './AttachmentPreview.svelte';
  import FloatingWindow from './FloatingWindow.svelte';
  import MessageHeaders from './MessageHeaders.svelte';
  import MessageAuthentication from './MessageAuthentication.svelte';
  import ReaderIcon from './ReaderIcon.svelte';
  import StorageStats from './StorageStats.svelte';

  const token = document.querySelector('meta[name="mail-token"]')?.content;
  const desktop = !!document.querySelector('meta[name="mail-desktop"]');
  let view = $state('all');
  let name = $state('');
  let query = $state('');
  let offset = $state(0);
  let sortColumn = $state(null);
  let order = $state(null);
  let collapsedSections = $state([]);
  const columns = [['star', 'Star'], ['subject', 'Subject'], ['from', 'From'], ['date', 'Date']];
  let listWidth = $state(54);
  let listHeight = $state(45);
  let mailLayout = $state('side_by_side');
  let compactList = $state(false);
  let stacked = $derived(mailLayout === 'stacked');
  let listSize = $derived(stacked ? listHeight : listWidth);
  let layoutLoaded = false;
  let panes;
  let drag = null;
  let preferenceWrites = Promise.resolve();
  let data = $state({ messages: [], folders: [], labels: [], label_colors: {}, searches: {}, has_more: false,
    page_size: 100, total_messages: 0, unread: { all: 0, folders: {} }, gmail: null });
  let openingGoogle = $state(false);
  let requestingSync = $state(false);
  let showStorageStats = $state(false);
  const syncing = $derived(requestingSync || Boolean(data.sync_busy));
  let syncDeadline = $state(null);
  let syncClock = $state(performance.now());
  const syncRemaining = $derived(syncDeadline === null ? 0 : Math.max(0, (syncDeadline - syncClock) / 1000));
  const showSyncGauge = $derived(!syncing && syncDeadline !== null && data.gmail?.connected !== false);
  const syncFraction = $derived(Math.min(1, syncRemaining / (data.sync_interval_seconds || 1)));
  const syncSeconds = $derived(Math.ceil(syncRemaining));
  const syncTooltip = $derived(`Next sync in ${Math.floor(syncSeconds / 60)}:${String(syncSeconds % 60).padStart(2, '0')}`);
  const syncCircumference = 2 * Math.PI * 8;
  let googleSignInUrl = $state('');
  let selected = $state(null);
  let previewOrdinal = $state(null);
  let showHeaders = $state(false);
  let detail = $state(null);
  let error = $state('');
  let notice = $state('');
  let compose = $state(null);
  let composeWindow = $state.raw(null);
  let composeOpening = false;
  let showCc = $state(false);
  let showBcc = $state(false);
  let searchForm = $state(null);
  let searchWindow = $state.raw(null);
  let draftQuery = $state(null);
  let beforePreviewOffset = 0;
  const previewingSearch = $derived(draftQuery !== null);
  let searchDeletion = $state(null);
  let sending = $state(false);
  let generation = 0;
  let detailGeneration = 0;
  let searchTimer;
  const title = $derived(previewingSearch ? 'Search preview' :
    name || ({ all: 'All mail', starred: 'Starred', sent: 'Sent', trash: 'Trash' }[view] ?? 'Mail'));
  const searchQuery = $derived(view === 'search' ? data.searches[name] || '' : query);
  const totalPages = $derived(Math.ceil(data.total_messages / data.page_size));
  const currentPage = $derived(Math.min(totalPages, Math.floor(offset / data.page_size) + 1));

  async function request(path, payload, signal) {
    const headers = { 'X-Mail-Token': token || '' };
    if (payload) headers['Content-Type'] = 'application/json';
    const response = await fetch('/api/' + path, { headers, signal, ...(payload && { method: 'POST', body: JSON.stringify(payload) }) });
    if (!response.ok) {
      const failure = await response.json().catch(() => ({}));
      throw new Error(failure.error || `Request failed (${response.status}).`);
    }
    return response;
  }

  async function api(path, payload) {
    return (await request(path, payload)).json();
  }

  async function load() {
    const version = ++generation;
    try {
      const params = new URLSearchParams(previewingSearch
        ? { view: 'all', q: draftQuery.trim() || '""', offset }
        : { view, name, q: query, offset });
      if (sortColumn) params.set('sort', sortColumn);
      if (order) params.set('order', order);
      const next = await api('data?' + params);
      if (version !== generation) return;
      if (!layoutLoaded) {
        sortColumn = next.ui.sort_column;
        order = next.ui.sort_order;
        listWidth = next.ui.mail_list_percent;
        listHeight = next.ui.mail_list_height_percent;
        mailLayout = next.ui.mail_layout;
        compactList = next.ui.compact_list;
        collapsedSections = next.ui.collapsed_sections;
        layoutLoaded = true;
      }
      data = next;
      syncClock = performance.now();
      syncDeadline = next.sync_in_seconds == null ? null : syncClock + next.sync_in_seconds * 1000;
      if (!next.gmail?.pending && !openingGoogle) googleSignInUrl = '';
      const lastOffset = Math.max(0, Math.ceil(data.total_messages / data.page_size) - 1) * data.page_size;
      if (offset > lastOffset) {
        offset = lastOffset;
        await load();
        return;
      }
      if (selected !== null) {
        if (!data.messages.some(message => message.id === selected)) clearSelection();
        else await loadDetail(selected);
      }
    } catch (problem) {
      if (version === generation) error = problem.message;
    }
  }

  function clearSelection() {
    detailGeneration++;
    selected = null;
    detail = null;
    previewOrdinal = null;
    showHeaders = false;
  }

  async function loadDetail(id) {
    const version = ++detailGeneration;
    try {
      const message = await api(`data?id=${id}`);
      if (selected === id && detailGeneration === version) detail = message;
    } catch (problem) {
      if (selected === id && detailGeneration === version) error = problem.message;
    }
  }

  onMount(() => {
    load();
    const timer = setInterval(load, 2500);
    const syncTimer = setInterval(() => { syncClock = performance.now(); }, 250);
    return () => { clearInterval(timer); clearInterval(syncTimer); clearTimeout(searchTimer); };
  });

  function go(type, label = '') {
    stopSearchPreview();
    clearTimeout(searchTimer);
    view = type;
    name = label;
    query = '';
    offset = 0;
    error = '';
    notice = '';
    clearSelection();
    load();
  }

  function search(event) {
    stopSearchPreview();
    query = event.currentTarget.value;
    if (view === 'search') {
      view = 'all';
      name = '';
    }
    offset = 0;
    clearSelection();
    clearTimeout(searchTimer);
    searchTimer = setTimeout(load, 180);
  }

  function page(delta) {
    offset = Math.max(0, offset + delta * data.page_size);
    clearSelection();
    load();
  }

  function savePreferences(preferences) {
    preferenceWrites = preferenceWrites.then(() => api('change', { action: 'save-ui', preferences })).catch(problem => {
      error = `Could not save view settings: ${problem.message}`;
    });
  }

  function toggleSection(section) {
    if (!layoutLoaded) return;
    collapsedSections = collapsedSections.includes(section)
      ? collapsedSections.filter(item => item !== section) : [...collapsedSections, section];
    savePreferences({ collapsed_sections: collapsedSections });
  }

  function sortBy(column) {
    if (!layoutLoaded) return;
    order = column === sortColumn ? (order === 'asc' ? 'desc' : 'asc')
      : (column === 'star' || column === 'date' ? 'desc' : 'asc');
    sortColumn = column;
    offset = 0;
    savePreferences({ sort_column: column, sort_order: order });
    load();
  }

  function toggleDensity() {
    if (!layoutLoaded) return;
    compactList = !compactList;
    savePreferences({ compact_list: compactList });
  }

  function toggleLayout() {
    if (drag || !layoutLoaded) return;
    mailLayout = stacked ? 'side_by_side' : 'stacked';
    savePreferences({ mail_layout: mailLayout });
  }

  function setListSize(size) {
    const percent = Math.min(75, Math.max(25, Math.round(size)));
    if (stacked) listHeight = percent;
    else listWidth = percent;
  }

  function saveListSize() {
    savePreferences({ [stacked ? 'mail_list_height_percent' : 'mail_list_percent']: listSize });
  }

  function resizeStart(event) {
    if (!layoutLoaded || event.button !== 0 || drag) return;
    drag = { pointer: event.pointerId, start: stacked ? event.clientY : event.clientX, size: listSize };
    event.currentTarget.setPointerCapture(event.pointerId);
  }

  function resizeMove(event) {
    if (drag?.pointer !== event.pointerId) return;
    const position = stacked ? event.clientY : event.clientX;
    const span = stacked ? panes.clientHeight : panes.clientWidth;
    if (span) setListSize(drag.size + 100 * (position - drag.start) / span);
  }

  function resizeEnd(event) {
    if (drag?.pointer !== event.pointerId) return;
    if (listSize !== drag.size) saveListSize();
    drag = null;
  }

  function resizeKey(event) {
    if (!layoutLoaded) return;
    const sizes = { [stacked ? 'ArrowUp' : 'ArrowLeft']: listSize - 2,
      [stacked ? 'ArrowDown' : 'ArrowRight']: listSize + 2, Home: 25, End: 75 };
    if (!Object.hasOwn(sizes, event.key)) return;
    event.preventDefault();
    setListSize(sizes[event.key]);
    saveListSize();
  }

  async function open(message) {
    if (selected === message.id && detail) return;
    selected = message.id;
    detail = null;
    previewOrdinal = null;
    showHeaders = false;
    if (!message.is_read && view !== 'trash') {
      await mutate('read', message.id, true);
    } else {
      await loadDetail(message.id);
    }
  }

  async function syncNow() {
    if (syncing) return;
    requestingSync = true;
    error = '';
    try {
      await api('change', { action: 'sync-now' });
      await load();
    } catch (problem) {
      error = problem.message;
    } finally {
      requestingSync = false;
    }
  }

  async function connectGmail() {
    openingGoogle = true;
    error = '';
    try {
      const result = await api('change', { action: 'connect-gmail' });
      googleSignInUrl = result.authorization_url;
      data.gmail = result.gmail;
      await load();
    } catch (problem) {
      error = problem.message;
    } finally {
      openingGoogle = false;
    }
  }

  async function mutate(action, id, value) {
    error = '';
    notice = '';
    try {
      const result = await api('change', { action, id, value });
      if (action === 'delete' || action === 'restore') clearSelection();
      if (result.auto_starred) notice = 'Message restored and starred so retention will keep it in every restored folder.';
      else if (action === 'restore') notice = 'Message restored.';
      else if (action === 'delete') notice = 'Message moved to Trash.';
      await load();
    } catch (problem) {
      error = problem.message;
    }
  }

  function changeLabel(label, checked) {
    const old = detail.labels;
    const labels = checked ? [...new Set([...old, label])] : old.filter(item => item !== label);
    mutate('labels', detail.id, labels);
  }

  function openSearch(edit = false) {
    if (searchForm) {
      searchWindow?.focus();
    } else {
      searchForm = { name: edit ? name : '', query: searchQuery, original: edit ? name : null, busy: false };
    }
    if (!previewingSearch) updateSearchPreview(searchForm.query);
  }

  function updateSearchPreview(value, debounce = false) {
    if (!previewingSearch) beforePreviewOffset = offset;
    draftQuery = value;
    offset = 0;
    clearSelection();
    clearTimeout(searchTimer);
    if (debounce) {
      generation++;
      searchTimer = setTimeout(load, 180);
    } else load();
  }

  function stopSearchPreview() {
    if (!previewingSearch) return false;
    clearTimeout(searchTimer);
    draftQuery = null;
    offset = beforePreviewOffset;
    clearSelection();
    return true;
  }

  function closeSearch() {
    searchForm = null;
    if (stopSearchPreview()) load();
  }

  async function saveSearch(event) {
    event.preventDefault();
    if (searchForm.busy) return;
    searchForm.busy = true;
    try {
      const target = searchForm.name.trim();
      const result = await api('change', { action: 'save-search', name: target, query: searchForm.query,
        original_name: searchForm.original });
      data.searches = result.searches;
      searchForm = null;
      go('search', target);
    } catch (problem) {
      searchForm.error = problem.message;
      searchForm.busy = false;
    }
  }

  function confirmRemoveSearch(target) {
    if (searchForm?.busy) return;
    searchDeletion = { name: target, error: '', busy: false };
  }

  async function removeSearch() {
    if (searchDeletion.busy) return;
    searchDeletion.busy = true;
    try {
      const result = await api('change', { action: 'save-search', name: searchDeletion.name, query: null });
      data.searches = result.searches;
      if (searchForm?.original === searchDeletion.name) searchForm = null;
      searchDeletion = null;
      go('all');
      notice = 'Search folder deleted. No messages were deleted.';
    } catch (problem) {
      searchDeletion.error = problem.message;
      searchDeletion.busy = false;
    }
  }

  function labelColor(label) {
    return Object.hasOwn(data.label_colors, label) ? data.label_colors[label] : 'var(--accent)';
  }

  async function beginCompose(mode = 'new') {
    if (compose) {
      composeWindow?.focus();
      return;
    }
    if (composeOpening) return;
    composeOpening = true;
    try {
      const original = mode === 'new' ? null : detail.id;
      const defaults = original ? await api(`data?id=${original}&mode=${mode}`) : { to: '', cc: '', subject: '', body: '' };
      showCc = !!defaults.cc;
      showBcc = false;
      compose = { ...defaults, original, mode, bcc: '', files: [], error: '' };
    } catch (problem) {
      error = problem.message;
    } finally {
      composeOpening = false;
    }
  }

  function readFile(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve({ name: file.name, mime: file.type, data: reader.result.split(',', 2)[1] });
      reader.onerror = () => reject(new Error(`Could not read ${file.name}.`));
      reader.readAsDataURL(file);
    });
  }

  async function send(event) {
    event.preventDefault();
    if (sending) return;
    sending = true;
    compose.error = '';
    try {
      if (compose.files.reduce((total, file) => total + file.size, 0) > 24 * 1024 * 1024) {
        throw new Error('Attachments exceed the 24 MiB total limit.');
      }
      const { files, error: previousError, ...fields } = compose;
      // Keep hidden addresses in the editor, but never send to recipients the user cannot see.
      if (!showCc) fields.cc = '';
      if (!showBcc) fields.bcc = '';
      const attachments = await Promise.all(files.map(readFile));
      const result = await api('change', { ...fields, attachments, action: 'send' });
      compose = null;
      notice = result.warning || 'Message sent.';
      await load();
    } catch (problem) {
      compose.error = problem.message;
    } finally {
      sending = false;
    }
  }

  async function download(attachment) {
    error = '';
    try {
      const { id } = detail;
      if (desktop) {
        const result = await api('change', { action: 'save-attachment', id, ordinal: attachment.ordinal });
        if (result.saved) notice = 'Attachment saved.';
        return;
      }
      const response = await request(`attachment?id=${id}&ordinal=${attachment.ordinal}`);
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement('a');
      link.href = url;
      link.download = attachment.name;
      document.body.append(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 30000);
    } catch (problem) {
      error = problem.message;
    }
  }

  function date(value) {
    return value == null ? '' : new Date(value * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });
  }
</script>

{#snippet sectionHeading(section, title)}
  <h2 class="sidebar-heading">
    <button type="button" class="section-toggle" aria-controls={`sidebar-${section}`}
      aria-expanded={!collapsedSections.includes(section)} onclick={() => toggleSection(section)}>
      <span>{title}</span><span aria-hidden="true">{collapsedSections.includes(section) ? '▸' : '▾'}</span>
    </button>
  </h2>
{/snippet}

<div class="mailbox" class:modal-open={Boolean(searchDeletion || showStorageStats)}>
  <aside class="sidebar">
    <div class="brand"><span>M</span> Mailbox</div>
    <button class="primary compose-button" onclick={() => beginCompose()}>✎ Compose</button>
    <div class="search-box">
      <input aria-label="Search mail" placeholder="Search mail" title='Use AND, OR, NOT and parentheses. Unquoted terms match word starts; use quotes for exact words or phrases.' value={searchQuery} oninput={search} />
      <button class="quiet" title="Save search folder" aria-label="Save search folder" onclick={() => openSearch()}>＋</button>
    </div>
    {#snippet unreadBadge(count)}
      {#if count > 0}
        <span class="unread-count" aria-label={`${count} unread`} title={`${count} unread`}>{count.toLocaleString()}</span>
      {/if}
    {/snippet}
    <nav aria-label="Mailbox views">
      <h2>Mailbox</h2>
      <button class:active={view === 'all'} onclick={() => go('all')}>
        ▤ <span>All mail</span>{@render unreadBadge(data.unread.all)}
      </button>
      <button class:active={view === 'starred'} onclick={() => go('starred')}>☆ <span>Starred</span></button>
      <button class:active={view === 'sent'} onclick={() => go('sent')}>➤ <span>Sent</span></button>
      <button class:active={view === 'trash'} onclick={() => go('trash')}>♲ <span>Trash</span></button>
      {@render sectionHeading('folders', 'Folders')}
      <div id="sidebar-folders" hidden={collapsedSections.includes('folders')}>
        {#each data.folders as folder (folder)}
          <button class:active={view === 'folder' && name === folder} onclick={() => go('folder', folder)}>
            ▱ <span>{folder}</span>{@render unreadBadge(data.unread.folders[folder])}
          </button>
        {/each}
      </div>
      {@render sectionHeading('labels', 'Labels')}
      <div id="sidebar-labels" hidden={collapsedSections.includes('labels')}>
        {#each data.labels as label (label)}
          <button class:active={view === 'label' && name === label} onclick={() => go('label', label)}><i class="dot" style:background={labelColor(label)} aria-hidden="true"></i> <span>{label}</span></button>
        {/each}
      </div>
      {@render sectionHeading('search_folders', 'Search folders')}
      <div id="sidebar-search_folders" hidden={collapsedSections.includes('search_folders')}>
        {#each Object.keys(data.searches) as folder (folder)}
          <button class:active={view === 'search' && name === folder} onclick={() => go('search', folder)}>⌕ <span>{folder}</span></button>
        {/each}
        <button onclick={() => openSearch()}>＋ <span>New search folder</span></button>
      </div>
    </nav>
    {#if data.gmail && (!data.gmail.connected || data.gmail.pending || data.gmail.error || data.sync_error)}
      <div class="gmail-connect">
        <button class="reader-button featured" onclick={connectGmail} disabled={openingGoogle}>
          <ReaderIcon name="mail" />{data.gmail.pending ? 'Restart Google sign-in' : data.gmail.connected ? 'Reconnect Gmail' : 'Connect Gmail'}
        </button>
        {#if data.gmail.pending || data.gmail.error}
          <small role="status">{data.gmail.error || 'Finish signing in in your browser.'}</small>
        {/if}
        {#if data.gmail.pending && googleSignInUrl}
          <label class="gmail-sign-in-link">
            <small>{desktop ? 'Browser didn’t open? Copy this link into your browser.' : 'Copy this sign-in link into your browser.'}</small>
            <input readonly value={googleSignInUrl} onfocus={(event) => event.currentTarget.select()}
              onclick={(event) => event.currentTarget.select()} />
          </label>
        {/if}
      </div>
    {/if}
    <div class="sync-state">
      <div class="sidebar-tools" role="group" aria-label="Mailbox tools">
        <button class="reader-button icon-button storage-button" aria-label="Storage statistics" title="Storage statistics"
          onclick={() => { showStorageStats = true; }}><ReaderIcon name="storage" /></button>
        <button class="reader-button icon-button sync-now" aria-label="Sync now" title={syncing ? 'Syncing…' : 'Sync now'}
          disabled={syncing || data.gmail?.connected === false} onclick={syncNow}><ReaderIcon name="sync" /></button>
      </div>
      <div class="sync-status-row">
        <small role="status" title={data.sync_error || ''}>
          {syncing ? 'Checking for new mail…' : data.sync_error || (data.synced_at ? 'Synced ' + date(data.synced_at) : 'Waiting for sync…')}
        </small>
        {#if showSyncGauge}
          <span class="sync-countdown" role="img" aria-label={syncTooltip} title={syncTooltip}>
            <svg viewBox="0 0 20 20" aria-hidden="true">
              <circle class="sync-gauge-track" cx="10" cy="10" r="8" />
              <circle class="sync-gauge-progress" cx="10" cy="10" r="8" transform="rotate(-90 10 10)"
                stroke-dasharray={syncCircumference} stroke-dashoffset={syncCircumference * (1 - syncFraction)} />
            </svg>
          </span>
        {/if}
      </div>
    </div>
  </aside>
  <main>
    <header class="view-title">
      <h1 title={title}>{title}</h1>
      {#if view === 'search' && !previewingSearch}
        <div class="search-folder-actions" role="group" aria-label="Search folder actions">
          <button class="reader-button featured search-folder-edit" aria-label="Edit or rename search folder"
            title="Edit or rename search folder" onclick={() => openSearch(true)}><ReaderIcon name="edit" />Edit</button>
          <button class="reader-button destructive search-folder-delete" aria-label="Delete search folder"
            title="Delete search folder" onclick={() => confirmRemoveSearch(name)}><ReaderIcon name="trash" />Delete</button>
        </div>
      {/if}
      <div class="view-tools">
        {#if totalPages}
          <nav class="pages" aria-label="Message pagination">
            <button class="page-button" aria-label="Previous page" disabled={!offset} onclick={() => page(-1)}>
              <span class="page-arrow" aria-hidden="true">‹</span><span class="page-label">Previous</span>
            </button>
            <span class="page-number" aria-live="polite" aria-atomic="true">
              Page <strong>{currentPage}</strong> of <strong>{totalPages}</strong>
            </span>
            <button class="page-button" aria-label="Next page" disabled={!data.has_more} onclick={() => page(1)}>
              <span class="page-label">Next</span><span class="page-arrow" aria-hidden="true">›</span>
            </button>
          </nav>
        {/if}
        <button class="reader-button icon-button density-toggle" class:featured={compactList} aria-pressed={compactList}
          aria-label="Compact message list" title={compactList ? 'Switch to standard row spacing' : 'Switch to compact row spacing'}
          onclick={toggleDensity}><ReaderIcon name="density" /></button>
        <button class="reader-button icon-button layout-toggle" class:featured={stacked} aria-pressed={stacked}
          aria-label="Stacked layout" title={stacked ? 'Switch to side-by-side layout' : 'Switch to stacked layout'}
          onclick={toggleLayout}><ReaderIcon name={stacked ? 'side-by-side' : 'stacked'} /></button>
      </div>
    </header>
    {#if error}<p class="banner error" role="alert">{error} <button class="quiet" onclick={() => { error = ''; }}>Dismiss</button></p>{/if}
    {#if notice}<p class="banner" role="status">{notice} <button class="quiet" onclick={() => { notice = ''; }}>Dismiss</button></p>{/if}
    <div class="panes" class:stacked bind:this={panes} style:--mail-list-width={`${listWidth}%`} style:--mail-list-height={`${listHeight}%`}>
      <section class="list" class:compact={compactList} id="message-list" aria-label="Message list">
        <table>
          <thead><tr>
            {#each columns as [column, label] (column)}
              <th scope="col" aria-sort={sortColumn === column ? (order === 'asc' ? 'ascending' : 'descending') : undefined}>
                <button class="quiet column-sort" data-sort={column} title={sortColumn === column ? 'Reverse sort order' : `Sort by ${label}`}
                  onclick={() => sortBy(column)}>{label}{#if sortColumn === column} <span aria-hidden="true">{order === 'asc' ? '↑' : '↓'}</span>{/if}</button>
              </th>
            {/each}
          </tr></thead>
          <tbody>
            {#each data.messages as message (message.id)}
              <!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_noninteractive_element_interactions (the subject button provides keyboard access; preserve table semantics) -->
              <tr class:unread={!message.is_read} class:chosen={selected === message.id} onclick={() => open(message)}>
                <td><button class="star" class:gold={message.starred} disabled={view === 'trash'} aria-label={message.starred ? 'Remove star' : 'Star message'} aria-pressed={!!message.starred} onclick={(event) => { event.stopPropagation(); mutate('star', message.id, !message.starred); }}>{message.starred ? '★' : '☆'}</button></td>
                <td><button class="subject" title={message.subject}>{message.subject || '(No subject)'}</button>
                  {#each message.labels as label (label)}
                    <span class="label-chip" style:--label-color={labelColor(label)} title={label}>{label}</span>
                  {/each}
                </td>
                <td class="ellipsize" title={message.sender}>{message.sender}</td>
                <td class="date">{date(message.date)}</td>
              </tr>
            {/each}
          </tbody>
        </table>
        {#if !data.messages.length}
          <div class="empty">{previewingSearch && !draftQuery.trim() ? 'Type a query to preview matching messages.'
            : previewingSearch || searchQuery ? 'No matching messages.' : 'No messages here yet.'}</div>
        {/if}
      </section>
      <!-- svelte-ignore a11y_no_noninteractive_tabindex, a11y_no_noninteractive_element_interactions (a focusable separator follows the ARIA window splitter pattern) -->
      <div class="pane-divider" role="separator" tabindex="0" aria-label="Resize mail list and reader"
        aria-orientation={stacked ? 'horizontal' : 'vertical'} aria-controls="message-list"
        aria-valuemin="25" aria-valuemax="75" aria-valuenow={listSize}
        onpointerdown={resizeStart} onpointermove={resizeMove} onpointerup={resizeEnd}
        onpointercancel={resizeEnd} onlostpointercapture={resizeEnd} onkeydown={resizeKey}></div>
      {#if detail}
        <section class="reader" aria-label="Message reader">
          <div class="actions" role="group" aria-label="Message actions">
            <button class="reader-button back-to-list" onclick={clearSelection}><ReaderIcon name="back" />Back to list</button>
            {#if detail.trashed_at !== null}
              <button class="reader-button featured" onclick={() => mutate('restore', detail.id)}><ReaderIcon name="restore" />Restore</button>
            {:else}
              <button class="reader-button featured" onclick={() => beginCompose('reply')}><ReaderIcon name="reply" />Reply</button>
              <button class="reader-button" onclick={() => beginCompose('reply-all')}><ReaderIcon name="reply-all" />Reply all</button>
              <button class="reader-button" onclick={() => beginCompose('forward')}><ReaderIcon name="forward" />Forward</button>
              <button class="reader-button" onclick={() => mutate('read', detail.id, !detail.is_read)}><ReaderIcon name="mail" />Mark {detail.is_read ? 'unread' : 'read'}</button>
            {/if}
            <button class="reader-button headers-toggle" aria-expanded={showHeaders} onclick={() => { showHeaders = !showHeaders; }}>
              <ReaderIcon name="headers" />{showHeaders ? 'Hide headers' : 'Show headers'}
            </button>
            {#if detail.trashed_at === null}
              <button class="reader-button delete-message" onclick={() => mutate('delete', detail.id)}><ReaderIcon name="trash" />Delete</button>
            {/if}
          </div>
          <div class="message-title">
            {#key detail.id}<MessageAuthentication messageId={detail.id} {request} />{/key}
            <h2>{detail.subject || '(No subject)'}</h2>
          </div>
          <div class="message-meta"><b>From:</b> {detail.sender}<br /><b>To:</b> {detail.recipients}<br />{date(detail.date)}</div>
          {#if showHeaders}
            {#key detail.id}<MessageHeaders messageId={detail.id} {request} />{/key}
          {/if}
          {#if data.labels.length && detail.trashed_at === null}
            <div class="label-controls">
              {#each data.labels as label (label)}
                <label style:--label-color={labelColor(label)}><input type="checkbox" checked={detail.labels.includes(label)} onchange={(event) => changeLabel(label, event.currentTarget.checked)} /> {label}</label>
              {/each}
            </div>
          {/if}
          {#if detail.html}
            <!-- Only server-sanitized markup: a fixed tag allowlist without attributes. -->
            <div class="email-html">{@html detail.html}</div>
          {:else}
            <div class="email-plain">{detail.body}</div>
          {/if}
          {#if detail.attachments.length}
            <section class="attachments" aria-labelledby="attachments-heading">
              <h3 id="attachments-heading"><ReaderIcon name="clip" />Attachments <span class="attachment-count">{detail.attachments.length}</span></h3>
              <ul class="attachment-list">
                {#each detail.attachments as attachment (attachment.ordinal)}
                  {@const expanded = previewOrdinal === attachment.ordinal}
                  <li class="attachment-card" class:expanded>
                    <div class="attachment">
                      <span class="attachment-icon"><ReaderIcon name="file" /></span>
                      <div class="attachment-info">
                        <strong>{attachment.name}</strong>
                        {#if attachment.ocr_state === 'pending'}<small>Indexing…</small>{/if}
                        {#if attachment.ocr_state === 'failed'}<small class="attachment-warning">Text extraction incomplete</small>{/if}
                      </div>
                      <div class="attachment-actions">
                        <button class="reader-button" aria-label={`Download ${attachment.name}`} onclick={() => download(attachment)}>
                          <ReaderIcon name="download" />Download
                        </button>
                        {#if attachment.preview}
                          <button class="reader-button" aria-label={`${expanded ? 'Hide preview of' : 'Preview'} ${attachment.name}`} aria-expanded={expanded}
                            onclick={() => { previewOrdinal = expanded ? null : attachment.ordinal; }}>
                            <ReaderIcon name="preview" />{expanded ? 'Hide preview' : 'Preview'}
                          </button>
                        {/if}
                      </div>
                    </div>
                    {#if expanded}
                      {#key detail.id}
                        <AttachmentPreview {attachment} messageId={detail.id} {request} close={() => { previewOrdinal = null; }} />
                      {/key}
                    {/if}
                  </li>
                {/each}
              </ul>
            </section>
          {/if}
        </section>
      {:else}
        <section class="reader empty-reader"><span>✉</span>Select a message to read it.</section>
      {/if}
    </div>
  </main>
</div>

{#if compose}
  <FloatingWindow variant="compose" bind:this={composeWindow} busy={sending} close={() => { compose = null; }}
    title={compose.mode === 'new' ? 'New message' : ({ reply: 'Reply', 'reply-all': 'Reply all', forward: 'Forward' }[compose.mode])}>
    <form onsubmit={send}>
      {#if compose.error}<p class="banner error" role="alert">{compose.error}</p>{/if}
      <div class="compose-to-row">
        <label>To<input bind:value={compose.to} placeholder="name@example.org" /></label>
        <div class="compose-address-tools" role="group" aria-label="Optional recipient fields">
          <button class="quiet" type="button" aria-expanded={showCc} onclick={() => { showCc = !showCc; }}>Cc</button>
          <button class="quiet" type="button" aria-expanded={showBcc} onclick={() => { showBcc = !showBcc; }}>Bcc</button>
        </div>
      </div>
      {#if showCc}<label>Cc<input bind:value={compose.cc} /></label>{/if}
      {#if showBcc}<label>Bcc<input bind:value={compose.bcc} /></label>{/if}
      <label>Subject<input bind:value={compose.subject} /></label>
      <label class="editor-grow">Message<textarea rows="9" bind:value={compose.body}></textarea></label>
      <label>Attachments<input type="file" multiple onchange={(event) => { compose.files = [...event.currentTarget.files]; }} /></label>
      {#if compose.mode === 'forward'}<small>Original attachments are included.</small>{/if}
      <footer><button class="primary editor-primary" type="submit" disabled={sending}><ReaderIcon name="send" />{sending ? 'Sending…' : 'Send'}</button></footer>
    </form>
  </FloatingWindow>
{/if}

{#if showStorageStats}
  <StorageStats {request} close={() => { showStorageStats = false; }} />
{/if}

{#if searchForm}
  <FloatingWindow variant="search" bind:this={searchWindow} busy={searchForm.busy} close={closeSearch}
    title={searchForm.original !== null ? 'Edit search folder' : 'New search folder'}>
    <form onsubmit={saveSearch}>
      {#if searchForm.error}<p class="banner error" role="alert">{searchForm.error}</p>{/if}
      <label>Name<input required maxlength="100" disabled={searchForm.busy} bind:value={searchForm.name} /></label>
      <label class="editor-grow">Query<textarea required rows="3" maxlength="2000" disabled={searchForm.busy}
        placeholder="from:alice subject:vacation" bind:value={searchForm.query}
        oninput={(event) => updateSearchPreview(event.currentTarget.value, true)}></textarea></label>
      <footer>
        {#if searchForm.original !== null}<button class="reader-button destructive" type="button" disabled={searchForm.busy} onclick={() => confirmRemoveSearch(searchForm.original)}><ReaderIcon name="trash" />Delete search folder</button>{/if}
        <button class="primary editor-primary" type="submit" disabled={searchForm.busy}><ReaderIcon name="check" />Save</button>
      </footer>
    </form>
  </FloatingWindow>
{/if}

{#if searchDeletion}
  <div class="overlay">
    <div class="modal small editor-dialog" role="dialog" aria-modal="true" aria-label="Delete search folder">
      <header><h2>Delete search folder?</h2></header>
      {#if searchDeletion.error}<p class="banner error" role="alert">{searchDeletion.error}</p>{/if}
      <p>Remove <strong>{searchDeletion.name}</strong> from saved searches? No messages will be deleted.</p>
      <footer>
        <button class="reader-button" disabled={searchDeletion.busy} onclick={() => { searchDeletion = null; }}>Cancel</button>
        <button class="primary editor-primary destructive" disabled={searchDeletion.busy} onclick={removeSearch}><ReaderIcon name="trash" />Delete search folder</button>
      </footer>
    </div>
  </div>
{/if}
