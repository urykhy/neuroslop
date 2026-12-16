<script>
  import { onMount, tick } from 'svelte';
  import { SvelteSet } from 'svelte/reactivity';
  import { ArrowRight, Bell, CalendarDays, CalendarRange, Check, CircleCheck, EllipsisVertical, Filter, Inbox, Layers3, Menu, Mic, Plus, RefreshCw, RotateCcw, Search, Square, Trash2, X } from 'lucide-svelte';
  import { appendDictation, appendNotesDictation, appendStep, changes, checklist, dayKey, facetIndex, facetToken, formatDay, hasNewSteps, moveDestinations, priorities, priorityBand, priorityLabel, priorityValue, setStep, stepStates, taskParts, titleParts, visibleTasks } from './model.js';
  import { native, store } from './store.js';
  import { voice } from './voice.js';
  import { reminderPresets, reminders } from './reminders.js';
  import Calendar from './Calendar.svelte';
  import TitleInput from './TitleInput.svelte';
  import Picker from './Picker.svelte';

  const listOptions = lists => lists.map(list => ({ value: list.id, label: list.name, color: list.color }));

  let lists = $state([]), tasks = $state([]), providers = $state([]);
  let provider = $state(''), connected = $state(false), loading = $state(true);
  let view = $state('all'), search = $state(''), quick = $state('');
  let today = $state(dayKey()), menu = $state(false), editing = $state(null), draft = $state(null);
  let calendarDay = $state(dayKey()), filter = $state(''), stepText = $state('');
  let busy = $state(false), error = $state(''), editorError = $state('');
  let tagReadFailed = $state(false);
  let listening = $state(''), stoppingVoice = $state(false), voiceError = $state('');
  let quickDictated = $state(false);
  let actionTask = $state(null), actionMode = $state('menu'), actionError = $state('');
  let reminder = $state(null), reminderNotice = $state('');
  let pendingReminders = $state(new SvelteSet()), reminderGeneration = 0;
  let timeout, timer, observer, mounted, generation = 0;
  let editorProvider, actionProvider, press, detailsBackdropPressed = false, actionBackdropPressed = false, blockEditUntil = 0;
  let dialog = $state(), actionDialog = $state(), searchInput = $state();

  const views = [
    { id: 'all', name: 'All tasks', icon: Layers3 },
    { id: 'today', name: 'Today', icon: CalendarDays },
    { id: 'calendar', name: 'Calendar', icon: CalendarRange },
    { id: 'complete', name: 'Completed', icon: CircleCheck },
  ];
  const writableLists = $derived(lists.filter(l => l.writable));
  const currentList = $derived(lists.find(l => l.id === view));
  const targetList = $derived(currentList ? (currentList.writable ? currentList.id : '') : writableLists[0]?.id ?? '');
  const title = $derived(views.find(v => v.id === view)?.name ?? currentList?.name ?? 'All tasks');
  const facets = $derived(facetIndex(tasks));
  const activeFacet = $derived(facets.find(f => f.key === filter));
  const scoped = $derived(activeFacet ? tasks.filter(t => taskParts(t).facets.some(f => f.key === activeFacet.key)) : tasks);
  const calendarTasks = $derived(visibleTasks(scoped, 'all', search, today));
  const visible = $derived(view === 'calendar' ? calendarTasks.filter(t => t.due === calendarDay) : visibleTasks(scoped, view, search, today));
  const pending = $derived(visible.filter(t => !t.completed));
  const done = $derived(visible.filter(t => t.completed));
  const steps = $derived(draft ? checklist(draft.notes) : []);
  const actionList = $derived(lists.find(l => l.id === actionTask?.listId));
  const editorLists = $derived(!editing ? [] : !editing.id ? writableLists : editing.moveLocked ? [] : moveDestinations(lists, editing.listId));
  const canAct = $derived(!!actionList?.writable && !actionTask?.moveLocked);
  const canComplete = $derived(!!actionList?.writable && !actionTask?.completionLocked);
  const canRemind = $derived(native && !!actionList && actionTask && !actionTask.completed);
  const reminderTime = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' });

  function count(id) {
    return tasks.filter(t => id === 'complete' ? t.completed : !t.completed &&
      (id === 'all' || (id === 'today' ? t.due && t.due <= today : t.listId === id))).length;
  }

  async function loadPendingReminders() {
    if (!native || !provider || !connected) return;
    const source = provider, request = ++reminderGeneration;
    try {
      const { ids } = await reminders.pending(source);
      if (request === reminderGeneration && provider === source && connected) pendingReminders = new SvelteSet(ids);
    } catch { /* Task lists remain usable if reminder status is unavailable. */ }
  }

  function resetPendingReminders() {
    ++reminderGeneration;
    pendingReminders.clear();
  }

  async function load() {
    if (native && (!provider || !connected)) return;
    const request = ++generation;
    void loadPendingReminders();
    try {
      const data = await store.load(provider);
      if (request !== generation) return;
      lists = data.lists;
      tasks = data.tasks;
      tagReadFailed = !!data.tagReadFailed;
      if (!views.some(v => v.id === view) && !lists.some(l => l.id === view)) view = 'all';
    } catch (e) {
      if (request !== generation) return;
      error = e.message;
    } finally {
      if (request === generation) loading = false;
    }
  }

  async function discover() {
    if (!native) return load();
    try {
      providers = await store.providers();
      if (!providers.some(p => p.id === provider)) {
        const next = providers.find(p => p.id === localStorage.getItem('stillday-provider'))?.id ?? providers[0]?.id ?? '';
        if (next !== provider) { ++generation; resetPendingReminders(); lists = []; tasks = []; view = 'all'; filter = ''; }
        provider = next;
      }
      const ready = !!providers.find(p => p.id === provider)?.granted;
      if (!ready) {
        ++generation;
        resetPendingReminders();
        lists = []; tasks = []; tagReadFailed = false;
      }
      connected = ready;
      if (connected) await load();
    } catch (e) { error = e.message; }
    finally { loading = false; }
  }

  async function selectProvider(id) {
    ++generation;
    resetPendingReminders();
    lists = []; tasks = []; view = 'all'; error = ''; filter = ''; tagReadFailed = false;
    connected = false;
    provider = id;
    localStorage.setItem('stillday-provider', id);
    await discover();
  }

  async function connect() {
    if (!provider || busy) return;
    busy = true;
    error = '';
    try {
      const result = await store.connect(provider);
      if (!result.granted) error = 'Allow task access in Android settings, then try again.';
      await discover();
    } catch (e) { error = e.message; }
    finally { busy = false; }
  }

  function foreground() {
    if (document.visibilityState === 'visible') {
      today = dayKey(); discover();
      if (actionMode === 'remind') void loadReminder();
    }
  }

  onMount(() => {
    mounted = true;
    discover();
    store.observe(() => {
      clearTimeout(timeout);
      timeout = setTimeout(load, 150);
    }).then(o => mounted ? observer = o : o.remove()).catch(e => { error = e.message; });
    document.addEventListener('visibilitychange', foreground);
    timer = setInterval(() => {
      today = dayKey();
      if (document.visibilityState === 'visible') void loadPendingReminders();
    }, 60_000);
    return () => {
      mounted = false;
      ++reminderGeneration;
      clearTimeout(timeout); clearInterval(timer);
      clearPress();
      if (listening) void voice.cancel().catch(() => {});
      observer?.remove();
      document.removeEventListener('visibilitychange', foreground);
    };
  });

  function navigate(id) {
    if (listening) void cancelVoice();
    view = id; search = ''; menu = false; voiceError = '';
  }
  function toggleFacet(key) { filter = filter === key ? '' : key; menu = false; }

  function reportVoiceError(target, message) {
    if (target === 'notes') editorError = message;
    else voiceError = message;
  }

  function setQuick(value) {
    quick = value;
    if (!value.trim()) quickDictated = false;
  }

  async function dictate(target) {
    if (!native || busy || listening || stoppingVoice) return;
    reportVoiceError(target, '');
    const originalDraft = draft;
    listening = target;
    try {
      const { text, cancelled } = await voice.listen();
      if (!mounted || cancelled || stoppingVoice) return;
      if (target === 'title') {
        const next = appendDictation(quick, text);
        if (next !== quick) {
          quick = next;
          quickDictated = true;
        }
      } else if (draft && draft === originalDraft && dialog?.open) draft.notes = appendNotesDictation(draft.notes, text);
    } catch (e) {
      if (mounted && !stoppingVoice) reportVoiceError(target, e.message);
    } finally { listening = ''; }
  }

  async function cancelVoice() {
    if (!listening || stoppingVoice) return;
    const target = listening;
    stoppingVoice = true;
    try { await voice.cancel(); }
    catch (e) { if (mounted) reportVoiceError(target, e.message); }
    finally { stoppingVoice = false; }
  }

  async function add(event) {
    event.preventDefault();
    let text = quick.trim().replace(/\s*[\r\n]+\s*/gu, ' ');
    if (!text || !targetList || busy || listening) return;
    const creatingUnder = activeFacet;
    if (creatingUnder && !quickDictated && !creatingUnder.synced && !titleParts(text).facets.some(f => f.key === creatingUnder.key)) {
      text += ` ${facetToken(creatingUnder)}`;
    }
    if (text.length > 500) { error = 'Enter a task title of up to 500 characters, including its projects and tags.'; return; }
    error = '';
    await edit({ title: text, listId: targetList, notes: '', due: view === 'calendar' ? calendarDay : view === 'today' ? today : '', priority: 0 });
  }

  async function changeCompletion() {
    if (!actionTask || !canComplete || busy) return;
    const task = actionTask;
    actionError = ''; busy = true;
    try {
      if (provider !== actionProvider) throw new Error('The task provider changed. Close this menu and try again.');
      await store.update(provider, task.id, { completed: !task.completed });
      actionDialog.close();
      await load();
    } catch (e) { actionError = e.message; }
    finally { busy = false; }
  }

  async function edit(task) {
    if (busy || actionTask || Date.now() < blockEditUntil) return;
    editorProvider = provider;
    editing = { ...task };
    draft = { title: task.title, notes: task.notes, due: task.due, priority: task.priority, listId: task.listId };
    editorError = '';
    stepText = '';
    detailsBackdropPressed = false;
    await tick();
    dialog.showModal();
  }

  function closeEditor() {
    if (listening === 'notes') void cancelVoice();
    dialog?.close();
  }

  function resetEditor() {
    if (listening === 'notes') void cancelVoice();
    editing = null;
    draft = null;
  }

  function clearPress() {
    clearTimeout(press?.timer);
    press = null;
  }

  function rowPress(event, task) {
    if (!event.isPrimary || !['touch', 'pen'].includes(event.pointerType) || event.button !== 0 || busy ||
        event.target.closest('button:not(.task-title)')) return;
    clearPress();
    press = {
      id: event.pointerId, x: event.clientX, y: event.clientY,
      timer: setTimeout(() => {
        blockEditUntil = Date.now() + 700;
        openActions(task);
      }, 500),
    };
  }

  function movePress(event) {
    if (press?.id === event.pointerId && Math.hypot(event.clientX - press.x, event.clientY - press.y) > 10) clearPress();
  }

  function endPress(event) { if (press?.id === event.pointerId) clearPress(); }

  function rowContext(event, task) {
    if (event.target.closest('button:not(.task-title)')) return;
    event.preventDefault();
    clearPress();
    openActions(task);
  }

  async function openActions(task) {
    if (busy || editing || actionTask) return;
    actionTask = { ...task };
    actionProvider = provider;
    actionBackdropPressed = false;
    actionMode = 'menu'; actionError = '';
    reminder = null;
    await tick();
    actionDialog.showModal();
  }

  function isBackdrop(event, modal) {
    if (event.target !== modal) return false;
    const { left, right, top, bottom } = modal.getBoundingClientRect();
    return event.clientX < left || event.clientX >= right || event.clientY < top || event.clientY >= bottom;
  }

  function dismissDetailsBackdrop(event) {
    const dismiss = detailsBackdropPressed && isBackdrop(event, dialog);
    detailsBackdropPressed = false;
    if (dismiss && !busy) closeEditor();
  }

  function dismissActionBackdrop(event) {
    const dismiss = actionBackdropPressed && isBackdrop(event, actionDialog);
    actionBackdropPressed = false;
    if (dismiss && !busy) actionDialog.close();
  }

  function showAction(mode) {
    actionError = '';
    actionMode = mode;
    if (mode === 'remind') void loadReminder();
  }

  async function loadReminder() {
    if (!canRemind || provider !== actionProvider) return;
    const task = actionTask;
    try {
      const current = await reminders.status(actionProvider, task.id);
      if (task === actionTask && actionMode === 'remind' && !busy) reminder = current;
    } catch (e) {
      if (task === actionTask && actionMode === 'remind' && !busy) actionError = e.message;
    }
  }

  async function setReminder(preset) {
    if (busy || !canRemind) return;
    const { id } = actionTask;
    actionError = ''; reminderNotice = ''; busy = true;
    try {
      if (provider !== actionProvider) throw new Error('The task provider changed. Close this menu and try again.');
      if (preset) {
        const result = await reminders.schedule(actionProvider, id, preset.minutes);
        reminderNotice = result.exact ? `Reminder set for ${preset.label} from now.` : `Reminder set for about ${preset.label} from now.`;
      } else {
        await reminders.cancel(actionProvider, id);
        reminderNotice = 'Reminder removed.';
      }
      if (provider === actionProvider && connected) {
        if (preset) pendingReminders.add(id);
        else pendingReminders.delete(id);
        void loadPendingReminders();
      }
      actionDialog.close();
    } catch (e) { actionError = e.message; }
    finally { busy = false; }
  }

  async function openExactSettings() {
    try { await reminders.exactSettings(); }
    catch (e) { actionError = e.message; }
  }

  async function confirmAction(event) {
    event.preventDefault();
    if (!actionTask || !canAct || busy || actionMode !== 'delete') return;
    const task = actionTask;
    actionError = ''; busy = true;
    try {
      if (provider !== actionProvider) throw new Error('The task provider changed. Close this menu and try again.');
      await store.remove(provider, task.id, task.listId);
      actionDialog.close();
      await load();
    } catch (e) { actionError = e.message; }
    finally { busy = false; }
  }

  function addStep() {
    if (!draft || editing?.completed || busy || !stepText.trim()) return;
    draft.notes = appendStep(draft.notes, stepText);
    stepText = '';
  }

  async function save(event) {
    event.preventDefault();
    if (!editing || busy || listening === 'notes' || !draft.title.trim() || (editing.id && !lists.some(l => l.id === editing.listId && l.writable))) return;
    if (editing.completed && hasNewSteps(editing.notes, draft.notes)) {
      editorError = 'Reopen this task before adding checklist steps.';
      return;
    }
    const { id, listId } = editing;
    const destination = draft.listId;
    if ((!id || destination !== listId) && !editorLists.some(list => list.id === destination)) {
      editorError = 'Choose an available task list.';
      return;
    }
    editorError = ''; busy = true;
    try {
      if (provider !== editorProvider) throw new Error('The task provider changed. Close this dialog and try again.');
      if (!id) {
        const title = draft.title.trim();
        await store.add(editorProvider, { ...draft, title });
        setQuick('');
        voiceError = '';
        if (activeFacet && !titleParts(title).facets.some(f => f.key === activeFacet.key)) filter = '';
        if (view === 'complete' || (currentList && currentList.id !== destination)) navigate(destination);
        else search = '';
      } else {
        const patch = changes(editing, { ...draft, title: draft.title === editing.title ? editing.title : draft.title.trim() });
        if (destination !== listId) patch.listId = destination;
        if (Object.keys(patch).length) await store.update(editorProvider, id, patch);
        if (destination !== listId && view === listId) navigate(destination);
      }
      closeEditor();
      await load();
    } catch (e) { editorError = e.message; }
    finally { busy = false; }
  }

  function shortcut(event) {
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k' && !editing && !actionTask) {
      event.preventDefault(); searchInput?.focus();
    }
  }
