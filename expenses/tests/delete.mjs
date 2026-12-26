import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { preview } from 'vite';
const { chromium } = createRequire(import.meta.url)('../.dev/browser/node_modules/playwright');

const browser = await chromium.launch({executablePath: process.env.CHROME_BIN});
const server = await preview({preview: {host: '127.0.0.1', port: 0}});
try {
  const page = await browser.newPage({viewport: {width: 360, height: 640}});
  page.setDefaultTimeout(5000);
  const changes = [];
  const receipt = {id: 'demo', shop: 'Sample shop', status: 'review', total: 1200, items: [], purchased: '2026-01-03T11:00'};
  let release;
  const pending = new Promise(resolve => release = resolve);
  await page.route('**/api/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path === '/api/snapshot') return route.fulfill({json: {
      receipts: changes.length < 2 ? [receipt] : [], categories: [], budgets: {},
    }});
    if (path === '/api/receipt') return route.fulfill({json: receipt});
    if (path !== '/api/change') return route.abort();
    changes.push(request.postDataJSON());
    if (changes.length === 1) return route.fulfill({status: 409, body: 'Please retry'});
    await pending;
    await route.fulfill({json: {}});
  });
  await page.goto(server.resolvedUrls.local[0]);
  const button = name => page.getByRole('button', {name, exact: true});
  await button('Receipts').click();
  await page.getByRole('button', {name: /Sample shop/}).click();
  const store = page.getByLabel('Store', {exact: true});
  await store.fill('Unsaved edit');
  const confirm = page.getByRole('dialog', {name: 'Delete receipt'});
  const open = async () => {
    await button('Delete receipt').click();
    await confirm.getByText(/original photo/).waitFor();
  };
  const back = () => page.evaluate(() => window.ledgerBack());
  for (const dismiss of [() => button('Cancel').click(), back, () => page.keyboard.press('Escape'), () => page.mouse.click(2, 2)]) {
    await open();
    await dismiss();
    await confirm.waitFor({state: 'hidden'});
    assert.equal(await store.inputValue(), 'Unsaved edit');
    assert.deepEqual(changes, []);
  }
  await open();
  const remove = confirm.getByRole('button', {name: 'Delete receipt'});
  await remove.click();
  await confirm.getByText('Please retry').waitFor();
  await remove.click();
  assert.equal(await back(), true);
  assert.ok(await remove.isDisabled());
  release();
  await page.getByText('Receipt deleted').waitFor();
  assert.deepEqual(changes, [{action: 'delete'}, {action: 'delete'}]);
  assert.equal(await page.getByRole('dialog').count(), 0);
  console.log('Receipt deletion: cancel, Back, Escape, backdrop, failure, retry and commit passed');
} finally {
  await browser.close();
  await server.close();
}
