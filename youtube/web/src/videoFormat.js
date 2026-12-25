import { publication } from './library.js';

const dateFormat = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeZone: 'UTC' });
const dateTimeFormat = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' });

export function publishedLabel(video) {
  const { published, publishedWithTime, publishedEstimated } = publication(video);
  if (!published) return '';
  const label = (publishedWithTime ? dateTimeFormat : dateFormat).format(published * 1000);
  return publishedEstimated ? `Around ${label}` : label;
}

export function durationSeconds(seconds) {
  return Number.isFinite(seconds) && seconds >= 1 ? Math.floor(seconds) : 0;
}

export function duration(seconds) {
  const s = durationSeconds(seconds);
  if (!s) return '';
  const ss = String(s % 60).padStart(2, '0');
  const mm = Math.floor(s / 60) % 60;
  return s >= 3600 ? `${Math.floor(s / 3600)}:${String(mm).padStart(2, '0')}:${ss}` : `${mm}:${ss}`;
}
