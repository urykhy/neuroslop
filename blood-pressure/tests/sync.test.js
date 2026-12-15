import assert from 'node:assert/strict';
import test from 'node:test';
import { applySnapshot, decodeSnapshot, encodeSnapshot, exchange, mergeSnapshots, planSnapshotImport, snapshot, stampChanges } from '../src/sync.js';

const id = 'fd92f7c1-27f0-4593-b24e-aa4db2d7010a';
const otherId = 'c4ddcb14-f701-471f-993b-688307521fbd';
const token = '66113bbc-68ca-4758-815c-42211982d8c6';
const otherToken = '88a4b168-ec78-48e2-8278-5cc2547a63fe';
const reading = { id, timestamp: Date.UTC(2026, 11, 15, 8), systolic: 120, diastolic: 80, pulse: 70, arm: 'left', tags: ['Morning'], note: '' };
const empty = { readings: [], targets: {} };

test('manual snapshot import skips known IDs and deletions, and lets the user review timestamp conflicts', () => {
  const deleted = { id: token, revision: [100, token], reading: null };
  const remote = [
    { id, revision: [200, token], reading: { ...reading, systolic: 130 } },
    { id: otherId, revision: [200, token], reading: { ...reading, id: otherId, systolic: 135 } },
    { id: token, revision: [200, token], reading: { ...reading, id: token } },
    { id: otherToken, revision: [200, token], reading: null },
  ];
  const local = { ...empty, readings: [reading], tombstones: [deleted] };
  const plan = planSnapshotImport(local, decodeSnapshot(encodeSnapshot(remote)));
  assert.deepEqual(plan.map(row => [row.index, row.status]), [[otherId, 'conflict']]);
  const imported = applySnapshot(local, [plan[0].record]);
  assert.equal(imported.readings.find(row => row.id === id).systolic, 120);
  assert.deepEqual(imported.revisions[otherId], [200, token]);
  assert.deepEqual(imported.tombstones, [deleted]);
  assert.deepEqual(planSnapshotImport(imported, remote), []);
});

test('sync merges independent additions and does not sync personal targets', () => {
  const local = stampChanges(empty, { readings: [reading], targets: { pulse: 65 } }, 100, token);
  const remote = stampChanges(empty, { readings: [{ ...reading, id: otherId }], targets: { pulse: 90 } }, 100, otherToken);
  const merged = applySnapshot(local, decodeSnapshot(encodeSnapshot(snapshot(remote))));
  assert.equal(merged.readings.length, 2);
  assert.equal(merged.targets.pulse, 65);
});

test('newer deletion tombstones prevent old readings from coming back', () => {
  const created = stampChanges(empty, { ...empty, readings: [reading] }, 100, token);
  const erased = stampChanges(created, empty, 200, otherToken);
  const result = applySnapshot(created, snapshot(erased));
  assert.equal(result.readings.length, 0);
  assert.equal(result.tombstones[0].id, id);
});

test('concurrent edits converge deterministically in either merge order', () => {
  const created = stampChanges(empty, { ...empty, readings: [reading] }, 100, token);
  const left = snapshot(stampChanges(created, { ...empty, readings: [{ ...reading, note: 'One' }] }, 200, token));
  const right = snapshot(stampChanges(created, { ...empty, readings: [{ ...reading, note: 'Two' }] }, 200, otherToken));
  assert.deepEqual(mergeSnapshots(left, right), mergeSnapshots(right, left));
});

test('failed conditional writes refetch and merge instead of overwriting concurrent changes', async () => {
  const local = stampChanges(empty, { ...empty, readings: [reading] }, 100, token);
  const remote = stampChanges(empty, { ...empty, readings: [{ ...reading, id: otherId }] }, 110, otherToken);
  let reads = 0;
  const writes = [];
  const merged = await exchange({
    read: async () => ++reads === 1 ? { exists: false } : { exists: true, etag: '"second"', text: encodeSnapshot(snapshot(remote)) },
    write: async args => { writes.push(args); return { retry: writes.length === 1 }; },
  }, () => local);
  assert.equal(writes[0].exists, false);
  assert.equal(writes[1].etag, '"second"');
  assert.equal(decodeSnapshot(writes[1].text).length, 2);
  assert.equal(merged.length, 2);
});

test('invalid remote files and missing version headers never get overwritten', async () => {
  const local = { ...empty, readings: [reading] };
  await assert.rejects(() => exchange({ read: async () => ({ exists: true, text: '{}' }), write: assert.fail }, () => local), /not a valid/u);
  await assert.rejects(() => exchange({ read: async () => ({ exists: true, text: encodeSnapshot([]) }), write: assert.fail }, () => local), /file version/u);
});
