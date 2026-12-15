export const arms = { '': 'Not recorded', left: 'Left', right: 'Right' };

export function localDateTime(time = Date.now()) {
  const d = new Date(time);
  const pad = n => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

export function wallTime(year, month, day, hour = 0, minute = 0, second = 0) {
  if (year < 1900 || year > 9999) return NaN;
  const d = new Date(year, month - 1, day, hour, minute, second);
  return d.getFullYear() === year && d.getMonth() + 1 === month && d.getDate() === day &&
    d.getHours() === hour && d.getMinutes() === minute && d.getSeconds() === second ? d.getTime() : NaN;
}

export function parseLocalDateTime(value) {
  const m = String(value).match(/^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2}))?$/u);
  return m ? wallTime(...m.slice(1).map(n => Number(n ?? 0))) : NaN;
}

export function cleanTags(tags) {
  const list = Array.isArray(tags) ? tags : String(tags ?? '').split(',');
  const labels = new Map();
  for (const tag of list) {
    const text = String(tag).trim();
    if (text && !labels.has(text.toLowerCase())) labels.set(text.toLowerCase(), text);
  }
  return [...labels.values()];
}

export function normalizeReading(input) {
  const timestamp = input.timestamp;
  if (!Number.isFinite(timestamp) || !Number.isFinite(new Date(timestamp).getTime())) throw new Error('Invalid date or time.');
  function number(raw, name, optional = false) {
    if (raw == null || String(raw).trim() === '' || String(raw).trim() === '-') {
      if (optional) return null;
      throw new Error(`${name} is missing.`);
    }
    const n = Number(raw);
    if (!/^\d+$/u.test(String(raw).trim()) || !Number.isInteger(n) || n < 1 || n > 999) throw new Error(`${name} must be a whole number between 1 and 999.`);
    return n;
  }
  const systolic = number(input.systolic, 'Systolic pressure');
  const diastolic = number(input.diastolic, 'Diastolic pressure');
  if (diastolic > systolic) throw new Error('Diastolic pressure cannot be higher than systolic pressure.');
  const arm = String(input.arm ?? '').trim().toLowerCase();
  if (!Object.hasOwn(arms, arm)) throw new Error('Arm must be left, right, or blank.');
  return { timestamp, systolic, diastolic, pulse: number(input.pulse, 'Pulse', true), arm,
    tags: cleanTags(input.tags), note: String(input.note ?? ''), ...(input.id && { id: String(input.id) }) };
}

export function readingIdentity(reading) {
  return JSON.stringify([reading.timestamp, reading.systolic, reading.diastolic, reading.pulse, reading.arm,
    reading.tags.map(t => t.toLowerCase()).sort(), reading.note]);
}

export function buildImportPlan(existing, incoming) {
  const times = new Map();
  const keys = new Set(existing.map(readingIdentity));
  for (const reading of [...existing, ...incoming]) times.set(reading.timestamp, (times.get(reading.timestamp) ?? new Set()).add(readingIdentity(reading)));
  return incoming.map((reading, index) => {
    const key = readingIdentity(reading);
    const status = keys.has(key) ? 'duplicate' : times.get(reading.timestamp).size > 1 ? 'conflict' : 'new';
    keys.add(key);
    return { reading, index, status };
  });
}

export function readingFlag(value, limits) {
  if (!Number.isFinite(value)) return '';
  if (Number.isFinite(limits?.low) && value < limits.low) return 'low';
  if (Number.isFinite(limits?.high) && value > limits.high) return 'high';
  return '';
}

export function chartReadings(readings, range, daily = false, now = Date.now()) {
  const cutoff = new Date(now);
  cutoff.setHours(0, 0, 0, 0);
  if (range === '3m' || range === '1y') {
    const day = cutoff.getDate();
    cutoff.setMonth(cutoff.getMonth() - (range === '3m' ? 3 : 12), 1);
    const lastDay = new Date(cutoff.getFullYear(), cutoff.getMonth() + 1, 0).getDate();
    cutoff.setDate(Math.min(day, lastDay));
  } else if (range) {
    cutoff.setDate(cutoff.getDate() - range + 1);
  }
  const sorted = readings.filter(r => !range || r.timestamp >= cutoff.getTime()).sort((a, b) => a.timestamp - b.timestamp);
  if (!daily) return sorted;
  const groups = new Map();
  for (const reading of sorted) {
    const date = new Date(reading.timestamp);
    date.setHours(12, 0, 0, 0);
    const time = date.getTime();
    if (!groups.has(time)) groups.set(time, []);
    groups.get(time).push(reading);
  }
  return [...groups].map(([timestamp, rows]) => {
    const avg = field => {
      const values = rows.map(r => r[field]).filter(Number.isFinite);
      return values.length ? values.reduce((a, b) => a + b, 0) / values.length : null;
    };
    return { timestamp, systolic: avg('systolic'), diastolic: avg('diastolic'), pulse: avg('pulse') };
  });
}

export function movingAverageReadings(readings, points) {
  if (!points.length) return [];
  const days = chartReadings(readings, 0, true);
  const byDay = new Map();
  const fields = ['systolic', 'diastolic', 'pulse'];
  const sums = [0, 0, 0], counts = [0, 0, 0];
  let first = 0;
  function accumulate(day, sign) {
    for (const [i, field] of fields.entries()) {
      if (!Number.isFinite(day[field])) continue;
      sums[i] += day[field] * sign;
      counts[i] += sign;
    }
  }
  for (const [i, day] of days.entries()) {
    const cutoff = new Date(day.timestamp);
    cutoff.setDate(cutoff.getDate() - 6);
    accumulate(day, 1);
    while (first < i && days[first].timestamp < cutoff.getTime()) accumulate(days[first++], -1);
    byDay.set(day.timestamp, Object.fromEntries(fields.map((field, j) => [field, counts[j] ? sums[j] / counts[j] : null])));
  }
  return points.map(({ timestamp }) => {
    const day = new Date(timestamp);
    day.setHours(12, 0, 0, 0);
    return { timestamp, ...byDay.get(day.getTime()) };
  });
}
