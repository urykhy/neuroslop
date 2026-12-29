import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { preview } from 'vite';
const { chromium } = createRequire(import.meta.url)('../.dev/browser/node_modules/playwright');

const browser = await chromium.launch({executablePath: process.env.CHROME_BIN});
const server = await preview({preview: {host:'127.0.0.1', port:0}});
try {
  for (const [width, height] of [[1200,820],[360,640],[360,340]]) {
    const page = await browser.newPage({viewport:{width,height}});
    page.setDefaultTimeout(5000);
    const errors = [], changes = [];
    page.on('pageerror', e => errors.push(e.message));
    const item = {ocr_id:'a', name:'Хле6 зерновой', category:'Другое', unit:'шт', package_size:{amount:350,unit:'г'},
      quantity:'1', total:9600, unit_price:9600};
    const receipt = {id:'sample', shop:'Market', status:'review', purchased:'2026-01-03T11:00', total:105600,
      items:[item, {...item, ocr_id:'b', unit_price:96000, total:96000}]};
    const hint = {name:'Хлеб зерновой', category:'Продукты', kind:'exact'};
    const counts = {receipts:2,items:4,name:3,added:1,removed:0,offered:2,kept:1};
    let release, delayed = false;
    const wait = new Promise(resolve => release = resolve);
    await page.route('**/api/**', async route => {
      const request = route.request();
      switch (new URL(request.url()).pathname) {
        case '/api/snapshot': return route.fulfill({json:{receipts:[receipt], categories:['Продукты','Другое'], budgets:{},
          quality:{total:counts, periods:[{...counts, month:'2026-01', version:'1'}]}}});
        case '/api/receipt':
          if (delayed) await wait;
          return route.fulfill({json:{...receipt, suggestions:{a:hint,b:hint}, recognition:{
            a:{confidence:96,reviews:2,prefill:true}, b:{confidence:91,reviews:2,unusual_price:true,typical_price:9500}}}});
        case '/api/change': changes.push(request.postDataJSON()); return route.fulfill({json:{ok:true}});
        default: return route.abort();
      }
    });
    await page.goto(server.resolvedUrls.local[0]);
    const button = name => page.getByRole('button',{name,exact:typeof name === 'string'});
    await button('Receipts').click();
    await page.getByText('Recognition quality',{exact:true}).click();
    await page.getByText('3/4',{exact:true}).waitFor();
    await page.getByLabel('Review period and OCR version').selectOption({index:1});
    await button(/Market/).click();
    const first = page.getByRole('combobox',{name:'Item 1',exact:true});
    await button('Undo').waitFor();
    assert.equal(await first.inputValue(),hint.name);
    await page.getByText(/Recent median/).waitFor();
    await button('Undo').click();
    assert.equal(await first.inputValue(),item.name);
    await button('Apply').first().click();
    assert.equal(await first.inputValue(),hint.name);
    await page.getByLabel('Store',{exact:true}).fill('Elsewhere');
    assert.equal(await first.inputValue(),item.name);
    assert.equal(await button('Apply').count(),0);
    await page.evaluate(() => window.ledgerBack());
    assert.deepEqual(changes,[]);
    delayed = true;
    await button(/Market/).click();
    await first.fill('Edited before reply');
    release();
    await page.getByText(/Recent median/).waitFor();
    assert.equal(await first.inputValue(),'Edited before reply');
    await button('Save and mark reviewed').click();
    await page.getByText('Receipt saved').waitFor();
    assert.equal(changes[0].items[0].name,'Edited before reply');
    assert.equal(changes[0].items[1].unit_price,96000);
    assert.deepEqual(changes[0].suggestions.a,hint);
    assert.deepEqual(errors,[]);
    await page.close();
  }
  console.log('Recognition: report, prefill, undo, shop changes, price warning, delayed replies and approval passed');
} finally {
  await browser.close();
  server.httpServer.close();
}
