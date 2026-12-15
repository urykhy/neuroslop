import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import XLSX from 'xlsx';
import { buildImportPlan, chartReadings, movingAverageReadings, normalizeReading, parseLocalDateTime, readingFlag } from '../src/model.js';

test('moving averages weight each day equally and skip missing pulse values', () => {
  const entry = (day, hour, systolic, diastolic, pulse = null) => ({ timestamp: +new Date(2026, 2, day, hour), systolic, diastolic, pulse });
  const rows = [entry(1, 8, 200, 100, 150), entry(2, 8, 100, 60, 60), entry(2, 20, 120, 80, 80), entry(8, 10, 130, 90), entry(9, 10, 140, 92, 90)];
  for (const daily of [false, true]) {
    const points = chartReadings(rows, 2, daily, new Date(2026, 2, 9, 23));
    assert.deepEqual(movingAverageReadings(rows, points), [
      { timestamp: points[0].timestamp, systolic: 120, diastolic: 80, pulse: 70 },
      { timestamp: points[1].timestamp, systolic: 135, diastolic: 91, pulse: 90 },
    ]);
  }
  const noPulse = entry(16, 10, 125, 82);
  assert.equal(movingAverageReadings([...rows, noPulse], [noPulse])[0].pulse, null);
});

test('reading colors apply only outside the configured limits', () => {
  const limits = { low: 60, high: 100 };
  assert.equal(readingFlag(59, limits), 'low');
  assert.equal(readingFlag(60, limits), '');
  assert.equal(readingFlag(100, limits), '');
  assert.equal(readingFlag(100.2, limits), 'high');
  assert.equal(readingFlag(101), '');
  assert.equal(readingFlag(null, limits), '');
});

test('long chart ranges use local calendar cutoffs, including short months and leap years', () => {
  const at = (year, month, day, hour = 0) => new Date(year, month - 1, day, hour).getTime();
  const readings = [at(2023, 2, 27, 23), at(2023, 2, 28), at(2023, 11, 28, 23), at(2023, 11, 29), at(2024, 2, 29)]
    .map(timestamp => ({ timestamp, systolic: 120, diastolic: 80, pulse: 70 }));
  const now = at(2024, 2, 29, 15);
  assert.deepEqual(chartReadings(readings, '3m', false, now), readings.slice(3));
  assert.deepEqual(chartReadings(readings, '1y', false, now), readings.slice(1));
  assert.equal(chartReadings(readings, '1y', true, now).length, 4);
  assert.deepEqual(chartReadings(readings, 0, false, now), readings);
});
import { exportCsv, importCsv, importMelStudio } from '../src/formats.js';

const timestamp = parseLocalDateTime('2026-12-15T08:02');
const reading = normalizeReading({ timestamp, systolic: 120, diastolic: 78, pulse: 67, arm: 'left', tags: ['Morning', 'After walk'], note: 'First, "second"\nThird' });

test('CSV round trips timestamps, pressure, pulse, arm, tags and multiline notes', () => {
  assert.deepEqual(importCsv(exportCsv([reading])).readings, [reading]);
  const formula = { ...reading, note: '=1+2' };
  const csv = exportCsv([formula]);
  assert.match(csv, /"'=1\+2"/u);
  assert.deepEqual(importCsv(csv).readings, [formula]);
});

test('CSV skips invalid rows with row numbers', () => {
  const result = importCsv('timestamp,systolic,diastolic,pulse\n2026-02-31T08:00,120,80,74\n2026-01-31T08:00,120,80,\n');
  assert.equal(result.errors[0].row, 2);
  assert.equal(result.readings[0].pulse, null);
});

test('repeat imports skip duplicates and flag every differing reading at a timestamp', () => {
  const changed = { ...reading, pulse: 69 };
  assert.deepEqual(buildImportPlan([reading], [reading, changed]).map(row => row.status), ['duplicate', 'conflict']);
  assert.deepEqual(buildImportPlan([], [reading, changed, changed]).map(row => row.status), ['conflict', 'conflict', 'duplicate']);
  assert.equal(buildImportPlan([], [reading])[0].status, 'new');
});

test('charts filter by calendar days and average only available pulse values', () => {
  const today = parseLocalDateTime('2026-12-15T09:00');
  const older = { ...reading, timestamp: parseLocalDateTime('2026-12-07T08:00') };
  const another = { ...reading, timestamp: today, systolic: 132, pulse: null };
  const points = chartReadings([older, reading, another], 7, true, today);
  assert.equal(points.length, 1);
  assert.equal(points[0].systolic, 126);
  assert.equal(points[0].pulse, 67);
});

test('MelStudio legacy Excel parses localized dates and ignores the report preamble', async () => {
  const sheet = XLSX.utils.aoa_to_sheet([
    ['Дневник Давления'], ['Период: Все'], ['Записи: 3'],
    ['#', 'Дата', 'Время', 'Систолич-е', 'Диастолич-е', 'Пульс', 'Комментарий', 'Теги'],
    ['1', '15 дек. 2026 г.', '08:02', '120', '78', '67', 'Note', 'Утро,После ходьбы'],
    ['2', '31 февр. 2026 г.', '08:03', '120', '78', '67', '-', '-'],
  ]);
  const wb = XLSX.utils.book_new(); XLSX.utils.book_append_sheet(wb, sheet, 'Дневник Давления');
  const file = XLSX.write(wb, { bookType: 'biff8', type: 'array' });
  const result = await importMelStudio(file);
  assert.equal(result.readings[0].timestamp, timestamp);
  assert.deepEqual(result.readings[0].tags, ['Утро', 'После ходьбы']);
  assert.equal(result.readings[0].arm, '');
  assert.equal(result.errors[0].row, 6);
  assert.match(result.warnings[0], /3 readings.*2 populated rows/u);
});

test('supplied MelStudio workbook reads all populated rows without modifying the file', async t => {
  const bytes = await readFile(new URL('../melstudio.mpresssure_2026-12-15-08-02-17.xls', import.meta.url)).catch(error => {
    if (error.code === 'ENOENT') return null;
    throw error;
  });
  if (!bytes) return t.skip('Private workbook not present');
  const result = await importMelStudio(bytes);
  assert.equal(result.readings.length, 33);
  assert.equal(result.errors.length, 0);
  assert.match(result.warnings[0], /185 readings.*33 populated rows/u);
});
