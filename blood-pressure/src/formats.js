import { cleanTags, normalizeReading, parseLocalDateTime, wallTime } from './model.js';

const HEADERS = ['timestamp', 'systolic', 'diastolic', 'pulse', 'arm', 'tags', 'note'];
const formula = /^[\s]*[=+\-@]|^[\t\r\n]/u;
const protect = value => formula.test(value) || value.startsWith("'") ? `'${value}` : value;
const unprotect = value => value.startsWith("'") && (formula.test(value.slice(1)) || value[1] === "'") ? value.slice(1) : value;
const csvCell = value => `"${String(value ?? '').replaceAll('"', '""')}"`;

export function exportCsv(readings) {
  return '\uFEFF' + [HEADERS.join(','), ...readings.map(r => [new Date(r.timestamp).toISOString(), r.systolic, r.diastolic, r.pulse,
    r.arm, JSON.stringify(r.tags), protect(r.note)].map(csvCell).join(','))].join('\r\n') + '\r\n';
}

export function csvRows(text) {
  const source = text.replace(/^\uFEFF/u, '');
  const delimiter = source.split(/\r?\n/u, 1)[0].includes(',') ? ',' : ';';
  const rows = [];
  let row = [], value = '', quoted = false, ended = false;
  for (let i = 0; i < source.length; i++) {
    const ch = source[i];
    if (quoted) {
      if (ch === '"' && source[i + 1] === '"') { value += '"'; i++; }
      else if (ch === '"') { quoted = false; ended = true; }
      else value += ch;
    } else if (ch === delimiter || ch === '\r' || ch === '\n') {
      row.push(value); value = ''; ended = false;
      if (ch !== delimiter) {
        rows.push(row); row = [];
        if (ch === '\r' && source[i + 1] === '\n') i++;
      }
    } else if (ch === '"' && value === '' && !ended) quoted = true;
    else if (ended || ch === '"') throw new Error('The CSV has an invalid quoted field.');
    else value += ch;
  }
  if (quoted) throw new Error('The CSV has an unclosed quoted field.');
  if (row.length || value || ended) rows.push([...row, value]);
  return rows;
}

function parseCsvTime(value) {
  const text = String(value ?? '').trim();
  if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,3})?(?:Z|[+-]\d{2}:\d{2})$/u.test(text)) {
    const date = new Date(text);
    const [y, m, d] = text.slice(0, 10).split('-').map(Number);
    const cal = new Date(Date.UTC(y, m - 1, d));
    return cal.getUTCFullYear() === y && cal.getUTCMonth() + 1 === m && cal.getUTCDate() === d ? date.getTime() : NaN;
  }
  return parseLocalDateTime(text);
}

export function importCsv(text) {
  const [header = [], ...rows] = csvRows(text);
  const columns = header.map(v => v.trim().toLowerCase());
  const own = columns.join(',') === HEADERS.join(',');
  if (!['timestamp', 'systolic', 'diastolic'].every(name => columns.includes(name))) throw new Error('CSV needs timestamp, systolic, and diastolic columns. Use a Pressure Log export as a template.');
  return collect(rows, 2, row => {
    const get = name => row[columns.indexOf(name)];
    const tags = get('tags') ?? '';
    let tagList = tags;
    if (tags.startsWith('[')) {
      try { const parsed = JSON.parse(tags); if (Array.isArray(parsed)) tagList = parsed; } catch { /* Accept plain comma-separated tags. */ }
    }
    return normalizeReading({ timestamp: parseCsvTime(get('timestamp')), systolic: get('systolic'), diastolic: get('diastolic'),
      pulse: get('pulse'), arm: get('arm'), tags: tagList, note: own ? unprotect(get('note') ?? '') : get('note') });
  });
}

const months = ['янв', 'фев', 'мар', 'апр', 'ма', 'июн', 'июл', 'авг', 'сен', 'окт', 'ноя', 'дек'];
const emptyDash = value => /^[-–—]$/u.test(String(value ?? '').trim()) ? '' : String(value ?? '');
const headerKey = value => String(value ?? '').trim().toLowerCase().replace(/[^\p{L}\p{N}]+/gu, '');

