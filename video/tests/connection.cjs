const assert = require('node:assert/strict');
const { join } = require('node:path');
process.env.PLAYWRIGHT_BROWSERS_PATH ??= join(__dirname, '.browser-cache');
const { chromium } = require('playwright');

async function check() {
  const browser = await chromium.launch({ channel: 'chromium', executablePath: process.env.BROWSER_EXECUTABLE });
  try {
    const page = await browser.newPage({ viewport: { width: 320, height: 360 } });
    page.setDefaultTimeout(4000);
    const local = 'https://appassets.androidplatform.net/assets/';
    const server = 'http://192.168.1.50:8080';
    const problems = [];
    page.on('pageerror', error => problems.push(error.message));
    await page.route('**/*', route => {
      const url = new URL(route.request().url());
      if (!url.href.startsWith(local)) {
        problems.push(url.href);
        return route.abort();
      }
      return route.fulfill({ path: join(__dirname, '../frontend/dist-connection', url.pathname.slice('/assets/'.length)) });
    });
    await page.addInitScript(() => {
      window.commands = [];
      window.LibraryConnection = { postMessage(command) {
        window.commands.push(command);
        if (command === 'connect:bad') this.onmessage({ data: 'invalid' });
      } };
    });
    const open = async (screen, address = server) => {
      await page.goto(local + 'connection.html?' + new URLSearchParams({ screen, server: address }));
      await page.locator('button').first().waitFor();
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), screen);
    };
    const click = name => page.getByRole('button', { name, exact: true }).click();
    const commands = () => page.evaluate(() => window.commands);
    const input = page.getByLabel('Server address');
    await open('setup', '');
    assert.equal(await page.getByText('Cancel').count(), 0);
    await input.fill('bad');
    await input.press('Enter');
    await page.getByRole('alert').getByText(/Use http/).waitFor();
    assert.equal(await input.inputValue(), 'bad');
    await input.fill(server);
    await click('Connect');
    assert.deepEqual(await commands(), ['connect:bad', 'connect:' + server]);

    await open('setup');
    assert.equal(await input.inputValue(), server);
    await input.fill('https://another.example');
    await click('Cancel');
    assert.deepEqual(await commands(), ['cancel']);
    await open('error');
    await page.getByText(server).waitFor();
    await click('Retry connection');
    assert.deepEqual(await commands(), ['retry']);
    await open('error');
    await click('Change server');
    assert.deepEqual(await commands(), ['edit']);
    await page.setViewportSize({ width: 768, height: 53 });
    await open('bar');
    await click('Server');
    assert.deepEqual(await commands(), ['edit']);
    assert.deepEqual(problems, []);
    console.log('Connection setup, validation, cancel, retry and server bar passed.');
  } finally {
    await browser.close();
  }
}

check().catch(error => { console.error(error); process.exitCode = 1; });
