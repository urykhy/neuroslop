import test from 'node:test';
import assert from 'node:assert/strict';
import { calendarDay } from '../src/calendar.js';
import { parseCalendar, readCalendar, refreshCalendar } from '../src/workCalendar.js';

function cells(year) {
  let html = '';
  const date = new Date(Date.UTC(year, 0, 1));
  while (date.getUTCFullYear() === year) {
    const day = date.getUTCDate();
    const month = date.getUTCMonth() + 1;
    const off = [0, 6].includes(date.getUTCDay()) || (month === 1 && day <= 3);
    const style = month === 2 && day === 29 ? ' col6' : off ? ' col5' : '';
    html += `<td class="day${style}" day="${day}" month="${month}">${day}</td>`;
    date.setUTCDate(day + 1);
  }
  return html;
}

const title = '<title>Беларусь - производственный календарь на 2028 год  </title>';
const page = title + cells(2028) + '<h1>Производственный календарь на 2029 год</h1>' + cells(2029);

test('work calendars isolate years, including leap days, and reject incomplete or unexpected grids', () => {
  const valid = parseCalendar(page, 'BY');
  assert.equal(valid[2028].short, '02-29');
  assert.equal(valid[2029].off, '01-01 01-02 01-03');
  assert.deepEqual(parseCalendar(page, 'RU'), {});
  assert.deepEqual(parseCalendar(page.slice(0, -10), 'BY'), { 2028: valid[2028] });
  for (const broken of ['day="28" month="2"', 'class="day unknown"', '']) {
    const html = page.replace('day="29" month="2"', broken);
    assert.deepEqual(parseCalendar(html, 'BY'), { 2029: valid[2029] });
  }
});

test('bundled transfers override weekends without mixing countries or years', () => {
  assert.equal(calendarDay('2026-04-20', 'BY').holiday, 'Day off');
  assert.equal(calendarDay('2026-04-20', 'RU').holiday, undefined);
  assert.equal(calendarDay('2026-04-21', 'BY').holiday, 'Radonitsa');
  assert.deepEqual(calendarDay('2026-04-25', 'BY'), { weekend: false, work: 'Shortened workday' });
  assert.equal(calendarDay('2026-12-31', 'RU').holiday, 'Day off');
  assert.deepEqual(calendarDay('2027-02-20', 'RU'), { weekend: false, work: 'Working weekend' });
  assert.equal(calendarDay('2028-02-29', 'BY', parseCalendar(page, 'BY')).work, 'Shortened workday');
});

test('refresh persists complete years, waits a week, retains stale data on failure and retries after a day', async t => {
  const data = new Map();
  Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: {
    getItem: key => data.get(key), setItem: (key, value) => data.set(key, value),
  } });
  t.after(() => delete globalThis.localStorage);
  let html = page;
  const request = t.mock.method(globalThis, 'fetch', async () => new Response(html));
  const day = 86400000;
  const update = (now, year = '2028') => refreshCalendar('BY', year, readCalendar('BY'), now);
  const saved = await update(0);
  assert.equal(saved.years[2028].short, '02-29');
  assert.deepEqual(readCalendar('RU').years, {});
  assert.deepEqual(await update(7 * day - 1), saved);
  assert.equal(request.mock.callCount(), 1);
  html = '<html>Unavailable</html>';
  assert.equal((await update(7 * day)).failed, true);
  assert.deepEqual((await update(8 * day - 1)).years, saved.years);
  assert.equal(request.mock.callCount(), 2);
  html = page;
  await update(8 * day);
  await update(8 * day + 1, '2029');
  assert.equal(request.mock.callCount(), 4);
});
