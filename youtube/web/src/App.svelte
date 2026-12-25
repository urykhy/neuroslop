<script>
  import { onMount, tick, untrack } from 'svelte';
  import { call as nativeCall, isAndroid, notify } from './bridge.js';
  import { blank, groupLikes, orderedChannels, merge, migrate, publication, same, sanitize } from './library.js';
  import ChannelOrder from './components/ChannelOrder.svelte';
  import Modal from './components/Modal.svelte';
  import StartupDiagnostics from './components/StartupDiagnostics.svelte';
  import PlaybackSettings from './components/PlaybackSettings.svelte';
  import VideoRow from './components/VideoRow.svelte';
  import Recommendations from './components/Recommendations.svelte';
  import RefreshButton from './components/RefreshButton.svelte';
  import { qualityOptions, streamModeOptions } from './playbackOptions.js';
  import { durationSeconds } from './videoFormat.js';
  import { mixSubscriptions, nextRecommendation, recommendationsFor, subscriptionPicks } from './recommendations.js';

  function saved(key, fallback) {
    try { return JSON.parse(localStorage.getItem('daytube.' + key)) ?? fallback; }
    catch { return fallback; }
  }
  function store(key, value) { localStorage.setItem('daytube.' + key, JSON.stringify(value)); }

  const tabs = ['Search', 'Latest', 'Following', 'Likes', 'Settings'];
  const languageOptions = [['en', 'English'], ['ru', 'Русский (Russian)']];
  const speedOptions = [.5, .75, 1, 1.25, 1.5, 1.75, 2];
  let tab = $state('Search');
  let query = $state('');
  let results = $state([]);
  let searched = $state(false);
  let searching = $state(false);
  let searchError = $state('');
  let discovery = $state(null);
  let discoveryBusy = $state(false);
  let discoveryError = $state('');
  let discoveryKey = $state('');
  let discoveryRun = 0;
  let library = $state({ ...blank(), ...(saved('library', null) || migrate(saved('channels', []), saved('seen', []),
    Object.fromEntries(['quality', 'language', 'dubbed'].map(key => [key, saved(key, null)])))) });
  const ignoredChannels = $derived(Object.entries(library.ignored).filter(([, c]) => c.active)
    .map(([id, c]) => ({ id, name: c.name })).sort((a, b) => a.name.localeCompare(b.name)));
  const channels = $derived(Object.entries(library.follows).filter(([, c]) => c.active).map(([id, c]) => ({ id, name: c.name })));
  const followingChannels = $derived(orderedChannels(channels, library.prefs.followingOrder?.value));
  const selectedChannel = $derived(channels.find(c => c.id === channelFilter));
  let channelPreviews = $state(saved('channelPreviews', {}));
  let brokenPreviews = $state({});
  let fetchingPreviews = false;
  let latest = $state(saved('latest', []));
  const seen = $derived(Object.keys(library.seen));
  let refreshedAt = $state(saved('refreshedAt', 0));
  let newOnly = $state(false);
  let channelFilter = $state('');
  let refreshing = $state(false);
  let feedError = $state('');
  const quality = $derived(library.prefs.quality?.value ?? 0);
  const streamMode = $derived(library.prefs.streamMode?.value ?? 'auto');
  const language = $derived(library.prefs.language?.value ?? 'en');
  const dubbed = $derived(library.prefs.dubbed?.value ?? false);
  const autoplay = $derived(library.prefs.autoplay?.value ?? false);
  const skipShorts = $derived(library.prefs.skipShorts?.value ?? true);
  let debug = $state(saved('debug', true));
  let forceIpv4 = $state(saved('forceIpv4', false));
  const ytDlpOperations = new Set(['play', 'reopenInline', 'search', 'discover', 'feed', 'channelPreview', 'networkBenchmark', 'watchNext', 'subscriptions']);
  let debugLines = $state([]);
  let openingSeconds = $state('0.0');
  $effect(() => {
    if (!opening || !debug) return;
    const start = performance.now();
    openingSeconds = '0.0';
    const timer = setInterval(() => openingSeconds = ((performance.now() - start) / 1000).toFixed(1), 200);
    return () => clearInterval(timer);
  });
  let debugLog = $state();
  let followDebug = true;
  let session = $state(false);
  let importedCookies = $state('');
  let sessionBusy = $state(false);
  let sessionLoaded = $state(false);
  let sessionRevision = 0;
  let returningFromSession = false;
  let version = $state('');
  let updateStatus = $state('');
  let updating = $state(false);
  let settingsError = $state('');
  let cloud = $state(false);
  let cloudStatus = $state('');
  let syncing = $state(false);
  let backupBusy = $state(false);
  let backupStatus = $state('');
  let cacheBytes = $state(null);
  let cacheError = $state('');
  let checkingCache = $state(false);
  let clearingScripts = $state(false);
  let scriptStatus = $state('');
  let connectionInfo = $state(null);
  let connectionError = $state('');
  let checkingConnection = $state(false);
  let testingNetwork = $state(false);
  let compareDns = $state(false);
  let networkResult = $state(null);
  let networkError = $state('');
  let retryTimer;
  let retryDelay = 15000;
  let modal = $state('');
  let modalBusy = $state(false);
  let modalError = $state('');
  let draft = $state(null);
  let captionOptions = $state([]);
  let opener;
  let playing = $state(null);
  let startedVideo = $state('');
  let suggestionSources = $state(null);
  let loadingSuggestions = $state(false);
  let subscriptionVideos = $state([]);
  let loadingSubscriptions = $state(false);
  let refreshFailed = $state(false);
  let suggestionsOwner = '';
  let suggestionsRun = 0;
  const suggestionCache = new Map();
  let pendingSuggestions;
  let autoplayHistory = $state([]);
  let expanded = $state('');
  let expandedAnchor = $state('');
  let expandedTab = $state('');
  let videoSlot = $state();
  let playerDirection = $state('');
  let frame = 0;
  let lastPlacement = '';
  let opening = $state('');
  let reopening = false;
  let playbackAttempt = 0;
  let playError = $state('');
  let searchField = $state();

  const knownShorts = $derived(new Set([...latest, ...results, ...(discovery?.videos ?? [])].filter(v => v.isShort).map(v => v.id)));
  const channelFeed = $derived(latest.filter(v => channels.some(c => c.id === v.channelId) && (!channelFilter || channelFilter === v.channelId)));
  const feed = $derived(channelFeed.filter(v => !shouldSkip(v)));
  const blankSearch = $derived(!query.trim());
  const cachedDiscovery = $derived(latest.filter(v => channels.some(c => c.id === v.channelId) && suggestible(v)).slice(0, 12));
  const discoveryVideos = $derived.by(() => {
    if (!discovery?.videos.length) return cachedDiscovery;
    if (!session || !discovery.uploads?.length) return discovery.videos;
    const home = discovery.videos.filter(v => v.id === expandedAnchor || suggestible(v));
    const uploads = subscriptionPicks(null, discovery.uploads, { same: [], others: discovery.videos }, suggestible);
    return mixSubscriptions(home, uploads);
  });
  const unseen = $derived(feed.filter(v => !seen.includes(v.id)));
  const activeExpanded = $derived(tab === expandedTab ? expanded : '');
  const activeAnchor = $derived(activeExpanded ? expandedAnchor : '');
  const visible = $derived(tab === 'Search'
    ? (blankSearch ? discoveryVideos : results).filter(v => v.direct || v.id === activeAnchor || (blankSearch ? suggestible(v) : !shouldSkip(v)))
    : channelFeed.filter(v => v.id === activeAnchor || (!shouldSkip(v) && (!newOnly || !seen.includes(v.id)))));
  const suggestions = $derived(suggestionSources && pickSuggestions(suggestionSources));
  const subscriptions = $derived(session && suggestions
    ? subscriptionPicks(suggestionSources.current, subscriptionVideos, suggestions.groups, suggestible) : []);
  const nextSuggestion = $derived(nextRecommendation(suggestions, autoplayHistory));
  $effect(() => {
    if (suggestions && !loadingSuggestions && isAndroid) {
      call('recommendationStats', { source: suggestionSources.source, ...suggestions.counts }).catch(() => {});
    }
  });
  let openLikeGroups = $state([]);
  const likeChannelOrder = $derived(library.prefs.likeChannelOrder?.value ?? []);
  const groupedLikes = $derived(groupLikes(library.likes, [...(discovery?.videos ?? []), ...results, ...latest, ...(playing ? [playing] : [])], channels, likeChannelOrder));

  function call(operation, args, onProgress) {
    return nativeCall(operation, forceIpv4 && ytDlpOperations.has(operation) ? { ...args, forceIpv4: true } : args, onProgress);
  }

  onMount(() => {
    if (!isAndroid) return;
    syncState();
    window.addEventListener('daytube:state', syncState);
    window.addEventListener('daytube:progress', progressChanged);
    window.addEventListener('daytube:collapse', collapse);
    window.addEventListener('daytube:stopped', resetPlayback);
    window.addEventListener('daytube:playing', onPlaying);
    window.addEventListener('daytube:ended', onEnded);
    window.addEventListener('daytube:playerOptions', openPlayerOptions);
    window.addEventListener('daytube:layout', refreshPosition);
    window.addEventListener('scroll', position, { passive: true });
    window.addEventListener('resize', position);
    window.addEventListener('online', online);
    return () => {
      window.removeEventListener('daytube:state', syncState);
      window.removeEventListener('daytube:progress', progressChanged);
      window.removeEventListener('daytube:collapse', collapse);
      window.removeEventListener('daytube:stopped', resetPlayback);
      window.removeEventListener('daytube:playing', onPlaying);
      window.removeEventListener('daytube:ended', onEnded);
      window.removeEventListener('daytube:playerOptions', openPlayerOptions);
      window.removeEventListener('daytube:layout', refreshPosition);
      window.removeEventListener('scroll', position);
      window.removeEventListener('resize', position);
      window.removeEventListener('online', online);
      cancelAnimationFrame(frame);
      clearTimeout(retryTimer);
    };
  });

  $effect(() => {
    const slot = videoSlot;
    const ready = playing?.id === activeExpanded && !opening && !playError;
    position();
    if (!slot || !ready) return;
    const resize = new ResizeObserver(position);
    resize.observe(slot);
    resize.observe(document.body);
    return () => resize.disconnect();
  });

  $effect(() => {
    if (debugLines.length && debugLog && followDebug) debugLog.scrollTop = debugLog.scrollHeight;
  });

  $effect(() => {
    if (isAndroid && sessionLoaded && tab === 'Search' && blankSearch) {
      const key = `${session}:${language}:${forceIpv4}`;
      if (key !== discoveryKey) untrack(() => loadDiscovery(key));
    }
  });

  $effect(() => {
    if (playing && playing.id === startedVideo) untrack(() => {
      if (suggestionsOwner !== playing.id) pendingSuggestions = loadSuggestions(playing);
    });
  });

  function onPlaying(event) { startedVideo = event.detail; }

  function shouldSkip(video) { return skipShorts && (video.isShort || knownShorts.has(video.id)); }

  function ignored(video) {
    if (video.channelId) return !!library.ignored[video.channelId]?.active;
    const name = video.channel?.trim().toLowerCase();
    return !!name && ignoredChannels.some(c => c.name.trim().toLowerCase() === name);
  }

  function suggestible(video) { return !shouldSkip(video) && !ignored(video); }

  function pickSuggestions(picks) {
    return recommendationsFor(picks.current, picks,
      video => ignored(video) || (!video.channelId && !video.channel && ignoredChannels.length > 0), shouldSkip);
  }

  async function onEnded({ detail: id }) {
    const attempt = playbackAttempt;
    const canAdvance = () => autoplay && playing?.id === id && attempt === playbackAttempt && !opening && !reopening;
    if (!canAdvance()) return;
    await pendingSuggestions;
    const next = nextSuggestion?.video;
    if (next && canAdvance()) await play(next, expandedAnchor, id);
  }

  function trackDebugScroll(event) {
    const log = event.currentTarget;
    followDebug = log.scrollHeight - log.clientHeight - log.scrollTop <= 8;
  }

  function position() {
    if (!isAndroid || frame) return;
    frame = requestAnimationFrame(() => {
      frame = 0;
      const rect = !opening && !playError && playing?.id === activeExpanded && videoSlot?.getBoundingClientRect();
      playerDirection = !rect ? '' : rect.bottom <= 0 ? 'up' : rect.top >= innerHeight ? 'down' : '';
      const args = rect && rect.bottom > 0 && rect.top < innerHeight ? {
        visible: true, x: rect.x, y: rect.y, width: rect.width, height: rect.height, viewport: innerWidth
      } : { visible: false };
      const key = JSON.stringify(args);
      if (key !== lastPlacement) { lastPlacement = key; notify('place', args); }
    });
  }

  function collapse() { expanded = ''; expandedAnchor = ''; expandedTab = ''; position(); }
  function refreshPosition() { lastPlacement = ''; position(); }

  function setSession(connected, imported, replaced = false) {
    if (!replaced && session === connected && importedCookies === imported) return;
    session = connected;
    importedCookies = imported;
    // Two different accounts can have the same cookie status. Invalidate both
    // the in-memory results and any unfinished requests from the old session.
    sessionRevision++;
    discoveryRun++;
    discoveryKey = '';
    discovery = null;
    discoveryBusy = false;
    suggestionCache.clear();
    subscriptionVideos = [];
    loadingSubscriptions = false;
    suggestionsRun++;
    suggestionsOwner = '';
    suggestionSources = null;
    if (playing && playing.id === startedVideo) pendingSuggestions = loadSuggestions(playing);
  }

  async function syncState() {
    const revision = sessionRevision;
    try {
      const state = await call('state');
      if (revision === sessionRevision) {
        setSession(state.session, state.importedCookies || '', returningFromSession);
        returningFromSession = false;
      }
      cloud = !!state.cloud;
      if (cloud) queueSync();
      if (state.shared) {
        query = state.shared;
        tab = 'Search';
        await search();
      }
    } catch (e) { settingsError = e.message; }
    finally { sessionLoaded = true; }
  }

  async function changeTab(next) {
    const returningToVideo = tab !== next && next === expandedTab;
    tab = next;
    if (next === 'Latest') {
      channelFilter = '';
      if (isAndroid && channels.length && Date.now() - refreshedAt > 15 * 60 * 1000) refresh();
    }
    if (next === 'Following') loadChannelPreviews();
    if (next === 'Settings') readCache();
    if (next === 'Settings' && !version) {
      try { version = await call('version'); }
      catch (e) { settingsError = e.message; }
    }
    if (returningToVideo) {
      await tick();
      if (tab === next) videoSlot?.scrollIntoView({ block: 'nearest' });
    }
  }

  async function search() {
    if (!query.trim() || searching) return;
    searchField?.blur();
    searched = true;
    if (expandedTab === 'Search') collapse();
    searching = true;
    searchError = '';
    results = [];
    try {
      const entries = await call('search', { query: query.trim().slice(0, 1200), language, debug });
      const cached = new Map(latest.map(video => [video.id, video]));
      results = entries.map(video => ({ ...video, publishedEstimated: false,
        ...publication(video, cached.get(video.id), library.likes[video.id]) }));
    }
    catch (e) { searchError = e.message; }
    finally { searching = false; }
  }

  async function loadDiscovery(key = `${session}:${language}:${forceIpv4}`, refresh = false) {
    discoveryKey = key;
    const run = ++discoveryRun;
    discoveryBusy = true;
    const cached = !session && saved('publicDiscovery', null);
    if (!refresh) discovery = cached?.key === key && Date.now() - cached.at < 24 * 60 * 60 * 1000 ? cached.data : null;
    discoveryError = '';
    try {
      const data = await call('discover', { language });
      if (run !== discoveryRun || key !== `${session}:${language}:${forceIpv4}`) return;
      if (refresh && discovery?.source === 'recommended' && data.source !== 'recommended') {
        discoveryError = 'Couldn’t refresh YouTube recommendations.';
      } else if (data.videos.length) {
        const fresh = { ...data, videos: [...new Map(data.videos.map(v => [v.id, v])).values()] };
        const includeUploads = session && data.source === 'recommended' && data.login !== 'signed_out';
        if (includeUploads && refresh) fresh.uploads = discovery?.uploads;
        // Keep a player opened from the cached list anchored while fresh results arrive.
        const anchor = expandedTab === 'Search' && blankSearch && discoveryVideos.find(v => v.id === expandedAnchor);
        discovery = anchor && !fresh.videos.some(v => v.id === anchor.id) ? { ...fresh, videos: [anchor, ...fresh.videos] } : fresh;
        if (!session) store('publicDiscovery', { key, at: Date.now(), data: fresh });
        if (includeUploads) {
          // Render Home first. Never persist the account feed in publicDiscovery.
          try {
            const uploads = await suggestionLookup('subscriptions', { language }, refresh);
            if (run === discoveryRun && key === `${session}:${language}:${forceIpv4}`) discovery.uploads = uploads;
          } catch { /* Keep Home usable when the subscription feed is unavailable. */ }
        }
      }
    } catch (e) {
      if (run === discoveryRun) discoveryError = e.message;
    } finally {
      if (run === discoveryRun) discoveryBusy = false;
    }
  }

  function following(id) { return channels.some(c => c.id === id); }

  function setLibrary(next, schedule = true) {
    if (same(library, next)) return;
    store('library', next);
    library = next;
    if (schedule) queueSync();
  }

  function edit(section, id, fields) {
    const at = Math.max(Date.now(), (library[section][id]?.at || 0) + 1);
    const next = { ...library, [section]: { ...library[section], [id]: { at, ...fields } } };
    setLibrary(sanitize(next));
  }

  function pref(key, value) { edit('prefs', key, { value }); }

  function setIgnored(id, name, active) {
    edit('ignored', id, { name, active });
  }

  function setSkipShorts(enabled) {
    pref('skipShorts', enabled);
    if (enabled) {
      refreshedAt = 0;
      store('refreshedAt', 0);
      if (playing && startedVideo === playing.id) {
        suggestionsOwner = '';
        pendingSuggestions = loadSuggestions(playing);
      }
    }
  }

  function markSeen(items) {
    const next = { ...library, seen: { ...library.seen } };
    for (const id of items) if (!next.seen[id]) next.seen[id] = Date.now();
    setLibrary(merge(sanitize(next), blank()));
  }

  function liked(id) { return !!library.likes[id]?.active; }

  let copiedId = $state('');
  let copyTimer;
  async function copyLink(video, trigger) {
    const url = `https://www.youtube.com/watch?v=${encodeURIComponent(video.id)}`;
    try {
      await navigator.clipboard.writeText(url);
      copiedId = video.id;
      clearTimeout(copyTimer);
      copyTimer = setTimeout(() => copiedId = '', 2000);
    } catch {
      copiedId = '';
      openDialog('link', trigger, url);
    }
  }

  function toggleLike(video) {
    const current = playing?.id === video.id ? playing : null;
    edit('likes', video.id, { active: !liked(video.id), title: video.title,
      channelId: video.channelId, channel: video.channel,
      duration: durationSeconds(video.duration || current?.duration), ...publication(video, current) });
  }

  function openChannel(id) {
    channelFilter = id;
    tab = 'Latest';
    if (isAndroid && !latest.some(v => v.channelId === id)) refresh();
  }

  async function loadChannelPreviews() {
    if (!isAndroid || fetchingPreviews) return;
    fetchingPreviews = true;
    try {
      while (tab === 'Following') {
        const now = Date.now();
        const channel = channels.find(({ id }) => (channelPreviews[id]?.retryAt ?? 0) <= now);
        if (!channel) break;
        const existing = channelPreviews[channel.id] || {};
        let info = existing;
        let delay = 15 * 60 * 1000;
        try {
          const preview = await call('channelPreview', { channelId: channel.id });
          if (preview) {
            info = { banner: preview.banner, latestId: preview.latestId };
            delay = 7 * 24 * 60 * 60 * 1000;
          }
        } catch { /* Decorative artwork must not block the channel list. */ }
        if (following(channel.id)) {
          channelPreviews = { ...channelPreviews, [channel.id]: { ...info, retryAt: Date.now() + delay } };
          store('channelPreviews', channelPreviews);
        }
      }
    } finally { fetchingPreviews = false; }
  }

  function channelBackground(id) {
    const preview = channelPreviews[id];
    const uploadId = latest.find(video => video.channelId === id)?.id || preview?.latestId;
    const thumbnail = /^[A-Za-z0-9_-]{11}$/.test(uploadId || '') ? `https://i.ytimg.com/vi/${uploadId}/mqdefault.jpg` : '';
    return [preview?.banner, thumbnail].find(url => url && !brokenPreviews[url]);
  }

  function toggleFollow(video) {
    if (!video.channelId) return;
    edit('follows', video.channelId, { active: !following(video.channelId), name: video.channel || video.channelId });
    refreshedAt = 0;
    store('refreshedAt', refreshedAt);
    if (!following(video.channelId)) {
      latest = latest.filter(v => v.channelId !== video.channelId);
      store('latest', latest);
      delete channelPreviews[video.channelId];
      store('channelPreviews', channelPreviews);
    }
  }

  async function refresh() {
    if (refreshing) return;
    refreshing = true;
    feedError = '';
    const filter = channelFilter;
    let failed = 0;
    for (const channel of [...channels].filter(c => !filter || c.id === filter)) {
      try {
        const knownDurations = latest.filter(v => v.channelId === channel.id && v.duration > 0).slice(0, 30).map(v => v.id);
        const entries = await call('feed', { channelId: channel.id, skipShorts, knownDurations });
        if (following(channel.id)) {
          const known = new Map(latest.filter(v => v.channelId === channel.id).map(v => [v.id, v]));
          latest = [...latest.filter(v => v.channelId !== channel.id),
            ...entries.map(v => ({ ...v, duration: v.duration || known.get(v.id)?.duration || 0,
              isShort: v.isShort || known.get(v.id)?.isShort || false }))];
        }
      } catch { failed++; }
    }
    latest = latest.sort((a, b) => b.published - a.published);
    store('latest', latest);
    if (!filter && !failed) {
      refreshedAt = Date.now();
      store('refreshedAt', refreshedAt);
    }
    if (failed) feedError = `Couldn’t refresh ${failed === 1 ? 'one channel' : `${failed} channels`}. Previously loaded videos are still shown.`;
    refreshing = false;
  }

  function rememberDurations(videos) {
    const known = new Map(videos.filter(v => v.duration).map(v => [v.id, v.duration]));
    if (!latest.some(v => !v.duration && known.has(v.id))) return;
    latest = latest.map(v => v.duration || !known.has(v.id) ? v : { ...v, duration: known.get(v.id) });
    store('latest', latest);
  }

  async function suggestionLookup(op, args, refresh) {
    const revision = sessionRevision;
    const key = JSON.stringify([op, args, forceIpv4]);
    const cached = suggestionCache.get(key);
    if (!refresh && cached && Date.now() - cached.at < 5 * 60 * 1000) return cached.value;
    const value = await call(op, args);
    if (revision !== sessionRevision) return value;
    if (op === 'watchNext' && !value.autoplay && !value.sameChannel?.length && !value.otherChannels?.length) return value;
    suggestionCache.delete(key);
    suggestionCache.set(key, { value, at: Date.now() });
    if (suggestionCache.size > 30) suggestionCache.delete(suggestionCache.keys().next().value);
    return value;
  }

  function refreshRecommendations() {
    if (playing && !loadingSuggestions && !loadingSubscriptions) pendingSuggestions = loadSuggestions(playing, true);
  }

  async function loadSuggestions(current, refresh = false) {
    if (!refresh && suggestionsOwner === current.id) return;
    suggestionsOwner = current.id;
    const run = ++suggestionsRun;
    loadingSuggestions = true;
    refreshFailed = false;
    if (!refresh) subscriptionVideos = [];
    // Queue the watch page first. Autoplay need not wait for the account feed.
    const watch = fetchSuggestions(current, run, refresh);
    loadingSubscriptions = session;
    if (session) {
      suggestionLookup('subscriptions', { language }, refresh).then(videos => {
        if (run === suggestionsRun) subscriptionVideos = videos;
      }).catch(() => {
        if (run === suggestionsRun && refresh) refreshFailed = true;
      }).finally(() => { if (run === suggestionsRun) loadingSubscriptions = false; });
    }
    try { await watch; }
    finally { if (suggestionsRun === run) loadingSuggestions = false; }
  }

  async function fetchSuggestions(current, run, refresh) {
    if (!refresh) suggestionSources = { current, source: 'loading' };
    let picks;
    try {
      picks = await suggestionLookup('watchNext', { id: current.id, channelId: current.channelId || '', language }, refresh);
    } catch {
      picks = { source: 'error' };
    }
    if (suggestionsRun !== run || playing?.id !== current.id) return;
    if (refresh && !picks.autoplay && !picks.sameChannel?.length && !picks.otherChannels?.length) {
      refreshFailed = true;
      return;
    }
    // Enrich existing YouTube cards only. Never insert a local video.
    const cached = new Map(latest.map(video => [video.id, video]));
    const withCachedMetadata = video => ({ ...video, duration: video.duration || cached.get(video.id)?.duration, publishedEstimated: false,
      ...publication(video, cached.get(video.id)), isShort: video.isShort || cached.get(video.id)?.isShort });
    suggestionSources = { current, source: picks.source, login: picks.login,
      sameChannel: (picks.sameChannel ?? []).map(withCachedMetadata),
      otherChannels: (picks.otherChannels ?? []).map(withCachedMetadata),
      autoplay: picks.autoplay ? withCachedMetadata(picks.autoplay) : null };
  }

  async function play(video, anchor = video.id, autoplayFrom = '') {
    if (opening || reopening) return;
    const attempt = ++playbackAttempt;
    const origin = tab;
    const args = { id: video.id, quality, streamMode, language, dubbed, debug };
    if (!autoplayFrom && streamMode === 'auto' && library.progress[video.id]) args.resume = library.progress[video.id];
    if (autoplayFrom) args.autoplayFrom = autoplayFrom;
    else autoplayHistory = [];
    autoplayHistory = [...autoplayHistory, video.id];
    if (playing?.id === video.id) {
      reopening = true;
      try {
        const reused = await call('reopenInline', args);
        if (attempt !== playbackAttempt) return;
        if (reused) {
          expanded = video.id;
          expandedAnchor = anchor;
          expandedTab = origin;
          playError = '';
          await tick();
          if (tab === origin && attempt === playbackAttempt) videoSlot?.scrollIntoView({ block: 'nearest' });
          return;
        }
      } catch { /* An unavailable player can still be resolved again. */ }
      finally { reopening = false; }
    }
    if (attempt !== playbackAttempt) return;
    opening = video.id;
    if (!autoplayFrom) {
      expanded = video.id;
      expandedAnchor = anchor;
      expandedTab = origin;
    }
    playError = '';
    followDebug = true;
    debugLines = [];
    await tick();
    if (attempt !== playbackAttempt) return;
    if (!autoplayFrom && tab === origin) videoSlot?.scrollIntoView({ block: 'nearest' });
    try {
      const result = await call('play', args, (line, elapsed) => {
        if (attempt === playbackAttempt) debugLines = [...debugLines, elapsed == null ? line : `${(elapsed / 1000).toFixed(2)}s · ${line}`];
      });
      if (attempt !== playbackAttempt || !result) return;
      if (autoplayFrom && expanded === autoplayFrom) expanded = result.id;
      if (playing?.id !== result.id) {
        suggestionsRun++;
        suggestionsOwner = '';
        suggestionSources = null;
      }
      playing = result;
      rememberDurations([result]);
      markSeen([video.id]);
      const like = library.likes[video.id];
      if (like?.active && ((playing.channelId && !like.channelId) || (playing.duration && !like.duration))) {
        edit('likes', video.id, { active: true, title: playing.title, channelId: playing.channelId || like.channelId,
          channel: playing.channel || like.channel, duration: durationSeconds(playing.duration) || like.duration,
          ...publication(like, playing) });
      }
    }
    catch (e) { if (attempt === playbackAttempt) playError = e.message; }
    finally { if (attempt === playbackAttempt) opening = ''; }
  }

  function resetPlayback() {
    playbackAttempt++;
    opening = '';
    playing = null;
    startedVideo = '';
    suggestionsRun++;
    suggestionsOwner = '';
    suggestionSources = null;
    pendingSuggestions = undefined;
    autoplayHistory = [];
    playError = '';
    debugLines = [];
    collapse();
  }

  async function stopPlayback() {
    resetPlayback();
    try { await call('stop'); }
    catch (e) { playError = e.message; }
  }

  function scrollToPlayer() {
    videoSlot?.scrollIntoView({ block: 'center', behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth' });
  }

  async function readCache() {
    if (checkingCache) return;
    checkingCache = true;
    cacheError = '';
    try { cacheBytes = await call('cacheSize'); }
    catch (e) { cacheError = e.message; }
    finally { checkingCache = false; }
  }

  async function clearScripts() {
    clearingScripts = true;
    scriptStatus = '';
    try {
      await call('clearPlayerCache');
      scriptStatus = 'Player scripts cleared.';
      await readCache();
    } catch (e) { scriptStatus = e.message; }
    finally { clearingScripts = false; }
  }

  async function testNetwork() {
    testingNetwork = true;
    networkResult = null;
    networkError = '';
    try { networkResult = await call('networkBenchmark', { compareDns }); }
    catch (e) { networkError = e.message; }
    finally { testingNetwork = false; }
  }

  async function checkConnection() {
    if (checkingConnection) return;
    checkingConnection = true;
    connectionError = '';
    connectionInfo = null;
    try { connectionInfo = await call('publicIp'); }
    catch (e) { connectionError = e.message; }
    finally { checkingConnection = false; }
  }


  function formatCache(bytes) {
    const units = ['B', 'KiB', 'MiB', 'GiB', 'TiB'];
    let scale = 0;
    while (bytes >= 1024 && scale < units.length - 1) { bytes /= 1024; scale++; }
    return `${new Intl.NumberFormat(undefined, { maximumFractionDigits: scale === 0 ? 0 : 1 }).format(bytes)} ${units[scale]}`;
  }

  function openDialog(name, trigger, value = null) {
    if (modal) return false;
    opener = trigger;
    modalError = '';
    draft = value;
    modal = name;
    notify('modal', { visible: true });
    return true;
  }

  async function closeDialog() {
    if (modalBusy) return;
    modal = '';
    notify('modal', { visible: false });
    await tick();
    if (opener?.isConnected) opener.focus();
    else document.querySelector('#youtube-connect')?.focus();
  }

  async function openPlayerOptions(event) {
    if (!openDialog('player', event?.currentTarget instanceof HTMLElement ? event.currentTarget : null)) return;
    try {
      const data = await call('playerOptions');
      if (modal !== 'player') return;
      captionOptions = data.captions;
      draft = { caption: data.caption, speed: data.speed };
    } catch (e) { if (modal === 'player') modalError = e.message; }
  }

  async function saveDialog() {
    if (modalBusy) return;
    modalBusy = true;
    modalError = '';
    try {
      if (modal === 'quality' || modal === 'language' || modal === 'streamMode') pref(modal, draft);
      else if (modal === 'player') await call('applyPlayerOptions', draft);
      else if (modal === 'clear') { await call('clear'); setSession(false, ''); }
      modalBusy = false;
      await closeDialog();
    } catch (e) { modalError = e.message; modalBusy = false; }
  }

  function online() { if (cloud) queueSync(0); }

  function progressChanged() { queueSync(); }

  async function collectProgress() {
    const progress = await call('readProgress');
    setLibrary(merge(library, sanitize({ ...blank(), progress })), false);
  }

  function queueSync(delay = 1200) {
    if (!cloud) return;
    clearTimeout(retryTimer);
    retryTimer = setTimeout(syncCloud, delay);
  }

  async function syncCloud() {
    if (!cloud || syncing) return;
    clearTimeout(retryTimer);
    syncing = true;
    let followUp = false;
    try {
      for (let attempt = 0; attempt < 3; attempt++) {
        const remote = await call('cloudRead');
        await collectProgress();
        const stored = remote.data == null ? blank() : sanitize(remote.data);
        const snapshot = merge(library, stored);
        setLibrary(snapshot, false);
        if (!same(snapshot, stored) || remote.data == null) {
          const result = await call('cloudWrite', { etag: remote.etag, data: snapshot });
          if (result.conflict) continue;
        }
        cloudStatus = 'Synced with Nextcloud.';
        retryDelay = 15000;
        followUp = !same(library, snapshot);
        return;
      }
      throw new Error('The cloud backup changed during sync.');
    } catch (e) {
      cloudStatus = `${e.message} Saved locally; Daytube will retry.`;
      queueSync(retryDelay);
      retryDelay = Math.min(retryDelay * 2, 300000);
    } finally {
      syncing = false;
      if (followUp) queueSync();
    }
  }

  async function connectCloud() {
    if (syncing) return;
    syncing = true;
    cloudStatus = '';
    try {
      if (await call('cloudConnect')) {
        cloud = true;
        queueSync(0);
      }
    } catch (e) { cloudStatus = e.message; }
    finally { syncing = false; }
  }

  async function disconnectCloud() {
    if (syncing) return;
    try {
      await call('cloudDisconnect');
      clearTimeout(retryTimer);
      cloud = false;
      cloudStatus = 'Disconnected. Your library is still saved here.';
    } catch (e) { cloudStatus = e.message; }
  }

  async function backup(op) {
    if (backupBusy) return;
    backupBusy = true;
    backupStatus = '';
    try {
      await collectProgress();
      const result = await call(op, op === 'exportBackup' ? { data: library } : {});
      if (result && op === 'importBackup') {
        setLibrary(merge(library, sanitize(result)));
        backupStatus = 'Backup merged with your library.';
      } else if (result) backupStatus = 'Daytube backup exported.';
    } catch (e) { backupStatus = e.message; }
    finally { backupBusy = false; }
  }

  async function update() {
    if (updating) return;
    updating = true;
    updateStatus = '';
    try { updateStatus = await call('update'); }
    catch (e) { updateStatus = e.message; }
    finally { updating = false; }
  }

  async function sessionAction(op) {
    settingsError = '';
    sessionBusy = true;
    if (op === 'connect') returningFromSession = true;
    try {
      const result = await call(op);
      if (op === 'importCookies' && result) setSession(true, result, true);
    }
    catch (e) { returningFromSession = false; settingsError = e.message; }
    finally { sessionBusy = false; }
  }

</script>

<header class="top">
  <div class="brand"><span class="mark" aria-hidden="true">▶</span> Daytube</div>
  <nav aria-label="Main">
    {#each tabs as item}
      <button class={{ active: tab === item }} aria-current={tab === item ? 'page' : undefined} onclick={() => changeTab(item)}>{item}</button>
    {/each}
  </nav>
</header>

<main>
  <div class="heading">
    <div class="heading-title">
      <div class="eyebrow">YOUR VIDEO LIBRARY</div>
      <div class="heading-line">
        <h1>{tab}<span>.</span></h1>
        {#if tab === 'Latest' && selectedChannel}
          <button class="channel-scope" aria-label={'Clear channel filter: ' + selectedChannel.name} onclick={() => channelFilter = ''}>
            <span>{selectedChannel.name}</span><span aria-hidden="true">×</span>
          </button>
        {/if}
      </div>
    </div>
  </div>
  {#if playerDirection && activeExpanded && videoSlot}
    <button class="primary jump-player" onclick={scrollToPlayer}>
      <span aria-hidden="true">{playerDirection === 'up' ? '↑' : '↓'}</span> Scroll to player
    </button>
  {/if}
  {#if playError && !expanded && tab !== 'Following'}<p class="error" role="alert">{playError}</p>{/if}

  {#if tab === 'Search'}
    <p class="description">Find a video by title, or paste a YouTube link.</p>
    <form class="search" onsubmit={e => { e.preventDefault(); search(); }}>
      <input type="search" aria-label="Search YouTube" placeholder="Title or YouTube link" bind:this={searchField} bind:value={query} maxlength="1200" />
      <button class="primary" disabled={!query.trim() || searching}>Search</button>
    </form>
    {#if blankSearch}
      {#if discoveryVideos.length}
        <div class="discovery-title">
          <h2>{discovery?.videos.length ? discovery.source === 'recommended' ? 'Recommended by YouTube' : 'Explore YouTube' : 'Recent from Following'}</h2>
          <RefreshButton label="Refresh YouTube recommendations" busy={discoveryBusy} refresh={() => loadDiscovery(undefined, true)} />
        </div>
        {#if discoveryError}<p class="status" role="status">{discoveryError}</p>
        {:else if discovery?.source === 'explore'}
          <p class="status">YouTube Home was unavailable. These are public search results.</p>
        {:else if session && discovery?.login === 'signed_out'}
          <p class="status">YouTube Home reports you’re signed out. Check your YouTube session in Settings.</p>
        {/if}
        {#if !visible.length && !discoveryBusy}<p class="status">No suggestions match your filters. Check ignored channels and Skip Shorts in Settings.</p>{/if}
        {#if discoveryBusy}<p class="status" role="status">Updating YouTube suggestions…</p>{/if}
      {:else if discoveryBusy}<p class="status" role="status">Loading YouTube suggestions…</p>
      {:else if sessionLoaded}
        <p class="status">{discoveryError || 'No YouTube suggestions are available right now.'}</p>
        <button class="quiet" onclick={() => loadDiscovery()}>Retry suggestions</button>
      {/if}
    {:else if searching}<p class="status" role="status">Searching YouTube…</p>
    {:else if searchError}<p class="error" role="alert">{searchError}</p>
    {:else if searched && !results.length}<p class="status">No videos found. Try a different search.</p>
    {:else if searched && !visible.length}<p class="status">All search results are Shorts. Turn off Skip Shorts to see them.</p>
    {/if}
  {:else if tab === 'Latest'}
    <p class="description">Subscription updates, newest first. {#if unseen.length}<strong class="new-count">{unseen.length} new</strong>{/if}</p>
    <div class="toolbar">
      <button class="primary" disabled={refreshing || !channels.length} onclick={refresh}>{refreshing ? 'Refreshing…' : 'Refresh feed'}</button>
      <button aria-pressed={newOnly} onclick={() => { newOnly = !newOnly; }}>New only</button>
      {#if unseen.length}<button onclick={() => markSeen(unseen.map(v => v.id))}>Mark all seen</button>{/if}
    </div>
    {#if feedError}<p class="error" role="alert">{feedError}</p>{/if}
    {#if !channelFeed.length && !refreshing}<p class="status">{channels.length ? 'Refresh the feed to load recent uploads.' : 'Follow a channel from the search results to start your feed.'}</p>
    {:else if !feed.length && !visible.length && !refreshing}<p class="status">All recent uploads are Shorts. Turn off Skip Shorts to see them.</p>{/if}
    {#if feed.length && !unseen.length && newOnly && !visible.length}<p class="status">You’re caught up. Turn off New only to see earlier uploads.</p>{/if}
  {:else if tab === 'Following'}
    <p class="description">Channels you follow. Find their uploads separately in Latest.</p>
    {#if channels.length}
      <ChannelOrder items={followingChannels} save={keys => pref('followingOrder', keys)}>
        {#snippet children(c, grip)}
          {const background = $derived(channelBackground(c.id))}
          <div class={['channel-row', { 'has-preview': !!background }]}>
            {#if background}
              {#key background}
                <img class="channel-preview" src={background} alt="" loading="lazy" onerror={() => brokenPreviews[background] = true} />
              {/key}
            {/if}
            <span class="channel-avatar" aria-hidden="true">{Array.from(c.name)[0]?.toUpperCase() ?? '·'}</span>
            <strong class="channel-name">{c.name}</strong>
            {@render grip()}
            <div class="channel-actions">
              <button class="quiet" aria-label={'View updates from ' + c.name} onclick={() => openChannel(c.id)}>View updates</button>
              <button class="quiet" aria-label={'Unfollow ' + c.name} onclick={() => toggleFollow({ channelId: c.id })}>Unfollow</button>
            </div>
          </div>
        {/snippet}
      </ChannelOrder>
      {#if library.prefs.followingOrder?.value.length}<button class="quiet" onclick={() => pref('followingOrder', [])}>Default order</button>{/if}
    {:else}<p class="status">No channels followed yet. Search for a video, then choose Follow.</p>{/if}
  {:else if tab === 'Likes'}
    <p class="description">Videos you’ve liked in Daytube, grouped by channel. Likes aren’t sent to YouTube.</p>
    {#if groupedLikes.length}
      <ChannelOrder items={groupedLikes} save={keys => pref('likeChannelOrder', keys)} {position}>
        {#snippet children(group, grip)}
          {const open = $derived(openLikeGroups.includes(group.key))}
          <section class="liked-group" aria-label={group.name}>
            <div class="liked-header">
              <h2><button class="liked-group-head" aria-expanded={open}
                onclick={() => openLikeGroups = open ? openLikeGroups.filter(key => key !== group.key) : [...openLikeGroups, group.key]}>
                <span class="channel-name">{group.name}</span>
                <span class="tag">{group.videos.length} {group.videos.length === 1 ? 'video' : 'videos'}</span>
              </button></h2>
              {@render grip()}
            </div>
            {#if open}{@render rows(group.videos)}{/if}
          </section>
        {/snippet}
      </ChannelOrder>
      {#if likeChannelOrder.length}<button class="quiet" onclick={() => pref('likeChannelOrder', [])}>Newest likes first</button>{/if}
    {:else}<p class="status">No liked videos yet. Choose Like on any video to save it here.</p>{/if}
  {:else}
    <p class="description">Playback, runtime updates, and your optional YouTube session.</p>
    <PlaybackSettings {quality} {streamMode} {dubbed} {autoplay} {skipShorts} {openDialog} {pref} {setSkipShorts} />
    <details class="settings">
      <summary>Ignored channels ({ignoredChannels.length})</summary>
      <p>Hidden from suggestions and autoplay. Searches, subscriptions, and likes are unchanged.</p>
      {#each ignoredChannels as channel (channel.id)}
        <div class="ignored-channel"><strong>{channel.name}</strong>
          <button class="quiet" aria-label={'Restore ' + channel.name} onclick={() => setIgnored(channel.id, channel.name, false)}>Restore</button>
        </div>
      {:else}<p>No ignored channels.</p>{/each}
    </details>
    <section class="settings">
      <h2>YouTube language</h2>
      <button aria-haspopup="dialog" onclick={e => openDialog('language', e.currentTarget, language)}>
        Search and video metadata: <strong class="trigger-value">{languageOptions.find(([value]) => value === language)?.[1]}</strong>
      </button>
    </section>
    <section class="settings">
      <h2>Library backup &amp; sync</h2>
      <p>Sync your follows, likes, seen videos, resume positions, and playback preferences through the Nextcloud Files app. Daytube works offline and retries while it’s open. Your YouTube session stays on this device.</p>
      {#if cloud}
        <div class="toolbar">
          <button class="primary" disabled={syncing} onclick={syncCloud}>{syncing ? 'Syncing…' : 'Sync now'}</button>
          <button disabled={syncing} onclick={disconnectCloud}>Disconnect Nextcloud</button>
        </div>
      {:else}
        <button class="primary" disabled={syncing} onclick={connectCloud}>{syncing ? 'Connecting…' : 'Connect Nextcloud Files'}</button>
      {/if}
      {#if cloudStatus}<p role="status">{cloudStatus}</p>{/if}
      <div class="toolbar backup-actions">
        <button disabled={backupBusy} onclick={() => backup('importBackup')}>Import backup</button>
        <button disabled={backupBusy} onclick={() => backup('exportBackup')}>Export backup</button>
      </div>
      {#if backupStatus}<p role="status">{backupStatus}</p>{/if}
    </section>
    <section class="settings">
      <h2>yt-dlp</h2>
      <p>{version ? `Installed: ${version}.` : 'Runtime version unavailable or loading.'} Deno updates with the APK.</p>
      <button disabled={updating} onclick={update}>{updating ? 'Checking…' : 'Check for yt-dlp updates'}</button>
      {#if updateStatus}<p role="status">{updateStatus}</p>{/if}
      <label class="check debug-toggle"><input type="checkbox" checked={debug} onchange={e => { debug = e.currentTarget.checked; store('debug', debug); }} /> Show yt-dlp debug messages while opening a video</label>
      <button onclick={e => openDialog('startup', e.currentTarget)}>Startup diagnostics</button>
    </section>
    <section class="settings">
      <h2>Storage</h2>
      <p role="status">{checkingCache ? 'Checking cache size…' : cacheError || (cacheBytes === null ? 'Cache size unavailable.' : `Cache size: ${formatCache(cacheBytes)}`)}</p>
      <p>Includes temporary app and Deno files and up to 24 MiB of downloaded player scripts. Clearing scripts won’t affect your account or library.</p>
      <div class="toolbar">
        <button onclick={readCache} disabled={checkingCache || clearingScripts}>Refresh cache size</button>
        <button onclick={clearScripts} disabled={checkingCache || clearingScripts}>{clearingScripts ? 'Clearing…' : 'Clear player scripts'}</button>
      </div>
      {#if scriptStatus}<p role="status">{scriptStatus}</p>{/if}
    </section>
    <section class="settings">
      <h2>Connection</h2>
      <label class="check"><input type="checkbox" checked={forceIpv4}
        onchange={e => { forceIpv4 = e.currentTarget.checked; store('forceIpv4', forceIpv4); }} /> Use IPv4 for yt-dlp</label>
      <p>IPv4 mode requests only IPv4 addresses and caches successful lookups for 60 seconds. Playback uses Android’s normal network settings.</p>
      <p>Test yt-dlp with three small HTTPS requests to YouTube, without your account cookies.</p>
      <label class="check"><input type="checkbox" bind:checked={compareDns} disabled={testingNetwork} /> Compare IPv4 and automatic DNS after the test</label>
      <div class="toolbar">
        <button disabled={testingNetwork} onclick={testNetwork}>{testingNetwork ? 'Testing network…' : 'Run network test'}</button>
        {#if networkResult}<button onclick={e => openDialog('network', e.currentTarget)}>View network report</button>{/if}
      </div>
      {#if networkResult}
        <p role="status">{networkResult.successes}/3 succeeded{networkResult.successes ? ` · Median ${networkResult.median} ms` : ''} · {networkResult.ipv4 ? 'IPv4 only' : 'Automatic IP'}</p>
      {:else if networkError}<p class="error" role="alert">{networkError}</p>{/if}
      <p>Checks your public IP through ifconfig.co only when you tap the button. Location is approximate and may reflect your VPN or proxy, not your device.</p>
      <button onclick={checkConnection} disabled={checkingConnection}>{checkingConnection ? 'Checking…' : 'Check public IP & location'}</button>
      {#if connectionInfo}
        <dl class="connection-result" aria-live="polite">
          <div><dt>Public IP</dt><dd>{connectionInfo.ip}</dd></div>
          <div><dt>Approximate location</dt><dd>{[...new Set([connectionInfo.city, connectionInfo.region, connectionInfo.country].filter(Boolean))].join(', ') || 'Unavailable'}</dd></div>
        </dl>
      {/if}
      {#if connectionError}<p class="error" role="alert">{connectionError}</p>{/if}
    </section>
    <section class="settings">
      <h2>YouTube session <span class="tag">Experimental</span></h2>
      <p role="status">
        {#if importedCookies === 'expired'}Imported cookies have expired. Replace cookies.txt to refresh them.
        {:else if importedCookies === 'incomplete'}The imported session is missing a sign-in cookie required by yt-dlp. Replace cookies.txt with a fresh export from your signed-in YouTube profile.
        {:else if importedCookies === 'guest'}Using imported cookies for yt-dlp. No YouTube sign-in cookie was found. For account access, export again while signed in.
        {:else if importedCookies}Using imported YouTube cookies for yt-dlp.
        {:else if session}Using cookies from the app’s YouTube WebView.
        {:else}Signed out. Try playback before connecting an account.{/if}
      </p>
      <p>Daytube automatically uses your YouTube session for recommendations and Up next. If personalized suggestions aren’t available, it shows public suggestions.</p>
      <p>Google may block WebView sign-in. You can import your own Netscape cookies.txt instead. Only YouTube cookies are saved on this device.</p>
      <div class="toolbar">
        <button id="youtube-connect" disabled={sessionBusy} onclick={() => sessionAction('connect')}>{session && !importedCookies ? 'Open YouTube session' : 'Connect YouTube session'}</button>
        <button disabled={sessionBusy} onclick={() => sessionAction('importCookies')}>{importedCookies ? 'Replace cookies.txt' : 'Import cookies.txt'}</button>
        {#if session}<button disabled={sessionBusy} aria-haspopup="dialog" onclick={e => openDialog('clear', e.currentTarget)}>Clear session</button>{/if}
      </div>
      {#if settingsError}<p class="error" role="alert">{settingsError}</p>{/if}
    </section>
  {/if}

  {#if (tab === 'Search' || tab === 'Latest') && visible.length}
    {@render rows(visible)}
  {/if}
</main>

{#if modal === 'network'}
  <StartupDiagnostics oncancel={closeDialog} {version} benchmark={networkResult} />
{:else if modal === 'startup'}
  <StartupDiagnostics oncancel={closeDialog} {version} />
{:else if modal}
  <Modal title={{ link: 'Copy video link', quality: 'Preferred quality', streamMode: 'Stream mode', language: 'YouTube language', clear: 'Clear YouTube session?', player: 'Playback options' }[modal]}
    busy={modalBusy} oncancel={closeDialog}>
    {#snippet children()}
      {#if modal === 'link'}
        <p>Couldn’t copy automatically. Select the link and copy it manually.</p>
        <input aria-label="Video link" readonly value={draft} onfocus={e => e.currentTarget.select()} />
      {:else if modal === 'clear'}
        <p>Remove YouTube sign-in cookies from Daytube? Your followed channels will stay.</p>
      {:else if modal === 'player'}
        {#if draft}
          <fieldset>
            <legend>Subtitles</legend>
            <label class="choice"><input type="radio" name="caption" value="" bind:group={draft.caption} disabled={modalBusy} /> Off</label>
            {#each captionOptions as option (option.value)}
              <label class="choice"><input type="radio" name="caption" value={option.value} bind:group={draft.caption} disabled={modalBusy} /> {option.label}</label>
            {/each}
            {#if !captionOptions.length}<p>No subtitles available for this video.</p>{/if}
          </fieldset>
          <fieldset class="speeds">
            <legend>Playback speed</legend>
            {#each speedOptions as speed}
              <label class="choice"><input type="radio" name="speed" value={speed} bind:group={draft.speed} disabled={modalBusy} /> {speed}×</label>
            {/each}
          </fieldset>
        {:else if !modalError}
          <p role="status">Loading playback options…</p>
        {/if}
      {:else}
        <div class="choices" role="radiogroup" aria-label={{ quality: 'Quality', streamMode: 'Stream mode', language: 'Language' }[modal]}>
          {#each { quality: qualityOptions, streamMode: streamModeOptions, language: languageOptions }[modal] as [value, label]}
            <label class="choice"><input type="radio" name="preference" {value} bind:group={draft} disabled={modalBusy} /> {label}</label>
          {/each}
        </div>
      {/if}
      {#if modalError}<p class="error" role="alert">{modalError}</p>{/if}
    {/snippet}
    {#snippet actions()}
      {#if modal === 'link'}
        <button type="button" data-dialog-focus onclick={closeDialog}>Close</button>
      {:else}
        <button type="button" data-dialog-focus disabled={modalBusy} onclick={closeDialog}>Cancel</button>
        <button type="button" class="primary" disabled={modalBusy || (modal !== 'clear' && draft === null)} onclick={saveDialog}>
          {modal === 'clear' ? 'Clear session' : 'Apply'}
        </button>
      {/if}
    {/snippet}
  </Modal>
{/if}

{#snippet rows(videos)}
    <ul class="list videos">
      {#each videos as anchor (anchor.id)}
        {const attached = $derived(activeAnchor === anchor.id)}
        {const v = $derived(attached && playing?.id === activeExpanded && activeExpanded !== anchor.id && !playError ? playing : anchor)}
        <li class="video-item">
          {#if attached}
            <div class="video-slot" bind:this={videoSlot} aria-label="Inline video player">
              {#if opening || playError}
                <div class="video-loading">
                  {#if opening}<p role="status">Opening video…{#if debug}<span aria-hidden="true"> {openingSeconds}s</span>{/if}</p>{:else}<p role="alert">{playError}</p>{/if}
                  {#if debugLines.length}<ol bind:this={debugLog} onscroll={trackDebugScroll} aria-label="yt-dlp debug messages" aria-live="polite">{#each debugLines as line}<li>{line}</li>{/each}</ol>{/if}
                  <button onclick={stopPlayback}>{opening ? 'Cancel opening video' : 'Close video'}</button>
                </div>
              {/if}
            </div>
          {/if}
          <VideoRow video={v} {attached} disabled={!!opening} onplay={() => play(v, anchor.id)}
            isNew={tab === 'Latest' && !seen.includes(v.id)} liked={liked(v.id)} {toggleLike}
            following={following(v.channelId)} toggleFollow={tab !== 'Likes' ? toggleFollow : null}
            {copyButton} ignoreButton={tab === 'Search' ? ignoreButton : null} />
          {#if attached && playing?.id === activeExpanded && !opening && !playError && suggestions}
            <Recommendations {suggestions} current={suggestionSources.current} next={nextSuggestion} loading={loadingSuggestions}
              {subscriptions} {loadingSubscriptions} {refreshFailed} refresh={refreshRecommendations}
              signedOut={session && (suggestionSources.source === 'public' || suggestionSources.login === 'signed_out')}
              failed={suggestionSources.source === 'error'} onplay={video => play(video, anchor.id)}
              {copyButton} {ignoreButton} />
          {/if}
        </li>
      {/each}
    </ul>
{/snippet}

{#snippet copyButton(video)}
  <button class="quiet copy-link" aria-label={`${copiedId === video.id ? 'Link copied for' : 'Copy link for'} ${video.title}`}
    aria-live="polite" onclick={e => copyLink(video, e.currentTarget)}>{copiedId === video.id ? 'Copied' : 'Copy link'}</button>
{/snippet}

{#snippet ignoreButton(video)}
  <button class="quiet ignore" aria-label={(ignored(video) ? 'Restore ' : 'Ignore channel: ') + (video.channel || video.channelId)}
    onclick={() => setIgnored(video.channelId, video.channel, !ignored(video))}>{ignored(video) ? 'Restore' : 'Ignore'}</button>
{/snippet}

<style>
  .top{background:var(--surface-muted);border-bottom:1px solid var(--border);padding:12px clamp(14px,4vw,36px);display:flex;align-items:center;justify-content:space-between;gap:8px 20px;flex-wrap:wrap}
  .brand{font-weight:750;display:flex;align-items:center;gap:8px;white-space:nowrap}
  .mark{display:grid;place-items:center;width:26px;height:26px;font-size:11px;border-radius:7px;background:#bc2d3e;color:white}
  nav,.toolbar{display:flex;flex-wrap:wrap;gap:6px}
  nav button{border-color:transparent;background:transparent;font-size:14px}
  nav .active{background:#dce7d9;color:#284532;font-weight:650}
  main{max-width:980px;margin:auto;padding:32px clamp(14px,4vw,36px) 48px}
  .eyebrow{display:block;color:#546450;font-weight:700;letter-spacing:.13em;font-size:10px}
  h1{font:500 clamp(43px,8vw,68px)/1 Georgia,serif;letter-spacing:-.055em;margin:4px 0 12px}
  h1 span{color:#365b3c}
  .heading{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:0 12px}
  .heading-title{min-width:0;max-width:100%}
  .heading-line{display:flex;align-items:center;gap:12px;min-width:0}
  .channel-scope{display:inline-flex;align-items:center;text-align:left;gap:8px;min-width:0;margin-bottom:8px;background:#e6eee2;font-size:14px}
  .channel-scope span:first-child{min-width:0;overflow-wrap:anywhere}
  .settings summary{cursor:pointer;font-size:16px;font-weight:700;padding:12px;margin:-12px}
  .settings[open] summary{margin-bottom:0}
  .description{color:var(--muted);margin:0 0 18px}
  .search{display:flex;gap:8px}
  .discovery-title{margin:10px 0 0;display:flex;align-items:center;justify-content:space-between;gap:8px}
  .discovery-title h2{margin:0}
  .list{padding:0;margin:16px 0 0;list-style:none;border:1px solid var(--border);border-radius:var(--card-radius);background:var(--surface);overflow:hidden}
  .video-item+.video-item{border-top:1px solid var(--divider)}
  .copy-link{min-width:76px;background:transparent;white-space:nowrap}
  .ignored-channel{display:flex;align-items:center;justify-content:space-between;gap:8px;border-top:1px solid #dfe4da}
  .ignored-channel strong{min-width:0}
  .liked-header{display:flex;align-items:center;border:1px solid #dfe4da;background:#fff;border-radius:10px;color:#365b3c}
  .liked-group h2{margin:0;flex:1;min-width:0;color:#252c23}
  .liked-group-head{display:flex;align-items:center;gap:10px;width:100%;text-align:left;font:inherit;min-height:48px;border:none;padding-right:2px}
  .liked-group-head::before{content:'▸';color:#365b3c}
  .liked-group-head[aria-expanded=true]::before{content:'▾'}
  .liked-group-head .channel-name{overflow-wrap:anywhere;min-width:0;flex:1}
  .liked-group-head .tag{flex:none}
  .liked-group .list{margin-top:6px}
  .video-slot{display:grid;place-items:center;aspect-ratio:auto;height:calc(min(53vw, 486px) + 44px);margin:8px 8px 0;background:#151c16;color:#fff;text-align:center}
  .video-slot p{max-width:34ch;padding:12px;margin:0}
  .video-loading{width:100%;height:100%;display:flex;flex-direction:column;align-items:center;justify-content:center;min-height:0;padding:8px}
  .video-loading p{padding:4px 8px}
  .video-loading ol{width:min(100%,36em);padding:4px 12px;min-height:0;overflow:auto;overflow-anchor:none;list-style:none;text-align:left;background:#ffffff14;font:12px/1.4 ui-monospace,monospace}
  .video-loading li{padding:2px 0;border:0;overflow-wrap:anywhere;display:block}
  .video-loading button{flex:none;color:#252c23}
  strong:not(.trigger-value){display:block;overflow-wrap:anywhere}
  .channel-name{min-width:0;flex:1;overflow-wrap:anywhere;font-weight:650}
  .channel-row{display:flex;align-items:center;gap:8px;position:relative;isolation:isolate;overflow:hidden;padding:12px;min-height:84px;border:1px solid #dfe4da;border-radius:11px;background:#fff}
  .channel-row.has-preview{background:#263027;color:#fff}
  .channel-preview,.has-preview::before{position:absolute;inset:0;width:100%;height:100%;pointer-events:none}
  .channel-preview{object-fit:cover;z-index:-2}
  .has-preview::before{content:'';background:linear-gradient(100deg,#152018eb,#152018a3 52%,#152018d9);z-index:-1}
  .has-preview .channel-name{text-shadow:0 1px 3px #000}
  .has-preview .quiet{color:#fff;background:#1f2c21eb;border-color:#ffffff64}
  .has-preview button:focus-visible{outline-color:#fff}
  .channel-avatar{display:grid;place-items:center;flex:none;width:36px;height:36px;border-radius:50%;background:#e6eee2;color:#365b3c;font-weight:750}
  .channel-actions{display:flex;justify-content:flex-end;flex-wrap:wrap}
  .channel-actions button+button{margin-left:4px}
  .jump-player{position:fixed;bottom:16px;right:16px;z-index:2;display:flex;align-items:center;gap:8px;border-radius:24px;padding:8px 16px;box-shadow:0 3px 12px #203b2633}
  .jump-player span{font-size:18px;line-height:1}
  .debug-toggle{margin-top:8px}
  fieldset{margin:0 0 12px;padding:8px 10px 0;border:1px solid #dfe4da;border-radius:8px;min-width:0}
  legend{font-weight:650}
  .choice{display:flex;align-items:center;min-height:44px;gap:8px;padding:4px 8px;border-radius:7px;margin:2px 0;cursor:pointer}
  .choice:has(input:checked){background:#e6eee2;font-weight:650}
  .speeds .choice{display:inline-flex;margin-right:4px}
  .error{color:#943b29;background:#fbede7;border-radius:7px;padding:8px 12px}
  .backup-actions{margin-top:12px}
  .connection-result{display:grid;gap:8px;margin:12px 0 0}
  .connection-result div{min-width:0}
  .connection-result dt{font-size:12px;color:#52604f}
  .connection-result dd{margin:0;overflow-wrap:anywhere}
  .new-count{display:inline;margin-left:4px;color:#365b3c}
  @media(max-width:480px){.top{align-items:flex-start;flex-direction:column}.channel-row{flex-wrap:wrap}.channel-actions{flex-basis:100%}nav button{padding-inline:7px}}
</style>