export function melStudioTime(date, time, decodeExcelDate) {
  let y, m, d;
  if (typeof date === 'number') {
    const excel = decodeExcelDate(date);
    if (!excel) return NaN;
    ({ y, m, d } = excel);
  } else {
    const s = String(date ?? '').trim().toLowerCase();
    const ru = s.match(/^(\d{1,2})\s+(\p{L}+)\.?\s+(\d{4})(?:\s*г\.?)?$/u);
    const numeric = s.match(/^(\d{1,2})[./](\d{1,2})[./](\d{4})$/u);
    const iso = s.match(/^(\d{4})-(\d{2})-(\d{2})$/u);
    if (ru) { d = +ru[1]; m = months.findIndex(p => ru[2].startsWith(p)) + 1; y = +ru[3]; }
    else if (numeric) [, d, m, y] = numeric.map(Number);
    else if (iso) [, y, m, d] = iso.map(Number);
    else return NaN;
  }
  let hour, minute, second = 0;
  if (typeof time === 'number' && time >= 0 && time < 1) {
    const seconds = Math.round(time * 86400);
    hour = Math.floor(seconds / 3600); minute = Math.floor(seconds / 60) % 60; second = seconds % 60;
  } else {
    const clock = String(time ?? '').trim().match(/^(\d{1,2}):(\d{2})(?::(\d{2}))?$/u);
    if (!clock) return NaN;
    hour = +clock[1]; minute = +clock[2]; second = +(clock[3] ?? 0);
  }
  return wallTime(y, m, d, hour, minute, second);
}

const melAliases = {
  date: ['дата', 'date'], time: ['время', 'time'], systolic: ['систоличе', 'систолическое', 'систолическоедавление', 'systolic', 'sys'],
  diastolic: ['диастоличе', 'диастолическое', 'диастолическоедавление', 'diastolic', 'dia'], pulse: ['пульс', 'pulse', 'heartrate'],
  note: ['комментарий', 'comment', 'notes', 'note'], tags: ['теги', 'tags', 'labels'], arm: ['рука', 'arm'],
};

function collect(rows, firstRow, convert) {
  const readings = [], errors = [];
  for (const [index, row] of rows.entries()) {
    if (!row.some(value => value != null && String(value).trim() !== '')) continue;
    try { readings.push(convert(row)); }
    catch (e) { errors.push({ row: firstRow + index, message: e.message }); }
  }
  return { readings, errors, warnings: [] };
}

export async function importMelStudio(buffer) {
  const XLSX = await import('xlsx');
  const workbook = XLSX.read(buffer, { type: 'array', cellFormula: false, cellHTML: false });
  for (const name of workbook.SheetNames) {
    const sheet = workbook.Sheets[name];
    if (!sheet['!ref']) continue;
    const bounds = XLSX.utils.decode_range(sheet['!ref']);
    if (bounds.e.r >= 25000 || bounds.e.c >= 128) throw new Error('The workbook contains a sheet too large to import.');
    const rows = XLSX.utils.sheet_to_json(sheet, { header: 1, raw: true, defval: null });
    const heading = rows.findIndex(row => {
      const keys = row.map(headerKey);
      return ['date', 'time', 'systolic', 'diastolic'].every(field => keys.some(key => melAliases[field].includes(key)));
    });
    if (heading < 0) continue;
    const columns = rows[heading].map(headerKey);
    const result = collect(rows.slice(heading + 1), heading + 2, row => {
      const get = field => row[columns.findIndex(key => melAliases[field].includes(key))];
      const decode = n => XLSX.SSF.parse_date_code(n, { date1904: !!workbook.Workbook?.WBProps?.date1904 });
      const a = emptyDash(get('arm')).trim().toLowerCase();
      return normalizeReading({ timestamp: melStudioTime(get('date'), get('time'), decode), systolic: get('systolic'), diastolic: get('diastolic'),
        pulse: get('pulse'), note: emptyDash(get('note')), tags: cleanTags(emptyDash(get('tags'))),
        arm: ['левая', 'левый', 'left'].includes(a) ? 'left' : ['правая', 'правый', 'right'].includes(a) ? 'right' : '' });
    });
    const declared = rows.slice(0, heading).flat().map(x => String(x ?? '').match(/^(?:Записи|Records|Entries)\s*:\s*(\d+)/iu)).find(Boolean);
    const populated = result.readings.length + result.errors.length;
    if (declared && +declared[1] !== populated) result.warnings.push(`The workbook says ${declared[1]} readings, but its data sheet contains ${populated} populated ${populated === 1 ? 'row' : 'rows'}.`);
    return result;
  }
  throw new Error('Couldn’t find the measurement table in this MelStudio workbook.');
}

export async function parseImport(file) {
  if (file.size > 10 * 1024 * 1024) throw new Error('Choose a file smaller than 10 MB.');
  if (/\.csv$/iu.test(file.name)) return importCsv(await file.text());
  if (/\.xls$/iu.test(file.name)) {
    const buffer = await file.arrayBuffer();
    const bytes = new Uint8Array(buffer, 0, Math.min(8, buffer.byteLength));
    if (![0xd0, 0xcf, 0x11, 0xe0, 0xa1, 0xb1, 0x1a, 0xe1].every((b, i) => bytes[i] === b)) throw new Error('This is not a legacy Excel (.xls) file.');
    return importMelStudio(buffer);
  }
  throw new Error('Choose a CSV file or a MelStudio .xls export.');
}
