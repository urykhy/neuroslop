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

  const item = {unit:'шт', package_size:null, unit_price:400, total:400, category:'Другое'};
  const items = ['Milk', 'Mlk', 'Other', 'Milkk'].map(name => ({...item, name}));
  items[2].unit = 'л';
  for (let i = 1; i <= 30; i++) items.push({...item, name:`Product ${i}`});
  for (const amount of [250, 500]) items.push({...item, name:'Tea', package_size:{amount,unit:'мл'}});
  const merges = [];
  await page.route('**/api/snapshot', route => route.fulfill({json: {
    receipts:[{...receipt, status:'approved', items}], categories:[], budgets:{},
  }}));
  await page.route('**/api/merge_products', route => {
    merges.push(route.request().postDataJSON());
    if (merges.length === 1) return route.fulfill({status:409, body:'Please retry'});
    if (merges.length === 3) {
      items[2].name = 'Juice';
      return route.fulfill({json:{merged:1}});
    }
    if (merges.length === 4) {
      items.at(-1).package_size = items.at(-2).package_size;
      return route.fulfill({json:{merged:2}});
    }
    items[0].name = items[1].name = items[3].name = 'Fresh milk';
    return route.fulfill({json:{merged:3}});
  });
  await page.reload();
  await button('Prices').click();
  const filter = page.getByLabel('Find a product');
  const check = name => page.getByRole('checkbox', {name});
  const sort = page.getByRole('combobox', {name:'Sort products'});
  await check(/^Milk /).check();
  await sort.selectOption('desc');
  assert.match(await page.getByRole('checkbox').first().getAttribute('aria-label'), /^Tea /);
  await filter.fill('Product');
  assert.match(await page.getByRole('checkbox').first().getAttribute('aria-label'), /^Product 30 /);
  await sort.selectOption('asc');
  assert.match(await page.getByRole('checkbox').nth(1).getAttribute('aria-label'), /^Product 2 /);
  await filter.fill('');
  assert.ok(await check(/^Milk /).isChecked());
  await button('Clear selection (1)').click();
  await sort.selectOption('recent');
  for (const [width, height] of [[1200,800], [360,340]]) {
    await page.setViewportSize({width,height});
    assert.ok(await button('Merge duplicates').isDisabled());
    await check(/^Product 25 /).evaluate(el => el.scrollIntoView({block:'center'}));
    await check(/^Product 25 /).check();
    assert.ok((await filter.boundingBox()).y < 0);
    const rowRename = page.getByRole('button', {name:/^Rename Product 25 /});
    assert.equal(await rowRename.innerText(), '');
    await rowRename.click();
    assert.equal(await page.getByLabel('New name').inputValue(), 'Product 25');
    await button('Cancel').click();
    await check(/^Product 26 /).check();
    const bounds = await button('Merge duplicates').boundingBox();
    assert.ok(bounds.y >= 0 && bounds.y + bounds.height < 80, 'Merge stays at the top after scrolling');
    await button('Clear selection (2)').click();
    await check(/^Mlk /).check();
    assert.ok(await button('Merge duplicates').isDisabled());
    assert.ok(await check(/Other/).isDisabled());
    await filter.fill('MIL');
    assert.equal(await page.getByRole('checkbox').count(), 2);
    await check(/^Milk /).check();
    await check(/^Milkk /).check();
    await button('Clear search').click();
    assert.equal(await filter.inputValue(), '');
    assert.ok(await filter.evaluate(el => el === document.activeElement));
    assert.equal(await button('Clear search').count(), 0);
    assert.ok(await check(/^Mlk /).isChecked());
    await filter.fill('MIL');
    await button('Merge duplicates').click();
    assert.equal(await page.getByRole('radio').count(), 3);
    await page.getByRole('radio', {name:'Milk',exact:true}).check();
    await page.getByText(/across all stores: 2/).waitFor();
    const newName = page.getByLabel('Merged product name');
    assert.equal(await newName.inputValue(), 'Milk');
    await newName.fill(' Fresh milk ');
    await page.getByText(/across all stores: 3/).waitFor();
    assert.deepEqual(merges, []);
    if (width === 1200) {
      await back();
      assert.equal(await filter.inputValue(), 'MIL');
      assert.ok(await check(/^Milk /).isChecked());
      await button('Clear selection (3)').click();
      assert.deepEqual(merges, []);
      await filter.fill('');
    }
  }
  await page.getByRole('radio', {name:'Milk',exact:true}).check();
  await button('Merge').click();
  await page.getByText('Please retry').waitFor();
  assert.deepEqual(merges[0], {sources:[{name:'Mlk',count:1},{name:'Milkk',count:1}],target:'Milk',unit:'шт',package_size:null});
  await page.getByLabel('Merged product name').fill(' Fresh milk ');
  await button('Merge').click();
  await page.getByText('Products merged').waitFor();
  assert.deepEqual(merges[1], {sources:[{name:'Mlk',count:1},{name:'Milk',count:1},{name:'Milkk',count:1}],new_name:'Fresh milk',unit:'шт',package_size:null});
  await page.getByRole('button', {name:/^Fresh milk/}).waitFor();
  assert.equal(await filter.inputValue(), 'MIL');
  assert.equal(await page.getByRole('checkbox').count(), 1);
  await filter.fill('');
  assert.equal(await page.getByRole('button', {name:/Mlk/}).count(), 0);
  await page.getByRole('button', {name:/^Rename Other /}).click();
  assert.ok(await button('Rename').isDisabled());
  const rename = page.getByLabel('New name');
  await rename.press('Enter');
  await rename.fill('   ');
  await rename.press('Enter');
  assert.equal(merges.length, 2);
  await rename.fill('Juice');
  await rename.press('Enter');
  await page.getByText('Product renamed').waitFor();
  await check(/Juice/).waitFor();
  assert.deepEqual(merges[2], {sources:[{name:'Other',count:1}],new_name:'Juice',unit:'л',package_size:null});
  await filter.fill('Tea');
  await check(/Tea.*250/).check();
  await check(/Tea.*500/).check();
  await button('Merge duplicates').click();
  const pack = page.getByRole('combobox', {name:'Pack size'});
  assert.equal(await pack.inputValue(), '');
  assert.ok(await button('Merge').isDisabled());
  await pack.selectOption('250мл');
  await page.getByText(/All selected purchases will use/).waitFor();
  await button('Merge').click();
  await page.getByRole('dialog').waitFor({state:'hidden'});
  assert.deepEqual(merges[3], {new_name:'Tea',unit:'шт',result_size:{amount:250,unit:'мл'},
    variants:[250,500].map(amount => ({name:'Tea',count:1,package_size:{amount,unit:'мл'}}))});
  console.log('Prices: filtering, selection, Back, merge retry, Enter to rename and mixed sizes passed');
} finally {
  await browser.close();
  await server.close();
}
