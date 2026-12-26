export const sources = {
  RU: 'https://www.calend.ru/work/',
  BY: 'https://www.calend.ru/work/belorus/',
};

// Calend.ru snapshots: exceptions to a normal Monday–Friday week.
export const bundled = {
  RU: {
    2026: { off: '01-01 01-02 01-05 01-06 01-07 01-08 01-09 02-23 03-09 05-01 05-11 06-12 11-04 12-31', short: '04-30 05-08 06-11 11-03', work: '' },
    2027: { off: '01-01 01-04 01-05 01-06 01-07 01-08 02-22 02-23 03-08 05-03 05-10 06-14 11-04 11-05 12-31', short: '04-30 06-11 11-03', work: '02-20' },
  },
  BY: {
    2026: { off: '01-01 01-02 01-07 04-20 04-21 05-01 07-03 12-25', short: '01-06 04-25 04-30 05-08 07-02 11-06 12-24', work: '' },
    2027: { off: '01-01 01-07 03-08 05-10 05-11', short: '01-06 04-30 05-08 07-02 12-24 12-31', work: '' },
  },
};

// Treat remote HTML strictly as text. Never mount it or load embedded resources.
export function parseCalendar(html, region) {
  const country = region === 'RU' ? 'Россия' : 'Беларусь';
  const years = {};
  const sections = html.split(/<h1>Производственный календарь на (\d{4}) год<\/h1>/i);
  const title = sections[0].match(/<title>(Россия|Беларусь) - производственный календарь на (\d{4}) год\s*<\/title>/i);
  if (title?.[1] !== country) return years;
  for (let i = 0; i < sections.length; i += 2) {
    const year = Number(i ? sections[i - 1] : title[2]);
    const date = new Date(Date.UTC(year, 0, 1));
    const off = [], short = [], work = [];
    const cells = sections[i].matchAll(/<td class="day( col5| col6)?" day="(\d+)" month="(\d+)">(\d+)<\/td>/g);
    let valid = true;
    for (const [, style, day, month, text] of cells) {
      if (day !== text || +day !== date.getUTCDate() || +month !== date.getUTCMonth() + 1 || date.getUTCFullYear() !== year ||
          (month === '1' && day === '1' && style !== ' col5')) {
        valid = false;
        break;
      }
      const key = date.toISOString().slice(5, 10);
      const weekend = [0, 6].includes(date.getUTCDay());
      if (style === ' col6') short.push(key);
      else if (style === ' col5' && !weekend) off.push(key);
      else if (!style && weekend) work.push(key);
      date.setUTCDate(date.getUTCDate() + 1);
    }
    if (valid && date.getUTCFullYear() === year + 1 && off.length && off.length < 40 && work.length < 20) {
      years[year] = { off: off.join(' '), short: short.join(' '), work: work.join(' ') };
    }
  }
  return years;
}

const dayMs = 86400000;
const storageKey = region => `daybreak-calendar-v1-${region}`;

export function readCalendar(region) {
  try {
    const saved = JSON.parse(localStorage.getItem(storageKey(region)));
    if (saved && saved.years && Object.values(saved.years).every(year =>
      ['off', 'short', 'work'].every(key => typeof year[key] === 'string'))) return saved;
  } catch { /* Storage unavailable or damaged. */ }
  return { years: {} };
}

export async function refreshCalendar(region, year, saved, now) {
  const interval = saved.failed ? dayMs : 7 * dayMs;
  if (saved.year === year && now >= saved.checked && now - saved.checked < interval) return saved;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 15000);
  let next = { ...saved, year, checked: now, failed: true };
  try {
    const response = await fetch(`/calendar/${region}`, { signal: controller.signal, cache: 'no-store' });
    if (!response.ok) throw new Error('Calendar unavailable');
    const years = parseCalendar(await response.text(), region);
    if (years[year]) next = { year, checked: now, years: { ...saved.years, ...years } };
  } catch { /* Keep the last complete calendar and retry tomorrow. */ }
  finally { clearTimeout(timer); }
  try { localStorage.setItem(storageKey(region), JSON.stringify(next)); } catch { /* Use in memory. */ }
  return next;
}
