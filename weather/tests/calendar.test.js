import assert from 'node:assert/strict';
import test from 'node:test';
import { calendarDay, holidayRegion } from '../src/calendar.js';
import { displayTemperature } from '../src/temperature.js';

test('the forecast country takes priority over time zone, including unsupported countries', () => {
  assert.equal(holidayRegion('BY', 'Europe/Moscow'), 'BY');
  assert.equal(holidayRegion('CA', 'America/New_York'), undefined);
  assert.equal(calendarDay('2026-07-03', holidayRegion('BY')).holiday, 'Independence Day');
  assert.equal(calendarDay('2026-07-03', holidayRegion('RU')).holiday, undefined);
});

test('GPS and legacy places use the forecast zone or weekends only', () => {
  assert.equal(holidayRegion(undefined, 'Europe/Minsk'), 'BY');
  assert.equal(holidayRegion(undefined, 'Asia/Vladivostok'), 'RU');
  assert.equal(holidayRegion(undefined, 'Europe/London'), 'GB');
  assert.equal(holidayRegion(undefined, 'America/Los_Angeles'), 'US');
  assert.deepEqual(calendarDay('2026-07-04', holidayRegion(undefined, 'America/Toronto')), { weekend: true, holiday: undefined });
});

test('weekends and fixed holidays are marked independently on the supplied calendar date', () => {
  assert.deepEqual(calendarDay('2026-05-09', 'RU'), { weekend: true, holiday: 'Victory Day' });
  assert.deepEqual(calendarDay('2026-05-09', 'US'), { weekend: true, holiday: undefined });
  assert.deepEqual(calendarDay('2027-01-07', 'RU'), { weekend: false, holiday: 'Orthodox Christmas' });
  assert.deepEqual(calendarDay('2026-12-25', 'US'), { weekend: false, holiday: 'Christmas Day' });
  assert.equal(calendarDay('2026-07-03', 'US').holiday, undefined);
});

test('movable holidays use the selected calendar’s dates', () => {
  assert.equal(calendarDay('2026-04-03', 'GB').holiday, 'Good Friday');
  assert.equal(calendarDay('2026-04-06', 'GB').holiday, 'Easter Monday');
  assert.equal(calendarDay('2026-04-07', 'GB').holiday, undefined);
  assert.equal(calendarDay('2026-05-25', 'US').holiday, 'Memorial Day');
  assert.equal(calendarDay('2026-11-26', 'US').holiday, 'Thanksgiving');
});

test('temperature tint follows the displayed value and leaves zero or unavailable values neutral', () => {
  assert.deepEqual(displayTemperature(2, 'metric'), { text: '2°', tone: 'warm' });
  assert.deepEqual(displayTemperature(-2, 'metric'), { text: '-2°', tone: 'cold' });
  assert.deepEqual(displayTemperature(-0.2, 'metric'), { text: '0°', tone: 'neutral' });
  assert.deepEqual(displayTemperature(-2, 'imperial'), { text: '28°', tone: 'warm' });
  assert.deepEqual(displayTemperature(null, 'metric'), { text: '—', tone: 'neutral' });
});
