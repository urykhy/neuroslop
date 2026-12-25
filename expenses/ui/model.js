export const rub = (value, locale = 'en-GB') => new Intl.NumberFormat(locale, {
  style: 'currency', currency: 'RUB', maximumFractionDigits: value % 100 ? 2 : 0,
}).format((value || 0) / 100);

export const normalize = (s = '') => s.toLowerCase().replaceAll('ё', 'е').trim();
export function newId() {
  if (crypto.randomUUID) return crypto.randomUUID();
  const b = crypto.getRandomValues(new Uint8Array(16));
  b[6] = (b[6] & 15) | 64;
  b[8] = (b[8] & 63) | 128;
  const hex = Array.from(b, n => n.toString(16).padStart(2, '0')).join('');
  return `${hex.slice(0,8)}-${hex.slice(8,12)}-${hex.slice(12,16)}-${hex.slice(16,20)}-${hex.slice(20)}`;
}
const words = (s) => normalize(s).match(/[а-яa-z0-9]+/g) || [];

function close(a, b) {
  if (b.startsWith(a)) return true;
  if (a.length < 4) return false;
  // Compare possible prefixes, allowing one insertion, deletion, substitution or transposition.
  return [a.length - 1, a.length, a.length + 1].some((n) => {
    const p = b.slice(0, n);
    let k = 0;
    while (k < a.length && a[k] === p[k]) k++;
    if (Math.abs(a.length - p.length) > 1) return false;
    if (a.length > p.length) return a.slice(k + 1) === p.slice(k);
    if (a.length < p.length) return a.slice(k) === p.slice(k + 1);
    return a.slice(k + 1) === p.slice(k + 1) ||
      (a[k] === p[k + 1] && a[k + 1] === p[k] && a.slice(k + 2) === p.slice(k + 2));
  });
}

export function localSearch(receipts, query) {
  const terms = words(query).slice(0, 12);
  return receipts.filter((r) => {
    const index = words([r.shop, ...r.items.map((i) => i.name)].join(' '));
    return terms.every((term) => index.some((w) => close(term, w)));
  });
}

export function knownGoods(receipts, editingId) {
  const goods = new Map();
  for (const receipt of receipts) {
    if (receipt.status !== 'approved' || receipt.id === editingId) continue;
    for (const {name, category} of receipt.items) {
      const key = normalize(name);
      if (!key) continue;
      const id = `${key}\0${category}`;
      if (!goods.has(id)) goods.set(id, {name, category, key, tokens:words(key), shops:new Set()});
      goods.get(id).shops.add(normalize(receipt.shop));
    }
  }
  return [...goods.values()];
}

export function goodHints(goods, query, shop) {
  const terms = words(query);
  if (!terms.length) return [];
  const key = normalize(query), store = normalize(shop);
  const matches = [];
  for (const good of goods) {
    if (good.key === key) continue;
    let score = 0, matched = 0, distinctive = false;
    for (const term of terms) {
      if (good.tokens.some(w => w.startsWith(term))) {
        score += 2;
        if (term.length >= 5 && /^[а-яa-z]+$/.test(term) && good.tokens.includes(term)) distinctive = true;
      } else if (!/^\d+$/.test(term) && good.tokens.some(w => close(term, w))) score++;
      else continue;
      matched++;
    }
    // Let a distinctive word survive stray OCR codes and abbreviations.
    if (matched < terms.length && !(terms.length > 2 && distinctive)) continue;
    matches.push({good, score:score * 4 + (good.key.startsWith(key) ? 2 : 0) + Number(good.shops.has(store))});
  }
  return matches.sort((a,b) => b.score - a.score).slice(0, 4).map(m => m.good);
}

export const monthKey = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;
export const dateOfMonth = (key) => new Date(`${key}-01T12:00:00`);
export const moveMonth = (key, n) => {const d = dateOfMonth(key); d.setMonth(d.getMonth() + n); return monthKey(d);};
export const monthLabel = (key, locale = 'en-GB') => dateOfMonth(key).toLocaleDateString(locale, {month:'long', year:'numeric'}).replace(' г.', '');
export const sum = (rs) => rs.reduce((acc, r) => acc + (r.total || 0), 0);
export const percent = (now, before) => before ? Math.round((now - before) / before * 1000) / 10 : null;

export function report(receipts, month, now = new Date()) {
  const selected = dateOfMonth(month);
  const len = new Date(selected.getFullYear(), selected.getMonth() + 1, 0).getDate();
  const partial = month === monthKey(now);
  const cutoff = partial ? now.getDate() : len;
  const approved = receipts.filter((r) => r.status === 'approved');
  const current = approved.filter((r) => r.purchased.slice(0, 7) === month && Number(r.purchased.slice(8, 10)) <= cutoff);
  const previous = approved.filter((r) => r.purchased.slice(0, 7) === moveMonth(month, -1) && (!partial || Number(r.purchased.slice(8, 10)) <= cutoff));
  const byCategory = Object.create(null), byShop = Object.create(null);
  for (const r of current) {
    byShop[r.shop] = Object.hasOwn(byShop, r.shop) ? byShop[r.shop] + r.total : r.total;
    let leftover = r.total;
    for (const i of r.items) {
      byCategory[i.category] = (byCategory[i.category] || 0) + i.total;
      leftover -= i.total;
    }
    byCategory['Другое'] = (byCategory['Другое'] || 0) + leftover;
  }
  const series = (rs) => {
    const days = new Map();
    for (const r of rs) { const day = +r.purchased.slice(8, 10); days.set(day, (days.get(day) || 0) + r.total); }
    return Array.from({length:len}, (_, k) => Array.from(days).reduce((a, [day, value]) => day <= (k === len - 1 && !partial ? 31 : k + 1) ? a + value : a, 0));
  };
  return {current, previous, total:sum(current), baseline:sum(previous), byCategory, byShop, cutoff, series:series(current), oldSeries:series(previous)};
}

export const packageKey = (size) => size ? `${size.amount}${size.unit}` : '';

export function unitRate(item) {
  if (item.unit_price == null) return null;
  if (/^кг$/i.test(item.unit?.trim())) return {price:item.unit_price, unit:'кг'};
  if (/^л$/i.test(item.unit?.trim())) return {price:item.unit_price, unit:'л'};
  const size = item.package_size;
  if (!size || !size.amount) return null;
  return {price:Math.round(item.unit_price * 1000 / size.amount), unit:size.unit === 'мл' ? 'л' : 'кг'};
}

export function productHistory(receipts, name, unit, size) {
  return receipts.filter((r) => r.status === 'approved').flatMap((r) => r.items.filter((i) =>
    normalize(i.name) === normalize(name) && normalize(i.unit) === normalize(unit) && i.unit_price > 0 &&
    packageKey(i.package_size) === packageKey(size)
  ).map((i) => ({date:r.purchased, shop:r.shop, price:i.unit_price, rate:unitRate(i)}))).sort((a,b) => b.date.localeCompare(a.date));
}
