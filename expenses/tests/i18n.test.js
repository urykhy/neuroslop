import assert from 'node:assert/strict';
import test from 'node:test';
import { categoryName, localeFor, readLanguage, storeLanguage, translate, translateMessage, unitName } from '../ui/i18n.js';
import { monthLabel, rub } from '../ui/model.js';

test('English is the default and an explicit choice takes precedence', () => {
  const values = new Map();
  const storage = {getItem: key => values.get(key), setItem: (key, value) => values.set(key, value)};
  assert.equal(readLanguage(storage), 'en');
  storeLanguage(storage, 'ru');
  assert.equal(readLanguage(storage), 'ru');
  storeLanguage(storage, 'en');
  assert.equal(readLanguage(storage), 'en');
});

test('interpolates messages and formats dates and RUB without changing the amount', () => {
  assert.equal(translate('ru', 'Item {n}', {n:14}), 'Товар 14');
  assert.equal(translate('en', 'Item {n}', {n:14}), 'Item 14');
  assert.equal(translate('en', 'Uncatalogued English text'), 'Uncatalogued English text');
  assert.equal(translateMessage('ru', 'Server rejected the photo (413)'), 'Сервер отклонил фото (413)');
  assert.equal(translateMessage('en', 'Сервер отклонил фото (413)'), 'Server rejected the photo (413)');
  assert.equal(categoryName('en', 'Продукты'), 'Groceries');
  assert.equal(unitName('ru', 'мл'), 'мл');
  assert.equal(unitName('en', 'мл'), 'mL');
  assert.equal(monthLabel('2026-12', localeFor('en')), 'December 2026');
  assert.match(rub(283184, localeFor('en')), /RUB\s*2,831\.84/);
  assert.match(rub(283184, localeFor('ru')), /2\s831,84\s₽/);
});