</script>

<svelte:window onkeydown={shortcut} onpointermove={movePress} onpointerup={endPress} onpointercancel={endPress} />

{#snippet row(task)}
  {@const list = lists.find(l => l.id === task.listId)}
  {@const parts = taskParts(task)}
  {@const taskSteps = checklist(task.notes)}
  {@const band = priorityBand(task.priority)}
  <li class:finished={task.completed} data-priority={band || undefined} onpointerdown={event => rowPress(event, task)} oncontextmenu={event => rowContext(event, task)}>
    <div class="task-content">
      <button class="task-title" onclick={() => edit(task)}>
        {#if band}<span class="priority-marker" title={`Priority ${priorityLabel(task.priority)}`} aria-hidden="true">({priorityLabel(task.priority)})</span><span class="sr-only">Priority {priorityLabel(task.priority)}: </span>{/if}
        <span>{parts.text || '(Untitled)'}</span>
        {#if !taskSteps.length && task.notes}<small>{task.notes}</small>{/if}
      </button>
      {#if parts.facets.length}<div class="facets">{#each parts.facets as facet (facet.key)}
        <button class="facet" class:project={facet.prefix === '+'} title={facet.synced ? 'Synced tag' : undefined} aria-pressed={activeFacet?.key === facet.key} onclick={() => toggleFacet(facet.key)}>{facet.prefix}{facet.name}</button>
      {/each}</div>{/if}
    </div>
    <div class="metadata">
      {#if !task.completed && pendingReminders.has(task.id)}
        <span class="reminder-indicator" title="Reminder scheduled"><Bell size={15} aria-hidden="true" /><span class="sr-only">Reminder scheduled</span></span>
      {/if}
      {#if task.due}<span class="due" class:late={!task.completed && task.due < today}><CalendarDays size={13} /> {task.due === today ? 'Today' : formatDay(task.due)}</span>{/if}
      {#if !currentList && list}<span class="tag"><i style:--dot={list.color}></i>{list.name}</span>{/if}
    </div>
    <button class="icon task-more" type="button" aria-label={`Actions for ${task.title || 'untitled task'}`} aria-haspopup="dialog" disabled={busy} onclick={() => openActions(task)}><EllipsisVertical size={18} /></button>
    {#if taskSteps.length}
      <progress class="task-progress" aria-label="Checklist progress" max={taskSteps.length} value={taskSteps.filter(step => step.state === 'x').length}></progress>
    {/if}
  </li>
{/snippet}

{#if menu}<button class="scrim" aria-label="Close navigation" onclick={() => menu = false}></button>{/if}
<div class="shell">
  <aside class:open={menu} aria-label="Navigation">
    <a class="brand" href="#all" onclick={(event) => { event.preventDefault(); navigate('all'); }}>
      <span class="brand-mark"><Check size={21} strokeWidth={3} /></span><span>Stillday<small>TASK MANAGER</small></span>
    </a>
    <nav>
      <p class="eyebrow">Workspace</p>
      {#each views as item (item.id)}
        <button class:active={view === item.id} aria-current={view === item.id ? 'page' : undefined} onclick={() => navigate(item.id)}>
          <item.icon size={17} /> <span>{item.name}</span>{#if item.id !== 'calendar'}<small>{count(item.id)}</small>{/if}
        </button>
      {/each}
      <details class="nav-group" open>
        <summary class="eyebrow">My lists</summary>
        {#each lists as list (list.id)}
          <button class:active={view === list.id} aria-current={view === list.id ? 'page' : undefined} onclick={() => navigate(list.id)}>
            <i class="list-dot" style:--dot={list.color}></i> <span>{list.name}</span><small>{count(list.id)}</small>
          </button>
        {:else}
          <p class="nav-empty">No lists yet</p>
        {/each}
      </details>
      {#each [{ prefix: '+', name: 'Projects' }, { prefix: '@', name: 'Tags' }] as group (group.prefix)}
        <details class="nav-group" open>
          <summary class="eyebrow">{group.name}</summary>
          {#each facets.filter(f => f.prefix === group.prefix) as facet (facet.key)}
            <button class:active={activeFacet?.key === facet.key} aria-pressed={activeFacet?.key === facet.key} onclick={() => toggleFacet(facet.key)}>
              <span class="nav-marker">{facet.prefix}</span><span>{facet.name}</span><small>{facet.count}</small>
            </button>
          {:else}
            <p class="nav-empty">Use {group.prefix}{group.prefix === '+' ? 'project' : 'tag'} in a title</p>
          {/each}
        </details>
      {/each}
    </nav>
    <div class="source"><i></i><div><strong>{native ? 'DAVx⁵' : 'Browser preview'}</strong><small>{native ? (connected ? 'Provider access granted' : 'Provider setup required') : 'Stored on this browser only'}</small></div></div>
  </aside>

  <main>
    <header class="top">
      <button class="icon mobile-menu" aria-label="Open navigation" onclick={() => menu = true}><Menu size={21} /></button>
      <span class="breadcrumb">Workspace <span>/</span> {title}</span>
      <label class="search"><Search size={16} /><input type="search" placeholder="Search tasks…" aria-label="Search tasks" bind:this={searchInput} bind:value={search} /><kbd>Ctrl K</kbd></label>
      {#if native}<button class="icon" aria-label="Reload local task lists" title="Reload local task lists" onclick={() => { error = ''; discover(); }}><RefreshCw size={17} /></button>{/if}
    </header>

    <section class="workspace" aria-labelledby="page-title">
      <p class="eyebrow date">{new Intl.DateTimeFormat(undefined, { weekday: 'long', month: 'long', day: 'numeric' }).format(new Date(`${today}T12:00:00`))}</p>
      <h1 id="page-title">{title}<span>.</span></h1>
      <p class="intro">{view === 'calendar' ? 'Pick a day to see the tasks due on it.' : view === 'today' ? 'Tasks due today or earlier.' : view === 'complete' ? 'A record of what you’ve finished.' : 'A clear view of what needs doing.'}</p>
      {#if activeFacet}<button class="facet active-filter" class:project={activeFacet.prefix === '+'} aria-label={`Clear ${activeFacet.prefix}${activeFacet.name} filter`} onclick={() => filter = ''}>{activeFacet.prefix}{activeFacet.name} <X size={13} /></button>{/if}

      {#if error}<p class="alert" role="alert">{error}</p>{/if}
      {#if reminderNotice}<div class="reminder-notice" role="status">{reminderNotice}<button type="button" class="icon" aria-label="Dismiss reminder message" onclick={() => reminderNotice = ''}><X size={15} /></button></div>{/if}
      {#if tagReadFailed}<p class="alert" role="status">Couldn’t load synced tags from the task provider. Title tags are still available.</p>{/if}
      {#if native && (!connected || providers.length > 1 || !lists.length)}
        <div class="connection">
          <strong>DAVx⁵ task provider</strong>
          {#if providers.length}
            <div class="provider-field"><span>Provider</span><Picker label="Task provider" value={provider} options={listOptions(providers)} disabled={busy} onchange={selectProvider} /></div>
            <p>Choose the same task provider in Stillday and DAVx⁵.</p>
            {#if !connected}<button class="primary" disabled={busy} onclick={connect}>Allow task access <ArrowRight size={15} /></button>
            {:else if !lists.length && !loading}<p>No DAVx⁵ task lists found. Enable a task list in DAVx⁵, sync it, then reload here.</p>{/if}
          {:else if !loading}<p>Install Tasks.org or OpenTasks, select it in DAVx⁵, then sync your Nextcloud task lists.</p>{/if}
        </div>
      {/if}

      {#if view === 'calendar'}
        <Calendar selected={calendarDay} {today} tasks={calendarTasks} onselect={day => calendarDay = day} />
        <p class="calendar-selection">Due {new Intl.DateTimeFormat(undefined, { dateStyle: 'full' }).format(new Date(`${calendarDay}T12:00:00`))}</p>
      {/if}
      {#if targetList && view !== 'complete'}
        <form class="quick" onsubmit={add}>
          <TitleInput label="New task title" placeholder="Add a task…" {facets} bind:value={() => quick, setQuick} expandable />
          {#if native}
            <button type="button" class="icon voice-button" class:listening={listening === 'title'} aria-label={listening === 'title' ? 'Cancel dictation' : 'Dictate task title'}
              disabled={busy || stoppingVoice || listening === 'notes'} onclick={() => listening === 'title' ? cancelVoice() : dictate('title')}>
              {#if listening === 'title'}<Square size={16} aria-hidden="true" />{:else}<Mic size={17} aria-hidden="true" />{/if}
            </button>
          {/if}
          <button type="submit" class="primary quick-add-button" aria-label="Add" title="Add task" disabled={!quick.trim() || busy || listening}><Plus size={19} aria-hidden="true" /></button>
        </form>
        {#if listening === 'title'}<p class="input-hint" role="status">Listening… Speak your task title, or tap Stop to cancel.</p>{/if}
        {#if voiceError}<p class="alert" role="alert">{voiceError}</p>{/if}
        <p class="input-hint">{#if activeFacet?.synced}Synced tags can be edited in your other task app. New tasks won’t inherit this tag.{:else}Use <code>+project</code> and <code>@tag</code> to organize tasks.{/if}</p>
      {/if}

      {#if loading}<p class="intro" role="status">Loading tasks…</p>
      {:else if !native || connected && lists.length}
        {#if view !== 'complete'}
          <div class="section-heading"><h2>To do <span>{pending.length}</span></h2><small><Filter size={13} /> Due date, then priority</small></div>
          {#if pending.length}<ul class="task-list">{#each pending as task (task.id)}{@render row(task)}{/each}</ul>
          {:else}<p class="empty"><Inbox size={20} /> {search ? 'No open tasks match your search.' : 'No open tasks here.'}</p>{/if}
        {/if}
        {#if done.length || view === 'complete'}
          <div class="section-heading"><h2>Completed <span>{done.length}</span></h2></div>
          {#if done.length}<ul class="task-list">{#each done as task (task.id)}{@render row(task)}{/each}</ul>
          {:else}<p class="empty"><CircleCheck size={20} /> {search ? 'No completed tasks match your search.' : 'No completed tasks yet.'}</p>{/if}
        {/if}
      {/if}
    </section>
  </main>
</div>

<dialog class="task-details" bind:this={dialog} aria-label="Task details" onclose={resetEditor} oncancel={event => { if (busy) event.preventDefault(); }}
  onpointerdown={event => detailsBackdropPressed = isBackdrop(event, dialog)} onpointercancel={() => detailsBackdropPressed = false} onclick={dismissDetailsBackdrop}>
  {#if editing && draft}
    {@const list = lists.find(l => l.id === editing.listId)}
    {@const writable = editing.id ? list?.writable : editorLists.length > 0}
    {@const selectedList = lists.find(l => l.id === draft.listId)}
    <form class="editor" onsubmit={save}>
      <div class="editor-body">
        <div class="editor-title-field"><TitleInput label="Title" placeholder="Task title" {facets} bind:value={draft.title} required readonly={!writable} hideFacets={editing.completed} /></div>
        <div class="details-meta" class:new-task-meta={!editing.id}>
          <Picker label="Task list" value={draft.listId} displayValue={selectedList ? `List: ${selectedList.name}` : 'List unavailable'} color={selectedList?.color}
            options={listOptions(editorLists)} compact disabled={busy || !editorLists.some(l => l.id !== draft.listId)} onchange={id => draft.listId = id} />
          <Picker label="Due date" value={draft.due} {today} compact disabled={editing.dueLocked || !writable} onchange={date => draft.due = date} />
          <Picker label="Priority" value={priorityBand(draft.priority)} displayValue={draft.priority ? `(${priorityLabel(draft.priority)})` : editing.id ? 'No priority' : 'Priority'} options={priorities} compact disabled={!writable}
            onchange={priority => draft.priority = priorityValue(editing.priority, priority)} />
        </div>
        {#if editing.dueLocked}<p class="intro">This date has a time, start date, duration, or recurrence. Edit it in the original task app to preserve those details.</p>{/if}
        <div class="notes-field">
          <textarea aria-label="Notes" placeholder="Notes…" bind:value={draft.notes} rows="4" readonly={!writable}></textarea>
          {#if native && writable}
            <button type="button" class="icon voice-button" class:listening={listening === 'notes'} aria-label={listening === 'notes' ? 'Cancel notes dictation' : 'Dictate notes'}
              disabled={busy || stoppingVoice || listening === 'title'} onclick={() => listening === 'notes' ? cancelVoice() : dictate('notes')}>
              {#if listening === 'notes'}<Square size={16} aria-hidden="true" />{:else}<Mic size={17} aria-hidden="true" />{/if}
            </button>
          {/if}
        </div>
        {#if listening === 'notes'}<p class="input-hint" role="status">Listening… Speak your notes, or tap Stop to cancel.</p>{/if}
        {#if (writable && !editing.completed) || steps.length}
          <section class="step-editor" aria-label="Checklist">
            {#if steps.length}<ul class="steps">{#each steps as step (step.index)}
              <li class:step-has-error={step.state === '!'}>
                <input type="checkbox" aria-label={`Mark ${step.text} done`} checked={step.state === 'x'} disabled={!writable || busy}
                  onchange={event => draft.notes = setStep(draft.notes, step.index, event.currentTarget.checked ? 'x' : ' ')} />
                <span class:struck={step.state === 'x'}>{step.text}</span>
                <Picker label={`Change status: ${step.text}`} heading="Step status" value={step.state} options={stepStates} compact disabled={!writable || busy}
                  onchange={state => draft.notes = setStep(draft.notes, step.index, state)} />
              </li>
            {/each}</ul>{/if}
            {#if writable && !editing.completed}<div class="add-step">
              <input aria-label="New checklist step" placeholder="Add a checklist step…" bind:value={stepText}
                onkeydown={event => { if (event.key === 'Enter' && !event.isComposing) { event.preventDefault(); addStep(); } }} />
              <button type="button" class="secondary" disabled={busy || !stepText.trim()} onclick={addStep}>Add step</button>
            </div>{/if}
          </section>
        {/if}
        {#if editorError}<p class="alert" role="alert">{editorError}</p>{/if}
      </div>
      <div class="editor-actions">
        <!-- svelte-ignore a11y_autofocus (Opening the dialog should focus a button, not summon the keyboard.) -->
        <button class="secondary" type="button" autofocus disabled={busy} onclick={closeEditor}>{writable ? 'Cancel' : 'Close'}</button>
        {#if writable}<button class="primary" disabled={busy || listening === 'notes' || !draft.title.trim()}>{editing.id ? 'Save changes' : 'Create task'}</button>{/if}
      </div>
    </form>
  {/if}
</dialog>

<dialog class="action-dialog" bind:this={actionDialog} aria-labelledby="action-title" onclose={() => actionTask = null} oncancel={event => { if (busy) event.preventDefault(); }}
  onpointerdown={event => actionBackdropPressed = isBackdrop(event, actionDialog)} onpointercancel={() => actionBackdropPressed = false} onclick={dismissActionBackdrop}>
  {#if actionTask}
    <form class="editor" onsubmit={confirmAction}>
      <div class="editor-header">
        <h2 id="action-title">{actionMode === 'delete' ? 'Delete task?' : actionMode === 'remind' ? 'Remind me' : 'Task actions'}</h2>
        <button class="icon" aria-label="Close task actions" type="button" disabled={busy} onclick={() => actionDialog.close()}><X size={20} /></button>
      </div>
      <div class="editor-body">
        <p class="action-task-name">{actionTask.title || '(Untitled)'}</p>
        {#if actionMode === 'menu'}
          <div class="task-action-options">
            <button type="button" class="secondary" disabled={busy || !canComplete} onclick={changeCompletion}>
              {#if actionTask.completed}<RotateCcw size={17} aria-hidden="true" /> Reopen task
              {:else}<CircleCheck size={17} aria-hidden="true" /> Mark as done{/if}
            </button>
            {#if canRemind}<button type="button" class="secondary" onclick={() => showAction('remind')}><Bell size={17} /> Remind me</button>{/if}
            <button type="button" class="secondary danger-text" disabled={!canAct} onclick={() => showAction('delete')}><Trash2 size={17} /> Delete task</button>
          </div>
          {#if !actionList?.writable}<p class="intro">This list is read-only or no longer available.</p>
          {:else if actionTask.moveLocked}<p class="intro">Delete linked and recurring tasks in the original app.</p>{/if}
        {:else if actionMode === 'remind'}
          <div class="reminder-times">
            {#each reminderPresets as preset (preset.minutes)}<button type="button" class="secondary" disabled={busy} onclick={() => setReminder(preset)}>{preset.label}</button>{/each}
          </div>
          {#if reminder?.at}
            <p class="intro">Scheduled for {reminderTime.format(reminder.at)}. Choosing a time replaces it.</p>
            <button type="button" class="secondary danger-text" disabled={busy} onclick={() => setReminder(null)}>Remove reminder</button>
          {/if}
          <p class="intro">Reminders stay on this phone.{reminder && !reminder.exact ? ' Android may deliver them late.' : ''}</p>
          {#if reminder && !reminder.exact}<button type="button" class="secondary" disabled={busy} onclick={openExactSettings}>Allow exact alarms</button>{/if}
        {:else}
          <p class="intro">{native ? 'DAVx⁵ will sync this deletion to Nextcloud. Stillday can’t undo it.' : 'This removes the task from this browser. Stillday can’t undo it.'}</p>
        {/if}
        {#if actionError}<p class="alert" role="alert">{actionError}</p>{/if}
      </div>
      {#if actionMode === 'delete'}
        <div class="editor-actions">
          <button type="button" class="secondary" disabled={busy} onclick={() => showAction('menu')}>Cancel</button>
          <button class="primary danger" disabled={busy || !canAct}>Delete task</button>
        </div>
      {/if}
    </form>
  {/if}
</dialog>
