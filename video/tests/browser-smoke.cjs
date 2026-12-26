// Optional browser gate. Install Playwright and browsers in tests/ (see README).
const assert = require('node:assert/strict');
const { spawn, execFileSync } = require('node:child_process');
const { mkdtempSync, mkdirSync, readFileSync, writeFileSync, rmSync, symlinkSync, copyFileSync } = require('node:fs');
const { createServer } = require('node:net');
const { tmpdir } = require('node:os');
const { join, resolve } = require('node:path');
const { setTimeout: sleep } = require('node:timers/promises');
process.env.PLAYWRIGHT_BROWSERS_PATH ??= join(__dirname, '.browser-cache');
const playwright = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const root = resolve(__dirname, '..');
const host = process.env.BROWSER_HOST || '127.0.0.1';

async function port() {
  const socket = createServer();
  await new Promise(done => socket.listen(0, host, done));
  const { port } = socket.address();
  await new Promise(done => socket.close(done));
  return port;
}

async function smoke(name) {
  const fixture = mkdtempSync(join(tmpdir(), 'video-smoke-'));
  const media = join(fixture, 'media');
  mkdirSync(media);
  const webm = process.env.BROWSER_MEDIA === 'webm';
  const conversion = process.env.BROWSER_CONVERSION === '1';
  const extension = webm ? 'webm' : 'mp4';
  const first = join(media, `Sample Show S01E01.${extension}`);
  const second = join(media, `Sample Show (2024) S01E02.${extension}`);
  const unsupported = join(media, 'Sample Show S01E03.avi');
  const config = join(fixture, 'config.yaml');
  const socket = await port();
  const base = `http://${host}:${socket}`;
  let server, browser, log = '';
  try {
    for (const path of [first, second, unsupported, join(media, `Sample Show S01E04.${extension}`)]) {
      const extra = conversion && path === unsupported ? [
        '-f', 'lavfi', '-i', 'sine=440', '-f', 'lavfi', '-i', 'sine=880',
        '-map', '0:v', '-map', '1:a', '-map', '2:a', '-c:a', 'ac3',
      ] : [];
      execFileSync('ffmpeg', ['-v', 'error', '-f', 'lavfi', '-i', 'color=s=160x90:c=blue:r=24', ...extra,
        '-t', extra.length ? '25' : '8', '-c:v', path.endsWith('.avi') ? 'mpeg4' : webm ? 'libvpx' : 'libx264',
        '-pix_fmt', 'yuv420p', path]);
    }
    writeFileSync(join(media, 'Sample Show S01E01.en.srt'), '1\n00:00:00,000 --> 00:00:07,000\nHello from captions\n');
    symlinkSync(first, join(media, `Search Alias.${extension}`));
    const alternate = `Sample Show S01E01 Alternate.${extension}`;
    const alternatePath = `Alternate Encodes/${alternate}`;
    mkdirSync(join(media, 'Alternate Encodes'));
    execFileSync('ffmpeg', ['-v', 'error', '-f', 'lavfi', '-i', 'color=s=320x180:c=blue:r=24',
      '-t', '8', '-c:v', webm ? 'libvpx' : 'libx264', '-pix_fmt', 'yuv420p', join(media, alternatePath)]);
    writeFileSync(config, `media_roots: [./media]\nhost: ${host}\nport: ${socket}\n${conversion
      ? 'transcoding:\n  enabled: true\n  h264_encoder: software\n' : ''}`);
    const venv = resolve(root, process.env.UV_PROJECT_ENVIRONMENT || '.venv');
    server = spawn(join(venv, 'bin/python'), [join(root, 'main.py'), '--config', config]);
    server.stdout.on('data', data => { log += data; });
    server.stderr.on('data', data => { log += data; });
    for (let i = 0; i < 100 && !log.includes('Bus STARTED'); i++) await sleep(50);
    assert.match(log, /Bus STARTED/);

    const executablePath = process.env.BROWSER_EXECUTABLE;
    browser = await playwright[name].launch(executablePath ? { executablePath }
      : name === 'chromium' ? { channel: 'chromium' } : {});
    const page = await browser.newPage();
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    const response = await page.goto(base);
    assert.ok(response?.ok(), `${name}: ${base} returned HTTP ${response?.status()}`);
    await page.getByText('No videos yet.', { exact: false }).waitFor();
    await page.getByRole('button', { name: 'Scan library' }).click();
    await page.getByText('4 videos', { exact: true }).waitFor();
    const totals = page.locator('.catalog-totals');
    assert.equal(await totals.locator('.badge').count(), 3);
    await totals.getByText(conversion ? '0:49' : '0:32', { exact: true }).waitFor();
    await totals.getByText(/^\d[\d.,]* (?:KiB|MiB)$/).waitFor();
    assert.equal(await page.getByRole('button', { name: 'Enrich catalog' }).count(), 0);
    const episodes = await (await page.request.get(`${base}/api/videos`)).json();
    const defaultVersion = episodes.find(episode => episode.episode === 1);
    assert.equal(defaultVersion.filename, alternate);
    assert.match(defaultVersion.quality, /^180p/);
    await page.getByRole('button', { name: 'Movies', exact: true }).click();
    await page.getByRole('columnheader', { name: 'Series name' }).waitFor({ state: 'hidden' });
    await page.getByRole('columnheader', { name: 'Playback' }).waitFor();
    await page.getByRole('button', { name: 'Series', exact: true }).click();
    await page.getByRole('columnheader', { name: 'Series name' }).waitFor();
    await page.getByText('4 videos', { exact: true }).waitFor();
    const viewport = page.viewportSize();
    await page.setViewportSize({ width: 480, height: 720 });
    const durationHeader = page.getByRole('columnheader', { name: 'Duration', exact: true });
    const duration = page.getByRole('cell', { name: '0:08', exact: true }).first();
    assert.equal(await page.getByRole('columnheader', { name: 'Year', exact: true }).count(), 0);
    for (const cell of [durationHeader, duration]) assert.ok(await cell.evaluate(cell => {
      const text = document.createRange();
      text.selectNodeContents(cell);
      const style = getComputedStyle(cell);
      return cell.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight) >= text.getBoundingClientRect().width;
    }), 'The duration and its header should fit in the column on a narrow screen');
    await page.setViewportSize(viewport);
    await page.getByRole('columnheader', { name: 'Quality' }).waitFor();
    await page.getByRole('columnheader', { name: 'Playback' }).waitFor();
    assert.ok((await page.getByRole('columnheader', { name: 'Quality' }).boundingBox()).width <= 64);
    await page.getByRole('searchbox').fill('media/ 90p transcoding');
    await page.getByText('1 video', { exact: true }).waitFor();
    await totals.getByText(conversion ? '0:25' : '0:08', { exact: true }).waitFor();
    const transcodingCell = page.getByRole('cell', { name: 'Transcoding', exact: true });
    await transcodingCell.waitFor();
    if (conversion && name === 'firefox') {
      assert.match(await transcodingCell.locator('.playback-tag').getAttribute('title'), /AC-3 audio requires transcoding in Firefox/);
    }
    await page.getByRole('searchbox').fill('90p -transcoding');
    await page.getByText('3 videos', { exact: true }).waitFor();
    const saveSearch = page.getByRole('button', { name: 'Save search', exact: true });
    assert.equal(await saveSearch.innerText(), '+');
    const searchBox = page.getByRole('searchbox');
    const [inputBounds, buttonBounds] = await Promise.all([searchBox.boundingBox(), saveSearch.boundingBox()]);
    assert.ok(buttonBounds.x >= inputBounds.x + inputBounds.width && Math.abs(buttonBounds.y - inputBounds.y) < 2);
    await saveSearch.click();
    const searchName = page.getByLabel('Search name');
    assert.equal(await searchName.evaluate(input => input === document.activeElement), true);
    await searchName.fill('Direct clips');
    await page.getByRole('button', { name: 'Save', exact: true }).click();
    const savedSearch = page.getByRole('navigation', { name: 'Saved searches' }).getByRole('button', { name: 'Direct clips', exact: true });
    await savedSearch.waitFor();
    await page.getByRole('searchbox').fill('nonexistent');
    await page.getByText('0 videos', { exact: true }).waitFor();
    await savedSearch.click();
    await page.getByRole('heading', { name: 'Direct clips', exact: true }).waitFor();
    assert.equal(await searchBox.inputValue(), '90p -transcoding');
    for (const view of ['All videos', 'Series']) {
      await page.getByRole('button', { name: view, exact: true }).click();
      await page.getByRole('heading', { name: view, exact: true }).waitFor();
      assert.equal(await searchBox.inputValue(), '');
      await page.getByText('4 videos', { exact: true }).waitFor();
      if (view === 'All videos') await savedSearch.click();
    }
    await searchBox.fill('Search Alias');
    await page.getByText('1 video', { exact: true }).waitFor();
    await page.getByRole('button', { name: 'All videos', exact: true }).click();
    assert.equal(await searchBox.inputValue(), 'Search Alias');
    await page.getByText('1 video', { exact: true }).waitFor();
    await page.getByRole('button', { name: 'Add favorite' }).click();
    await page.getByRole('button', { name: 'Remove favorite' }).waitFor();
    assert.equal(await page.getByRole('heading', { name: 'Sample Show S01E01' }).count(), 0, 'Starring a row should not open it');
    const videoRow = page.getByRole('row').filter({ has: page.getByRole('button', { name: 'Sample Show', exact: true }) });
    const directory = videoRow.locator('.title-line + .video-directory');
    assert.equal(await directory.innerText(), 'media');
    assert.equal(await directory.getAttribute('title'), 'media');
    assert.ok(await directory.evaluate(label => {
      const line = label.previousElementSibling;
      const title = line.querySelector('.video-title');
      return label.getBoundingClientRect().top >= line.getBoundingClientRect().bottom &&
        parseFloat(getComputedStyle(label).fontSize) < parseFloat(getComputedStyle(title).fontSize);
    }), 'The folder should appear below the title in a smaller font');
    const [titleBounds, episodeBounds, versionsBounds] = await Promise.all([
      videoRow.locator('.title-line .video-title').boundingBox(),
      videoRow.locator('.title-line .badge:not(.version-count)').boundingBox(),
      videoRow.locator('.title-line .version-count').boundingBox(),
    ]);
    assert.ok(episodeBounds.x >= titleBounds.x + titleBounds.width && episodeBounds.y < titleBounds.y + titleBounds.height,
      'The episode badge should be beside the title');
    assert.ok(versionsBounds.x >= episodeBounds.x + episodeBounds.width && versionsBounds.y < titleBounds.y + titleBounds.height,
      'The versions badge should also be on the title line');
    await videoRow.getByRole('cell', { name: /90p/ }).click();
    await page.getByRole('heading', { name: 'Sample Show S01E01' }).waitFor();
    const reader = page.getByRole('region', { name: 'Video player and details' });
    const codecs = reader.getByRole('list', { name: 'Source media details' });
    const videoCodec = webm ? 'VP8' : 'H.264';
    await codecs.getByText(`Video: 90p · ${videoCodec}`, { exact: true }).waitFor();
    await codecs.getByText('Duration: 0:08', { exact: true }).waitFor();
    await codecs.getByText('Direct', { exact: true }).waitFor();
    assert.equal(await codecs.getByText(videoCodec, { exact: false }).count(), 1);
    assert.equal(await codecs.getByText(/^Audio/).count(), 0, 'The direct-play fixture has no audio');
    await page.getByText('2 versions', { exact: true }).waitFor();
    assert.equal(await page.getByRole('list', { name: 'Episode versions' }).getByRole('listitem').count(), 2);
    await page.waitForFunction(() => document.querySelector('video')?.readyState >= 2);
    await reader.getByText('External playback', { exact: true }).click();
    const directSrc = await reader.locator('video').getAttribute('src');
    assert.equal(await reader.getByLabel('Original video URL').inputValue(), new URL(directSrc, base).href);
    assert.equal(await reader.getByRole('link', { name: 'Open in Android player' }).count(), 0);
    const directId = new URL(directSrc, base).pathname.split('/').pop();
    assert.equal(await reader.getByRole('link', { name: 'Open in Library Companion' }).getAttribute('href'),
      `videolib://play?server=${encodeURIComponent(base)}&id=${directId}`);
    assert.equal(await page.locator('.last-watched').count(), 0);
    await page.locator('.vjs-big-play-button').click();
    await page.locator('.vjs-subs-caps-button button').click();
    await page.getByText('en · srt', { exact: true }).click();
    await page.getByText('Hello from captions', { exact: true }).waitFor();
    await page.waitForFunction(() => document.querySelector('video').currentTime > 1);
    await page.evaluate(() => document.querySelector('video').pause());
    await page.locator('.last-watched time').waitFor();
    const withProgress = await (await page.request.get(`${base}/api/videos`)).json();
    assert.equal(withProgress.find(episode => episode.episode === 1).filename, 'Sample Show S01E01.' + extension);

    const remote = await browser.newPage(); // New context: no shared cookies or localStorage.
    await remote.goto(base);
    await remote.getByRole('navigation', { name: 'Saved searches' }).getByRole('button', { name: 'Direct clips', exact: true }).waitFor();
    await remote.getByRole('button', { name: 'Resume' }).click();
    await remote.getByText('1 video', { exact: true }).waitFor();
    await remote.getByRole('columnheader', { name: 'Progress', exact: true }).waitFor();
    assert.equal(await remote.getByRole('columnheader', { name: 'Quality', exact: true }).count(), 0);
    await remote.locator('.resume-position').filter({ hasText: /^0:0[1-8]$/ }).waitFor();
    await remote.getByRole('button', { name: 'Sample Show', exact: true }).press('Enter');
    await remote.waitForFunction(() => document.querySelector('video')?.currentTime > 1);
    await remote.locator('.last-watched summary').click();
    assert.match(await remote.locator('.last-watched details span').textContent(), /\d{4}/);
    await remote.getByRole('button', { name: `media/${alternatePath}`, exact: true }).click();
    await remote.waitForFunction(name => document.querySelector('.filename')?.textContent === name, alternatePath);
    assert.equal(await remote.locator('.last-watched').count(), 0);
    await remote.close();

    await page.evaluate(async () => {
      const video = document.querySelector('video');
      video.currentTime = video.duration - 0.4;
      await video.play();
    });
    await page.getByRole('heading', { name: 'Sample Show S01E02' }).waitFor();
    await page.waitForFunction(() => document.querySelector('video')?.currentTime > 0 || document.body.innerText.includes('Autoplay was blocked'));
    await page.getByRole('button', { name: /Sample Show S01E03\.avi/ }).click();
    await page.getByText('Video not supported or unavailable').waitFor();
    if (conversion) {
      await codecs.getByText('Video: 90p · MPEG-4', { exact: true }).waitFor();
      await codecs.getByText('Duration: 0:25', { exact: true }).waitFor();
      await codecs.getByText('Transcoding', { exact: true }).waitFor();
      assert.equal(await codecs.getByText(/MPEG-?4/i).count(), 1);
      await codecs.getByText('Audio 1: AC-3', { exact: true }).waitFor();
      await codecs.getByText('Audio 2: AC-3', { exact: true }).waitFor();
      await page.getByLabel('Output format').selectOption(webm ? 'webm' : 'hls');
      await page.getByLabel('Source sound track').selectOption('2');
      const started = page.waitForResponse(r => r.request().method() === 'POST' && r.url().includes('/api/convert/'));
      await page.getByRole('button', { name: 'Play with conversion' }).click();
      const firstSession = await (await started).json();
      await page.waitForFunction(() => document.querySelector('video')?.currentTime > 0.4);
      const running = await page.evaluate(id => fetch(`/api/conversion/${id}`).then(r => r.json()), firstSession.id);
      assert.equal(running.state, 'working', 'Playback should start before conversion finishes');
      await page.getByLabel('Source sound track').selectOption('1');
      await page.getByLabel('Jump to source time (seconds)').fill('3');
      const restarted = page.waitForResponse(r => r.request().method() === 'POST' && r.url().includes('/api/convert/'));
      await page.getByRole('button', { name: 'Jump', exact: true }).click();
      const restart = await restarted;
      assert.equal(restart.request().postDataJSON().audio, 1);
      const session = await restart.json();
      assert.equal(session.offset, 3);
      await page.waitForFunction(id => document.querySelector(`[data-session="${id}"] video`)?.currentTime > 0.4, session.id);
      await page.getByText(/Source position: 0:03/).waitFor();
      await page.getByRole('button', { name: 'Stop conversion' }).click();
      await page.getByText('Video not supported or unavailable').waitFor();
      console.log(`${name}: ${webm ? 'WebM' : 'HLS'} conversion, timestamp restart, and stop passed`);
    }

    // An Android UA exercises the handoff UI; a physical device is needed to launch another app.
    const android = await browser.newPage({ userAgent: 'Mozilla/5.0 (Linux; Android 14) Chrome/131.0 Mobile Safari/537.36' });
    await android.goto(base);
    await android.getByRole('searchbox').fill('90p transcoding');
    await android.getByRole('cell', { name: 'Transcoding', exact: true }).click();
    await android.getByText('Video not supported or unavailable').waitFor();
    const link = android.getByRole('link', { name: 'Open in Android player' });
    await link.waitFor();
    const original = new URL(await android.getByLabel('Original video URL').inputValue());
    assert.equal(original.origin, base);
    assert.match(original.pathname, /^\/api\/stream\/[^/]+$/);
    assert.equal(await link.getAttribute('href'), `intent://${original.host}${original.pathname}#Intent;scheme=http;action=android.intent.action.VIEW;type=video%2F%2A;end`);
    const companion = android.getByRole('link', { name: 'Open in Library Companion' });
    const id = original.pathname.split('/').pop();
    assert.equal(await companion.getAttribute('href'), `intent://play?server=${encodeURIComponent(base)}&id=${id}#Intent;scheme=videolib;package=org.localvideolib.companion;end`);
    const range = await android.request.get(original.href, { headers: { Range: 'bytes=0-31' } });
    assert.equal(range.status(), 206);
    assert.deepEqual(await range.body(), readFileSync(unsupported).subarray(0, 32));
    await android.close();

    const firefoxAndroid = await browser.newPage({ userAgent: 'Mozilla/5.0 (Android 14; Mobile; rv:140.0) Gecko/140.0 Firefox/140.0' });
    await firefoxAndroid.goto(base);
    await firefoxAndroid.getByRole('searchbox').fill('90p transcoding');
    await firefoxAndroid.getByRole('cell', { name: 'Transcoding', exact: true }).click();
    const firefoxCompanion = firefoxAndroid.getByRole('link', { name: 'Open in Library Companion' });
    await firefoxCompanion.waitFor();
    assert.equal(await firefoxCompanion.getAttribute('href'), `videolib://play?server=${encodeURIComponent(base)}&id=${id}`);
    await firefoxAndroid.close();

    // Exercise the standalone catalog with a simulated WebView message bridge.
    const native = await browser.newPage({ viewport: { width: 320, height: 800 } });
    await native.addInitScript(() => {
      window.LocalVideoLibrary = { postMessage(message) {
        if (message === 'catalog-ready') window.catalogReady = true;
        else window.requestedVideo = message;
      } };
    });
    await native.goto(base);
    await native.waitForFunction(() => window.catalogReady === true);
    await native.getByRole('columnheader', { name: 'Quality' }).waitFor();
    assert.deepEqual(await native.getByRole('columnheader').allTextContents(), ['Star', 'Title', 'Series name', 'Quality']);
    await native.getByRole('searchbox').fill('Sample Show S01E04');
    await native.getByText('1 video', { exact: true }).waitFor();
    await native.locator('tbody .video-title').click();
    await native.getByRole('button', { name: 'Play video', exact: true }).click();
    assert.equal(await native.locator('video').count(), 0);
    assert.equal(await native.getByText('External playback', { exact: true }).count(), 0);
    const requested = await native.evaluate(() => window.requestedVideo);
    const detail = await native.request.get(`${base}/api/video/${requested}`);
    assert.match((await detail.json()).filename, /S01E04/);
    const savedProgress = await native.request.post(`${base}/api/progress/${requested}`, { data: { position: 2, finished: false } });
    assert.ok(savedProgress.ok());
    const showNativeDetails = id => native.evaluate(id => {
      window.dispatchEvent(new CustomEvent('videolib:open', { detail: id }));
    }, id);
    await showNativeDetails(requested);
    await native.getByRole('button', { name: 'Resume video', exact: true }).waitFor();
    const otherEpisode = episodes.find(episode => episode.episode === 2);
    await showNativeDetails(otherEpisode.id);
    await native.getByRole('heading', { name: /S01E02/ }).waitFor();
    assert.equal(await native.getByRole('searchbox').inputValue(), 'Sample Show S01E04');
    assert.equal(await native.locator('video').count(), 0);
    assert.equal(await native.evaluate(() => window.requestedVideo), requested);
    await showNativeDetails(requested);
    await native.getByRole('heading', { name: /S01E04/ }).waitFor();
    await native.getByRole('button', { name: 'Resume video', exact: true }).waitFor();
    assert.equal(await native.evaluate(() => window.dispatchEvent(new Event('videolib:back', { cancelable: true }))), false);
    const resumeList = native.waitForResponse(response => new URL(response.url()).searchParams.get('view') === 'resume');
    await native.getByRole('button', { name: 'Resume', exact: true }).click();
    assert.deepEqual((await (await resumeList).json()).map(row => row.id), [requested]);
    await native.getByRole('cell', { name: '0:02', exact: true }).waitFor();
    assert.deepEqual(await native.getByRole('columnheader').allTextContents(), ['Star', 'Title', 'Series name', 'Progress']);

    const longTitle = 'A Very Long Movie Title That Must Stay Fully Visible Even On A Narrow Android Phone Screen';
    copyFileSync(first, join(media, `${longTitle}.${extension}`));
    writeFileSync(join(media, 'Narrow Android Phone Unknown Runtime.avi'), 'not a video');
    await native.getByRole('button', { name: 'Movies', exact: true }).click();
    await native.getByRole('button', { name: 'Scan library' }).click();
    await native.getByRole('searchbox').fill('Narrow Android Phone');
    const movieTitle = native.getByRole('button', { name: longTitle, exact: true });
    await movieTitle.waitFor();
    const partialRuntime = native.locator('.catalog-totals').getByText('0:08', { exact: true });
    await partialRuntime.waitFor();
    assert.equal(await partialRuntime.getAttribute('title'), '1 video has an unknown runtime');
    assert.deepEqual(await native.getByRole('columnheader').allTextContents(), ['Star', 'Title', 'Quality']);
    assert.ok((await native.getByRole('columnheader', { name: 'Quality' }).boundingBox()).width <= 58);
    assert.ok(await movieTitle.evaluate(button => {
      const text = document.createRange();
      text.selectNodeContents(button);
      const lines = [...text.getClientRects()];
      const titleBox = button.getBoundingClientRect();
      const list = button.closest('.list');
      return lines.length > 1 && lines.every(line => line.left >= titleBox.left && line.right <= titleBox.right + 1)
        && list.scrollWidth <= list.clientWidth + 1;
    }), 'The complete title should wrap within the Android catalog without sideways scrolling');
    await native.route('**/api/videos?**', async route => {
      const response = await route.fetch();
      const rows = await response.json();
      await route.fulfill({ response, json: rows.map(row => ({ ...row, duration: 51 * 3600 + 29 * 60 })) });
    });
    await native.getByRole('searchbox').fill('Stay Fully Visible');
    await native.locator('.catalog-totals').getByText('2d 3h', { exact: true }).waitFor();
    await native.close();

    assert.deepEqual(errors, []);
    console.log(`${name} (${extension}): catalog, playback, shared resume, auto-next, Android handoff, and standalone catalog UI passed`);
  } catch (error) {
    console.error(log);
    throw error;
  } finally {
    await browser?.close();
    server?.kill();
    if (server && server.exitCode === null) await new Promise(done => server.on('exit', done));
    assert.ok(readFileSync(first).length > 0);
    rmSync(fixture, { recursive: true, force: true });
  }
}

(async () => {
  for (const name of process.argv.slice(2).length ? process.argv.slice(2) : ['chromium', 'firefox']) await smoke(name);
})().catch(error => { console.error(error); process.exitCode = 1; });
