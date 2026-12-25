import test from 'node:test';
import assert from 'node:assert/strict';
import { localSearch, percent, report, productHistory, unitRate, knownGoods, goodHints } from '../ui/model.js';

test('editing hints use approved goods, prioritise the shop and tolerate noisy OCR', () => {
  const row = (id, name, shop, status = 'approved') => ({id, shop, status, items:[{name, category:'Продукты'}]});
  const goods = knownGoods([
    row('1', 'Вода минеральная', 'Б'), row('2', 'Вода боржоми', 'А'), row('3', 'ВОДА БОРЖОМИ', 'Б'),
    row('4', 'Вода сырая', 'А', 'review'), row('editing', 'Вода из этого чека', 'А'),
  ], 'editing');
  const names = text => goodHints(goods, text, 'А').map(g => g.name);
  assert.deepEqual(names('вод'), ['Вода боржоми', 'Вода минеральная']);
  assert.deepEqual(names('вода бор'), ['Вода боржоми']);
  assert.deepEqual(names('боржмои'), ['Вода боржоми']);
  assert.deepEqual(names('5917Вода БОРЖОМИ мин .гидрокар'), ['Вода боржоми']);
  assert.deepEqual(names(''), []);
});

const receipt = (id, date, total, status = 'approved') => ({id, purchased:date, total, status, shop:'Перекрёсток',
  items:[{name:'Яблоки 1 кг', unit:'шт', total:total-50, unit_price:total-50, category:'Продукты'}]});

test('offline search supports prefix, transposition, and ё', () => {
  const data = [receipt('a','2026-12-10',200)];
  assert.equal(localSearch(data, 'ябл перeкр').length, 1);
  assert.equal(localSearch(data, 'яблкои перекресток').length, 1);
  assert.equal(localSearch(data, 'манго').length, 0);
});

test('rates use package size rather than item count or weighed quantity', () => {
  assert.deepEqual(unitRate({unit_price:19999, unit:'шт', package_size:{amount:750,unit:'мл'}, quantity:'2'}), {price:26665,unit:'л'});
  assert.deepEqual(unitRate({unit_price:26999, unit:'шт', package_size:{amount:450,unit:'г'}}), {price:59998,unit:'кг'});
  assert.deepEqual(unitRate({unit_price:29999, unit:'кг', quantity:'0.352'}), {price:29999,unit:'кг'});
});

test('charts use approved receipts and compare MTD to matching days', () => {
  const data = [receipt('a','2026-12-10',200), receipt('b','2026-11-10',100), receipt('c','2026-11-20',300), receipt('d','2026-12-01',400,'review')];
  const r = report(data,'2026-12',new Date(2026,11,14));
  assert.equal(r.total,200);
  assert.equal(r.baseline,100);
  assert.equal(r.byCategory['Другое'],50);
  assert.equal(percent(r.total,r.baseline),100);
  assert.equal(percent(200,0),null);
  assert.equal(productHistory(data,'яблоки 1 кг','шт').length,3);
});
