import { Capacitor, registerPlugin } from '@capacitor/core';
import { dayKey } from './model.js';

export const native = Capacitor.getPlatform() === 'android';
const bridge = registerPlugin('DavTasks');
const key = 'stillday-preview-v1';

function demo() {
  const lists = [
    { id: 'personal', name: 'Personal', color: '#678858', writable: true },
    { id: 'work', name: 'Work', color: '#826cb1', writable: true },
    { id: 'home', name: 'Home', color: '#bb8c52', writable: true },
  ];
  const tomorrow = new Date();
  tomorrow.setDate(tomorrow.getDate() + 1);
  const tasks = [
    ['Plan the week ahead', 'personal', dayKey(), 1, false],
    ['Send the project update', 'work', dayKey(), 5, false],
    ['Pick up coffee beans', 'home', dayKey(tomorrow), 9, false],
    ['Book a dentist appointment', 'personal', '', 0, false],
    ['Clear out the downloads folder', 'work', '', 0, true],
  ].map(([title, listId, due, priority, completed], i) => ({ id: String(i + 1), title, listId, due, priority, completed, notes: '', dueLocked: false, completionLocked: false }));
  return { lists, tasks };
}

function readPreview() {
  const value = localStorage.getItem(key);
  if (value) return JSON.parse(value);
  const data = demo();
  localStorage.setItem(key, JSON.stringify(data));
  return data;
}

function writePreview(fn) {
  const data = readPreview();
  fn(data);
  localStorage.setItem(key, JSON.stringify(data));
}

export const store = native ? {
  providers: async () => (await bridge.providers()).providers,
  connect: (provider) => bridge.connect({ provider }),
  load: (provider) => bridge.load({ provider }),
  add: (provider, task) => bridge.add({ provider, ...task }),
  update: (provider, id, patch) => bridge.update({ provider, id, patch }),
  remove: (provider, id, listId) => bridge.remove({ provider, id, listId }),
  observe: (listener) => bridge.addListener('tasksChanged', listener),
} : {
  providers: async () => [],
  load: async () => readPreview(),
  add: async (_, task) => {
    const id = crypto.randomUUID();
    writePreview(data => data.tasks.push({ ...task, id, completed: false, dueLocked: false, completionLocked: false }));
    return { id };
  },
  update: async (_, id, patch) => writePreview(data => {
    const task = data.tasks.find(t => t.id === id);
    if (!task) throw new Error('This task is no longer available.');
    Object.assign(task, patch);
  }),
  remove: async (_, id, listId) => writePreview(data => {
    const index = data.tasks.findIndex(t => t.id === id && t.listId === listId);
    if (index < 0) throw new Error('This task is no longer in the selected list.');
    data.tasks.splice(index, 1);
  }),
  observe: async (listener) => {
    const handler = event => { if (event.key === key) listener(); };
    window.addEventListener('storage', handler);
    return { remove: () => window.removeEventListener('storage', handler) };
  },
};
