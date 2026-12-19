import assert from 'node:assert/strict';
import test from 'node:test';
import { dayKey, forecastView, shouldAutoRefresh, wetType } from '../src/weather.js';
import { afterMidnight, beforeMidnight, fixture } from './fixtures/forecast.js';

test('automatic downloads wait an hour after a successful forecast or failed attempt, even across local midnight', () => {
  const record = fixture();
  const hour = 60 * 60 * 1000;
  assert.equal(shouldAutoRefresh(record, null, afterMidnight), false);
  assert.equal(shouldAutoRefresh(record, null, beforeMidnight + hour - 1), false);
  assert.equal(shouldAutoRefresh(record, null, beforeMidnight + hour), true);
  assert.equal(shouldAutoRefresh(null, beforeMidnight, afterMidnight), false);
  assert.equal(shouldAutoRefresh(null, beforeMidnight, beforeMidnight + hour), true);
  const { daily, ...widgetOnly } = record.data;
  assert.equal(shouldAutoRefresh({ ...record, data: widgetOnly }, null, afterMidnight), true);
});

test('cached forecasts roll over at the city’s midnight even when the cache is only minutes old', () => {
  const cache = fixture();
  const previous = forecastView(cache, beforeMidnight);
  assert.equal(previous.todayKey, '2026-12-19');
  assert.equal(previous.daily.length, 11);
  assert.equal(previous.current.temperature_2m, 22);
  assert.equal(previous.stale, false);

  const next = forecastView(cache, afterMidnight);
  assert.equal(next.todayKey, '2026-12-20');
  assert.equal(next.daily[0].key, previous.daily[1].key);
  assert.equal(next.today.temperature_2m_min, 13);
  assert.equal(next.todayHours[0].time, previous.tomorrowHours[0].time);
  assert.equal(next.current.temperature_2m, 17);
  assert.equal(next.stale, true);
});

test('past the last cached date, no prior day is reused for current, daily or hourly conditions', () => {
  const view = forecastView(fixture(), afterMidnight + 10 * 86400000);
  assert.equal(view.current, null);
  assert.equal(view.today, undefined);
  assert.deepEqual(view.daily, []);
  assert.deepEqual(view.todayHours, []);
  assert.deepEqual(view.tomorrowHours, []);
});

test('today begins at the current local hour and tomorrow still starts at midnight', () => {
  const cache = fixture();
  const now = Date.parse('2026-12-19T03:27:00Z'); // 14:27 in Sydney.
  const view = forecastView(cache, now);
  assert.equal(view.todayHours[0].time, Date.parse('2026-12-19T03:00:00Z') / 1000);
  assert.equal(view.todayHours.length, 10);
  assert.equal(view.tomorrowHours[0].time, Date.parse('2026-12-19T13:00:00Z') / 1000);
  assert.equal(view.tomorrowHours.length, 24);
});

test('an hour that ends exactly now is not shown in today’s forecast', () => {
  const now = Date.parse('2026-12-19T03:00:00Z');
  assert.equal(forecastView(fixture(), now).todayHours[0].time, now / 1000);
});

test('a saved rain estimate uses the start of the preceding hourly accumulation interval', () => {
  const cache = fixture();
  cache.data.hourly.rain[26] = 0.4;
  const view = forecastView(cache, afterMidnight);
  assert.deepEqual(view.notice, { type: 'Rain', time: Date.parse('2026-12-19T14:00:00Z') / 1000, soon: false });
});

test('precipitation starting exactly six hours ahead does not trigger a notice', () => {
  const cache = fixture();
  cache.data.hourly.snowfall[31] = 0.2;
  const start = afterMidnight - 5 * 60000;
  assert.equal(forecastView(cache, start).notice, null);
  assert.equal(forecastView(cache, start + 60000).notice.type, 'Snow');
});

test('precipitation already falling does not trigger an onset banner', () => {
  const cache = fixture();
  cache.data.current.weather_code = 73;
  cache.data.hourly.snowfall[25] = 0.2;
  assert.equal(forecastView(cache, beforeMidnight).notice, null);
  assert.equal(wetType({ rain: 0, snowfall: 1, precipitation: 2 }), 'Snow');
  assert.equal(wetType({ rain: 1, snowfall: 1, precipitation: 2 }), 'Rain and snow');
});

test('daily API dates use the response offset, while the current day follows the zone after DST', () => {
  const cache = fixture();
  const localMidnight = Date.parse('2026-04-04T13:00:00Z') / 1000;
  cache.data.daily.time = [localMidnight, localMidnight + 86400];
  const now = Date.parse('2026-04-05T14:05:00Z');
  assert.equal(dayKey(now / 1000, cache.data.timezone), '2026-04-06');
  const view = forecastView(cache, now);
  assert.equal(view.today.key, '2026-04-06');
  assert.equal(view.today.temperature_2m_min, 13);
});
