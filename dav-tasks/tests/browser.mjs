import assert from 'node:assert/strict';
import { preview } from 'vite';
import { chromium } from '../.dev/browser/node_modules/playwright/index.mjs';
import { dayKey } from '../src/model.js';

const server = await preview({ preview: { host: '127.0.0.1', port: 0 } });
const port = server.httpServer.address().port;
let browser;
try {
  browser = await chromium.launch();
  for (const viewport of [{ width: 1200, height: 840 }, { width: 390, height: 844 }]) {
    const page = await browser.newPage({ viewport });
    page.setDefaultTimeout(5000);
    const errors = [];
    page.on('pageerror', err => errors.push(err.message));
    await page.goto(`http://127.0.0.1:${port}/`);
    await page.getByText('Browser preview', { exact: true }).waitFor({ state: 'attached' });
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
    const composer = page.getByLabel('New task title');
    assert.equal(await composer.getAttribute('rows'), '1');
    await composer.click();
    assert.equal(await composer.getAttribute('rows'), '3');
    await composer.fill('Validate the round trip\n+Sync @desk');
    async function pick(label, option) {
      await page.getByRole('button', { name: label, exact: true }).click();
      const picker = page.getByRole('dialog', { name: label.startsWith('Change status:') ? 'Step status' : label, exact: true });
      await picker.getByRole('button', { name: option, exact: true }).click();
      await picker.waitFor({ state: 'hidden' });
    }
    assert.equal(await page.locator('select, input[type=date]').count(), 0);
    assert.equal(await page.getByRole('button', { name: 'Add', exact: true }).innerText(), '');
    assert.equal(await page.getByRole('button', { name: 'Task list', exact: true }).count(), 0);
    await page.getByRole('button', { name: 'Add', exact: true }).click();
    await page.getByRole('dialog').waitFor();
    await page.getByText('List: Personal', { exact: true }).waitFor();
    const listControl = page.getByRole('button', { name: 'Task list', exact: true });
    const dotColor = dot => dot.evaluate(el => getComputedStyle(el).backgroundColor);
    assert.equal(await dotColor(listControl.locator('.list-dot')), 'rgb(103, 136, 88)');
    await listControl.click();
    const workOption = page.getByRole('dialog', { name: 'Task list', exact: true }).getByRole('button', { name: 'Work', exact: true });
    assert.equal(await dotColor(workOption.locator('.list-dot')), 'rgb(130, 108, 177)');
    await page.mouse.click(2, 2);
    await workOption.waitFor({ state: 'hidden' });
    assert.equal(await page.getByLabel('Title', { exact: true }).inputValue(), 'Validate the round trip +Sync @desk');
    await page.getByText('List: Personal', { exact: true }).waitFor();
    await listControl.click();
    await workOption.click();
    await page.getByText('List: Work', { exact: true }).waitFor();
    assert.equal(await dotColor(listControl.locator('.list-dot')), 'rgb(130, 108, 177)');
    assert.equal(await page.getByLabel('Title', { exact: true }).inputValue(), 'Validate the round trip +Sync @desk');
    assert.equal(await page.getByLabel('Title', { exact: true }).evaluate(input => input === document.activeElement), false);
    if (viewport.width < 701) {
      await page.setViewportSize({ width: viewport.width, height: 325 });
      const box = await page.getByRole('button', { name: 'Create task' }).boundingBox();
      assert.ok(box.y >= 0 && box.y + box.height <= 325);
      assert.equal(await page.evaluate(() => getComputedStyle(document.documentElement).overflowY), 'hidden');
    }
    await page.getByLabel('Notes', { exact: true }).fill('Test detail\n- [x] Open DAVx⁵');
    await page.getByLabel('New checklist step').fill('Check Nextcloud');
    await page.getByRole('button', { name: 'Add step', exact: true }).click();
    await page.getByLabel('Mark Check Nextcloud done').check();
    await pick('Change status: Check Nextcloud', 'Error');
    await page.getByRole('button', { name: 'Change status: Check Nextcloud', exact: true }).click();
    const errorPicker = page.getByRole('dialog', { name: 'Step status', exact: true });
    await errorPicker.waitFor();
    for (const option of await errorPicker.locator('.picker-option').all()) {
      const [buttonColor, labelColor] = await option.evaluate(el => [getComputedStyle(el).color, getComputedStyle(el.querySelector('span')).color]);
      assert.equal(labelColor, buttonColor);
      assert.notEqual(labelColor, 'rgb(150, 47, 33)');
    }
    await errorPicker.getByRole('button', { name: 'Close picker' }).click();
    const priority = page.getByRole('button', { name: 'Priority', exact: true });
    await priority.click();
    const priorityPicker = page.getByRole('dialog', { name: 'Priority' });
    assert.deepEqual(await priorityPicker.locator('.picker-option span').allTextContents(), ['None', 'A', 'B', 'C']);
    await priorityPicker.getByRole('button', { name: 'A', exact: true }).click();
    const today = await page.evaluate(`(${dayKey.toString()})()`);
    const dateButton = page.getByRole('button', { name: 'Due date', exact: true });
    await dateButton.click();
    const datePicker = page.getByRole('dialog', { name: 'Due date' });
    await datePicker.getByRole('button', { name: 'Next month' }).click();
    await datePicker.getByRole('button', { name: 'Previous month' }).click();
    await datePicker.locator(`[data-date="${today}"]`).click();
    await page.getByRole('button', { name: 'Create task' }).click();
    await page.getByRole('dialog').waitFor({ state: 'hidden' });
    await page.setViewportSize(viewport);
    await page.evaluate(() => {
      const key = 'stillday-preview-v1';
      const data = JSON.parse(localStorage.getItem(key));
      data.tasks.find(task => task.title.startsWith('Validate the round trip')).syncedTags = ['Needs review', 'Desk'];
      localStorage.setItem(key, JSON.stringify(data));
    });
    await page.reload();
    await page.getByLabel('Search tasks').fill('test detail');
    const priorityRow = page.getByRole('button', { name: /^(Priority A: )?Validate the round trip$/ });
    assert.doesNotMatch(await priorityRow.innerText(), /\d|steps done/i);
    const progress = page.getByRole('progressbar', { name: 'Checklist progress' });
    assert.equal(await progress.evaluate(bar => bar.position), 0.5);
    assert.deepEqual(await priorityRow.evaluate(button => {
      const border = getComputedStyle(button.closest('li'));
      return [border.borderLeftWidth, border.borderLeftColor, getComputedStyle(button.querySelector('.priority-marker')).color];
    }), ['5px', 'rgb(188, 67, 83)', 'rgb(188, 67, 83)']);
    await priorityRow.click();
    assert.equal(await priority.innerText(), '(A)');
    await dateButton.click();
    assert.equal(await datePicker.locator(`[data-date="${today}"]`).getAttribute('aria-pressed'), 'true');
    await datePicker.getByRole('button', { name: 'Close picker' }).click();
    assert.match(await page.getByLabel('Notes', { exact: true }).inputValue(), /- \[!\] Check Nextcloud/);
    await page.getByRole('button', { name: 'Cancel', exact: true }).click();
    await page.getByRole('button', { name: '+Sync', exact: true }).click();
    await page.getByRole('button', { name: 'Clear +Sync filter' }).waitFor();
    await page.getByRole('button', { name: 'Clear +Sync filter' }).click();
    await page.getByLabel('Search tasks').fill('');
    if (viewport.width < 701) await page.getByRole('button', { name: 'Open navigation' }).click();
    const navigation = page.getByRole('navigation');
    const sections = navigation.locator('details.nav-group');
    for (const [label, item] of [['My lists', /^Work \d/], ['Projects', /Sync/], ['Tags', /Needs review/]]) {
      const section = sections.filter({ has: page.locator('summary').filter({ hasText: label }) });
      const heading = section.locator('summary');
      const entry = section.getByRole('button', { name: item });
      await entry.waitFor();
      await heading.click();
      await entry.waitFor({ state: 'hidden' });
      assert.equal(await navigation.getByRole('button', { name: /^All tasks \d/ }).isVisible(), true);
      await heading.click();
      await entry.waitFor();
    }
    if (viewport.width < 701) await page.getByRole('button', { name: 'Close navigation' }).click({ position: { x: 380, y: 30 } });
    await page.getByRole('button', { name: '@Needs review', exact: true }).click();
    await page.getByRole('button', { name: 'Clear @Needs review filter' }).waitFor();
    assert.equal(await page.getByRole('button', { name: /Plan the week ahead/ }).count(), 0);
    assert.equal(await page.getByRole('button', { name: '@Desk', exact: true }).count(), 1);
    await page.getByRole('button', { name: 'Clear @Needs review filter' }).click();
    const newTitle = page.getByLabel('New task title');
    await newTitle.fill('Follow up +s');
    await page.getByRole('option', { name: '+Sync' }).waitFor();
    await newTitle.press('ArrowDown');
    await newTitle.press('Enter');
    assert.equal(await newTitle.inputValue(), 'Follow up +Sync ');
    await newTitle.pressSequentially('@nee');
    await page.getByRole('option', { name: '@Needs review' }).click();
    assert.equal(await newTitle.inputValue(), 'Follow up +Sync @{Needs review} ');
    await newTitle.fill('');
    if (viewport.width < 701) await page.getByRole('button', { name: 'Open navigation' }).click();
    await page.getByRole('button', { name: 'Calendar', exact: true }).click();
    const calendar = page.getByRole('region', { name: 'Due-date calendar' });
    await calendar.getByRole('button', { name: 'Next month' }).click();
    await calendar.getByRole('button', { name: 'Today', exact: true }).click();
    await calendar.locator('[aria-current=date][aria-pressed=true]').waitFor();
    const taskActions = page.getByRole('button', { name: 'Actions for Validate the round trip +Sync @desk' });
    await taskActions.click();
    await page.getByRole('button', { name: 'Mark as done', exact: true }).click();
    await page.getByRole('dialog').waitFor({ state: 'hidden' });
    if (viewport.width < 701) await page.getByRole('button', { name: 'Open navigation' }).click();
    await page.getByRole('button', { name: /^Completed \d/ }).click();
    await priorityRow.click();
    const completedDetails = page.getByRole('dialog', { name: 'Task details' });
    const completedTitle = completedDetails.getByLabel('Title', { exact: true });
    assert.equal(await completedTitle.inputValue(), 'Validate the round trip');
    assert.equal(await completedDetails.getByLabel('New checklist step').count(), 0);
    const doneStatus = completedDetails.getByRole('button', { name: 'Change status: Open DAVx⁵' });
    assert.equal(await completedDetails.getByText('Open DAVx⁵', { exact: true }).evaluate(el => getComputedStyle(el).textDecorationLine), 'line-through');
    assert.equal(await doneStatus.locator('.picker-value').evaluate(el => getComputedStyle(el).textDecorationLine), 'none');
    await doneStatus.click();
    const statusPicker = page.getByRole('dialog', { name: 'Step status', exact: true });
    for (const label of ['Open', 'Done', 'Error']) {
      const option = statusPicker.getByRole('button', { name: label, exact: true });
      assert.equal(await option.locator('span').evaluate(el => getComputedStyle(el).textDecorationLine), 'none');
    }
    await statusPicker.getByRole('button', { name: 'Close picker' }).click();
    await completedTitle.focus();
    assert.equal(await completedTitle.inputValue(), 'Validate the round trip +Sync @desk');
    const completedNotes = completedDetails.getByLabel('Notes', { exact: true });
    const originalNotes = await completedNotes.inputValue();
    await completedNotes.fill(`${originalNotes}\n- [ ] New step`);
    await completedDetails.getByRole('button', { name: 'Save changes' }).click();
    await completedDetails.getByRole('alert').getByText('Reopen this task before adding checklist steps.').waitFor();
    await page.mouse.click(5, 5);
    await completedDetails.waitFor({ state: 'hidden' });
    await priorityRow.click();
    assert.equal(await completedNotes.inputValue(), originalNotes);
    await completedDetails.getByRole('button', { name: 'Cancel', exact: true }).click();
    await taskActions.click();
    await page.getByRole('button', { name: 'Reopen task', exact: true }).click();
    await taskActions.waitFor({ state: 'hidden' });
    if (viewport.width < 701) await page.getByRole('button', { name: 'Open navigation' }).click();
    await page.getByRole('navigation').getByRole('button', { name: /^Work \d/ }).click();
    const taskTitle = page.getByRole('button', { name: /^(Priority A: )?Validate the round trip$/ });
    await taskTitle.click();
    const details = page.getByRole('dialog', { name: 'Task details' });
    await details.getByText('List: Work', { exact: true }).waitFor();
    await pick('Task list', 'Home');
    await details.getByText('List: Home', { exact: true }).waitFor();
    await details.getByRole('button', { name: 'Cancel', exact: true }).click();
    await details.waitFor({ state: 'hidden' });
    await taskTitle.click();
    await details.getByText('List: Work', { exact: true }).waitFor();
    await pick('Task list', 'Home');
    await details.getByRole('button', { name: 'Save changes', exact: true }).click();
    await page.getByRole('heading', { name: 'Home.', exact: true }).waitFor();
    await page.getByRole('button', { name: '@Needs review', exact: true }).waitFor();
    if (viewport.width < 701) {
      await taskTitle.scrollIntoViewIfNeeded();
      const box = await taskTitle.boundingBox();
      const touch = { x: box.x + box.width / 2, y: box.y + box.height / 2 };
      const cdp = await page.context().newCDPSession(page);
      await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [touch] });
      await cdp.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ ...touch, y: touch.y - 35 }] });
      await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
      assert.equal(await page.getByRole('dialog').count(), 0);
      await taskTitle.scrollIntoViewIfNeeded();
      const next = await taskTitle.boundingBox();
      await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x: next.x + next.width / 2, y: next.y + next.height / 2 }] });
      await page.getByRole('dialog', { name: 'Task actions' }).waitFor();
      await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
      await cdp.detach();
    } else await taskTitle.click({ button: 'right' });
    await page.getByRole('button', { name: 'Mark as done', exact: true }).waitFor();
    assert.equal(await page.getByRole('button', { name: 'Move task', exact: true }).count(), 0);
    await page.getByRole('button', { name: 'Close task actions' }).click();
    const more = page.getByRole('button', { name: 'Actions for Validate the round trip +Sync @desk' });
    await more.click();
    const actions = page.getByRole('dialog', { name: 'Task actions' });
    await actions.getByRole('heading', { name: 'Task actions' }).click();
    assert.equal(await actions.isVisible(), true);
    await page.mouse.click(5, 5);
    await actions.waitFor({ state: 'hidden' });
    await more.click();
    await page.getByRole('button', { name: 'Delete task', exact: true }).click();
    await page.getByRole('dialog', { name: 'Delete task?' }).waitFor();
    await page.getByRole('button', { name: 'Cancel', exact: true }).click();
    await page.getByRole('button', { name: 'Close task actions' }).click();
    await taskTitle.waitFor();
    await more.click();
    await page.getByRole('button', { name: 'Delete task', exact: true }).click();
    await page.getByRole('button', { name: 'Delete task', exact: true }).click();
    await taskTitle.waitFor({ state: 'hidden' });
    await page.reload();
    if (viewport.width < 701) await page.getByRole('button', { name: 'Open navigation' }).click();
    await page.getByRole('navigation').getByRole('button', { name: /^Home \d/ }).click();
    assert.equal(await page.getByRole('button', { name: /Validate the round trip/ }).count(), 0);
    assert.deepEqual(errors, []);
    await page.close();
    console.log(`Browser smoke passed (${viewport.width}px)`);
  }
  const phone = await browser.newPage({ viewport: { width: 390, height: 844 } });
  // Exercise the real Svelte UI and bridge wrapper without recording microphone audio in CI.
  await phone.addInitScript(() => {
    let response;
    let reminderAt = 0;
    const tasks = [];
    window.CapacitorCustomPlatform = { name: 'android' };
    window.Capacitor = {
      PluginHeaders: [
        { name: 'DavTasks', methods: ['providers', 'load', 'add', 'update', 'addListener', 'removeListener'].map(name => ({ name, rtype: 'promise' })) },
        { name: 'VoiceInput', methods: ['listen', 'cancel'].map(name => ({ name, rtype: 'promise' })) },
        { name: 'Reminders', methods: ['status', 'pending', 'schedule', 'cancel', 'exactSettings'].map(name => ({ name, rtype: 'promise' })) },
      ],
      async nativePromise(plugin, method, params) {
        if (plugin === 'DavTasks') {
          if (method === 'providers') return { providers: [{ id: 'tasks', name: 'Tasks.org', granted: true }] };
          if (method === 'load') return { lists: [{ id: '1', name: 'Sandbox calendar with a long display name', writable: true }], tasks };
          if (method === 'add') {
            tasks.push({ ...params, id: String(tasks.length + 1), completed: false });
            return { id: tasks.at(-1).id };
          }
          if (method === 'update') Object.assign(tasks.find(task => task.id === params.id), params.patch);
        } else if (plugin === 'Reminders') {
          if (method === 'pending') return { ids: params.provider === 'tasks' && reminderAt ? ['1'] : [] };
          if (method === 'schedule') {
            if (params.id !== '1' || params.provider !== 'tasks') throw new Error('Wrong reminder task');
            window.lastReminderMinutes = params.minutes;
            reminderAt = Date.now() + params.minutes * 60_000;
          } else if (method === 'cancel') reminderAt = 0;
          return { at: reminderAt, exact: false };
        } else if (method === 'listen') {
          return new Promise((resolve, reject) => response = { resolve, reject });
        } else if (method === 'cancel') {
          response.resolve({ cancelled: true, text: '' });
        }
      },
    };
    window.finishDictation = text => response.resolve({ text, cancelled: false });
    window.failDictation = () => response.reject(new Error('Microphone access denied'));
    window.taskSnapshot = () => tasks;
    window.setStoredReminder = at => { reminderAt = at; };
  });
  await phone.goto(`http://127.0.0.1:${port}/`);
  const title = phone.getByLabel('New task title');
  const mic = phone.getByRole('button', { name: 'Dictate task title' });
  const cancel = phone.getByRole('button', { name: 'Cancel dictation' });
  await title.fill('Call');
  await mic.click();
  await cancel.waitFor();
  assert.equal(await phone.getByRole('button', { name: 'Add', exact: true }).isEnabled(), false);
  await phone.evaluate(() => window.finishDictation('the office'));
  await mic.waitFor();
  assert.equal(await title.inputValue(), 'Call the office');
  await mic.click();
  await cancel.click();
  await mic.waitFor();
  assert.equal(await title.inputValue(), 'Call the office');
  await mic.click();
  await cancel.waitFor();
  await phone.evaluate(() => window.failDictation());
  await phone.getByRole('alert').getByText('Microphone access denied').waitFor();
  assert.equal(await phone.evaluate(() => window.taskSnapshot().length), 0);
  await phone.getByRole('button', { name: 'Add', exact: true }).click();
  const details = phone.getByRole('dialog', { name: 'Task details' });
  await details.waitFor();
  await phone.setViewportSize({ width: 320, height: 844 });
  const metadata = details.locator('.details-meta');
  await metadata.getByRole('button', { name: 'Priority', exact: true }).getByText('Priority', { exact: true }).waitFor();
  const { oneRow, fits } = await metadata.evaluate(el => {
    const bounds = [...el.querySelectorAll(':scope > button')].map(button => button.getBoundingClientRect());
    return {
      oneRow: Math.max(...bounds.map(box => box.top)) < Math.min(...bounds.map(box => box.bottom)),
      fits: el.scrollWidth <= el.clientWidth,
    };
  });
  assert.equal(oneRow, true);
  assert.equal(fits, true);
  await phone.setViewportSize({ width: 390, height: 844 });
  assert.equal(await phone.evaluate(() => window.taskSnapshot().length), 0);
  await details.getByLabel('Notes', { exact: true }).fill('Existing notes');
  await details.getByRole('button', { name: 'Dictate notes' }).click();
  await details.getByRole('status').getByText(/Speak your notes/).waitFor();
  assert.equal(await details.getByRole('button', { name: 'Create task' }).isEnabled(), false);
  await phone.evaluate(() => window.finishDictation('Ask for the opening hours'));
  await details.getByRole('button', { name: 'Dictate notes' }).waitFor();
  assert.equal(await details.getByLabel('Notes', { exact: true }).inputValue(), 'Existing notes\nAsk for the opening hours');
  await details.getByRole('button', { name: 'Create task' }).click();
  await details.waitFor({ state: 'hidden' });
  assert.equal(await phone.evaluate(() => window.taskSnapshot()[0].notes), 'Existing notes\nAsk for the opening hours');
  const taskMenu = phone.getByRole('button', { name: 'Actions for Call the office', exact: true });
  const bell = phone.getByRole('listitem').filter({ has: taskMenu }).getByTitle('Reminder scheduled');
  await bell.waitFor({ state: 'hidden' });
  await taskMenu.click();
  await phone.getByRole('button', { name: 'Remind me', exact: true }).click();
  const reminderDialog = phone.getByRole('dialog', { name: 'Remind me' });
  assert.deepEqual(await reminderDialog.locator('.reminder-times button').allTextContents(), ['10 minutes', '20 minutes', '1 hour', '3 hours', '6 hours', '1 day']);
  await reminderDialog.getByRole('button', { name: 'Allow exact alarms' }).waitFor();
  await reminderDialog.getByRole('button', { name: '20 minutes', exact: true }).click();
  await reminderDialog.waitFor({ state: 'hidden' });
  await phone.getByText('Reminder set for about 20 minutes from now.').waitFor();
  await bell.waitFor();
  assert.equal(await phone.evaluate(() => window.lastReminderMinutes), 20);
  await taskMenu.click();
  await phone.getByRole('button', { name: 'Remind me', exact: true }).click();
  await reminderDialog.getByRole('button', { name: 'Remove reminder', exact: true }).click();
  await phone.getByText('Reminder removed.').waitFor();
  await bell.waitFor({ state: 'hidden' });
  const reload = phone.getByRole('button', { name: 'Reload local task lists' });
  await phone.evaluate(() => window.setStoredReminder(Date.now() + 60_000));
  await reload.click();
  await bell.waitFor();
  await phone.evaluate(() => window.setStoredReminder(0));
  await reload.click();
  await bell.waitFor({ state: 'hidden' });

  const add = phone.getByRole('button', { name: 'Add', exact: true });
  const closeDetails = details.getByRole('button', { name: 'Cancel', exact: true });
  const createTask = details.getByRole('button', { name: 'Create task', exact: true });
  await title.fill('Project seed +Work');
  await add.click();
  await createTask.click();
  await phone.getByRole('button', { name: '+Work', exact: true }).click();
  const projectFilter = phone.getByRole('button', { name: 'Clear +Work filter' });
  await projectFilter.waitFor();
  await mic.click();
  await cancel.waitFor();
  await phone.evaluate(() => window.finishDictation('Buy milk'));
  await mic.waitFor();
  assert.equal(await title.inputValue(), 'Buy milk');
  await add.click();
  assert.equal(await details.getByLabel('Title', { exact: true }).inputValue(), 'Buy milk');
  await closeDetails.click();
  await details.waitFor({ state: 'hidden' });
  assert.equal(await phone.evaluate(() => window.taskSnapshot().length), 2);
  await projectFilter.waitFor();
  assert.equal(await title.inputValue(), 'Buy milk');
  await add.click();
  await createTask.click();
  await details.waitFor({ state: 'hidden' });
  assert.equal(await phone.evaluate(() => window.taskSnapshot().at(-1).title), 'Buy milk');
  await projectFilter.waitFor({ state: 'hidden' });

  await phone.getByRole('button', { name: '+Work', exact: true }).click();
  await title.fill('Typed follow-up');
  await add.click();
  assert.equal(await details.getByLabel('Title', { exact: true }).inputValue(), 'Typed follow-up +Work');
  await createTask.click();
  await projectFilter.waitFor();
  await phone.close();
  console.log('Android dictation and reminder UI smoke passed (mocked native services)');
} finally {
  await browser?.close();
  await server.close();
}
