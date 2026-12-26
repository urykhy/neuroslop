<script>
  import { onMount, tick } from 'svelte';
  import { get, set } from 'idb-keyval';
  import { ArrowDownRight, ArrowUpRight, Camera, ChartNoAxesCombined, ChevronLeft, ChevronRight, CircleHelp,
    Clock3, CloudOff, LayoutDashboard, ReceiptText, Search, Settings, ShoppingBasket, Target, Plus, X, Wifi, Wallet, Trash2 } from 'lucide-svelte';
  import { api, android, native } from './api.js';
  import { rub as formatRub, localSearch, knownGoods, monthKey, moveMonth, monthLabel, percent, report, productHistory, newId, unitRate, packageKey } from './model.js';
  import GoodName from './GoodName.svelte';
  import { localeFor, readLanguage, storeLanguage, translate, translateMessage, categoryName, unitName } from './i18n.js';

  const nav = [{id:'overview', title:'Overview', icon:LayoutDashboard}, {id:'receipts', title:'Receipts', icon:ReceiptText},
    {id:'prices', title:'Prices', icon:ChartNoAxesCombined}, {id:'budgets', title:'Limits', icon:Target}];
  const colors = ['#566650', '#ad683f', '#7b769a', '#8e907e'];
  const titles = {overview:'Overview', receipts:'Receipts', prices:'Product prices', budgets:'Spending limits'};
  const labels = {approved:'Reviewed', pending:'Processing OCR', review:'Needs review', failed:'OCR failed'};
  let language = $state(readLanguage(localStorage));
  let locale = $derived(localeFor(language));
  const t = (text, values) => translate(language, text, values);
  const message = (text) => translateMessage(language, text);
  const category = (id) => categoryName(language, id);
  const unit = (id) => unitName(language, id);
  const rub = (value) => formatRub(value, locale);
  $effect(() => {
    document.documentElement.lang = language;
  });
  let page = $state('overview'), month = $state(monthKey(new Date())), receipts = $state([]), categories = $state(['Продукты','Дом','Здоровье','Другое']);
  let budgets = $state({}), online = $state(false), last = $state(''), connection = $state(false), server = $state(android.server());
  let configured = $state(Boolean(android.server()));
  let query = $state(''), remoteIds = $state(null), queue = $state([]), notice = $state(''), busy = $state(false), uploadInput;
  let selected = $state(null), showSettings = $state(false), detailBusy = $state(false), detailError = $state(''), productQuery = $state(''), product = $state(null);
  let deletion = $state(), deleteBackdrop;
  let selectedItemTotal = $derived(selected?.items.reduce((a,i) => a + (i.total || 0), 0) ?? 0);
  let normalizedPrices = $state(false), currentMonth = $state(monthKey(new Date()));
  let searchTimer, noticeTimer, refreshing = false, generation = 0;
  const narrowPrices = matchMedia('(max-width: 760px)');
  let compactPrices = $state(narrowPrices.matches);
  let productTrigger;
  const productKey = (item) => `${item.name.toLowerCase()}\0${item.unit}\0${packageKey(item.package_size)}`;
  let openProductKey = $derived(product ? productKey(product) : null);
  let stats = $derived(report(receipts, month));
  let goods = $derived(knownGoods(receipts, selected?.id));
  let thisMonth = $derived(report(receipts, monthKey(new Date())));
  let change = $derived(percent(stats.total, stats.baseline));
  let pending = $derived(receipts.filter(r => r.status !== 'approved').length);
  let matches = $derived(query.trim() ? (remoteIds ? remoteIds.map(id => receipts.find(r => r.id === id)).filter(Boolean) : localSearch(receipts, query)) : receipts);
  let purchases = $derived(product ? productHistory(receipts, product.name, product.unit, product.package_size) : []);
  let rateUnit = $derived(product?.package_size && purchases[0]?.rate?.unit !== product.unit ? purchases[0]?.rate?.unit : null);
  let history = $derived(normalizedPrices && rateUnit ? purchases.map(p => ({...p, price:p.rate.price})) : purchases);
  let pricePlot = $derived.by(() => {
    const prices = history.slice(0, 30).reverse().map(h => h.price);
    const min = Math.min(...prices), range = Math.max(1, Math.max(...prices) - min);
    return prices.map((price, i) => `${5 + 290 * i / Math.max(1, prices.length - 1)},${prices.every(p => p === min) ? 41 : 72 - 62 * (price - min) / range}`).join(' ');
  });
  let ideas = $derived([...new Map(localSearch(receipts.filter(r => r.status === 'approved'), productQuery)
    .flatMap(r => r.items.filter(i => !productQuery || localSearch([{shop:'',items:[i]}], productQuery).length))
    .filter(i => i.unit_price > 0).map(i => [productKey(i), i])).values()].slice(0, 40));
  let scale = $derived(Math.max(10000, Math.ceil(Math.max(stats.total, stats.baseline) / 40000) * 40000));

  function tell(text) { notice = text; clearTimeout(noticeTimer); noticeTimer = setTimeout(() => notice = '', 5500); }
  async function navigate(id) {
    if (page === id) {
      if (id === 'prices' && product && compactPrices) await closeProduct();
      return;
    }
    page = id;
    if (id === 'prices') product = null;
    await tick();
    window.scrollTo(0, 0);
  }
  async function showProduct(idea, event) {
    const row = event.currentTarget;
    if (compactPrices && openProductKey === productKey(idea)) {
      await closeProduct();
      return;
    }
    productTrigger = row;
    product = {...idea};
    normalizedPrices = false;
    if (compactPrices) {
      await tick();
      const bounds = row.getBoundingClientRect();
      if (productTrigger === row && (bounds.top < 0 || bounds.bottom > innerHeight - 200)) {
        row.scrollIntoView({block:'start'});
      }
    }
  }
  async function closeProduct() {
    const row = productTrigger;
    product = null;
    await tick();
    row?.scrollIntoView({block:'nearest'});
    row?.focus({preventScroll:true});
  }
  const cacheKey = () => `ledger-v1:${native ? android.server() : location.origin}`;
  function apply(data) { receipts = data.receipts; budgets = data.budgets; categories = data.categories; }
  async function restore() {
    const key = cacheKey();
    const data = await get(key).catch(() => null);
    if (key === cacheKey() && data && !online) { apply(data); last = data.last; }
  }
  async function refresh() {
    currentMonth = monthKey(new Date());
    queue = android.queue();
    if (refreshing) return;
    refreshing = true;
    const version = generation, key = cacheKey();
    try {
      const data = await api('/api/snapshot');
      if (version !== generation) return;
      apply(data); online = true; last = new Date().toISOString();
      await set(key, {...data, last}).catch(() => {});
    } catch { if (version === generation) online = false; }
    finally { refreshing = false; connection = true; if (version !== generation) void refresh(); }
  }
  onMount(() => {
    const resizePrices = (event) => compactPrices = event.matches;
    narrowPrices.addEventListener('change', resizePrices);
    window.ledgerBack = () => {
      if (detailBusy) return true;
      if (deletion?.open) {deletion.close(); return true;}
      if (showSettings) {showSettings = false; return true;}
      if (selected) {selected = null; return true;}
      if (page === 'prices' && product && compactPrices) {void closeProduct(); return true;}
      if (page !== 'overview') {void navigate('overview'); return true;}
      return false;
    };
    window.ledgerCameraError = tell;
    void restore(); void refresh();
    const interval = setInterval(refresh, 8000);
    window.addEventListener('ledgerQueue', refresh);
    window.addEventListener('online', refresh);
    document.addEventListener('visibilitychange', refresh);
    return () => {clearInterval(interval); narrowPrices.removeEventListener('change', resizePrices); delete window.ledgerBack; delete window.ledgerCameraError; window.removeEventListener('ledgerQueue', refresh); window.removeEventListener('online', refresh); document.removeEventListener('visibilitychange', refresh);};
  });
  $effect(() => {
    const term = query.trim(), reachable = online;
    remoteIds = null;
    clearTimeout(searchTimer);
    let valid = true;
    if (term && reachable) searchTimer = setTimeout(async () => {
      try { const ids = await api(`/api/search?q=${encodeURIComponent(term)}`); if (valid) remoteIds = ids; }
      catch { if (valid) void refresh(); }
    }, 160);
    return () => { valid = false; clearTimeout(searchTimer); };
  });

  async function upload(event) {
    const photo = event.currentTarget.files?.[0];
    event.currentTarget.value = '';
    if (!photo) return;
    busy = true;
    try {
      const response = await fetch(`/api/upload?id=${newId()}`, {
        method:'POST', headers:{'Content-Type':photo.type}, body:photo,
      });
      if (!response.ok) throw new Error(response.status === 413 ? 'File exceeds 20 MB' : 'Upload a JPEG or PNG photo');
      tell('Photo saved. The receipt is queued for OCR.'); page = 'receipts'; await refresh();
    } catch (error) { tell(error.message); } finally {busy = false;}
  }
  function addReceipt() {
    if (native) {android.capture(); page = 'receipts';} else uploadInput.click();
  }

  function openReceipt(r) {
    selected = {...r, items:r.items.map(i => ({...i}))};
    const opened = selected;
    detailError = '';
    if (online) api(`/api/receipt?id=${r.id}`).then(detail => {
      if (selected === opened) {
        selected.raw = detail.raw;
        selected.suggestions = detail.suggestions || {};
        selected.suggestionShop = detail.shop;
      }
    }).catch(() => {});
  }
  function suggestionFor(item) {
    const entry = selected.shop === selected.suggestionShop && selected.suggestions?.[item.ocr_id];
    return entry && (entry.name !== item.name || entry.category !== item.category) ? entry : null;
  }
  function applySuggestion(item, suggestion) {
    if (item.name !== suggestion.name && item.package_size === null) delete item.package_size;
    item.name = suggestion.name;
    item.category = suggestion.category;
  }
  function changePackage(item, amount, unit) {
    item.measure_unit = unit;
    item.package_size = Number.isFinite(amount) && amount > 0 ? {amount, unit} : null;
    delete item.package_warning;
  }
  function deletePointer(event) {
    const outside = event.target === deletion && event.type !== 'pointercancel';
    if (event.type === 'pointerdown') {
      deleteBackdrop = outside && event.button === 0 ? event.pointerId : undefined;
    } else if (event.pointerId === deleteBackdrop) {
      deleteBackdrop = undefined;
      if (outside && !detailBusy) deletion.close();
    }
  }
  async function modify(action) {
    if (!selected || !online || detailBusy) return;
    if (action === 'delete' && !deletion?.open) return;
    detailBusy = true; detailError = '';
    try {
      const {id, shop, purchased, total, items} = $state.snapshot(selected);
      await api(`/api/change?id=${id}`, action === 'approve' ? {action, shop, purchased, total, items} : {action});
      selected = null; await refresh(); tell(action === 'approve' ? 'Receipt saved' : action === 'delete' ? 'Receipt deleted' : 'Receipt queued for OCR again');
    } catch (e) { detailError = e.message; void refresh(); }
    finally {detailBusy = false;}
  }
  async function saveLimit(event, category) {
    event.preventDefault();
    if (!online) return;
    const value = Number(new FormData(event.currentTarget).get('limit'));
    try { await api('/api/budget', {category, amount:Math.round(value * 100)}); await refresh(); tell('Limit saved'); }
    catch (e) { tell(e.message); void refresh(); }
  }
  function connect(event) {
    event.preventDefault();
    const error = android.configure(server.trim());
    if (error) return tell(error);
    server = android.server(); configured = Boolean(server); showSettings = false; generation++; online = false;
    receipts = []; budgets = {}; last = ''; selected = null; product = null;
    void restore(); void refresh();
  }
  const dateLabel = (d) => d ? new Date(d).toLocaleDateString(locale, {day:'numeric', month:'short', year:'numeric'}) : t('Date not detected');
  const y = (v) => 144 - v / scale * 129;
  const x = (n) => 2 + n / Math.max(1, stats.series.length - 1) * 596;
  const plot = (seq, stop = seq.length) => seq.slice(0, stop).flatMap((v,n) => n ? [`${x(n)},${y(seq[n-1])}`, `${x(n)},${y(v)}`] : [`${x(n)},${y(v)}`]).join(' ');
  const diff = (value) => value === null ? t('No baseline') : `${value > 0 ? '+' : ''}${value.toLocaleString(locale)}%`;
  const rubValue = (n) => n == null ? '' : n / 100;
  const asMoney = (e) => e.currentTarget.value === '' ? null : Math.round(e.currentTarget.valueAsNumber * 100);
  function modal(node, close) {
    const active = document.activeElement;
    node.querySelector('button')?.focus();
    function keys(e) {
      if (e.key === 'Escape') { e.preventDefault(); close(); }
      if (e.key !== 'Tab') return;
      const list = [...node.querySelectorAll('button:not(:disabled), input:not(:disabled), select:not(:disabled), [tabindex="0"]')].filter(el => el.getClientRects().length);
      if (!list.length) return;
      if (e.shiftKey && document.activeElement === list[0]) { e.preventDefault(); list.at(-1).focus(); }
      else if (!e.shiftKey && document.activeElement === list.at(-1)) { e.preventDefault(); list[0].focus(); }
    }
    node.addEventListener('keydown', keys);
    return {destroy() {node.removeEventListener('keydown', keys); active?.focus();}};
  }
