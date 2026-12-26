<script>
  import { onMount, tick, untrack } from 'svelte';
  import { AlarmClock, ArrowDown, ArrowUp, Check, ChevronDown, ChevronRight, CloudSun, Droplets, GripVertical, LocateFixed,
    RefreshCw, Search, Settings as Gear, Settings2, Star, Sunrise, Sunset, Wind, X } from 'lucide-svelte';
  import WeatherIcon from './WeatherIcon.svelte';
  import { AUTO_REFRESH_INTERVAL, condition, dayKey, forecastView, loadForecast, loadPlaceLabel, searchPlaces, shouldAutoRefresh, WIDGET_CACHE_NOTICE_AGE } from './weather.js';
  import { weatherArt, widgetArt } from './weather-art.js';
  import { landmarkArt, placeLandmark } from './landmarks.js';
  import { translator } from './i18n.js';
  import { calendarDay, holidayRegion } from './calendar.js';
  import { readCalendar, refreshCalendar, sources } from './workCalendar.js';
  import { displayTemperature } from './temperature.js';

  const storageKey = 'daybreak-v1';
  const native = window.DaybreakAndroid;
  let widgetConfiguration = null;
  let widgetLaunch = null;
  try { widgetConfiguration = JSON.parse(native?.widgetConfiguration() || 'null'); } catch { /* No widget setup was requested. */ }
  try { widgetLaunch = JSON.parse(native?.widgetForecast?.() || 'null'); } catch { /* No widget forecast was requested. */ }
  const widgetMode = Number.isInteger(widgetConfiguration?.id);
  let initial = {};
  try { initial = JSON.parse(localStorage.getItem(storageKey)) ?? {}; } catch { /* Start with an empty cache. */ }
  if (widgetLaunch?.place && widgetLaunch.record?.data?.hourly?.time?.length) {
    const id = widgetLaunch.place.id;
    const previous = initial.records?.[id];
    if (!previous || ((!previous.data?.daily?.time?.length || widgetLaunch.record.data.daily?.time?.length) && widgetLaunch.record.savedAt > previous.savedAt)) {
      initial.records = { ...initial.records, [id]: widgetLaunch.record };
    }
  }
  let favorites = $state(initial.favorites ?? []);
  let selected = $state(widgetLaunch?.place ?? initial.selected ?? null);
  let records = $state(initial.records ?? {});
  let forecastAttempts = $state(initial.forecastAttempts ?? {});
  let localizedPlaces = $state(initial.localizedPlaces ?? {});
  let units = $state(initial.units ?? 'metric');
  let language = $state(initial.language === 'ru' ? 'ru' : 'en');
  const t = $derived(translator(language));
  const locale = $derived(language === 'ru' ? 'ru-RU' : /^en\b/i.test(navigator.language) ? navigator.language : 'en-US');
  let now = $state(Date.now());
  let page = $state(widgetMode ? 'widget' : 'forecast');
  let widgetPlace = $state(widgetConfiguration?.place ?? initial.selected ?? null);
  let widgetStyle = $state(widgetConfiguration?.style === 'scenic' ? 'scenic' : 'classic');
  let widgetPlaces = $state(readWidgetPlaces());
  const savedShade = widgetConfiguration?.shade;
  let widgetShade = $state(savedShade === 'clear' || savedShade === 'light' ? savedShade : 'medium');
  let widgetInk = $state(widgetConfiguration?.ink === 'black' ? 'black' : 'white');
  const savedScenicShade = widgetConfiguration?.scenicShade;
  let scenicShade = $state(savedScenicShade === 'clear' || savedScenicShade === 'landmark' ? savedScenicShade : 'art');
  let scenicInk = $state(widgetConfiguration?.scenicInk === 'black' ? 'black' : 'white');
  const previewShade = $derived(widgetStyle === 'scenic' ? scenicShade : widgetShade);
  const previewInk = $derived(widgetStyle === 'scenic' ? scenicInk : widgetInk);
  let widgetShowAlarm = $state(widgetConfiguration?.showAlarm !== false);
  let widgetAlarm = $state(readWidgetAlarm());
  let widgetError = $state(false);
  let widgetSaving = $state(false);
  const shades = [{ id: 'clear', label: 'Transparent' }, { id: 'light', label: 'Light shade', opacity: '10%' },
    { id: 'medium', label: 'Semi-transparent gray', opacity: '25%' }];
  const scenicShades = [{ id: 'art', label: 'Weather artwork' }, { id: 'landmark', label: 'Location sketch' }, { id: 'clear', label: 'Transparent' }];
  const inks = [{ id: 'white', label: 'White' }, { id: 'black', label: 'Black' }];
  let favoritesScroll = null;
  let settingsReturn;
  let favoriteDraft = $state(null);
  let draggingId = $state(null);
  let orderStatus = $state('');
  let drag;
  let hourlyOpen = $state(false);
  let pending = $state({});
  let failed = $state({});
  let online = $state(navigator.onLine);
  let storageIssue = $state(false);
  let dialog;
  let searchInput = $state();
  let dialogOpener;
  let backdropDown = false;
  let query = $state('');
  let results = $state([]);
  let searchStatus = $state('');
  let locating = $state(false);
  let locationError = $state('');
  let pullStart;
  let paused = false;
  const pendingLabels = new Set();
  const failedLabels = new Map();
  const labelQueue = [];
  let activeLabels = 0;

  const saved = $derived(selected && favorites.some(place => place.id === selected.id));
  const searchFavorites = $derived(favorites.filter(place => {
    const labels = Object.values(localizedPlaces[place.id] ?? {});
    return [placeName(place), place.detail, ...labels.flatMap(label => [label.name, label.detail])]
      .filter(Boolean).join(' ').toLowerCase().includes(query.trim().toLowerCase());
  }));
  const otherResults = $derived(results.filter(place => !searchFavorites.some(favorite => favorite.id === place.id)));
  const record = $derived(selected && records[selected.id]);
  const view = $derived(record ? forecastView(record, now) : null);
  const region = $derived(holidayRegion(selected?.countryCode, view?.zone));
  const calendars = $state({ RU: readCalendar('RU'), BY: readCalendar('BY') });
  const updating = new Set();
  $effect(() => {
    const country = region;
    const year = view?.todayKey.slice(0, 4);
    const time = now;
    if (!sources[country] || !year || page !== 'forecast' || !online || paused || document.hidden || updating.has(country)) return;
    updating.add(country);
    const saved = untrack(() => calendars[country]);
    refreshCalendar(country, year, saved, time).then(next => {
      calendars[country] = next;
    }).finally(() => updating.delete(country));
  });
  const current = $derived(view?.current);
  const reading = $derived(condition(current?.weather_code, current?.is_day));
  const widgetRecord = $derived.by(() => {
    if (!widgetMode || !widgetPlace) return null;
    const appRecord = records[widgetPlace.id];
    const saved = widgetConfiguration?.place?.id === widgetPlace.id ? widgetConfiguration.record : null;
    return saved?.data?.hourly?.time?.length && saved.savedAt > (appRecord?.savedAt ?? 0) ? saved : appRecord;
  });
  const widgetView = $derived(widgetRecord ? forecastView(widgetRecord, now) : null);
  const widgetZone = $derived(widgetView?.zone ?? widgetAlarm.zone ?? Intl.DateTimeFormat().resolvedOptions().timeZone);
  const widgetHourCycle = $derived(typeof widgetAlarm.is24Hour === 'boolean' ? (widgetAlarm.is24Hour ? 'h23' : 'h12') : undefined);
  const widgetTime = $derived(widgetClock(widgetZone).formatToParts(now));
  const widgetAlarmTime = $derived.by(() => {
    const { triggerAt, zone, time } = widgetAlarm;
    if (!Number.isFinite(triggerAt) || !zone) return time;
    const sameDay = dayKey(triggerAt / 1000, zone) === dayKey(now / 1000, zone);
    return widgetClock(zone).format(triggerAt) + (sameDay ? '' : ` ${dayName(dayKey(triggerAt / 1000, zone), { weekday: 'short' })}`);
  });
  const widgetReading = $derived(widgetView?.current);
  const widgetLandmark = $derived(placeLandmark(widgetPlace?.id));
  const forecastLandmark = $derived(placeLandmark(selected?.id));
  const widgetFromCache = $derived(widgetReading && now - widgetRecord.savedAt > WIDGET_CACHE_NOTICE_AGE);
  const widgetCondition = $derived(condition(widgetReading?.weather_code, widgetReading?.is_day));
  const hours = $derived(view ? [...view.todayHours, ...view.tomorrowHours] : []);
  const unitOptions = [
    { value: 'metric', name: 'Metric', temp: '°C', wind: 'm/s', rain: 'mm' },
    { value: 'imperial', name: 'Imperial', temp: '°F', wind: 'mph', rain: 'in' },
  ];
  const languageOptions = [{ value: 'en', name: 'English' }, { value: 'ru', name: 'Русский' }];

  $effect(() => {
    document.documentElement.lang = language;
    try { localStorage.setItem(storageKey, JSON.stringify({ favorites, selected, units, records, forecastAttempts, localizedPlaces, language })); storageIssue = false; }
    catch { storageIssue = true; }
  });
  $effect(() => {
    const labels = Object.fromEntries(widgetPlaces.filter(place => localizedPlaces[place.id])
      .map(place => [place.id, localizedPlaces[place.id]]));
    native?.widgetPreferences(language, units, JSON.stringify(labels));
  });

  $effect(() => {
    const places = [...favorites, selected, ...widgetPlaces, widgetMode ? widgetPlace : null];
    const preferred = language;
    const connected = online;
    untrack(() => schedulePlaceLabels(places, preferred, connected));
  });

  function readWidgetPlaces() {
    try { return JSON.parse(native?.widgetPlaces?.() || '[]'); }
    catch { return []; }
  }

  function readWidgetAlarm() {
    if (!widgetMode) return {};
    try { return JSON.parse(native?.widgetAlarm?.() || '{}'); }
    catch { return {}; }
  }

  function rememberLabel(id, lang, label) {
    localizedPlaces[id] = { ...localizedPlaces[id], [lang]: { name: label.name, detail: label.detail ?? '' } };
  }

  function schedulePlaceLabels(places, preferred, connected) {
    const cities = places.filter(place => /^city:\d+$/.test(place?.id));
    for (const city of cities) {
      if (city.language && !localizedPlaces[city.id]?.[city.language]) rememberLabel(city.id, city.language, city);
    }
    if (!connected) return;
    for (const lang of [preferred, preferred === 'ru' ? 'en' : 'ru']) {
      for (const { id } of cities) {
        const key = `${id}:${lang}`;
        if (localizedPlaces[id]?.[lang] || pendingLabels.has(key) || (failedLabels.get(key) ?? 0) > Date.now()) continue;
        pendingLabels.add(key);
        labelQueue.push({ id, lang, key });
      }
    }
    drainPlaceLabels();
  }

  function drainPlaceLabels() {
    while (!paused && !document.hidden && navigator.onLine && activeLabels < 3 && labelQueue.length) {
      const { id, lang, key } = labelQueue.shift();
      activeLabels++;
      void loadPlaceLabel(id, lang).then(label => {
        rememberLabel(id, lang, label);
        failedLabels.delete(key);
      }).catch(() => {
        failedLabels.set(key, Date.now() + 5 * 60 * 1000);
      }).finally(() => {
        pendingLabels.delete(key);
        activeLabels--;
        drainPlaceLabels();
      });
    }
  }

  function prune() {
    const keep = new Set([...favorites.map(p => p.id), selected?.id]);
    records = Object.fromEntries(Object.entries(records).filter(([id]) => keep.has(id)));
    const now = Date.now();
    forecastAttempts = Object.fromEntries(Object.entries(forecastAttempts).filter(([, started]) => started <= now && now - started < AUTO_REFRESH_INTERVAL));
  }

  async function refresh(place, force = false) {
    if (!place || pending[place.id]) return;
    const started = Date.now();
    if (!force && !shouldAutoRefresh(records[place.id], forecastAttempts[place.id], started)) return;
    if (!navigator.onLine) { online = false; return; }
    forecastAttempts[place.id] = started;
    pending[place.id] = true;
    failed[place.id] = false;
    try {
      const forecast = await loadForecast(place);
      if (selected?.id === place.id || favorites.some(p => p.id === place.id)) records[place.id] = forecast;
      now = Date.now();
    } catch { failed[place.id] = true; }
    finally { pending[place.id] = false; }
  }

  async function refreshAll(force = false) {
    const places = [...new Map([selected, ...favorites].filter(Boolean).map(place => [place.id, place])).values()];
    // Keep requests bounded even when the user has many saved cities.
    let index = 0;
    await Promise.all(Array.from({ length: Math.min(3, places.length) }, async () => {
      while (!paused && !document.hidden && index < places.length) await refresh(places[index++], force);
    }));
  }

  function selectPlace(place) {
    if (place.language) rememberLabel(place.id, place.language, place);
    if (widgetMode) {
      widgetPlace = place;
      widgetError = false;
      if (dialog.open) dialog.close();
      return;
    }
    const previousScroll = page === 'favorites' ? window.scrollY : null;
    selected = place;
    changePage('forecast');
    favoritesScroll = previousScroll;
    prune();
    if (dialog.open) dialog.close();
    void refresh(place);
  }

  function saveWidget() {
    if (!widgetPlace) return;
    widgetSaving = true;
    widgetError = false;
    try {
      if (native.saveWidget(JSON.stringify({ place: widgetPlace, style: widgetStyle, shade: widgetShade, ink: widgetInk, scenicShade, scenicInk,
        showAlarm: widgetShowAlarm, record: widgetRecord, labels: localizedPlaces[widgetPlace.id] }))) return;
    } catch { /* Show an actionable error in the form. */ }
    widgetSaving = false;
    widgetError = true;
  }

  function changePage(next) {
    if (next !== page) {
      stopDrag();
      orderStatus = '';
      favoritesScroll = null;
    }
    page = next;
    window.scrollTo(0, 0);
  }

  function openSettings() {
    if (page === 'settings') return;
    settingsReturn = { page, scroll: window.scrollY, favoritesScroll };
    changePage('settings');
  }

  async function closeSettings() {
    const previous = settingsReturn;
    settingsReturn = null;
    changePage(previous?.page ?? 'forecast');
    favoritesScroll = previous?.favoritesScroll ?? null;
    await tick();
    window.scrollTo(0, previous?.scroll ?? 0);
  }

  function moved(places, from, to) {
    const next = [...places];
    const [place] = next.splice(from, 1);
    next.splice(to, 0, place);
    return next;
  }

  function saveFavoriteOrder(next, id) {
    const index = next.findIndex(place => place.id === id);
    favorites = next;
    orderStatus = t('{name} moved to position {index} of {total}.', { name: placeName(next[index]), index: index + 1, total: next.length });
  }

  async function moveFavorite(index, delta, event) {
    const target = index + delta;
    if (drag || target < 0 || target >= favorites.length) return;
    const button = event.currentTarget;
    saveFavoriteOrder(moved(favorites, index, target), favorites[index].id);
    await tick();
    button.focus();
  }

  function startDrag(event, place) {
    if (event.button !== 0 || drag) return;
    event.preventDefault();
    const list = event.currentTarget.closest('ul');
    list.setPointerCapture(event.pointerId);
    draggingId = place.id;
    favoriteDraft = [...favorites];
    drag = { list, pointer: event.pointerId, y: event.clientY, frame: null };
    drag.frame = requestAnimationFrame(dragFrame);
  }

  function dragFrame() {
    if (!drag) return;
    const { y } = drag;
    const lowerEdge = window.innerHeight - 64;
    if (y < 48) window.scrollBy(0, -Math.min(14, (48 - y) / 4));
    else if (y > lowerEdge - 48) window.scrollBy(0, Math.min(14, (y - lowerEdge + 48) / 4));
    updateDragOrder(y);
    drag.frame = requestAnimationFrame(dragFrame);
  }

  function updateDragOrder(y) {
    const index = favoriteDraft.findIndex(place => place.id === draggingId);
    const target = Array.from(drag.list.children).findIndex((row, i) => {
      if (i === index) return false;
      const { top, bottom } = row.getBoundingClientRect();
      const middle = (top + bottom) / 2;
      return y >= top && y <= bottom && (i < index ? y < middle : y > middle);
    });
    if (target >= 0) favoriteDraft = moved(favoriteDraft, index, target);
  }

  function trackDrag(event) {
    if (drag?.pointer === event.pointerId) drag.y = event.clientY;
  }

  function releaseDrag(event) {
    if (drag?.pointer !== event.pointerId) return;
    updateDragOrder(event.clientY);
    stopDrag(true);
  }

  function stopDrag(commit = false) {
    if (!drag) return;
    const { frame, list, pointer } = drag;
    if (commit && favoriteDraft.some((place, index) => place.id !== favorites[index].id)) {
      saveFavoriteOrder(favoriteDraft, draggingId);
    }
    drag = null;
    draggingId = null;
    favoriteDraft = null;
    cancelAnimationFrame(frame);
    if (list.hasPointerCapture(pointer)) list.releasePointerCapture(pointer);
  }

  function toggleFavorite() {
    if (!selected) return;
    const wasSaved = saved;
    favorites = wasSaved ? favorites.filter(p => p.id !== selected.id) : [...favorites, selected];
    prune();
    if (!wasSaved) void refresh(selected);
  }

  function startPull(event) {
    const onGrip = event.target instanceof Element && event.target.closest('.drag-handle');
    pullStart = page === 'favorites' && !drag && !onGrip && window.scrollY === 0 && event.touches.length === 1 ? event.touches[0] : null;
  }

  function finishPull(event) {
    const end = event.changedTouches[0];
    if (pullStart && end && end.clientY - pullStart.clientY >= 72 && Math.abs(end.clientX - pullStart.clientX) < 40) {
      void refreshAll(true);
    }
    pullStart = null;
  }

  onMount(() => {
    prune();
    function foreground() {
      online = navigator.onLine;
      now = Date.now();
      if (widgetMode && !document.hidden) widgetAlarm = readWidgetAlarm();
      if (!widgetMode && !paused && !document.hidden && online) void refreshAll();
      if (!paused && !document.hidden) schedulePlaceLabels([...favorites, selected, ...widgetPlaces, widgetMode ? widgetPlace : null], language, online);
    }
    function pause() { paused = true; }
    function resume() { paused = false; widgetPlaces = readWidgetPlaces(); foreground(); }
    function offline() { online = false; }
    async function back(event) {
      if (dialog.open) { dialog.close(); event.preventDefault(); }
      else if (widgetMode) return;
      else if (page === 'settings') { event.preventDefault(); void closeSettings(); }
      else if (drag) { stopDrag(); event.preventDefault(); }
      else if (favoritesScroll !== null) {
        event.preventDefault();
        const scroll = favoritesScroll;
        changePage('favorites');
        await tick();
        window.scrollTo(0, scroll);
      }
      else if (page !== 'forecast') { changePage('forecast'); event.preventDefault(); }
    }
    foreground();
    const timer = setInterval(foreground, 60_000);
    window.addEventListener('online', foreground);
    window.addEventListener('offline', offline);
    window.addEventListener('daybreak-resume', resume);
    window.addEventListener('daybreak-pause', pause);
    window.addEventListener('daybreak-back', back);
    document.addEventListener('visibilitychange', foreground);
    return () => {
      clearInterval(timer);
      window.removeEventListener('online', foreground);
      window.removeEventListener('offline', offline);
      window.removeEventListener('daybreak-resume', resume);
      window.removeEventListener('daybreak-pause', pause);
      window.removeEventListener('daybreak-back', back);
      document.removeEventListener('visibilitychange', foreground);
    };
  });

  $effect(() => {
    const name = query.trim();
    const connected = online;
    const searchLanguage = language;
    results = [];
    searchStatus = '';
    if (name.length < 2) return;
    if (!connected) { searchStatus = 'New city searches need an internet connection.'; return; }
    const controller = new AbortController();
    searchStatus = 'Searching…';
    const timer = setTimeout(async () => {
      try {
        const found = await searchPlaces(name, controller.signal, searchLanguage);
        if (controller.signal.aborted) return;
        results = found;
        searchStatus = found.length ? '' : searchFavorites.length ? 'No additional cities found.' : 'No matches. Try another name or spelling.';
      } catch {
        if (!controller.signal.aborted) searchStatus = 'Search is unavailable. Try again in a moment.';
      }
    }, 250);
    return () => { clearTimeout(timer); controller.abort(); };
  });

  async function openSearch(event) {
    dialogOpener = event?.currentTarget;
    locationError = '';
    query = '';
    await tick();
    dialog.showModal();
    if (!favorites.length) searchInput.focus();
  }

  function locate() {
    if (!navigator.geolocation) { locationError = 'Location is unavailable on this device.'; return; }
    locating = true;
    locationError = '';
    navigator.geolocation.getCurrentPosition(({ coords }) => {
      locating = false;
      if (!dialog.open) return;
      const lat = Number(coords.latitude.toFixed(2));
      const lon = Number(coords.longitude.toFixed(2));
      selectPlace({ id: `geo:${lat}:${lon}`, name: 'My location', detail: `${lat.toFixed(2)}°, ${lon.toFixed(2)}°`, lat, lon });
    }, error => {
      locating = false;
      locationError = error.code === 1 ? 'Location permission was denied. You can still search for a city.' :
        'Could not get your location. Try again or search for a city.';
    }, { timeout: 15000, maximumAge: 300000 });
  }

  function placeName(place) { return place.id.startsWith('geo:') ? t('My location') : localizedPlaces[place.id]?.[language]?.name ?? place.name; }
  function placeDetail(place) { return localizedPlaces[place.id]?.[language]?.detail ?? place.detail; }
  function noticeText(notice, zone, compact = false) {
    const type = t(notice.type);
    if (notice.soon) return t(compact ? '{type} expected soon' : '{type} expected within the hour', { type });
    return t('{type} expected around {time}', { type, time: compact ? widgetClock(zone).format(notice.time * 1000) : clock(notice.time, zone) });
  }
  function wind(value) { return Number.isFinite(value) ? `${Math.round(units === 'imperial' ? value * 2.23694 : value)} ${t(units === 'imperial' ? 'mph' : 'm/s')}` : '—'; }
  function rain(value) {
    if (!Number.isFinite(value)) return '—';
    const imperial = units === 'imperial';
    const number = new Intl.NumberFormat(locale, { maximumFractionDigits: imperial ? 2 : 1, minimumFractionDigits: imperial ? 2 : 0 });
    return `${number.format(imperial ? value / 25.4 : value)} ${t(imperial ? 'in' : 'mm')}`;
  }
  function clock(time, zone) {
    if (!Number.isFinite(time)) return '—';
    return new Intl.DateTimeFormat(locale, { timeZone: zone, hour: language === 'ru' ? '2-digit' : 'numeric', minute: '2-digit' }).format(time * 1000);
  }
  function widgetClock(zone) {
    return new Intl.DateTimeFormat(locale, { timeZone: zone, hourCycle: widgetHourCycle,
      hour: widgetHourCycle === 'h23' || (!widgetHourCycle && language === 'ru') ? '2-digit' : 'numeric', minute: '2-digit' });
  }
  function dayName(key, options) {
    return new Intl.DateTimeFormat(locale, { timeZone: 'UTC', ...options }).format(new Date(`${key}T12:00:00Z`));
  }
  function oldTime(timestamp, zone) {
    const minutes = Math.max(0, Math.floor((now - timestamp) / 60000));
    if (minutes < 1) return t('just now');
    if (minutes < 60) return t('{count} min ago', { count: minutes });
    if (minutes < 24 * 60) return t('{count} hr ago', { count: Math.floor(minutes / 60) });
    return new Intl.DateTimeFormat(locale, { timeZone: zone, month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' }).format(timestamp);
  }
</script>

{#snippet forecastWeather(summary, speed, amount, daily = false)}
  <div class="forecast-weather">
    <span class="condition-line"><WeatherIcon kind={summary.kind} size={21} /><span>{t(summary.label)}</span></span>
    <dl class="forecast-metrics">
      <div><dt class="visually-hidden">{t(daily ? 'Peak wind' : 'Wind')}</dt><dd><Wind size={13} aria-hidden="true" />{wind(speed)}</dd></div>
      <div><dt class="visually-hidden">{t('Precipitation')}</dt><dd><Droplets size={13} aria-hidden="true" />{rain(amount)}</dd></div>
    </dl>
  </div>
{/snippet}

{#snippet forecastTemperatures(actual, apparent)}
  <span class="forecast-temps">
    <strong>
      {#if actual.length > 1}
        <span class="visually-hidden">{t('Low')} </span>{@render tempValue(actual[0])}<span aria-hidden="true"> / </span><span class="visually-hidden"> {t('High')} </span>{@render tempValue(actual[1])}
      {:else}{@render tempValue(actual[0])}{/if}
    </strong>
    <small>{t('Feels')} <span class="temp-range">{@render tempValue(apparent[0])}{#if apparent.length > 1}–{@render tempValue(apparent[1])}{/if}</span></small>
  </span>
{/snippet}

{#snippet tempValue(value)}
  {@const temperature = displayTemperature(value, units)}
  <span class="temp-reading temp-{temperature.tone}">{temperature.text}</span>
{/snippet}

<svelte:window ontouchstart={startPull} ontouchend={finishPull} ontouchcancel={() => { pullStart = null; }}
  onpointermove={trackDrag} onpointerup={releaseDrag}
  onpointercancel={(event) => { if (drag?.pointer === event.pointerId) stopDrag(); }} onblur={() => stopDrag()} />

<header class="top">
  <div class="top-inner">
    {#if widgetMode}<span class="wordmark"><Sunrise size={22} /> Daybreak<span>.</span></span>
    {:else}
      <a class="wordmark" href="#forecast" onclick={(event) => { event.preventDefault(); changePage('forecast'); }}><Sunrise size={22} /> Daybreak<span>.</span></a>
      <div class="top-actions">
        <button class="search-button" aria-label={t('Find a place')} onclick={openSearch}><Search size={18} /> <span>{t('Find a place')}</span></button>
      </div>
    {/if}
  </div>
</header>

<main>
  {#if !online}<p class="connection" role="status">{t('Offline · Showing saved forecasts when available')}</p>{/if}
  {#if storageIssue}<p class="connection" role="status">{t('Device storage is full or unavailable. Changes may not be saved for offline use.')}</p>{/if}
  {#if page === 'widget'}
    <div class="heading"><div><p class="eyebrow">{t('HOME SCREEN')}</p><h1>{t('Weather widget')}<span>.</span></h1></div></div>
    <section class="widget-preview" aria-label={t('Widget preview')} data-style={widgetStyle} data-shade={previewShade} data-ink={previewInk} data-kind={widgetCondition.kind}>
      {#snippet symbol()}
        {#if widgetReading}<span class="widget-preview-icon" role="img" aria-label={t(widgetCondition.label)}><WeatherIcon kind={widgetCondition.kind} size={24} /></span>{/if}
      {/snippet}
      {#snippet location()}
        {#if widgetPlace}<small class="widget-preview-place">{placeName(widgetPlace)}</small>{/if}
      {/snippet}
      {#snippet temperatures()}
        <div class="widget-preview-temps">
          {#if widgetStyle === 'classic'}{@render symbol()}{/if}
          <strong>{@render tempValue(widgetReading?.temperature_2m)}</strong>
          {#if Number.isFinite(widgetReading?.apparent_temperature)}<small><span class="visually-hidden">{t('Feels like')} </span>({@render tempValue(widgetReading.apparent_temperature)})</small>{/if}
        </div>
      {/snippet}
      {#snippet stats()}
        {#if widgetReading}
          <div class="widget-preview-glance">
            <small><Wind size={12} /> {wind(widgetReading.wind_speed_10m)}</small>
            <small><Droplets size={12} /> {rain(widgetReading.precipitation)}</small>
          </div>
        {/if}
      {/snippet}
      {#snippet notice()}
        {#if widgetView?.notice}<small class="widget-preview-notice">{noticeText(widgetView.notice, widgetZone, true)}{widgetFromCache ? ` · ${t('From cache')}` : ''}</small>
        {:else if widgetFromCache}<small class="widget-preview-notice">{t('From cache')}</small>
        {:else if !widgetReading && widgetStyle === 'classic'}<small class="widget-preview-notice">{t(widgetPlace ? 'No forecast available' : 'No place selected')}</small>{/if}
      {/snippet}
      {#if widgetStyle === 'scenic' && scenicShade !== 'clear'}
        {@html widgetArt(widgetReading?.weather_code, widgetCondition.kind, widgetReading?.is_day !== 0)}
        {#if scenicShade === 'landmark' && widgetLandmark}{@html landmarkArt(widgetLandmark, 'widget')}{/if}
      {/if}
      <div class="widget-preview-clock">
        <div class="widget-preview-date">
          <small>{dayName(dayKey(now / 1000, widgetZone), { weekday: widgetStyle === 'classic' ? 'short' : undefined, day: 'numeric', month: 'short' })}</small>
        </div>
        <div class="widget-preview-time">
          <strong>{widgetTime.filter(part => part.type !== 'dayPeriod').map(part => part.value).join('').trim()}</strong>
          {#if widgetTime.some(part => part.type === 'dayPeriod')}<small>{widgetTime.find(part => part.type === 'dayPeriod').value}</small>{/if}
        </div>
        {#if widgetShowAlarm && widgetAlarmTime}<small class="widget-preview-alarm"><AlarmClock size={14} /> {widgetAlarmTime}</small>{/if}
      </div>
      <span class="widget-preview-settings" aria-hidden="true"><Gear size={16} /></span>
      <div class="widget-preview-weather">
        {#if widgetStyle === 'scenic'}
          <div class="widget-preview-conditions">
            {@render symbol()}
            <div>
              {@render location()}
              {@render temperatures()}
            </div>
          </div>
          <small class="widget-preview-condition">{t(widgetReading ? widgetCondition.label : widgetPlace ? 'No forecast available' : 'No place selected')}</small>
          {#if widgetReading}<div class="widget-preview-footer">{@render stats()}</div>{/if}
          {@render notice()}
        {:else}
          {@render location()}
          {@render temperatures()}
          {@render stats()}
          {@render notice()}
        {/if}
      </div>
    </section>
    <fieldset class="surface unit-picker">
      <legend>{t('Widget style')}</legend>
      {#each [{ id: 'classic', label: 'Classic' }, { id: 'scenic', label: 'Scenic' }] as style (style.id)}
        <label class="unit-option" class:chosen={widgetStyle === style.id}>
          <input type="radio" name="widget-style" value={style.id} bind:group={widgetStyle} />
          <span class="unit-option-content"><strong>{t(style.label)}</strong><span class="unit-indicator" aria-hidden="true">{#if widgetStyle === style.id}<Check size={16} strokeWidth={2.5} />{/if}</span></span>
        </label>
      {/each}
    </fieldset>
    <div class="surface widget-location">
      <div><strong>{t('Location')}</strong><small>{widgetPlace ? placeName(widgetPlace) : t('No place selected')}</small></div>
      <button class="search-button" onclick={openSearch}><Search size={17} /> {t('Find a place')}</button>
    </div>
    <fieldset class="surface unit-picker">
      <legend>{t('Background shade')}</legend>
      {#each (widgetStyle === 'scenic' ? scenicShades : shades) as shade (shade.id)}
        <label class="unit-option" class:chosen={previewShade === shade.id}>
          <input type="radio" name="widget-shade" value={shade.id} checked={previewShade === shade.id}
            onchange={() => { if (widgetStyle === 'scenic') scenicShade = shade.id; else widgetShade = shade.id; }} />
          <span class="unit-option-content"><strong>{t(shade.label)}{shade.opacity ? ` · ${shade.opacity}` : ''}</strong><span class="unit-indicator" aria-hidden="true">{#if previewShade === shade.id}<Check size={16} strokeWidth={2.5} />{/if}</span></span>
        </label>
      {/each}
    </fieldset>
    {#if widgetStyle === 'scenic' && scenicShade === 'landmark' && widgetPlace}
      <p class="settings-note">{widgetLandmark ? t(widgetLandmark.name) : t('No sketch for this location yet. The widget will use weather artwork instead.')}</p>
    {/if}
    <fieldset class="surface unit-picker">
      <legend>{t('Text color')}</legend>
      {#each inks as ink (ink.id)}
        <label class="unit-option" class:chosen={previewInk === ink.id}>
          <input type="radio" name="widget-ink" value={ink.id} checked={previewInk === ink.id}
            onchange={() => { if (widgetStyle === 'scenic') scenicInk = ink.id; else widgetInk = ink.id; }} />
          <span class="unit-option-content"><strong>{t(ink.label)}</strong><span class="unit-indicator" aria-hidden="true">{#if previewInk === ink.id}<Check size={16} strokeWidth={2.5} />{/if}</span></span>
        </label>
      {/each}
    </fieldset>
    <p class="settings-note">{t('Try white text on dark wallpaper and black text on light wallpaper.')}</p>
    <div class="surface widget-alarm-setting">
      <label class="unit-option" class:chosen={widgetShowAlarm}>
        <input type="checkbox" bind:checked={widgetShowAlarm} aria-describedby="widget-alarm-status" />
        <span class="unit-option-content"><strong>{t('Show next alarm')}</strong><span class="unit-indicator" aria-hidden="true">{#if widgetShowAlarm}<Check size={16} strokeWidth={2.5} />{/if}</span></span>
      </label>
      <div class="settings-note" id="widget-alarm-status">
        {#if widgetAlarm.time}
          <p>{t('Next alarm: {time} ({zone}).', { time: widgetAlarm.time, zone: widgetAlarm.zone })}</p>
          {#if widgetAlarm.source}<p>{t('Reported alarm app: {source}', { source: widgetAlarm.source })}</p>{/if}
        {:else}<p>{t('Android reports no upcoming alarm.')}</p>{/if}
        <details>
          <summary>{t('Alarm diagnostics')}</summary>
          <div>AlarmManager: {widgetAlarm.managerTime || widgetAlarm.time || t('Unavailable')}</div>
          <div>{t('Legacy alarm setting')}: {widgetAlarm.legacyTime || t('Unavailable')}</div>
          <div>{t('Source package')}: {widgetAlarm.sourcePackage || t('Unavailable')}</div>
          <div>{t('Phone time zone')}: {widgetAlarm.zone || t('Unavailable')}</div>
          <div>{t('UTC offset')}: {widgetAlarm.offset === 'Z' ? '+00:00' : widgetAlarm.offset || t('Unavailable')}</div>
          <div>{t('Daylight saving time')}: {t(widgetAlarm.dst == null ? 'Unavailable' : widgetAlarm.dst ? 'Yes' : 'No')}</div>
        </details>
      </div>
    </div>
    {#if widgetError}<p class="connection" role="alert">{t('The widget could not be saved. Try again.')}</p>{/if}
    <div class="widget-actions"><button class="search-button" disabled={widgetSaving} onclick={() => native.cancelWidget()}>{t('Cancel')}</button><button class="primary" disabled={!widgetPlace || widgetSaving} onclick={saveWidget}>{t('Save widget')}</button></div>
  {:else if page === 'settings'}
    <div class="heading"><div><p class="eyebrow">{t('PREFERENCES')}</p><h1>{t('Settings')}<span>.</span></h1></div></div>
    <fieldset class="surface unit-picker">
      <legend>{t('Language')}</legend>
      {#each languageOptions as option (option.value)}
        <label class="unit-option" class:chosen={language === option.value}>
          <input type="radio" name="language" value={option.value} bind:group={language} />
          <span class="unit-option-content">
            <strong lang={option.value}>{option.name}</strong>
            <span class="unit-indicator" aria-hidden="true">{#if language === option.value}<Check size={16} strokeWidth={2.5} />{/if}</span>
          </span>
        </label>
      {/each}
    </fieldset>
    <fieldset class="surface unit-picker">
      <legend>{t('Weather units')}</legend>
      {#each unitOptions as option (option.value)}
        <label class="unit-option" class:chosen={units === option.value}>
          <input type="radio" name="weather-units" value={option.value} bind:group={units} />
          <span class="unit-option-content">
            <span><strong>{t(option.name)}</strong><small>{option.temp} · {t(option.wind)} · {t(option.rain)}</small></span>
            <span class="unit-indicator" aria-hidden="true">{#if units === option.value}<Check size={16} strokeWidth={2.5} />{/if}</span>
          </span>
        </label>
      {/each}
    </fieldset>
    <p class="settings-note">{t('Forecast times are local to the selected place. My location uses an approximate position to fetch the forecast.')}</p>
  {:else if page === 'favorites'}
    <div class="heading favorites-heading">
      <div><p class="eyebrow">{t('YOUR PLACES')}</p><h1>{t('Favorites')}<span>.</span></h1><p class="subtle">{t(favorites.length > 1 ? 'Drag the handles to change the order.' : 'A quick look at the places you care about.')}</p></div>
      <button class="icon-button bordered" aria-label={t('Refresh favorites')} title={t('Refresh favorites')} disabled={!online || !favorites.length || favorites.some(p => pending[p.id])} onclick={() => refreshAll(true)}><RefreshCw size={19} /></button>
    </div>
    {#if favorites.length}
      <div class="visually-hidden" role="status">{orderStatus}</div>
      <ul class="surface favorites-list" class:dragging={draggingId !== null} aria-label={t('Favorite places in display order')}>
        {#each (favoriteDraft ?? favorites) as place, index (place.id)}
          {@const cached = records[place.id]}
          {@const snapshot = cached && forecastView(cached, now)}
          {@const point = snapshot?.current}
          {@const summary = condition(point?.weather_code, point?.is_day)}
          <li class="favorite-item" class:moving={draggingId === place.id}>
            {#if favorites.length > 1}
              <span class="drag-handle" aria-hidden="true" onpointerdown={(event) => startDrag(event, place)}><GripVertical size={20} /></span>
            {/if}
            <button class="favorite-row" onclick={() => selectPlace(place)}>
            <WeatherIcon kind={summary.kind} size={27} />
            <span class="favorite-name"><strong>{placeName(place)}</strong><small>{placeDetail(place) || t(point ? summary.label : 'No current reading')}</small>
              {#if snapshot?.notice}<small class="accent">{noticeText(snapshot.notice, snapshot.zone, true)}</small>{/if}
              {#if pending[place.id]}<small>{t('Updating…')}</small>{:else if !cached && failed[place.id]}<small>{t('Forecast unavailable')}</small>{/if}
            </span>
            <span class="favorite-temp">{@render tempValue(point?.temperature_2m)}<small>{#if point}{t(summary.label)} · {t('Feels')} {@render tempValue(point.apparent_temperature)}{:else}{t('Unavailable')}{/if}</small></span>
            <ChevronRight size={17} />
            </button>
            {#if favorites.length > 1}
              <div class="favorite-move">
                <button class="icon-button bordered" aria-label={t('Move {name} up', { name: placeName(place) })} aria-disabled={index === 0} onclick={(event) => moveFavorite(index, -1, event)}><ArrowUp size={19} /></button>
                <button class="icon-button bordered" aria-label={t('Move {name} down', { name: placeName(place) })} aria-disabled={index === favorites.length - 1} onclick={(event) => moveFavorite(index, 1, event)}><ArrowDown size={19} /></button>
              </div>
            {/if}
          </li>
        {/each}
      </ul>
    {:else}
      <div class="surface empty"><Star size={30} /><h2>{t('No favorites yet')}</h2><p>{t('Open a forecast and tap the star to save it here and keep it available offline.')}</p><button class="primary" onclick={openSearch}>{t('Find a place')}</button></div>
    {/if}
  {:else if !selected}
    <div class="welcome"><p class="eyebrow">{t('A LITTLE LOOK AHEAD')}</p><h1>{t('Weather for where you are')}<span>.</span></h1></div>
    <div class="surface empty welcome-card"><CloudSun size={48} strokeWidth={1.3} /><h2>{t('Start with a place')}</h2><p>{t('See what’s happening now and what’s coming next. Saved forecasts travel with you, even offline.')}</p><button class="primary" onclick={openSearch}><Search size={18} /> {t('Find a place')}</button></div>
  {:else}
    <div class="heading">
      <div>
        <p class="eyebrow">{view ? dayName(view.todayKey, { weekday: 'long', month: 'short', day: 'numeric' }) : t('LOCAL FORECAST')}</p>
        <h1>{placeName(selected)}<span>.</span></h1>
        {#if placeDetail(selected)}<p class="subtle">{placeDetail(selected)}</p>{/if}
      </div>
      <div class="heading-actions">
        <button class="icon-button bordered" aria-label={t('Refresh forecast')} disabled={!online || pending[selected.id]} onclick={() => refresh(selected, true)}><RefreshCw size={18} /></button>
        <button class="icon-button bordered" class:starred={saved} aria-label={t('Favorite this place')} aria-pressed={saved} onclick={toggleFavorite}><Star size={20} fill={saved ? 'currentColor' : 'none'} /></button>
      </div>
    </div>
    {#if view}
      <section class="hero {reading.kind}" class:after-dark={current?.is_day === 0} aria-label={t('Current conditions')}>
        {#if Number.isFinite(current?.weather_code)}
          {#key `${selected.id}:${current.weather_code}:${reading.kind}`}
            {@html weatherArt(current.weather_code, reading.kind)}
          {/key}
        {/if}
        {#if forecastLandmark}{@html landmarkArt(forecastLandmark)}{/if}
        <div class="hero-main">
          <div>
            {#if !view.stale || !current}
              <p class="eyebrow">{t(view.stale ? 'CURRENT CONDITIONS UNAVAILABLE' : online ? 'NOW' : 'LAST REPORTED')}</p>
            {/if}
            <div class="temperature">{@render tempValue(current?.temperature_2m)}{#if current}<small>{units === 'imperial' ? 'F' : 'C'}</small>{/if}</div>
            {#if current}<div class="hero-description">{t(reading.label)} <span>{t('Feels like')} {@render tempValue(current.apparent_temperature)}</span></div>{:else}<div class="hero-description">{t('No reading for this hour')}</div>{/if}
          </div>
          <div class="hero-icon"><WeatherIcon kind={reading.kind} size={98} stroke={1.15} /></div>
        </div>
        <dl class="hero-stats">
          <div><dt><Wind size={17} /> {t('Wind')}</dt><dd>{wind(current?.wind_speed_10m)}</dd></div>
          <div><dt><Droplets size={17} /> {t('Precipitation')}</dt><dd>{rain(current?.precipitation)}</dd></div>
        </dl>
      </section>
      <p class="updated" role="status">{pending[selected.id] ? t('Updating forecast…') : t(failed[selected.id] ? 'Refresh failed · Saved {age}' : 'Updated {age}', { age: oldTime(record.savedAt, view.zone) })}</p>
      {#if view.notice}
        <aside class="notice"><Droplets size={22} /><div><strong>{noticeText(view.notice, view.zone)}</strong><small>{t(view.stale ? 'Based on the saved forecast' : 'Timing is approximate · Next 6 hours')}</small></div></aside>
      {/if}
      {#if view.today}
        <section class="surface sun-times" aria-label={t('Today’s daylight')}>
          <div><Sunrise size={25} /><div><small>{t('Sunrise')}</small><strong>{clock(view.today.sunrise, view.zone)}</strong></div></div>
          <div><Sunset size={25} /><div><small>{t('Sunset')}</small><strong>{clock(view.today.sunset, view.zone)}</strong></div></div>
        </section>
      {/if}
      <section class="section" aria-labelledby="hourly-title">
        <h2 id="hourly-title">
          <button class="hourly-toggle" aria-expanded={hourlyOpen} aria-controls="hourly-panel" onclick={() => hourlyOpen = !hourlyOpen}>
            <span class="hourly-title-text">{t('Hourly forecast')} <ChevronDown size={16} class={hourlyOpen ? 'turned' : ''} aria-hidden="true" /></span>
            <small class="subtle">{t('Today and tomorrow')}</small>
          </button>
        </h2>
        <div id="hourly-panel" hidden={!hourlyOpen}>
          {#if hourlyOpen}
            {#if hours.length}
              <ul class="surface hourly" aria-label={t('Hourly forecast for today and tomorrow')}>
                {#each hours as hour, index (hour.time)}
                  {@const summary = condition(hour.weather_code, hour.is_day)}
                  <li>
                    {#if index === 0 || index === view.todayHours.length}
                      {@const today = index < view.todayHours.length}
                      {@const calendar = calendarDay(today ? view.todayKey : view.tomorrowKey, region, calendars[region]?.years)}
                      <div class="hour-date" class:special-date={calendar.weekend || calendar.holiday} class:work-date={calendar.work}>
                        <h3>{t(today ? 'Today' : 'Tomorrow')}</h3>
                        {#if calendar.work || calendar.holiday || calendar.weekend}<span>{t(calendar.work || calendar.holiday || 'Weekend')}</span>{/if}
                      </div>
                    {/if}
                    <div class="forecast-row">
                      <strong class="hour-time">{clock(hour.time, view.zone)}</strong>
                      {@render forecastWeather(summary, hour.wind_speed_10m, hour.precipitation)}
                      {@render forecastTemperatures([hour.temperature_2m], [hour.apparent_temperature])}
                    </div>
                  </li>
                {/each}
              </ul>
            {:else}<p class="surface unavailable">{t('No saved hourly forecast for today or tomorrow.')}</p>{/if}
          {/if}
        </div>
      </section>
      <section class="section" aria-labelledby="daily-title">
        <div class="section-heading"><h2 id="daily-title">{t('Daily forecast')}</h2><span class="subtle">{view.daily.length === 11 ? t('Today + 10 days') : view.daily.length ? t('Through {date}', { date: dayName(view.daily.at(-1).key, { month: 'short', day: 'numeric' }) }) : ''}</span></div>
        {#if !view.today && view.daily.length}<p class="subtle">{t('There’s no saved daily forecast for today.')}</p>{/if}
        {#if view.daily.length}
          <ul class="surface daily" aria-label={t('Daily forecast')}>
            {#each view.daily as day (day.key)}
              {@const summary = condition(day.weather_code)}
              {@const calendar = calendarDay(day.key, region, calendars[region]?.years)}
              <li class="forecast-row" class:special-date={calendar.weekend || calendar.holiday} class:work-date={calendar.work}>
                <span class="daily-date"><strong>{day.key === view.todayKey ? t('Today') : dayName(day.key, { weekday: 'short' })}</strong><small>{dayName(day.key, { month: 'short', day: 'numeric' })}</small></span>
                {@render forecastWeather(summary, day.wind_speed_10m_max, day.precipitation_sum, true)}
                {@render forecastTemperatures([day.temperature_2m_min, day.temperature_2m_max], [day.apparent_temperature_min, day.apparent_temperature_max])}
                {#if calendar.work || calendar.holiday}<p class="holiday-name">{t(calendar.work || calendar.holiday)}</p>{:else if calendar.weekend}<span class="visually-hidden">{t('Weekend')}</span>{/if}
              </li>
            {/each}
          </ul>
        {:else}<p class="surface unavailable">{t(record.data.daily?.time?.length ? 'The saved daily forecast has ended. Reconnect to get new dates.' : 'No daily forecast is saved for this place.')}</p>{/if}
      </section>
    {:else}
      <div class="surface empty" role="status"><CloudSun size={36} /><h2>{t(pending[selected.id] ? 'Getting the forecast…' : 'No forecast available')}</h2><p>{t(pending[selected.id] ? 'Checking Open-Meteo for this place.' : 'There’s no saved forecast for this place. Try refreshing when you’re connected.')}</p>{#if online && !pending[selected.id]}<button class="primary" onclick={() => refresh(selected, true)}>{t('Try again')}</button>{/if}</div>
    {/if}
  {/if}
  <footer>
    {#if view && page === 'forecast'}<p>{view.zone.replaceAll('_', ' ')}</p>{/if}
    {#if view && page === 'forecast' && sources[region]}<p>{t('Work calendar')}: <a href={sources[region]}>Calend.ru</a></p>{/if}
    {t('Weather')}: <a href="https://open-meteo.com/">Open-Meteo</a> (<a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a>) · {t('Places')}: <a href="https://www.geonames.org/">GeoNames</a>
  </footer>
</main>

{#if !widgetMode}<nav class="bottom" aria-label={t('Main')}>
  <div>
    <button aria-current={page === 'forecast' ? 'page' : undefined} onclick={() => changePage('forecast')}><CloudSun size={22} /> {t('Forecast')}</button>
    <button aria-current={page === 'favorites' ? 'page' : undefined} onclick={() => changePage('favorites')}><Star size={21} /> {t('Favorites')}</button>
    <button aria-current={page === 'settings' ? 'page' : undefined} onclick={openSettings}><Settings2 size={21} /> {t('Settings')}</button>
  </div>
</nav>{/if}

<dialog bind:this={dialog} aria-labelledby="dialog-title" onclose={() => { query = ''; dialogOpener?.focus(); }}
  onpointerdown={(event) => { backdropDown = event.target === dialog; }} onpointerup={(event) => { if (backdropDown && event.target === dialog) dialog.close(); backdropDown = false; }}>
  <div class="dialog-inner">
    <div class="dialog-heading"><h2 id="dialog-title">{t('Find a place')}</h2><button class="icon-button" aria-label={t('Close')} onclick={() => dialog.close()}><X size={21} /></button></div>
      <label class="search-field"><Search size={19} /><input type="search" placeholder={t('City name')} aria-label={t('City name')} bind:this={searchInput} bind:value={query} /></label>
      <button class="location-button" disabled={locating} onclick={locate}><LocateFixed size={19} /> {t(locating ? 'Finding your location…' : 'Use my location')}</button>
      {#if locationError}<p class="search-status" role="status">{t(locationError)}</p>{/if}
      {#if searchFavorites.length}
        <p class="eyebrow result-label" id="saved-results">{t('Favorites')}</p>
        <ul class="results" aria-labelledby="saved-results">
          {#each searchFavorites as place (place.id)}
            <li><button onclick={() => selectPlace(place)}><Star size={16} /><span><strong>{placeName(place)}</strong><small>{placeDetail(place)}</small></span><ChevronRight size={17} /></button></li>
          {/each}
        </ul>
      {/if}
      {#if searchStatus}<p class="search-status" role="status">{t(searchStatus)}</p>{/if}
      {#if otherResults.length}
        <p class="eyebrow result-label" id="city-results">{t('Search results')}</p>
        <ul class="results" aria-labelledby="city-results">
          {#each otherResults as place (place.id)}
            <li><button onclick={() => selectPlace(place)}><span><strong>{place.name}</strong><small>{place.detail}</small></span><ChevronRight size={17} /></button></li>
          {/each}
        </ul>
      {/if}
  </div>
</dialog>
