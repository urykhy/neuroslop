// Optional real-browser smoke test against an isolated server where the sample receipt is uploaded.
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { readFile } from 'node:fs/promises';
const require = createRequire(import.meta.url);
const { chromium } = require('../.dev/browser/node_modules/playwright');
const { TEST_URL = 'http://127.0.0.1:18765', CHROME_BIN } = process.env;
const browser = await chromium.launch({executablePath:CHROME_BIN || undefined, args:['--no-proxy-server']});
const context = await browser.newContext({viewport:{width:1366,height:900}, locale:'ru-RU'});
const page = await context.newPage();
const errors = [];
page.on('pageerror', e => errors.push(e.message));
try {
  await page.goto(TEST_URL);
  await page.getByRole('combobox', {name:'Interface language'}).selectOption('ru');
  await page.getByText('Сервер доступен', {exact:true}).waitFor();
  await page.getByRole('button', {name:'Чеки', exact:true}).click();
  await page.getByRole('button', {name:/Перекрёсток.*На проверку/}).waitFor({timeout:40000});
  await page.getByRole('button', {name:/Перекрёсток.*На проверку/}).click();
  const editor = page.getByRole('dialog');
  assert.equal(await editor.getByLabel('Итого, ₽').inputValue(), '2831.84');
  assert.equal(await editor.getByLabel(/Товар \d+/).count(), 14);
  await editor.getByText(/Совпадает с итогом чека/).waitFor();
  const form = editor.getByRole('form', {name:'Распознанные данные чека'});
  const rawOCR = editor.getByRole('region', {name:'Распознанный текст OCR'});
  const photo = editor.getByAltText('Оригинал чека');
  await rawOCR.waitFor();
  await photo.evaluate(img => img.decode());
  for (const width of [1366,390]) {
    await page.setViewportSize({width,height:900});
    const fixed = [await rawOCR.boundingBox(), await photo.boundingBox()];
    assert.ok(fixed[0].x + fixed[0].width <= fixed[1].x);
    assert.ok(await form.evaluate(el => {el.scrollTop = el.scrollHeight; return el.scrollTop > 0;}));
    assert.deepEqual([await rawOCR.boundingBox(), await photo.boundingBox()], fixed);
    await form.evaluate(el => el.scrollTop = 0);
  }
  await page.setViewportSize({width:1366,height:900});
  await editor.getByLabel('Товар 1', {exact:true}).fill('Яблоки красные 1 кг');
  await editor.getByLabel('Категория').first().selectOption('Продукты');
  await editor.getByRole('button', {name:'Сохранить и проверить'}).click();
  await page.getByRole('button', {name:/Перекрёсток.*Проверен/}).waitFor();
  await page.getByLabel('Поиск чеков').fill('яблоками');
  await page.getByText(/Поиск на сервере/).waitFor();
  await page.getByRole('button', {name:/Перекрёсток.*Проверен/}).waitFor();
  await page.getByRole('button', {name:'Обзор', exact:true}).click();
  const monthShown = await page.locator('.month span').textContent();
  await page.getByRole('button', {name:'Предыдущий месяц'}).click();
  assert.notEqual(await page.locator('.month span').textContent(), monthShown);
  await page.getByRole('button', {name:'Текущий месяц',exact:true}).click();
  assert.equal(await page.locator('.month span').textContent(), monthShown);
  await page.getByText(/2\s831,84/).first().waitFor();
  await page.getByRole('status').waitFor({state:'hidden',timeout:8000});
  await page.screenshot({path:'.dev/overview-desktop.png',fullPage:true});
  await page.setViewportSize({width:390,height:844});
  await page.screenshot({path:'.dev/overview-mobile.png',fullPage:true});
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
  await context.setOffline(true);
  await page.getByText('Локальные данные', {exact:false}).waitFor({timeout:15000});
  await page.getByRole('button', {name:'Чеки', exact:true}).click();
  await page.getByLabel('Поиск чеков').fill('яблкои');
  await page.getByRole('button', {name:/Перекрёсток.*Проверен/}).click();
  assert.equal(await page.getByRole('button', {name:'Сохранить и проверить'}).isDisabled(), true);
  await context.setOffline(false);
  await page.getByRole('button', {name:'Закрыть', exact:true}).click();
  await page.getByLabel('Поиск чеков').fill('');
  const repeated = await context.request.post(`${TEST_URL}/api/upload`, {
    headers:{'Content-Type':'image/jpeg'}, data:await readFile('IMG_20261214_203114.jpg'),
  });
  assert.ok(repeated.ok());
  const newReceipt = page.getByRole('button', {name:/Перекрёсток.*На проверку/});
  await newReceipt.waitFor({timeout:50000});
  await newReceipt.click();
  const apply = editor.getByRole('button', {name:'Применить',exact:true});
  await apply.waitFor();
  const firstItem = editor.getByLabel('Товар 1', {exact:true});
  assert.notEqual(await firstItem.inputValue(), 'Яблоки красные 1 кг');
  const unitPrice = await editor.getByLabel('Цена, ₽').first().inputValue();
  await apply.click();
  assert.equal(await firstItem.inputValue(), 'Яблоки красные 1 кг');
  assert.equal(await editor.getByLabel('Цена, ₽').first().inputValue(), unitPrice);
  assert.deepEqual(errors, []);
  console.log('Browser smoke passed: review, stationary photo/OCR, correction memory, online morphology, offline search and write lock');
} finally {
  await browser.close();
}
