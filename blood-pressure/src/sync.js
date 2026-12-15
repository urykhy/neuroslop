import { registerPlugin } from '@capacitor/core';
import { buildImportPlan, normalizeReading } from './model.js';

export const cloud = registerPlugin('NextcloudSync');
const schema = 'pressure-log-v1';
const validId = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/iu;

export function snapshot(log) {
  const records = new Map((log.tombstones ?? []).map(row => [row.id, row]));
  for (const reading of log.readings) {
    const revision = log.revisions?.[reading.id] ?? [0, ''];
    records.set(reading.id, { id: reading.id, revision, reading: normalizeReading(reading) });
  }
  return [...records.values()].sort((a, b) => a.id.localeCompare(b.id));
}

function fromSnapshot(log, records) {
  return { ...log, readings: records.flatMap(row => row.reading ? [row.reading] : []),
    revisions: Object.fromEntries(records.filter(row => row.reading).map(row => [row.id, row.revision])),
    tombstones: records.filter(row => !row.reading) };
}

export function stampChanges(before, after, now = Date.now(), token = crypto.randomUUID()) {
  const existing = new Map(snapshot(before).map(row => [row.id, row]));
  const current = new Map(after.readings.map(reading => [reading.id, normalizeReading(reading)]));
  for (const [id, reading] of current) {
    const row = existing.get(id);
    if (!row || JSON.stringify(row.reading) !== JSON.stringify(reading)) {
      existing.set(id, { id, revision: [Math.max(now, (row?.revision[0] ?? 0) + 1), token], reading });
    }
  }
  for (const [id, row] of existing) {
    if (row.reading && !current.has(id)) existing.set(id, { id, revision: [Math.max(now, row.revision[0] + 1), token], reading: null });
  }
  return fromSnapshot(after, [...existing.values()]);
}

function compare(a, b) {
  const version = a.revision[0] - b.revision[0] || a.revision[1].localeCompare(b.revision[1]);
  if (version) return version;
  if (!a.reading && b.reading) return 1;
  if (a.reading && !b.reading) return -1;
  return JSON.stringify(a.reading).localeCompare(JSON.stringify(b.reading));
}

export function mergeSnapshots(left, right) {
  const merged = new Map(left.map(row => [row.id, row]));
  for (const row of right) {
    const current = merged.get(row.id);
    if (!current || compare(row, current) > 0) merged.set(row.id, row);
  }
  return [...merged.values()].sort((a, b) => a.id.localeCompare(b.id));
}

export function applySnapshot(log, records) { return fromSnapshot(log, mergeSnapshots(snapshot(log), records)); }
export function encodeSnapshot(records) { return JSON.stringify({ schema, records }); }

export function decodeSnapshot(text) {
  try {
    const { schema: id, records } = JSON.parse(text);
    if (id !== schema || !Array.isArray(records) || records.length > 50000) throw new Error();
    const seen = new Set();
    return records.map(row => {
      if (!validId.test(row.id) || seen.has(row.id) || !Array.isArray(row.revision) || row.revision.length !== 2 ||
          !Number.isSafeInteger(row.revision[0]) || row.revision[0] < 0 ||
          (row.revision[1] !== '' && !validId.test(row.revision[1]))) throw new Error();
      seen.add(row.id);
      return { id: row.id, revision: row.revision, reading: row.reading === null ? null : normalizeReading({ ...row.reading, id: row.id }) };
    }).sort((a, b) => a.id.localeCompare(b.id));
  } catch { throw new Error('The Nextcloud file is not a valid Pressure Log sync file. It was not overwritten.'); }
}

export function planSnapshotImport(log, records) {
  const knownIds = new Set([...log.readings, ...(log.tombstones ?? [])].map(row => row.id));
  const live = records.filter(row => row.reading && !knownIds.has(row.id));
  return buildImportPlan(log.readings, live.map(row => row.reading))
    .map(row => ({ ...row, record: live[row.index], index: live[row.index].id }));
}

export async function exchange(remote, getLog) {
  for (let attempt = 0; attempt < 3; attempt++) {
    const { exists, etag, text } = await remote.read();
    const existing = exists ? decodeSnapshot(text) : [];
    const local = snapshot(getLog());
    const merged = mergeSnapshots(local, existing);
    if (!exists || encodeSnapshot(existing) !== encodeSnapshot(merged)) {
      if (exists && !etag) throw new Error('Nextcloud did not provide a file version. Nothing was overwritten.');
      const { retry } = await remote.write({ etag, exists, text: encodeSnapshot(merged) });
      if (retry) continue;
    }
    return merged;
  }
  throw new Error('The sync file changed during upload. Try again shortly.');
}