</script>

<svelte:head><title>{t('Checklist — receipt ledger')}</title><meta name="description" content={t('A household receipt and price tracker')} /></svelte:head>

<input type="file" accept="image/jpeg,image/png" bind:this={uploadInput} onchange={upload} hidden />
<aside class="sidebar">
  <button class="brand" onclick={() => navigate('overview')}><span class="brand-mark"><ReceiptText size={22} strokeWidth={2.2} /></span><span>{t('Checklist')}<small>{t('RECEIPT LEDGER')}</small></span></button>
  <p class="side-label">{t('WORKSPACE')}</p>
  <nav aria-label={t('Sections')}>
    {#each nav as n}<button class:active={page === n.id} onclick={() => navigate(n.id)} aria-current={page === n.id ? 'page' : undefined}><n.icon size={19} /><span>{t(n.title)}</span></button>{/each}
  </nav>
  <div class="sidebar-bottom">
    {#if native}<button class="connection" onclick={() => {server = android.server(); showSettings = true;}}><Settings size={17} /> {t('Server')}</button>{/if}
    <div class="connection"><span class:live={online} class="dot"></span>{t(online ? 'Server available' : connection ? 'Offline' : 'Connecting')}</div>
    <small>{t('Personal ledger · RUB')}</small>
  </div>
</aside>

<main>
  <header class="top">
    <div class="mobile-brand"><ReceiptText size={19} /> {t('Checklist')}</div><span class="crumb">{t('Personal ledger')} <span>/</span> {t(titles[page])}</span>
    <div class="actions">
      {#if native}<button class="icon mobile-settings" aria-label={t('Server settings')} onclick={() => {server = android.server(); showSettings = true;}}><Settings size={19} /></button>{/if}
      <select class="language-picker" bind:value={language} onchange={(e) => storeLanguage(localStorage, e.currentTarget.value)} aria-label={t('Interface language')}><option value="en" lang="en" aria-label="English">EN</option><option value="ru" lang="ru" aria-label="Русский">RU</option></select>
      <span class="status-pill" class:disconnected={!online}>{#if online}<Wifi size={14} /> {t('Online')}{:else}<CloudOff size={14} /> {t('Offline')}{/if}</span>
      <button class="primary" disabled={busy || (!native && !online)} onclick={addReceipt}><Camera size={17} /> <span>{t(busy ? 'Uploading…' : 'Add receipt')}</span></button>
    </div>
  </header>

  {#if native && !configured}
    <div class="banner"><CloudOff size={20} /><div><strong>{t('Connect your home server')}</strong><p>{t('Take photos now and upload them later.')}</p></div><button class="secondary" onclick={() => showSettings = true}>{t('Set up')}</button></div>
  {:else if !online && last}
    <div class="offline-note"><CloudOff size={15} /> {t('Local data · updated {date}', {date:new Date(last).toLocaleString(locale)})}</div>
  {/if}

  {#if page === 'overview'}
    <section class="heading"><div><div class="eyebrow"><span></span> {t('HOUSEHOLD SHOPPING')}</div><h1>{t('Spending overview')}<span>.</span></h1><p>{t('Your receipts, prices, and spending limits in one place.')}</p></div>
      <div class="month-tools">{#if month !== currentMonth}<button class="text-button" onclick={() => {currentMonth = monthKey(new Date()); month = currentMonth;}}>{t('Current month')}</button>{/if}<div class="month"><button class="icon" aria-label={t('Previous month')} onclick={() => month = moveMonth(month, -1)}><ChevronLeft size={18}/></button><span>{monthLabel(month, locale)}</span><button class="icon" aria-label={t('Next month')} onclick={() => month = moveMonth(month, 1)} disabled={month >= currentMonth}><ChevronRight size={18}/></button></div></div>
    </section>
    <section class="metrics" aria-label={t('Monthly totals')}>
      <article class="metric hero"><div class="metric-top"><Wallet size={19}/><span>{t('RECEIPT SPENDING')}</span></div><strong>{rub(stats.total)}</strong><div class="metric-foot">{#if change !== null}<span class="trend">{#if change > 0}<ArrowUpRight size={14}/>{:else}<ArrowDownRight size={14}/>{/if}{diff(change)}</span>{/if}{change === null ? t('No baseline') : t('{amount} vs. previous period', {amount:`${stats.total > stats.baseline ? '+' : ''}${rub(stats.total - stats.baseline)}`})}</div></article>
      <article class="metric"><div class="metric-top"><ShoppingBasket size={19}/><span>{t('AVERAGE RECEIPT')}</span></div><strong>{rub(stats.current.length ? Math.round(stats.total / stats.current.length) : 0)}</strong><div class="metric-foot">{t('Receipts this period: {n}', {n:stats.current.length})}</div></article>
      <button class="metric review-link" onclick={() => {void navigate('receipts'); query = '';}}><div class="metric-top"><Clock3 size={19}/><span>{t('IN PROGRESS')}</span></div><strong>{pending + queue.length}</strong><div class="metric-foot">{t('Queued and unreviewed receipts')} <ChevronRight size={14}/></div></button>
    </section>

    <section class="dashboard-grid">
      <article class="card chart-card"><div class="card-head"><div><span class="tag">{t('TRENDS')}</span><h2>{t('Spending by day')}</h2></div><div class="legend"><span></span> {t('Current')} <span></span> {t('Previous')}</div></div>
        <div class="chart"><div class="axis"><span>{rub(scale)}</span><span>{rub(scale * .75)}</span><span>{rub(scale * .5)}</span><span>{rub(scale * .25)}</span><span>{rub(0)}</span></div><div class="plot"><svg viewBox="0 0 600 150" preserveAspectRatio="none" role="img" aria-label={t('Cumulative spending in the current and previous periods')}>
          <defs><linearGradient id="fill" x1="0" x2="0" y1="0" y2="1"><stop offset="0%" stop-color="#b5c6a9" stop-opacity=".55"/><stop offset="100%" stop-color="#b5c6a9" stop-opacity=".04"/></linearGradient></defs>
          {#each [15,47.25,79.5,111.75,144] as line}<line x1="0" x2="600" y1={line} y2={line} stroke="#e9ebe3" vector-effect="non-scaling-stroke"/>{/each}
          {#if stats.current.length}<polygon points={`2,144 ${plot(stats.series,stats.cutoff)} ${x(stats.cutoff - 1)},144`} fill="url(#fill)"/>{/if}
          {#if stats.previous.length}<polyline points={plot(stats.oldSeries,stats.cutoff)} fill="none" stroke="#b2ad9d" stroke-width="2" stroke-dasharray="5 5" vector-effect="non-scaling-stroke"/>{/if}
          {#if stats.current.length}<polyline points={plot(stats.series,stats.cutoff)} fill="none" stroke="#506849" stroke-width="2.5" stroke-linejoin="round" stroke-linecap="round" vector-effect="non-scaling-stroke"/><circle cx={x(stats.cutoff-1)} cy={y(stats.total)} r="3" fill="#506849"/>{/if}
          </svg>{#if !stats.current.length && !stats.previous.length}<span class="chart-empty">{t('No reviewed receipts for this period')}</span>{/if}<div class="days">{#each [1,7,14,21,stats.series.length] as d}<span style:left={`${x(d-1)/6}%`}>{d}</span>{/each}</div></div></div>
      </article>
      <article class="card category-card"><div class="card-head"><div><span class="tag">{t('BREAKDOWN')}</span><h2>{t('By category')}</h2></div><Target size={19}/></div>
        {#each categories as c, i}<div class="category"><div><span class="category-dot" style:background={colors[i]}></span>{category(c)}<strong>{rub(stats.byCategory[c] || 0)}</strong></div><progress max={Math.max(1,stats.total)} value={stats.byCategory[c] || 0} style:--bar={colors[i]}></progress></div>{/each}
        <button class="text-button" onclick={() => navigate('budgets')}>{t('Set spending limits')} <ChevronRight size={15}/></button>
      </article>
    </section>
    <section class="dashboard-grid lower"><article class="card"><div class="card-head"><div><span class="tag">{t('ACTIVITY')}</span><h2>{t('Recent receipts')}</h2></div><button class="text-button" onclick={() => navigate('receipts')}>{t('All receipts')} <ChevronRight size={15}/></button></div>
      {#if receipts.length}{#each receipts.slice(0, 4) as r (r.id)}{@render receiptRow(r)}{/each}{:else}<div class="empty compact"><ReceiptText size={23}/><p>{t('Add your first receipt to get started.')}</p></div>{/if}</article>
      <article class="card"><div class="card-head"><div><span class="tag">{t('STORES')}</span><h2>{t('Where you shopped')}</h2></div></div>
        {#each Object.entries(stats.byShop).sort((a,b) => b[1]-a[1]).slice(0,5) as [shop, total]}<div class="shop-row"><span>{shop}</span><strong>{rub(total)}</strong></div>{:else}<div class="empty compact"><ShoppingBasket size={23}/><p>{t('Stores from your receipts will appear here.')}</p></div>{/each}</article></section>
  {:else if page === 'receipts'}
    <section class="heading"><div><div class="eyebrow"><span></span> {t('JOURNAL')}</div><h1>{t('Receipts')}<span>.</span></h1><p>{t('Photos, OCR results, and purchase history.')}</p></div></section>
    {#if queue.length}<section class="card queue"><h2>{t('Phone upload queue')}</h2>
      {#each queue as item (item.id)}<div class="receipt-row"><span class="row-icon"><Camera size={18}/></span><div class="row-text"><strong>{t('Receipt photo')}</strong><small>{message(item.state === 'uploading' ? 'Uploading photo…' : item.state === 'retry' ? 'Checking upload status' : item.state === 'failed' ? (item.error || 'Upload failed') : 'Waiting for a connection')}</small></div>
      {#if item.state === 'failed'}<button class="secondary" onclick={() => {android.retry(item.id); queue = android.queue();}}>{t('Retry')}</button>{/if}
      <button class="icon" disabled={['uploading','retry'].includes(item.state)} aria-label={t('Remove photo from the queue')} onclick={() => {const error = android.discard(item.id); if(error) tell(error); queue = android.queue();}}><Trash2 size={18}/></button></div>{/each}</section>{/if}
    <section class="card"><label class="search"><Search size={20}/><input aria-label={t('Search receipts')} bind:value={query} placeholder={t('Store or product…')} maxlength="160"/>{#if query}<button class="icon" aria-label={t('Clear search')} onclick={() => query = ''}><X size={17}/></button>{/if}</label>
      {#if query}<p class="search-note">{t(remoteIds ? 'Server search · matches Russian word forms' : 'Local search · prefixes and typos')}</p>{/if}
      {#each matches as r (r.id)}{@render receiptRow(r)}{:else}<div class="empty"><ReceiptText size={26}/><p>{t(query ? 'No results' : 'Your receipts will appear here')}</p></div>{/each}
    </section>
  {:else if page === 'budgets'}
    <section class="heading"><div><div class="eyebrow"><span></span> {t('PLANNING')}</div><h1>{t('Spending limits')}<span>.</span></h1><p>{t('Monthly targets for purchases recorded in receipts.')}</p></div></section>
    <div class="budget-grid">{#each categories as c, i}
      {@const spent = thisMonth.byCategory[c] || 0}
      <article class="card limit"><div class="card-head"><h2>{category(c)}</h2><Target size={20}/></div>
      <strong>{rub(spent)} <small>{t('this month')}</small></strong><progress max={Math.max(1,budgets[c] || spent)} value={budgets[c] ? Math.min(spent,budgets[c]) : 0} style:--bar={spent > budgets[c] && budgets[c] ? '#ad683f' : colors[i]}></progress>
      <p>{budgets[c] ? t(spent > budgets[c] ? '{amount} over the limit' : '{amount} remaining', {amount:rub(Math.abs(spent-budgets[c]))}) : t('No limit set')}</p>
      {#if online}<form onsubmit={(e) => saveLimit(e,c)}><label>{t('Limit, ₽')}<input name="limit" type="number" min="0" max="1000000000" step="0.01" value={(budgets[c] || 0) / 100} required /></label><button class="secondary">{t('Save')}</button></form>{/if}
      </article>{/each}</div>
    <div class="banner advice"><CircleHelp size={21}/><div><strong>{t('How to set a limit')}</strong><p>{t('Start with typical spending in recent full months. Leave room for irregular purchases, and lower limits only where you’re ready to change your habits.')}</p></div></div>
  {:else}
    <section class="heading"><div><div class="eyebrow"><span></span> {t('PURCHASE HISTORY')}</div><h1>{t('Product prices')}<span>.</span></h1><p>{t('Compare unit prices paid on reviewed receipts.')}</p></div></section>
    <div class="dashboard-grid prices-grid"><section class="card prices-list"><label class="search"><Search size={20}/><input bind:value={productQuery} aria-label={t('Find a product')} placeholder={t('Find a product…')}/></label>
      {#each ideas as idea (productKey(idea))}
        {@const expanded = compactPrices && openProductKey === productKey(idea)}
        <button class="receipt-row price-row" class:expanded aria-expanded={compactPrices ? expanded : undefined} aria-controls={expanded ? 'inline-price-history' : undefined} onclick={(event) => showProduct(idea, event)}><span class="row-icon"><ShoppingBasket size={17}/></span><div class="row-text"><strong>{idea.name}</strong><small>{idea.unit ? unit(idea.unit) : t('per unit')}{idea.package_size ? ` · ${idea.package_size.amount.toLocaleString(locale)} ${unit(idea.package_size.unit)}` : ''}</small></div><ChevronRight class="price-caret" size={16}/></button>
        {#if expanded}<section id="inline-price-history" class="inline-prices" aria-label={t('Price history for {product}', {product:idea.name})}><span class="tag">{t('UNIT PRICE')}</span>{@render priceHistory()}</section>{/if}
      {:else}<div class="empty"><p>{t('No matching products on reviewed receipts.')}</p></div>{/each}
    </section>{#if !compactPrices}<section class="card price-details"><span class="tag">{t('UNIT PRICE')}</span><h2>{product?.name || t('Choose a product')}</h2>{@render priceHistory()}</section>{/if}</div>
  {/if}
</main>

{#snippet priceHistory()}
  {#if history.length}{#if rateUnit}<button class="secondary" type="button" onclick={() => normalizedPrices = !normalizedPrices}>{t(normalizedPrices ? 'Show price per pack' : 'Show price per {unit}', {unit:unit(rateUnit)})}</button>{/if}<p class="price-diff">{rub(history[0].price)}{#if normalizedPrices && rateUnit} / {unit(rateUnit)}{/if} <span>{history.length > 1 ? diff(percent(history[0].price,history[1].price)) : t('No baseline')}</span></p>
  {#if history.length > 1}<svg class="price-plot" viewBox="0 0 300 82" preserveAspectRatio="none" role="img" aria-label={t('Recent purchase prices in chronological order')}><line x1="5" x2="295" y1="74" y2="74" stroke="#e1e6d9"/><polyline points={pricePlot} fill="none" stroke="#506849" stroke-width="2.5" stroke-linejoin="round" stroke-linecap="round" vector-effect="non-scaling-stroke"/></svg>{/if}
  {#each history as h}<div class="shop-row"><span>{dateLabel(h.date)} · {h.shop}</span><strong>{rub(h.price)}</strong></div>{/each}{:else}<p class="muted">{t('Prices are compared only when the name, unit, and pack size match.')}</p>{/if}
{/snippet}

{#snippet receiptRow(r)}
  <button class="receipt-row" onclick={() => openReceipt(r)}><span class="row-icon"><ReceiptText size={18}/></span><div class="row-text"><strong>{r.shop || t('New receipt')}</strong><small>{dateLabel(r.purchased)}</small></div><span class="badge" class:checked={r.status === 'approved'}>{t(labels[r.status])}</span><strong class="row-total">{r.total == null ? '—' : rub(r.total)}</strong><ChevronRight size={16}/></button>
{/snippet}

{#if selected}
  <div class="veil"><div class="dialog wide" role="dialog" aria-modal="true" aria-label={t('Receipt details')} use:modal={() => {if (!detailBusy) selected = null;}}><div class="dialog-head"><div><span class="tag">{t('RECEIPT')} · {t(labels[selected.status])}</span><h2>{selected.shop || t('New receipt')}</h2></div><button class="icon" aria-label={t('Close')} disabled={detailBusy} onclick={() => selected = null}><X size={22}/></button></div>
    <div class="review-grid"><div class="receipt-source" class:with-ocr={Boolean(selected.raw)}>
      {#if selected.raw}<section class="ocr-panel" aria-label={t('Recognized OCR text')}><h3>{t('OCR text')}</h3>
        <!-- svelte-ignore a11y_no_noninteractive_tabindex (The OCR pane scrolls independently and needs keyboard focus.) -->
        <pre tabindex="0" aria-label={t('Recognized text')}>{selected.raw}</pre>
      </section>{/if}
      <section class="photo-panel" aria-label={t('Receipt photo')}><h3>{t('Receipt photo')}</h3>{#if online}<img src={android.photo(selected.id)} alt={t('Original receipt')}/>{:else}<div class="empty"><CloudOff size={23}/><p>{t('This photo is available on the server.')}</p></div>{/if}</section>
    </div>
      <form class="review-form" aria-label={t('Recognized receipt data')} onsubmit={(e) => {e.preventDefault(); modify('approve');}}>
        {#if selected.error}<p class="error">{message(selected.error)}</p>{/if}
        <fieldset disabled={!online || detailBusy}><div class="fields"><label>{t('Store')}<input bind:value={selected.shop} required maxlength="160"/></label><label>{t('Date and time')}<input type="datetime-local" bind:value={selected.purchased} required/></label><label>{t('Total, ₽')}<input type="number" min="0" step="0.01" required value={rubValue(selected.total)} oninput={(e) => selected.total = asMoney(e)}/></label></div>
          <div class="item-heading"><h3>{t('Line items')}</h3><button type="button" class="text-button" onclick={() => selected.items.push({name:'',quantity:'1',unit:'шт',unit_price:0,total:0,category:'Другое'})}><Plus size={16}/> {t('Add item')}</button></div>
          {#each selected.items as item, i}
            {@const suggested = suggestionFor(item)}
            {@const rate = unitRate(item)}
            <div class="item" class:needs-review={Boolean(item.ocr_warning || item.package_warning)}><div class="item-title">
              <GoodName bind:name={item.name} {goods} shop={selected.shop} label={t('Item {n}', {n:i+1})}
                heading={t('Previously purchased')} {category} choose={(good) => applySuggestion(item, good)}/>
              <button type="button" class="icon" aria-label={t('Remove item {n}', {n:i+1})} onclick={() => selected.items.splice(i,1)}><Trash2 size={16}/></button></div>
            {#if online && suggested}<div class="correction-suggestion"><div><small>{t(suggested.kind === 'exact' ? 'From previous receipts at this store' : 'Similar item — check the photo')}</small><strong>{suggested.name}</strong><span>{category(suggested.category)}</span></div><button class="secondary" type="button" onclick={() => applySuggestion(item,suggested)}>{t('Apply')}</button></div>{/if}
            <div class="item-fields"><label>{t('Qty')}<input bind:value={item.quantity} inputmode="decimal" required/></label><label>{t('Unit')}<input bind:value={item.unit} maxlength="16"/></label><label>{t('Price, ₽')}<input type="number" min="0" step="0.01" value={rubValue(item.unit_price)} oninput={(e) => item.unit_price = asMoney(e)} required/></label><label>{t('Amount, ₽')}<input type="number" min="0" step="0.01" value={rubValue(item.total)} oninput={(e) => item.total = asMoney(e)} required/></label><label>{t('Category')}<select bind:value={item.category}>{#each categories as c}<option value={c}>{category(c)}</option>{/each}</select></label></div>
            <div class="package-fields"><label>{t('Pack size')}<input type="number" min="1" max="100000" step="1" inputmode="numeric" value={item.package_size?.amount ?? ''} oninput={(e) => changePackage(item,e.currentTarget.valueAsNumber,item.package_size?.unit || item.measure_unit || 'г')}/></label><label>{t('Pack unit')}<select value={item.package_size?.unit || item.measure_unit || 'г'} onchange={(e) => changePackage(item,item.package_size?.amount,e.currentTarget.value)}><option value="г">{unit('г')}</option><option value="мл">{unit('мл')}</option></select></label>{#if rate}<small>{rub(rate.price)} / {unit(rate.unit)}</small>{/if}</div>
            {#if item.ocr_warning}<p class="error">{message(item.ocr_warning)}</p>{/if}
            {#if item.package_warning}<p class="error">{message(item.package_warning)}</p>{/if}
          </div>{/each}
          <div class="reconcile" class:needs-review={selected.total != null && selectedItemTotal !== selected.total}>
            <p class="muted"><strong>{t('Line-item total: {amount}.', {amount:rub(selectedItemTotal)})}</strong>{#if selected.total != null && selectedItemTotal === selected.total} {t('Matches the receipt total.')}{/if}</p>
            {#if selected.total != null && selectedItemTotal !== selected.total}<p class="error">{t('Difference from the receipt total: {amount}.', {amount:rub(Math.abs(selected.total - selectedItemTotal))})} {t(selectedItemTotal < selected.total ? 'Check for missing items. Any remainder will be saved as Other.' : 'Check the line amounts against the photo.')}</p>{/if}
          </div>
          <div class="form-actions"><button class="primary" type="submit">{t('Save and mark reviewed')}</button>{#if ['failed','review'].includes(selected.status)}<button type="button" class="secondary" onclick={() => modify('retry')}>{t('Retry OCR')}</button>{/if}<button type="button" class="danger" onclick={() => {detailError = ''; deletion.showModal();}}>{t('Delete receipt')}</button></div>
        </fieldset>{#if !online}<p class="muted">{t('Reconnect to make changes.')}</p>{/if}{#if detailError}<p class="error" role="alert">{message(detailError)}</p>{/if}
      </form>
    </div></div></div>
  <dialog class="deletion" bind:this={deletion} aria-labelledby="delete-heading" aria-describedby="delete-warning"
    onpointerdown={deletePointer} onpointerup={deletePointer} onpointercancel={deletePointer}
    oncancel={event => {if (detailBusy) event.preventDefault();}} onclose={() => deleteBackdrop = undefined}>
    <div>
      <h2 id="delete-heading">{t('Delete receipt')}</h2>
      <p id="delete-warning">{t('Delete the receipt and its original photo from the server?')}</p>
      {#if detailError}<p class="error" role="alert">{message(detailError)}</p>{/if}
      {#if !online}<p class="muted">{t('Reconnect to make changes.')}</p>{/if}
      <div class="form-actions">
        <button class="secondary" disabled={detailBusy} onclick={() => deletion.close()}>{t('Cancel')}</button>
        <button class="danger" disabled={!online || detailBusy} onclick={() => modify('delete')}>{t('Delete receipt')}</button>
      </div>
    </div>
  </dialog>
{/if}

{#if showSettings}
  <div class="veil"><div class="dialog" role="dialog" aria-modal="true" aria-label={t('Server connection')} use:modal={() => showSettings = false}><div class="dialog-head"><h2>{t('Home server')}</h2><button class="icon" aria-label={t('Close')} onclick={() => showSettings = false}><X size={22}/></button></div><form onsubmit={connect}><label>{t('Server address')}<input bind:value={server} placeholder="http://192.168.1.10:8080" type="url" required/></label><p class="muted">{t('The phone and server must be on the same trusted network.')}</p><button class="primary">{t('Connect')}</button></form></div></div>
{/if}

{#if notice}<div class="toast" role="status">{message(notice)}</div>{/if}

<style>
  .deletion { width: min(400px, calc(100% - 28px)); max-height: calc(100dvh - 28px); padding: 0; border: 0; border-radius: 16px; background: var(--paper); color: inherit; }
  .deletion::backdrop { background: #19241988; }
  .deletion > div { padding: 20px; }
  .deletion p { margin: 12px 0; line-height: 1.5; }
  .deletion .form-actions { justify-content: flex-end; }
  .deletion button { min-height: 48px; }
</style>
