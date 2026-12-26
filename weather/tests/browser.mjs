import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { preview as startPreview } from 'vite';
import { afterMidnight, beforeMidnight, fixture } from './fixtures/forecast.js';

const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PLAYWRIGHT_MODULE ?? '../.dev/browser/node_modules/playwright');
const browser = await chromium.launch();
let server;

try {
  if (!process.env.DAYBREAK_URL) server = await startPreview({ preview: { host: '127.0.0.1', port: 0 } });
  const base = process.env.DAYBREAK_URL || server.resolvedUrls.local[0];
  const context = await browser.newContext({ viewport: { width: 390, height: 800 },
    isMobile: true, hasTouch: true, timezoneId: 'America/Los_Angeles', locale: 'en-US',
    geolocation: { latitude: -33.862, longitude: 151.207 }, permissions: ['geolocation'] });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.clock.setFixedTime(beforeMidnight);
  const requested = [];
  let failing = false;
  await context.route('https://geocoding-api.open-meteo.com/**', async route => {
    const url = new URL(route.request().url());
    const name = url.searchParams.get('name');
    const sydney = { id: 1, name: 'Sydney', latitude: -33.86, longitude: 151.21, country: 'Australia', country_code: 'AU', admin1: 'New South Wales' };
    const hobart = { id: 2, name: 'Hobart', latitude: -42.88, longitude: 147.33, country: 'Australia', admin1: 'Tasmania' };
    if (url.pathname === '/v1/get') {
      const city = url.searchParams.get('id') === '1' ? sydney : hobart;
      await route.fulfill({ json: url.searchParams.get('language') === 'ru'
        ? { ...city, name: city.id === 1 ? 'Сидней' : 'Хобарт', country: 'Австралия', admin1: city.id === 1 ? 'Новый Южный Уэльс' : 'Тасмания' }
        : city });
      return;
    }
    await route.fulfill({ json: { results: name === 'Sydney' ? [sydney] : name === 'Hobart' ? [hobart] : [] } });
  });
  await context.route('https://api.open-meteo.com/**', async route => {
    const params = new URL(route.request().url()).searchParams;
    requested.push(params.get('latitude'));
    assert.equal(params.get('wind_speed_unit'), 'ms');
    assert.equal(params.get('forecast_days'), '11');
    const data = fixture().data;
    data.current.weather_code = params.get('latitude') === '-33.86' ? 63 : 73;
    data.hourly.temperature_2m[23] = -4;
    data.hourly.apparent_temperature[23] = 0;
    await route.fulfill(failing ? { status: 503 } : { json: data });
  });
  await page.goto(base);
  const search = () => page.getByRole('button', { name: 'Find a place' }).first().click();
  const favorite = () => page.getByRole('button', { name: 'Favorite this place' }).click();
  const tabs = page.getByRole('navigation', { name: 'Main' });
  await search();
  await page.getByRole('button', { name: 'Close', exact: true }).click();
  assert.equal(await page.getByRole('dialog').count(), 0);

  async function pick(name) {
    await search();
    await page.getByRole('searchbox').fill(name);
    await page.getByRole('button', { name: new RegExp(name) }).click();
    await page.getByRole('region', { name: 'Current conditions' }).waitFor();
  }
  await pick('Sydney');
  await page.getByText('4 m/s', { exact: true }).waitFor();
  const weatherMotion = () => page.locator('.weather-art-motion').evaluate(node => {
    const style = getComputedStyle(node);
    return [style.animationName, style.animationIterationCount];
  });
  assert.deepEqual(await weatherMotion(), ['rain-drift', '1']);
  await page.emulateMedia({ reducedMotion: 'reduce' });
  assert.deepEqual(await weatherMotion(), ['none', '1']);
  await page.emulateMedia({ reducedMotion: 'no-preference' });
  const hourlyToggle = () => page.locator('.hourly-toggle');
  const hourList = () => page.getByRole('list', { name: 'Hourly forecast for today and tomorrow' });
  assert.equal(await hourlyToggle().getAttribute('aria-expanded'), 'false');
  const hourlyRange = hourlyToggle().getByText('Today and tomorrow', { exact: true });
  await hourlyRange.waitFor();
  const hourlyRight = await hourlyRange.boundingBox();
  const dailyRight = await page.getByText('Today + 10 days', { exact: true }).boundingBox();
  assert.ok(Math.abs((hourlyRight.x + hourlyRight.width) - (dailyRight.x + dailyRight.width)) < 1);
  await hourlyToggle().click();
  await hourlyRange.waitFor();
  const firstHour = hourList().getByRole('listitem').first();
  assert.equal(await firstHour.locator('.hour-time').innerText(), '11:00 PM');
  assert.equal(await hourList().getByRole('listitem').count(), 25);
  const hourlyTemps = firstHour.locator('.forecast-temps');
  assert.match(await hourlyTemps.innerText(), /-4°\nFeels 0°/);
  assert.equal(await hourlyTemps.locator('.temp-cold').innerText(), '-4°');
  assert.equal(await hourlyTemps.locator('.temp-neutral').innerText(), '0°');
  const coldStyle = await hourlyTemps.locator('.temp-cold').evaluate(node => {
    const style = getComputedStyle(node);
    return { background: style.backgroundColor, size: parseFloat(style.fontSize) };
  });
  assert.equal(coldStyle.background, 'rgba(0, 0, 0, 0)');
  assert.ok(coldStyle.size >= 16);
  const weather = firstHour.locator('.forecast-weather');
  assert.deepEqual(await weather.locator('dt').allTextContents(), ['Wind', 'Precipitation']);
  assert.deepEqual(await weather.locator('dd').allTextContents(), ['3 m/s', '0 mm']);
  const conditionBox = await weather.locator('.condition-line').boundingBox();
  const metricsBox = await weather.locator('.forecast-metrics').boundingBox();
  assert.equal(metricsBox.x, conditionBox.x);
  assert.ok(metricsBox.y >= conditionBox.y + conditionBox.height);
  assert.equal(await firstHour.getByRole('button').count(), 0);
  assert.equal(await page.getByText(/WMO code/i).count(), 0);
  const firstDay = page.getByRole('list', { name: 'Daily forecast' }).getByRole('listitem').first();
  assert.deepEqual(await firstDay.locator('.forecast-metrics dt').allTextContents(), ['Peak wind', 'Precipitation']);
  const daylight = page.getByRole('region', { name: 'Today’s daylight' });
  await daylight.getByText('Sunrise', { exact: true }).waitFor();
  await daylight.getByText('Sunset', { exact: true }).waitFor();
  assert.match(await firstDay.locator('.forecast-temps small').innerText(), /^Feels 11°–25°$/);
  assert.equal(await firstDay.locator('.temp-warm').count(), 4);
  assert.match(await firstDay.getAttribute('class'), /special-date/);
  assert.equal(await page.evaluate(() => JSON.parse(localStorage.getItem('daybreak-v1')).selected.countryCode), 'AU');
  assert.equal(await page.locator('.holiday-name').count(), 0);
  assert.equal(await firstDay.getByRole('button').count(), 0);
  await favorite();
  await pick('Hobart');
  await favorite();
  await tabs.getByRole('button', { name: 'Favorites' }).click();
  const order = async () => page.locator('.favorites-list .favorite-name strong').allTextContents();
  assert.equal(await page.getByRole('button', { name: 'Reorder', exact: true }).count(), 0);
  const cdp = await context.newCDPSession(page);
  const handle = await page.locator('.drag-handle').nth(1).boundingBox();
  const target = await page.locator('.drag-handle').first().boundingBox();
  const x = handle.x + handle.width / 2;
  const touch = (type, y) => cdp.send('Input.dispatchTouchEvent', { type, touchPoints: y === undefined ? [] : [{ x, y }] });
  await touch('touchStart', handle.y + handle.height / 2);
  await touch('touchMove', target.y + 5);
  await page.waitForFunction(() => document.querySelector('.favorites-list li strong')?.textContent === 'Hobart');
  await touch('touchEnd');
  assert.deepEqual(await order(), ['Hobart', 'Sydney']);
  await page.getByRole('button', { name: 'Move Sydney up' }).press('Enter');
  assert.deepEqual(await order(), ['Sydney', 'Hobart']);
  await page.getByRole('button', { name: 'Move Hobart up' }).press('Enter');
  assert.deepEqual(await order(), ['Hobart', 'Sydney']);
  const before = requested.length;
  await page.getByRole('button', { name: 'Refresh favorites' }).click();
  await page.waitForFunction(() => !document.querySelector('[aria-label="Refresh favorites"]').disabled);
  assert.deepEqual(requested.slice(before).sort(), ['-33.86', '-42.88']);

  failing = true;
  await page.getByRole('button', { name: /^Sydney/ }).click();
  await page.getByRole('heading', { name: 'Sydney.' }).waitFor();
  const handled = await page.evaluate(() => !window.dispatchEvent(new Event('daybreak-back', { cancelable: true })));
  assert.equal(handled, true);
  await page.getByRole('heading', { name: 'Favorites.' }).waitFor();
  assert.deepEqual(await order(), ['Hobart', 'Sydney']);
  await page.getByRole('button', { name: /^Sydney/ }).click();
  await page.getByRole('button', { name: 'Refresh forecast' }).click();
  await page.getByText(/Refresh failed · Saved/).waitFor();
  await page.getByText('4 m/s', { exact: true }).waitFor();
  failing = false;

  await search();
  await page.getByRole('button', { name: 'Use my location' }).click();
  await page.getByRole('heading', { name: 'My location.' }).waitFor();
  await page.getByText('-33.86°, 151.21°', { exact: true }).waitFor();
  await tabs.getByRole('button', { name: 'Favorites' }).click();
  await page.getByRole('button', { name: /^Sydney/ }).click();
  await page.waitForFunction(() => {
    const names = JSON.parse(localStorage.getItem('daybreak-v1')).localizedPlaces;
    return names['city:1']?.ru?.name && names['city:2']?.ru?.name;
  });

  // The installed Android bundle can load its UI offline; keep localhost available to emulate that in Chromium.
  await page.addInitScript(() => Object.defineProperty(navigator, 'onLine', { get: () => false }));
  await page.clock.setFixedTime(afterMidnight);
  const offlineBefore = requested.length;
  await page.reload();
  await page.getByRole('heading', { name: 'Sydney.' }).waitFor();
  assert.doesNotMatch(await page.locator('.hero').innerText(), /cached hourly estimate/i);
  assert.match(await page.locator('.updated').innerText(), /^Updated /i);
  assert.match(await page.locator('.temperature').innerText(), /^17°/);
  await page.getByText(/Sunday, Dec 20/i).waitFor();
  await hourlyToggle().click();
  await hourList().waitFor();
  const firstTomorrow = hourList().getByRole('listitem').filter({ has: page.getByRole('heading', { name: 'Tomorrow', exact: true }) });
  assert.equal(await firstTomorrow.locator('.hour-time').innerText(), '12:00 AM');
  assert.equal(await hourList().getByRole('listitem').count(), 48);
  assert.equal(await page.getByRole('button', { name: 'Tomorrow', exact: true }).count(), 0);
  await hourlyToggle().click();
  await page.screenshot({ path: '.dev/daybreak-mobile.png', fullPage: true });
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), true);
  await page.setViewportSize({ width: 1024, height: 650 });
  await page.screenshot({ path: '.dev/daybreak-wide.png', fullPage: true });
  await page.setViewportSize({ width: 390, height: 340 });
  const settings = tabs.getByRole('button', { name: 'Settings' });
  await settings.click();
  await page.getByRole('heading', { name: 'Settings.' }).waitFor();
  assert.equal(await settings.getAttribute('aria-current'), 'page');
  const units = page.getByRole('group', { name: 'Weather units' });
  assert.equal(await units.getByRole('radio', { name: /^Metric/ }).isChecked(), true);
  await units.getByText('Imperial', { exact: true }).click();
  assert.equal(await units.getByRole('radio', { name: /^Imperial/ }).isChecked(), true);
  const settingsBack = await page.evaluate(() => !window.dispatchEvent(new Event('daybreak-back', { cancelable: true })));
  assert.equal(settingsBack, true);
  assert.match(await page.locator('.temperature').innerText(), /^63°/);
  await page.setViewportSize({ width: 390, height: 800 });

  await search();
  const savedResults = page.getByRole('list', { name: 'Favorites' });
  assert.deepEqual(await savedResults.locator('strong').allTextContents(), ['Hobart', 'Sydney']);
  await page.getByRole('searchbox').fill('Hob');
  assert.deepEqual(await savedResults.locator('strong').allTextContents(), ['Hobart']);
  await savedResults.getByRole('button', { name: /Hobart/ }).click();
  await page.getByRole('heading', { name: 'Hobart.' }).waitFor();
  await tabs.getByRole('button', { name: 'Favorites' }).click();
  assert.doesNotMatch(await page.locator('.favorites-list').innerText(), /\bSaved /i);
  await tabs.getByRole('button', { name: 'Forecast' }).click();
  await tabs.getByRole('button', { name: 'Settings' }).click();
  await page.getByText('Русский', { exact: true }).click();
  await page.getByRole('heading', { name: 'Настройки.' }).waitFor();
  assert.equal(await page.getByRole('group', { name: 'Календарь праздников' }).count(), 0);
  assert.equal(await page.locator('html').getAttribute('lang'), 'ru');
  await page.reload();
  await page.getByRole('heading', { name: 'Хобарт.' }).waitFor();
  await page.getByRole('main').getByText('Тасмания, Австралия', { exact: true }).waitFor();
  await page.getByRole('region', { name: 'Текущая погода' }).getByText('Переменная облачность').waitFor();
  await hourlyToggle().click();
  const russianHours = page.getByRole('list', { name: 'Почасовой прогноз на сегодня и завтра' });
  const midnight = russianHours.getByRole('listitem').filter({ has: page.getByRole('heading', { name: 'Завтра', exact: true }) });
  assert.equal(await midnight.locator('.hour-time').innerText(), '00:00');
  await page.getByRole('button', { name: 'Найти место', exact: true }).click();
  await page.getByRole('searchbox').fill('Sydney');
  await page.getByRole('list', { name: 'Избранное' }).getByRole('button', { name: /^Сидней/ }).waitFor();
  await page.getByRole('button', { name: 'Закрыть', exact: true }).click();
  await page.getByRole('button', { name: 'Настройки', exact: true }).click();
  await page.getByText('English', { exact: true }).click();
  await page.getByRole('heading', { name: 'Settings.' }).waitFor();
  await page.getByRole('button', { name: 'Forecast', exact: true }).click();
  await page.getByRole('heading', { name: 'Hobart.' }).waitFor();
  assert.equal(requested.length, offlineBefore);
  assert.deepEqual(errors, []);

  const widgetContext = await browser.newContext({ viewport: { width: 390, height: 800 }, locale: 'en-US' });
  await widgetContext.route('https://geocoding-api.open-meteo.com/**', route => route.fulfill({ status: 503 }));
  const widgetPage = await widgetContext.newPage();
  const widgetCity = { id: 'city:1', name: 'Sydney', detail: 'Australia', lat: -33.86, lon: 151.21 };
  const widgetCache = fixture();
  const widgetLabels = { en: { name: 'Sydney', detail: 'Australia' }, ru: { name: 'Сидней', detail: 'Австралия' } };
  await widgetPage.clock.setFixedTime(beforeMidnight);
  await widgetPage.addInitScript(({ city, cache, labels }) => {
    localStorage.setItem('daybreak-v1', JSON.stringify({ favorites: [city], records: { [city.id]: cache }, localizedPlaces: { [city.id]: labels } }));
    window.DaybreakAndroid = {
      widgetConfiguration: () => JSON.stringify({ id: 17, shade: 'dark' }),
      widgetPlaces: () => JSON.stringify([city]),
      widgetAlarm: () => JSON.stringify({ time: '7:35 AM', managerTime: '6:35 AM', zone: 'America/New_York', source: 'Test Clock', is24Hour: true,
        legacyTime: '7:35 AM', sourcePackage: 'com.android.deskclock', offset: '-05:00', dst: false }),
      widgetPreferences(language, units, labelsJson) { window.widgetLabels = JSON.parse(labelsJson); },
      saveWidget(data) { window.widgetSave = JSON.parse(data); return true; },
      cancelWidget() { window.widgetCancelled = true; },
    };
  }, { city: widgetCity, cache: widgetCache, labels: widgetLabels });
  await widgetPage.goto(base);
  await widgetPage.getByRole('heading', { name: 'Weather widget.' }).waitFor();
  const saveWidget = widgetPage.getByRole('button', { name: 'Save widget' });
  assert.equal(await saveWidget.isDisabled(), true);
  await widgetPage.getByRole('button', { name: 'Cancel' }).click();
  assert.equal(await widgetPage.evaluate(() => window.widgetCancelled), true);
  await widgetPage.getByRole('button', { name: 'Find a place' }).click();
  await widgetPage.getByRole('list', { name: 'Favorites' }).getByRole('button', { name: /^Sydney/ }).click();
  const preview = widgetPage.getByRole('region', { name: 'Widget preview' });
  await preview.getByText('22°', { exact: true }).waitFor();
  assert.equal(await preview.getByText('From cache', { exact: true }).count(), 0);
  await preview.locator('.widget-preview-time').getByText('23:55', { exact: true }).waitFor();
  assert.equal(await preview.locator('.widget-preview-time small').count(), 0);
  assert.equal(await preview.getAttribute('data-shade'), 'medium');
  assert.deepEqual(await widgetPage.getByRole('group', { name: 'Background shade' }).getByRole('radio').count(), 3);
  await widgetPage.getByText('Light shade · 10%', { exact: true }).click();
  assert.equal(await preview.getAttribute('data-shade'), 'light');
  await widgetPage.getByText('Semi-transparent gray · 25%', { exact: true }).click();
  assert.equal(await preview.getAttribute('data-shade'), 'medium');
  await preview.getByText('7:35 AM', { exact: true }).waitFor();
  await widgetPage.getByText('Next alarm: 7:35 AM (America/New_York).', { exact: true }).waitFor();
  await widgetPage.getByText('Reported alarm app: Test Clock', { exact: true }).waitFor();
  await widgetPage.getByText('Alarm diagnostics', { exact: true }).click();
  for (const line of ['AlarmManager: 6:35 AM', 'Legacy alarm setting: 7:35 AM', 'Source package: com.android.deskclock',
    'Phone time zone: America/New_York', 'UTC offset: -05:00', 'Daylight saving time: No']) {
    await widgetPage.getByText(line, { exact: true }).waitFor();
  }
  const temps = preview.locator('.widget-preview-temps');
  assert.match(await temps.locator('small').innerText(), /\(21°\)/);
  assert.equal(await temps.locator('strong').evaluate(node => getComputedStyle(node).fontSize),
    await temps.locator('small').evaluate(node => getComputedStyle(node).fontSize));
  const glance = preview.locator('.widget-preview-glance');
  const icon = temps.getByRole('img', { name: 'Clear' }).locator('svg');
  const fontSize = await temps.locator('strong').evaluate(node => parseFloat(getComputedStyle(node).fontSize));
  assert.ok(Math.abs((await icon.boundingBox()).width - fontSize) < 0.1);
  await glance.getByText('0 mm', { exact: true }).waitFor();
  await glance.getByText('4 m/s', { exact: true }).waitFor();
  assert.deepEqual((await glance.locator('small').allTextContents()).map(text => text.trim()), ['4 m/s', '0 mm']);
  const tempBox = await temps.boundingBox();
  const glanceBox = await glance.boundingBox();
  assert.ok(glanceBox.y > tempBox.y);
  assert.ok(Math.abs((tempBox.x + tempBox.width / 2) - (glanceBox.x + glanceBox.width / 2)) < 1);
  assert.equal(await glance.locator('svg').count(), 2);
  const placeBox = await preview.getByText('Sydney', { exact: true }).boundingBox();
  assert.ok(placeBox.y < tempBox.y);
  assert.ok(Math.abs((tempBox.x + tempBox.width / 2) - (placeBox.x + placeBox.width / 2)) < 1);
  assert.deepEqual(await widgetPage.evaluate(() => window.widgetLabels), { [widgetCity.id]: widgetLabels });
  await widgetPage.getByText('Transparent', { exact: true }).click();
  await widgetPage.getByText('Black', { exact: true }).click();
  assert.equal(await preview.getAttribute('data-shade'), 'clear');
  assert.equal(await preview.getAttribute('data-ink'), 'black');
  await widgetPage.getByRole('radio', { name: 'Scenic' }).check();
  assert.equal(await preview.getAttribute('data-style'), 'scenic');
  await preview.locator('.widget-art').waitFor();
  await preview.getByText('Clear', { exact: true }).waitFor();
  const scenicWeather = await preview.locator('.widget-preview-weather').boundingBox();
  const scenicClock = await preview.locator('.widget-preview-clock').boundingBox();
  const scenicFooter = await preview.locator('.widget-preview-footer').boundingBox();
  const scenicIcon = await preview.getByRole('img', { name: 'Clear' }).boundingBox();
  const scenicCondition = await preview.locator('.widget-preview-condition').boundingBox();
  const scenicClockSize = await preview.locator('.widget-preview-time strong').evaluate(node => parseFloat(getComputedStyle(node).fontSize));
  const scenicDateSize = await preview.locator('.widget-preview-date small').evaluate(node => parseFloat(getComputedStyle(node).fontSize));
  const gearBox = await preview.locator('.widget-preview-settings').boundingBox();
  const previewBox = await preview.boundingBox();
  const scenicTemps = await temps.boundingBox();
  const feels = await temps.locator('small').boundingBox();
  assert.ok(scenicClock.x < scenicWeather.x);
  assert.ok(scenicIcon.x + scenicIcon.width <= scenicTemps.x);
  assert.ok(previewBox.x + previewBox.width - (feels.x + feels.width) >= 16);
  assert.ok(scenicIcon.width >= 52);
  assert.ok(scenicCondition.y >= scenicIcon.y + scenicIcon.height);
  assert.ok(Math.abs(scenicCondition.x - scenicIcon.x) < 1);
  assert.ok(scenicCondition.y + scenicCondition.height <= scenicFooter.y);
  assert.ok(scenicClockSize >= 44 && scenicDateSize >= 17);
  assert.ok(Math.abs(scenicClock.height - scenicWeather.height) < 23);
  assert.ok(previewBox.x + previewBox.width - (gearBox.x + gearBox.width) <= 10);
  assert.ok(previewBox.y + previewBox.height - (gearBox.y + gearBox.height) <= 6);
  assert.ok(scenicFooter.x >= scenicWeather.x && scenicFooter.x + scenicFooter.width <= scenicWeather.x + scenicWeather.width + 1);
  assert.ok(scenicFooter.y > scenicTemps.y + scenicTemps.height);
  await preview.locator('.widget-preview-clock').getByText('7:35 AM', { exact: true }).waitFor();
  assert.deepEqual((await glance.locator('small').allTextContents()).map(text => text.trim()), ['4 m/s', '0 mm']);
  const background = widgetPage.getByRole('group', { name: 'Background shade' });
  assert.equal(await background.getByRole('radio').count(), 3);
  await background.getByRole('radio', { name: 'Location sketch' }).check();
  await widgetPage.getByText('No sketch for this location yet. The widget will use weather artwork instead.', { exact: true }).waitFor();
  assert.equal(await preview.locator('.landmark-art').count(), 0);
  assert.equal(await preview.locator('.widget-art').count(), 1);
  assert.equal(await preview.getAttribute('data-ink'), 'white');
  await widgetPage.getByRole('radio', { name: 'Black', exact: true }).check();
  assert.equal(await preview.getAttribute('data-ink'), 'black');
  assert.equal(await preview.locator('.widget-art').count(), 1);
  await background.getByRole('radio', { name: 'Transparent' }).check();
  assert.equal(await preview.getAttribute('data-shade'), 'clear');
  assert.equal(await preview.locator('.widget-art').count(), 0);
  await widgetPage.getByRole('radio', { name: 'Classic' }).check();
  assert.equal(await preview.getAttribute('data-style'), 'classic');
  assert.equal(await preview.getAttribute('data-shade'), 'clear');
  await widgetPage.getByRole('radio', { name: 'Scenic' }).check();
  assert.equal(await preview.getAttribute('data-shade'), 'clear');
  assert.equal(await preview.getAttribute('data-ink'), 'black');
  await widgetPage.getByText('Show next alarm', { exact: true }).click();
  assert.equal(await preview.getByText('7:35 AM', { exact: true }).count(), 0);
  await saveWidget.click();
  assert.deepEqual(await widgetPage.evaluate(() => window.widgetSave), { place: widgetCity, style: 'scenic', shade: 'clear', ink: 'black', scenicShade: 'clear', scenicInk: 'black', showAlarm: false, record: widgetCache, labels: widgetLabels });
  assert.equal(await widgetPage.getByRole('navigation').count(), 0);

  const russianWidget = await widgetContext.newPage();
  await russianWidget.clock.setFixedTime(beforeMidnight);
  await russianWidget.addInitScript(({ city, cache, labels }) => {
    localStorage.setItem('daybreak-v1', JSON.stringify({ language: 'ru', localizedPlaces: { [city.id]: labels } }));
    window.DaybreakAndroid = {
      widgetConfiguration: () => JSON.stringify({ id: 18, style: 'scenic', place: city,
        record: sessionStorage.getItem('oldWidgetCache') ? { ...cache, savedAt: cache.savedAt - 24 * 60 * 60 * 1000 - 1 } : cache }),
      widgetPreferences() {},
      widgetAlarm: () => JSON.stringify({ zone: 'America/New_York', is24Hour: false }),
    };
  }, { city: widgetCity, cache: widgetCache, labels: widgetLabels });
  await russianWidget.goto(base);
  const russianPreview = russianWidget.locator('.widget-preview');
  await russianPreview.getByText('Сидней', { exact: true }).waitFor();
  await russianPreview.getByText('Ясно', { exact: true }).waitFor();
  await russianPreview.locator('.widget-preview-time strong').getByText('11:55', { exact: true }).waitFor();
  assert.equal(await russianPreview.locator('.widget-preview-time small').count(), 1);
  assert.match(await russianPreview.locator('.widget-preview-date').innerText(), /19\s+дек/);
  assert.equal(await russianPreview.getByText('Из кэша', { exact: true }).count(), 0);
  await russianWidget.evaluate(() => sessionStorage.setItem('oldWidgetCache', 'yes'));
  await russianWidget.reload();
  await russianPreview.getByText('Из кэша', { exact: true }).waitFor();

  const landmarkPage = await widgetContext.newPage();
  const minsk = { id: 'city:625144', name: 'Minsk', detail: 'Belarus', lat: 53.9, lon: 27.57 };
  await landmarkPage.clock.setFixedTime(beforeMidnight);
  await landmarkPage.addInitScript(({ city, cache }) => {
    localStorage.setItem('daybreak-v1', JSON.stringify({ selected: city, records: { [city.id]: cache } }));
    Object.defineProperty(navigator, 'onLine', { get: () => false });
    window.DaybreakAndroid = {
      widgetConfiguration: () => sessionStorage.getItem('forecastMode') ? '' :
        JSON.stringify({ id: 19, style: 'scenic', scenicShade: 'landmark', place: city, record: cache }),
      widgetPreferences() {},
      saveWidget(data) { window.widgetSave = JSON.parse(data); return true; },
    };
  }, { city: minsk, cache: widgetCache });
  await landmarkPage.goto(base);
  const landmarkPreview = landmarkPage.getByRole('region', { name: 'Widget preview' });
  await landmarkPreview.locator('.landmark-art').waitFor();
  const widgetSketch = landmarkPreview.locator('.landmark-art');
  assert.equal((await widgetSketch.boundingBox()).width, 234);
  const proportional = svg => {
    const matrix = svg.getScreenCTM();
    return Math.abs(Math.hypot(matrix.a, matrix.b) - Math.hypot(matrix.c, matrix.d)) < .001;
  };
  assert.ok(await widgetSketch.evaluate(proportional));
  const widgetStrokes = await widgetSketch.locator('path').count();
  await landmarkPage.getByText('National Library of Belarus', { exact: true }).waitFor();
  await landmarkPage.getByRole('button', { name: 'Save widget' }).click();
  assert.equal(await landmarkPage.evaluate(() => window.widgetSave.scenicShade), 'landmark');
  await landmarkPage.evaluate(() => sessionStorage.setItem('forecastMode', 'yes'));
  await landmarkPage.reload();
  const cardSketch = landmarkPage.getByRole('region', { name: 'Current conditions' }).locator('.landmark-art');
  await cardSketch.waitFor();
  assert.ok(await cardSketch.locator('path').count() > widgetStrokes);
  assert.ok(await cardSketch.evaluate(proportional));

  const launchPage = await widgetContext.newPage();
  const { daily, ...widgetOnlyData } = widgetCache.data;
  await launchPage.clock.setFixedTime(beforeMidnight);
  await launchPage.addInitScript(({ city, cache }) => {
    localStorage.setItem('daybreak-v1', JSON.stringify({ selected: { id: 'city:elsewhere', name: 'Elsewhere', lat: 0, lon: 0 } }));
    Object.defineProperty(navigator, 'onLine', { get: () => false });
    window.DaybreakAndroid = {
      widgetConfiguration: () => '',
      widgetPreferences() {},
      widgetForecast: () => JSON.stringify({ place: city, record: cache }),
    };
  }, { city: widgetCity, cache: { ...widgetCache, data: widgetOnlyData } });
  await launchPage.goto(base);
  await launchPage.getByRole('heading', { name: 'Sydney.' }).waitFor();
  await launchPage.getByRole('region', { name: 'Current conditions' }).getByText('4 m/s', { exact: true }).waitFor();
  await launchPage.getByText('No daily forecast is saved for this place.').waitFor();
  console.log('Browser smoke test passed: forecasts, offline rollover, favorites, widget setup, and opening a widget’s location.');
} finally {
  await browser.close();
  await server?.close();
}
