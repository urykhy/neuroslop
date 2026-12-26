import assert from 'node:assert/strict';
import { once } from 'node:events';
import { readFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { extname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

async function serveBuild() {
  const directory = process.env.DAYTUBE_WEB_DIR || fileURLToPath(new URL('../web/dist', import.meta.url));
  await readFile(join(directory, 'index.html'));
  const types = { '.html': 'text/html', '.css': 'text/css', '.js': 'text/javascript' };
  const server = createServer(async (request, response) => {
    const file = (request.url === '/' ? '/index.html' : request.url).slice(1);
    if (!/^(?:index\.html|session\.html|assets\/[\w.-]+\.(?:css|js))$/.test(file)) {
      response.writeHead(404).end();
      return;
    }
    try {
      const body = await readFile(join(directory, file));
      response.writeHead(200, { 'Content-Type': types[extname(file)] }).end(body);
    } catch { response.writeHead(404).end(); }
  });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  return server;
}

const { chromium } = await import(process.env.PLAYWRIGHT_MODULE || 'playwright');
const server = process.env.DAYTUBE_URL ? null : await serveBuild();
const base = process.env.DAYTUBE_URL || `http://127.0.0.1:${server.address().port}/`;
let browser;

try {
  browser = await chromium.launch({ args: ['--no-sandbox'] });
  for (const viewport of [{ width: 360, height: 640 }, { width: 1120, height: 800 }]) {
    const page = await browser.newPage({ viewport });
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    const artwork = '<svg xmlns="http://www.w3.org/2000/svg" width="960" height="180"><rect width="960" height="180" fill="#d5ded2"/></svg>';
    await page.route('https://i.ytimg.com/**', route => route.fulfill({ contentType: 'image/svg+xml', body: artwork }));
    await page.route('https://yt3.googleusercontent.com/**', route => viewport.width < 500
      ? route.fulfill({ contentType: 'image/svg+xml', body: artwork }) : route.fulfill({ status: 404 }));
    await page.addInitScript(() => {
      const card = { id: 'JMI_jWFLET0', title: 'Island documentary', channel: 'Nature Channel',
        channelId: 'UCQtW2oz8ec8pHjjxawujNjg', duration: 108,
        image: 'https://i.ytimg.com/vi/JMI_jWFLET0/mqdefault.jpg' };
      const upload = { ...card, id: 'AAAAAAAAAAA', title: 'Coastal trails', duration: 3723,
        published: 1718712000, publishedWithTime: true };
      const other = { ...card, id: 'BBBBBBBBBBB', title: 'Ocean wildlife', channelId: 'UCorfZSjFWKau7PRc3RDC9Sg', channel: 'Wildlife Channel' };
      const duplicateChannel = { ...other, id: 'CCCCCCCCCCC', title: 'More ocean wildlife' };
      const short = { ...card, id: 'DDDDDDDDDDD', title: 'Cliff clip', isShort: true, duration: 35,
        published: 1718712000, publishedEstimated: true };
      const youtubePick = { ...card, id: 'EEEEEEEEEEE', title: 'YouTube picks: Hills at dawn' };
      const youtubeAutoplay = { ...other, id: 'FFFFFFFFFFF', title: 'YouTube next: Valley birds',
        channelId: 'UCo8gnqXw2tio1P3cIc6XqFQ', channel: 'Bird Channel' };
      let session = true;
      let cloud = false;
      let cloudData;
      let playbackMode;
      let playbackIpv4 = false;
      window.calls = [];
      window.Daytube = { postMessage(raw) {
        const request = JSON.parse(raw);
        window.calls.push(request);
        const { id, op, args } = request;
        if (op === 'clear') { session = false; window.pickTitle = ''; }
        if (op === 'cloudConnect') cloud = true;
        if (op === 'cloudWrite') cloudData = args.data;
        const error = op === 'watchNext' && window.failRefresh ? 'Unavailable'
          : op === 'cloudRead' && window.cloudOffline ? 'Nextcloud Files could not reach the server.'
          : op === 'publicIp' && window.failPublicIp ? 'Couldn’t reach ifconfig.co or read the result. Try again.' : null;
        const result = { version: '2026.12.12', session, importCookies: window.acceptCookies, state: { session, cloud, shared: '' },
          startupHistory: window.startupHistory ?? [],
          networkBenchmark: { successes: 2, ipv4: args.forceIpv4, median: 225, fastest: 200, slowest: 250,
            events: [[0, 'event=http_start http=1 site=youtube'], [200, 'event=http_end http=1 open_ms=200 outcome=headers status=204'],
              [200, 'event=http_phases http=1 backend=urllib attempts=1 reused=0/1 dns_hits=0 dns_misses=1 dns_ms=2 tcp_ms=5 tls_ms=42 send_ms=1 headers_ms=148 other_ms=2'],
              [201, 'event=http_read http=1 read_ms=0 bytes=0'],
              ...(args.compareDns ? [[1010, 'event=dns_test mode=automatic duration_ms=109 success=1']] : [])] },
          discover: { source: 'recommended', videos: [card] },
          subscriptions: [card, other, short, { ...other, id: 'WWWWWWWWWWW', title: 'Subscribed episode' }],
          watchNext: args.id === card.id ? { sameChannel: [{ ...youtubePick, title: window.pickTitle || youtubePick.title }, short],
            otherChannels: [other, ...Array.from({ length: 16 }, (_, i) => ({ ...other, id: String(i).padStart(11, '0'), title: `Related ${i}` }))], autoplay: youtubeAutoplay }
            : { sameChannel: [], otherChannels: args.id === other.id ? [card] : [], autoplay: null },
          search: args.query === card.title ? [short, card, other, duplicateChannel] : [short, card],
          cacheSize: 2 * 1024 * 1024, clearPlayerCache: true,
          publicIp: { ip: '2001:db8::24', city: 'Paris', region: '', country: 'France' },
          cloudConnect: true, cloudRead: { data: cloudData ?? null, etag: cloudData ? '"mock-etag"' : '' }, cloudWrite: { conflict: false },
          readProgress: window.progress ?? {},
          channelPreview: { banner: 'https://yt3.googleusercontent.com/test-banner', latestId: card.id },
          playerOptions: { caption: '', captions: [{ value: 'ru', label: 'Russian' }], speed: 1 },
          reopenInline: !window.cannotReusePlayback && args.streamMode === playbackMode && !!args.forceIpv4 === playbackIpv4,
          feed: args.channelId === other.channelId ? [] : [short, { ...card, published: upload.published + 86400 }, upload],
          play: { ...([card, upload, other, youtubePick, youtubeAutoplay].find(v => v.id === args.id) || card), height: args.quality } }[op] ?? null;
        const reply = () => {
          this.onmessage({ data: JSON.stringify({ id, result, error }) });
          if (op === 'play') {
            playbackMode = args.streamMode;
            playbackIpv4 = !!args.forceIpv4;
            window.dispatchEvent(new CustomEvent('daytube:playing', { detail: result.id }));
          }
        };
        if (op === 'play' && window.holdPlayback) {
          window.pushPlaybackLine = (progress, elapsed) => this.onmessage({ data: JSON.stringify({ id, progress, elapsed }) });
          queueMicrotask(() => window.pushPlaybackLine('Fetching the YouTube page.', 120));
          window.releasePlayback = reply;
        } else queueMicrotask(reply);
      } };
    });
    await page.goto(base);
    const nav = page.getByRole('navigation');
    async function dragChannel(from, to) {
      assert.equal(await page.getByRole('button', { name: 'Reorder channels', exact: true }).count(), 0);
      const grip = name => page.getByRole('button', { name: `Reorder ${name}`, exact: true });
      await grip(from).scrollIntoViewIfNeeded();
      const a = await grip(from).boundingBox(), b = await grip(to).boundingBox();
      const x = a.x + a.width / 2, start = a.y + a.height / 2, end = b.y + b.height / 2;
      if (viewport.width < 500) {
        const client = await page.context().newCDPSession(page);
        const touch = (type, y) => client.send('Input.dispatchTouchEvent', { type, touchPoints: y == null ? [] : [{ x, y }] });
        await touch('touchStart', start);
        await touch('touchMove', end);
        await touch('touchEnd');
        await client.detach();
      } else {
        await page.mouse.move(x, start);
        await page.mouse.down();
        await page.mouse.move(x, end, { steps: 6 });
        await page.mouse.up();
      }
    }
    await page.getByRole('heading', { name: 'Recommended by YouTube' }).waitFor();
    await page.getByRole('button', { name: 'Refresh YouTube recommendations' }).click();
    await page.waitForFunction(() => calls.filter(c => c.op === 'discover').length >= 2);
    await page.locator('button.video').filter({ hasText: 'Subscribed episode' }).getByText('Subscription', { exact: true }).waitFor();
    assert.equal(await page.locator('button.video').getByText('Island documentary').count(), 1);
    await page.locator('button.video').getByText('Island documentary').waitFor();
    await page.context().grantPermissions(['clipboard-read', 'clipboard-write']);
    await page.getByRole('button', { name: 'Copy link for Island documentary' }).click();
    await page.getByText('Copied', { exact: true }).waitFor();
    assert.equal(await page.evaluate(() => navigator.clipboard.readText()), 'https://www.youtube.com/watch?v=JMI_jWFLET0');
    await page.getByRole('button', { name: 'Ignore channel: Nature Channel' }).click();
    await page.locator('button.video').getByText('Island documentary').waitFor({ state: 'hidden' });
    await page.getByRole('searchbox').fill('islands');
    await page.getByRole('searchbox').press('Enter');
    await page.locator('button.video').getByText('Island documentary').waitFor();
    assert.equal(await page.locator('button.video').getByText('Cliff clip').count(), 0);
    await nav.getByRole('button', { name: 'Settings' }).click();
    const skipShorts = page.getByLabel('Skip Shorts');
    assert.equal(await skipShorts.isChecked(), true);
    await skipShorts.uncheck();
    await nav.getByRole('button', { name: 'Search' }).click();
    await page.locator('button.video').getByText('Cliff clip').waitFor();
    await page.evaluate(() => {
      Object.defineProperty(navigator, 'clipboard', { configurable: true, value: undefined });
    });
    await page.getByRole('button', { name: 'Copy link for Cliff clip' }).click();
    assert.equal(await page.getByLabel('Video link', { exact: true }).inputValue(), 'https://www.youtube.com/watch?v=DDDDDDDDDDD');
    await page.getByRole('button', { name: 'Close', exact: true }).click();
    await page.evaluate(() => delete navigator.clipboard);
    await page.locator('.video-row').filter({ hasText: 'Island documentary' }).getByRole('button', { name: 'Restore Nature Channel' }).click();
    await page.locator('button.video').filter({ hasText: 'Cliff clip' }).getByText(/Around /).waitFor();
    assert.equal(await page.getByRole('heading', { name: 'Recommended by YouTube' }).count(), 0);
    await page.locator('.video-row').filter({ hasText: 'Island documentary' }).getByRole('button', { name: 'Follow Nature Channel' }).click();
    await page.getByRole('button', { name: 'Like Island documentary' }).click();
    await page.getByRole('button', { name: 'Unlike Island documentary' }).click();
    await page.getByRole('button', { name: 'Like Island documentary' }).click();
    await nav.getByRole('button', { name: 'Following' }).click();
    await page.getByRole('button', { name: 'View updates from Nature Channel' }).waitFor();
    await page.waitForFunction(host => {
      const image = document.querySelector('.channel-preview');
      return image?.complete && image.naturalWidth > 0 && new URL(image.src).hostname === host;
    }, viewport.width < 500 ? 'yt3.googleusercontent.com' : 'i.ytimg.com');
    assert.equal(await page.locator('.video-row').count(), 0);
    await page.getByRole('button', { name: 'View updates from Nature Channel' }).click();
    const channelScope = page.locator('.heading-line').getByRole('button', { name: 'Clear channel filter: Nature Channel' });
    await channelScope.waitFor();
    const latestTitle = await page.getByRole('heading', { name: 'Latest.' }).boundingBox();
    assert.ok((await channelScope.boundingBox()).x > latestTitle.x + latestTitle.width);
    await channelScope.click();
    await channelScope.waitFor({ state: 'hidden' });
    await nav.getByRole('button', { name: 'Likes' }).click();
    const likedChannel = page.getByRole('region', { name: 'Nature Channel' });
    await likedChannel.getByRole('heading', { name: 'Nature Channel' }).waitFor();
    await likedChannel.getByText('1 video', { exact: true }).waitFor();
    const likeGroup = likedChannel.getByRole('button', { name: /Nature Channel.*1 video/ });
    assert.equal(await likeGroup.getAttribute('aria-expanded'), 'false');
    await likeGroup.click();
    await likedChannel.locator('.video-row').getByText('1:48', { exact: true }).waitFor();
    assert.ok((await likedChannel.locator('.thumb').boundingBox()).width >= 120);
    await nav.getByRole('button', { name: 'Latest' }).click();
    await page.getByRole('button', { name: 'Refresh feed' }).click();
    await page.locator('button.video').filter({ hasText: 'Island documentary' }).waitFor();
    await page.locator('button.video').filter({ hasText: 'Coastal trails' }).getByText('1:02:03', { exact: true }).waitFor();
    await nav.getByRole('button', { name: 'Settings' }).click();
    await page.setViewportSize({ width: viewport.width, height: 440 });
    const quality = page.getByRole('button', { name: /^Preferred quality:/ });
    await quality.click();
    const qualityDialog = page.getByRole('dialog', { name: 'Preferred quality' });
    await qualityDialog.getByRole('radio', { name: '480p' }).check();
    await page.mouse.click(2, 2);
    await qualityDialog.waitFor({ state: 'hidden' });
    assert.match(await quality.innerText(), /Best available/);
    assert.equal(await quality.evaluate(el => document.activeElement === el), true);
    await quality.click();
    await qualityDialog.getByRole('radio', { name: '720p' }).check();
    await qualityDialog.getByRole('button', { name: 'Apply' }).click();
    await page.getByRole('button', { name: /^Search and video metadata:/ }).click();
    const language = page.getByRole('dialog', { name: 'YouTube language' });
    await language.getByRole('radio', { name: 'Русский (Russian)' }).check();
    await language.getByRole('button', { name: 'Apply' }).click();
    await page.setViewportSize(viewport);
    assert.equal(await page.getByLabel(/Show subtitles by default|Keep screen awake while watching|Show current video beside the page title/).count(), 0);
    assert.equal(await skipShorts.isChecked(), false);
    await skipShorts.check();
    await page.getByText('Cache size: 2 MiB').waitFor();
    assert.equal(await page.evaluate(() => calls.some(c => c.op === 'publicIp')), false);
    await page.evaluate(() => { window.failPublicIp = true; });
    const publicIp = page.getByRole('button', { name: 'Check public IP & location' });
    await publicIp.click();
    await page.getByText(/Couldn’t reach ifconfig.co/).waitFor();
    await page.evaluate(() => { window.failPublicIp = false; });
    await publicIp.click();
    await page.getByText('2001:db8::24', { exact: true }).waitFor();
    await page.getByText('Paris, France', { exact: true }).waitFor();
    await page.getByLabel('Show yt-dlp debug messages while opening a video').check();
    await page.getByRole('button', { name: 'Startup diagnostics' }).click();
    const diagnostics = page.getByRole('dialog', { name: 'Startup diagnostics' });
    await diagnostics.getByText(/No recordings yet/).waitFor();
    await page.evaluate(() => {
      window.startupHistory = [
        { request: 17, time: Date.now(), status: 'Playback started', queue: 0, resolve: 1500, play: 2010,
          events: [[10, 'event=player_cache result=hit bytes=12345'], [12, 'event=http_start http=1 site=youtube'], [1212, 'event=http_end http=1 open_ms=1200 outcome=headers status=200'],
            [1400, 'event=deno_run call=1 duration_ms=180 outcome=ok'], [1410, 'event=deno_output call=1 duration_ms=10'],
            [1490, 'event=extract_end duration_ms=1480 requests=1 request_errors=0 timeouts=0 retries=0 omitted_requests=0']] },
        { request: 14, time: Date.now() - 60000, status: 'Cancelled', events: [[47, 'Cancelled']] }
      ];
    });
    await diagnostics.getByRole('button', { name: 'Refresh' }).click();
    await diagnostics.getByText('+1200 ms since previous event').waitFor();
    await diagnostics.getByRole('button', { name: 'Copy report' }).click();
    await diagnostics.getByText('Copied', { exact: true }).waitFor();
    const report = await page.evaluate(() => navigator.clipboard.readText());
    assert.match(report, /Request to playback: 2010 ms/);
    assert.match(report, /Player script cache hit · Download skipped \(12345 decoded bytes\)/);
    assert.match(report, /Deno #1 · Process: 180 ms/);
    assert.match(report, /Deno #1 · Process output: 10 ms/);
    assert.match(report, /HTTP #1 · headers 200 · 1200 ms/);
    assert.match(report, /Extraction: 1480 ms.*0 retries/);
    const previousAttempt = diagnostics.getByRole('button', { name: /#14 .*Cancelled/ });
    await previousAttempt.click();
    assert.equal(await previousAttempt.getAttribute('aria-pressed'), 'true');
    await diagnostics.getByRole('button', { name: 'Copy report' }).waitFor();
    await diagnostics.getByText('47 ms', { exact: true }).waitFor();
    await diagnostics.getByRole('button', { name: 'Close' }).click();
    await page.getByRole('button', { name: 'Clear player scripts' }).click();
    await page.getByText('Player scripts cleared.').waitFor();
    assert.equal(await page.evaluate(() => calls.filter(c => c.op === 'clearPlayerCache').length), 1);
    await page.evaluate(() => { window.cloudOffline = true; });
    await page.getByRole('button', { name: 'Connect Nextcloud Files' }).click();
    await page.getByText(/Saved locally; Daytube will retry/).waitFor();
    await page.evaluate(() => { window.cloudOffline = false; window.dispatchEvent(new Event('online')); });
    await page.getByText('Synced with Nextcloud.').waitFor();
    const write = await page.evaluate(() => calls.find(c => c.op === 'cloudWrite'));
    assert.ok(write.args.data.likes.JMI_jWFLET0.active);
    assert.ok(write.args.data.follows.UCQtW2oz8ec8pHjjxawujNjg.active);
    await page.evaluate(() => {
      window.progress = { JMI_jWFLET0: { at: 12345, positionMs: 54321 } };
      window.dispatchEvent(new Event('daytube:progress'));
    });
    await page.waitForFunction(() => calls.some(c => c.op === 'cloudWrite' && c.args.data.progress.JMI_jWFLET0?.positionMs === 54321));
    const connection = await page.evaluate(() => calls.find(c => c.op === 'cloudConnect'));
    assert.deepEqual(connection.args, {});
    const importCookies = page.getByRole('button', { name: 'Import cookies.txt' });
    await importCookies.click();
    await page.getByText('Using cookies from the app’s YouTube WebView.').waitFor();
    await page.evaluate(() => { window.acceptCookies = 'guest'; });
    await importCookies.click();
    await page.getByText(/No YouTube sign-in cookie was found/).waitFor();
    await page.evaluate(() => { window.acceptCookies = 'session'; });
    await page.getByRole('button', { name: 'Replace cookies.txt' }).click();
    await page.getByText('Using imported YouTube cookies for yt-dlp.').waitFor();
    await page.getByRole('button', { name: 'Clear session' }).click();
    const confirm = page.getByRole('dialog', { name: 'Clear YouTube session?' });
    await confirm.getByRole('button', { name: 'Cancel' }).click();
    assert.equal(await page.evaluate(() => calls.filter(c => c.op === 'clear').length), 0);
    await page.getByRole('button', { name: 'Clear session' }).click();
    await confirm.getByRole('button', { name: 'Clear session' }).click();
    await page.getByText('Signed out.', { exact: false }).waitFor();
    assert.equal(await page.evaluate(() => calls.filter(c => c.op === 'clear').length), 1);
    await importCookies.waitFor();
    await page.reload();
    await nav.getByRole('button', { name: 'Latest' }).click();
    const video = page.locator('button.video').filter({ hasText: 'Island documentary' });
    await page.evaluate(() => { window.holdPlayback = true; });
    await video.click();
    await page.locator('.video-slot').getByText('0.12s · Fetching the YouTube page.').waitFor();
    const log = page.locator('.video-slot ol');
    await page.evaluate(() => { for (let i = 0; i < 32; i++) window.pushPlaybackLine(`Progress ${i}`); });
    await page.waitForFunction(() => {
      const el = document.querySelector('.video-slot ol');
      return el.scrollHeight > el.clientHeight && el.scrollHeight - el.clientHeight - el.scrollTop <= 1;
    });
    await log.evaluate(el => new Promise(resolve => {
      el.addEventListener('scroll', resolve, { once: true }); el.scrollTop = 0;
    }));
    await page.evaluate(() => window.pushPlaybackLine('While reading older lines'));
    await log.getByText('While reading older lines').waitFor({ state: 'attached' });
    assert.equal(await log.evaluate(el => el.scrollTop), 0);
    await log.evaluate(el => new Promise(resolve => {
      el.addEventListener('scroll', resolve, { once: true }); el.scrollTop = el.scrollHeight;
    }));
    await page.evaluate(() => window.pushPlaybackLine('Back at the live end'));
    await page.waitForFunction(() => {
      const el = document.querySelector('.video-slot ol');
      return el.lastElementChild.textContent === 'Back at the live end' && el.scrollHeight - el.clientHeight - el.scrollTop <= 1;
    });
    await page.getByRole('button', { name: 'Cancel opening video' }).click();
    await page.evaluate(() => { window.releasePlayback(); window.holdPlayback = false; });
    assert.equal(await page.locator('.video-slot').count(), 0);
    assert.equal(await page.getByText('PLAYER · 720p').count(), 0);
    await video.click();
    await page.locator('.video-slot').waitFor();
    assert.equal(await page.locator('.now').count(), 0);
    assert.equal(await page.locator('.video-slot + .video-row').count(), 1);
    const upNext = page.getByRole('region', { name: 'Up next' });
    await upNext.getByText('YouTube’s next video', { exact: true }).waitFor();
    await upNext.getByRole('button', { name: 'Play YouTube next: Valley birds' }).waitFor();
    await upNext.getByRole('button', { name: 'Ignore channel: Bird Channel' }).click();
    await upNext.getByRole('button', { name: 'Play YouTube next: Valley birds' }).waitFor({ state: 'hidden' });
    await nav.getByRole('button', { name: 'Settings' }).click();
    assert.equal(await page.getByRole('button', { name: 'Restore Bird Channel' }).count(), 0);
    await page.getByText('Ignored channels (1)', { exact: true }).click();
    await page.getByRole('button', { name: 'Restore Bird Channel' }).click();
    await page.getByText('Ignored channels (0)', { exact: true }).click();
    await nav.getByRole('button', { name: 'Latest' }).click();
    await upNext.getByRole('button', { name: 'Play YouTube next: Valley birds' }).waitFor();
    assert.equal(await upNext.getByText('Recent upload', { exact: true }).count(), 0);
    await upNext.getByRole('button', { name: 'Play Subscribed episode' }).waitFor();
    assert.deepEqual(await upNext.locator('h3').allTextContents(), ['This channel', 'Other channels']);
    await upNext.getByRole('button', { name: 'Play Subscribed episode' }).getByText('Subscription', { exact: true }).waitFor();
    const refreshNext = upNext.getByRole('button', { name: 'Refresh Up next' });
    const beforeRefresh = await page.evaluate(() => calls.filter(c => c.op === 'subscriptions').length);
    await page.evaluate(() => { window.failRefresh = true; });
    await refreshNext.click();
    await upNext.getByText('Couldn’t refresh all suggestions. Try again.').waitFor();
    await upNext.getByRole('button', { name: 'Play YouTube picks: Hills at dawn' }).waitFor();
    await page.evaluate(() => { window.failRefresh = false; });
    await refreshNext.click();
    await page.waitForFunction(n => calls.filter(c => c.op === 'subscriptions').length === n + 2, beforeRefresh);
    assert.equal(await upNext.locator('.suggestion-play strong').first().innerText(), 'YouTube picks: Hills at dawn');
    await upNext.getByRole('button', { name: 'Play YouTube picks: Hills at dawn' }).waitFor();
    assert.equal(await upNext.getByRole('button', { name: 'Play Coastal trails' }).count(), 0);
    await upNext.getByRole('button', { name: 'Play Ocean wildlife' }).waitFor();
    assert.equal(await upNext.getByRole('button', { name: 'Play Cliff clip' }).count(), 0);
    assert.equal(await page.locator('button.video').getByText('Cliff clip').count(), 0);
    assert.equal(await upNext.getByRole('button', { name: 'Play More ocean wildlife' }).count(), 0);
    const playback = await page.evaluate(() => calls.find(c => c.op === 'play'));
    assert.deepEqual(playback.args, { id: 'JMI_jWFLET0', quality: 720, streamMode: 'auto', language: 'ru', dubbed: false, debug: true,
      resume: { at: 12345, positionMs: 54321 } });
    assert.equal(await page.getByRole('button', { name: 'Playback options' }).count(), 0);
    assert.equal(await page.getByRole('button', { name: 'Fullscreen', exact: true }).count(), 0);
    const plays = await page.evaluate(() => calls.filter(c => c.op === 'play').length);
    await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
    const jump = page.getByRole('button', { name: 'Scroll to player' });
    await jump.click();
    await jump.waitFor({ state: 'hidden' });
    await page.waitForFunction(() => document.querySelector('.video-slot').getBoundingClientRect().top >= 0);
    assert.equal(await page.evaluate(() => calls.filter(c => c.op === 'play').length), plays);
    await page.evaluate(() => window.dispatchEvent(new CustomEvent('daytube:ended', { detail: 'JMI_jWFLET0' })));
    await nav.getByRole('button', { name: 'Search' }).click();
    await page.getByRole('searchbox').fill('other results');
    await page.getByRole('searchbox').press('Enter');
    await video.waitFor();
    assert.equal(await page.locator('button.video').getByText('Cliff clip').count(), 0);
    await page.getByRole('searchbox').clear();
    await page.getByRole('heading', { name: 'Recommended by YouTube' }).waitFor();
    await page.locator('button.video').getByText('Island documentary').waitFor();
    assert.equal(await page.locator('.video-slot').count(), 0);
    await page.waitForFunction(() => calls.filter(c => c.op === 'place').at(-1)?.args.visible === false);
    await nav.getByRole('button', { name: 'Latest' }).click();
    await page.locator('.video-slot + .video-row').waitFor();
    await page.waitForFunction(() => calls.filter(c => c.op === 'place').at(-1)?.args.visible === true);
    assert.equal(await page.evaluate(() => calls.filter(c => c.op === 'play').length), plays);
    await page.evaluate(() => window.dispatchEvent(new Event('daytube:collapse')));
    await page.locator('.video-slot').waitFor({ state: 'hidden' });
    await video.click();
    await page.locator('.video-slot + .video-row').waitFor();
    assert.ok(await page.evaluate(() => calls.some(c => c.op === 'reopenInline')));
    assert.equal(await page.evaluate(() => calls.filter(c => c.op === 'play').length), plays);

    await page.evaluate(() => {
      window.cannotReusePlayback = true;
      window.dispatchEvent(new Event('daytube:collapse'));
    });
    await page.locator('.video-slot').waitFor({ state: 'hidden' });
    await video.click();
    await page.waitForFunction(count => calls.filter(c => c.op === 'play').length === count + 1, plays);
    await page.evaluate(() => window.dispatchEvent(new Event('daytube:playerOptions')));
    const options = page.getByRole('dialog', { name: 'Playback options' });
    await options.getByRole('radio', { name: 'Russian' }).check();
    assert.equal(await options.getByLabel(/Listen only/).count(), 0);
    await options.getByRole('button', { name: 'Apply' }).click();
    assert.equal(await page.evaluate(() => calls.find(c => c.op === 'applyPlayerOptions').args.caption), 'ru');
    await upNext.getByRole('button', { name: 'Play Ocean wildlife' }).click();
    await upNext.getByRole('button', { name: 'Play Island documentary' }).waitFor();
    const activeRow = page.locator('.video-slot + .video-row');
    await activeRow.getByRole('button', { name: 'Like Ocean wildlife' }).click();
    await activeRow.getByRole('button', { name: 'Copy link for Ocean wildlife' }).waitFor();
    await activeRow.getByRole('button', { name: 'Follow Wildlife Channel' }).click();
    assert.equal(await activeRow.getByText('Island documentary').count(), 0);
    assert.equal(await page.locator('.video-slot + .video-row').count(), 1);
    assert.ok(await page.evaluate(() => calls.some(c => c.op === 'play' && c.args.id === 'BBBBBBBBBBB')));
    const shortcut = page.getByRole('button', { name: 'Open current video: Ocean wildlife' });
    for (const tab of ['Search', 'Likes', 'Settings']) {
      await nav.getByRole('button', { name: tab }).click();
      assert.equal(await page.locator('.now').count(), 0);
      assert.equal(await shortcut.count(), 0);
    }
    const autoplay = page.getByLabel('Autoplay next video');
    assert.equal(await autoplay.isChecked(), false);
    await autoplay.check();
    await nav.getByRole('button', { name: 'Following' }).click();
    assert.equal(await shortcut.count(), 0);
    const followingNames = page.locator('.channel-row .channel-name');
    const originalNames = await followingNames.allTextContents();
    assert.equal(originalNames.length, 2);
    await dragChannel(originalNames[0], originalNames[1]);
    assert.deepEqual(await followingNames.allTextContents(), [...originalNames].reverse());
    await nav.getByRole('button', { name: 'Latest' }).click();
    await activeRow.getByText('Ocean wildlife').waitFor();
    await page.evaluate(() => window.dispatchEvent(new CustomEvent('daytube:ended', { detail: 'BBBBBBBBBBB' })));
    await activeRow.getByText('Island documentary').waitFor();
    assert.equal(await page.evaluate(() => calls.filter(c => c.op === 'play' && c.args.autoplayFrom === 'BBBBBBBBBBB').at(-1).args.id), 'JMI_jWFLET0');
    await page.evaluate(() => { window.cannotReusePlayback = false; });
    await nav.getByRole('button', { name: 'Settings' }).click();
    await page.getByRole('button', { name: 'Stream mode: Auto' }).click();
    const streamModeDialog = page.getByRole('dialog', { name: 'Stream mode' });
    await streamModeDialog.getByRole('radio', { name: 'Single stream' }).check();
    await streamModeDialog.getByRole('button', { name: 'Apply' }).click();
    await page.getByRole('button', { name: 'Stream mode: Single stream' }).waitFor();
    await nav.getByRole('button', { name: 'Search' }).click();
    await video.click();
    await page.waitForFunction(() => calls.some(c => c.op === 'play' && c.args.streamMode === 'single'));
    assert.ok(await page.evaluate(() => calls.some(c => c.op === 'reopenInline' && c.args.streamMode === 'single')));
    for (const [label, mode] of [['Separate: direct video', 'separateDirect'], ['Separate: HLS video', 'separateHls']]) {
      await nav.getByRole('button', { name: 'Settings' }).click();
      await page.getByRole('button', { name: /^Stream mode:/ }).click();
      await streamModeDialog.getByRole('radio', { name: label, exact: true }).check();
      await streamModeDialog.getByRole('button', { name: 'Apply' }).click();
      await nav.getByRole('button', { name: 'Search' }).click();
      await video.click();
      await page.waitForFunction(mode => calls.some(c => c.op === 'play' && c.args.streamMode === mode && c.args.quality === 720), mode);
    }
    await nav.getByRole('button', { name: 'Settings' }).click();
    const forceIpv4 = page.getByLabel('Use IPv4 for yt-dlp');
    assert.equal(await page.getByLabel('Reuse preprocessed player scripts').count(), 0);
    assert.equal(await forceIpv4.isChecked(), false);
    await forceIpv4.check();
    assert.equal(await page.evaluate(() => calls.some(c => c.op === 'networkBenchmark')), false);
    await page.getByLabel('Compare IPv4 and automatic DNS after the test').check();
    await page.getByRole('button', { name: 'Run network test' }).click();
    await page.getByText('2/3 succeeded · Median 225 ms · IPv4 only').waitFor();
    await page.getByRole('button', { name: 'View network report' }).click();
    const network = page.getByRole('dialog', { name: 'Network report' });
    await network.getByText(/TLS handshake: 42 ms/).waitFor();
    await network.getByRole('button', { name: 'Copy report' }).click();
    await network.getByText('Copied', { exact: true }).waitFor();
    const networkText = await page.evaluate(() => navigator.clipboard.readText());
    assert.match(networkText, /IPv4 DNS cache: 0 hits, 1 misses\nDNS: 2 ms\nTCP: 5 ms/);
    assert.match(networkText, /Automatic DNS \(system\): 109 ms/);
    assert.match(networkText, /Read after open: 0 ms/);
    await network.getByRole('button', { name: 'Close' }).click();
    await nav.getByRole('button', { name: 'Search' }).click();
    await video.click();
    await page.waitForFunction(() => calls.some(c => c.op === 'play' && c.args.forceIpv4 === true));
    await page.evaluate(() => window.dispatchEvent(new CustomEvent('daytube:ended', { detail: 'JMI_jWFLET0' })));
    await page.waitForFunction(() => calls.some(c => c.op === 'play' && c.args.id === 'FFFFFFFFFFF' && c.args.autoplayFrom === 'JMI_jWFLET0'));
    await page.evaluate(() => window.dispatchEvent(new Event('daytube:stopped')));
    await page.getByRole('button', { name: /^Open current video:/ }).waitFor({ state: 'hidden' });
    await nav.getByRole('button', { name: 'Likes' }).click();
    const channelNames = page.locator('.liked-group .channel-name');
    assert.deepEqual(await channelNames.allTextContents(), ['Wildlife Channel', 'Nature Channel']);
    await dragChannel('Nature Channel', 'Wildlife Channel');
    assert.deepEqual(await channelNames.allTextContents(), ['Nature Channel', 'Wildlife Channel']);
    await likeGroup.click();
    await likedChannel.locator('button.video').filter({ hasText: 'Island documentary' }).click();
    const likedNext = likedChannel.getByRole('region', { name: 'Up next' });
    await likedNext.getByRole('button', { name: 'Play YouTube next: Valley birds' }).waitFor();
    await likedNext.getByRole('button', { name: 'Play Subscribed episode' }).waitFor();
    assert.deepEqual(await likedNext.locator('h3').allTextContents(), ['This channel', 'Other channels']);
    assert.equal(await likedNext.locator('.suggestion-play strong').first().innerText(), 'YouTube picks: Hills at dawn');
    for (const [action, title] of [['Import cookies.txt', 'Account one pick'], ['Replace cookies.txt', 'Account two pick']]) {
      await nav.getByRole('button', { name: 'Settings' }).click();
      await page.evaluate(value => { window.acceptCookies = 'session'; window.pickTitle = value; }, title);
      await page.getByRole('button', { name: action }).click();
      await nav.getByRole('button', { name: 'Likes' }).click();
      await likedNext.getByRole('button', { name: `Play ${title}` }).waitFor();
    }
    await nav.getByRole('button', { name: 'Settings' }).click();
    await page.getByRole('button', { name: 'Clear session' }).click();
    await confirm.getByRole('button', { name: 'Clear session' }).click();
    await nav.getByRole('button', { name: 'Likes' }).click();
    await likedNext.getByRole('button', { name: 'Play YouTube picks: Hills at dawn' }).waitFor();
    assert.equal(await likedNext.getByText('Account two pick').count(), 0);
    assert.equal(await likedNext.getByText('Subscribed episode').count(), 0);
    await likedNext.getByRole('button', { name: 'Ignore channel: Bird Channel' }).click();
    await likedNext.getByRole('button', { name: 'Play YouTube next: Valley birds' }).waitFor({ state: 'hidden' });
    await likedNext.getByRole('button', { name: 'Play YouTube picks: Hills at dawn' }).click();
    await activeRow.getByRole('button', { name: 'Like YouTube picks: Hills at dawn' }).click();
    await activeRow.getByRole('button', { name: 'Unlike YouTube picks: Hills at dawn' }).waitFor();
    await likedNext.getByText('No YouTube recommendations available for this video.').waitFor();
    assert.equal(await likedNext.locator('.suggestion-play').count(), 0);
    assert.equal(await page.locator('.video-slot').count(), 1);
    const channelToggle = likedChannel.getByRole('button', { name: /Nature Channel.*2 videos/ });
    await channelToggle.click();
    assert.equal(await likedChannel.locator('.video-row').count(), 0);
    await channelToggle.click();
    await activeRow.getByRole('button', { name: 'Unlike YouTube picks: Hills at dawn' }).waitFor();
    await page.evaluate(() => window.dispatchEvent(new Event('daytube:collapse')));
    await page.locator('.video-slot').waitFor({ state: 'hidden' });
    await likedChannel.getByRole('button', { name: 'Unlike Island documentary' }).waitFor();
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
    assert.deepEqual(errors, []);
    console.log(`Passed browser smoke test at ${viewport.width}×${viewport.height}`);
    await page.close();
  }
} finally {
  try { await browser?.close(); }
  finally { if (server) await new Promise(resolve => server.close(resolve)); }
}
