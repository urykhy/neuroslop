import { Capacitor, registerPlugin } from '@capacitor/core';
import { Preferences } from '@capacitor/preferences';

export const android = Capacitor.getPlatform() === 'android';
const files = registerPlugin('PressureFiles');
const key = 'pressure-log-v1';

export async function loadLog() {
  const { value } = await Preferences.get({ key });
  if (!value) return { readings: [] };
  const data = JSON.parse(value);
  if (!Array.isArray(data?.readings)) throw new Error('Stored data could not be read. It has not been overwritten.');
  return data;
}

export async function saveLog(data) {
  await Preferences.set({ key, value: JSON.stringify(data) });
}

export async function saveCsv(name, text) {
  if (android) return (await files.saveCsv({ name, text })).saved;
  const url = URL.createObjectURL(new Blob([text], { type: 'text/csv;charset=utf-8' }));
  const link = document.createElement('a');
  link.href = url;
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  return true;
}
