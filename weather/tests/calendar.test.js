import assert from 'node:assert/strict';
import test from 'node:test';
import { calendarDay, holidayRegion } from '../src/calendar.js';
import { displayTemperature } from '../src/temperature.js';

test('automatic holidays follow the language, and manual selection overrides it', () => {
  assert.equal(holidayRegion('auto', 'ru', 'ru-RU'), 'RU');
  assert.equal(holidayRegion('auto', 'en', 'en-GB'), 'GB');
  assert.equal(holidayRegion('auto', 'en', 'en-US'), 'US');
  assert.equal(holidayRegion('GB', 'ru', 'ru-RU'), 'GB');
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
