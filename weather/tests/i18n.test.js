import assert from 'node:assert/strict';
import test from 'node:test';
import { translator } from '../src/i18n.js';
import { condition } from '../src/weather.js';

test('all supported weather codes have Russian condition labels', () => {
  const ru = translator('ru');
  for (const code of [0, 1, 2, 3, 45, 48, 51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 71, 73, 75, 77, 80, 81, 82, 85, 86, 95, 96, 99]) {
    assert.match(ru(condition(code).label), /[а-яё]/iu, `Weather code ${code}`);
  }
});

test('notices interpolate the localized condition and time', () => {
  const ru = translator('ru');
  assert.equal(ru('{type} expected around {time}', { type: ru('Snow'), time: '18:30' }), 'Снег — около 18:30');
  assert.equal(translator('en')('{type} expected around {time}', { type: 'Snow', time: '6:30 PM' }), 'Snow expected around 6:30 PM');
});
