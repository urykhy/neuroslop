export const priorities = [
  { value: 0, label: 'None' },
  { value: 1, label: 'A' },
  { value: 5, label: 'B' },
  { value: 9, label: 'C' },
];

export function priorityBand(value) {
  if (value >= 1 && value <= 4) return 1;
  if (value === 5) return 5;
  if (value >= 6 && value <= 9) return 9;
  return 0;
}

export function priorityLabel(value) {
  return priorities.find(p => p.value === priorityBand(value)).label;
}

// Keep the original provider value when the user has not changed its letter.
export function priorityValue(original, selected) {
  return priorityBand(original) === selected ? original : selected;
}

export function appendDictation(title, text) {
  const spoken = text.trim().replace(/\s+/gu, ' ');
  if (!spoken) return title;
  const existing = title.trimEnd();
  const next = existing ? `${existing} ${spoken}` : spoken;
  if (next.length > 500) throw new Error('Dictation would put the title over 500 characters. Shorten it and try again.');
  return next;
}

export function appendNotesDictation(notes, text) {
  const spoken = text.trim();
  if (!spoken) return notes;
  const newline = notes.match(/\r?\n/)?.[0] ?? '\n';
  return notes + (notes && !notes.endsWith('\n') ? newline : '') + spoken;
}

export function dayKey(date = new Date()) {
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`;
}

export function formatDay(key) {
  if (!key) return '';
  const [y, m, d] = key.split('-').map(Number);
  return new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric', ...(y !== new Date().getFullYear() && { year: 'numeric' }) }).format(new Date(y, m - 1, d));
}

export function visibleTasks(tasks, view, search, today) {
  const q = search.trim().toLocaleLowerCase();
  return tasks.filter(t => {
    if (q && !`${t.title}\n${t.notes}`.toLocaleLowerCase().includes(q)) return false;
    if (view === 'complete') return t.completed;
    if (view === 'today') return !t.completed && !!t.due && t.due <= today;
    if (view === 'all') return true;
    return t.listId === view;
  }).sort((a, b) => Number(a.completed) - Number(b.completed) ||
    (a.due || '9999-12-31').localeCompare(b.due || '9999-12-31') ||
    (priorityBand(a.priority) || 10) - (priorityBand(b.priority) || 10) || a.title.localeCompare(b.title));
}

export function changes(original, draft) {
  return Object.fromEntries(['title', 'notes', 'due', 'priority'].filter(k => k in draft && original[k] !== draft[k]).map(k => [k, draft[k]]));
}

export function moveDestinations(lists, sourceId) {
  const source = lists.find(list => list.id === sourceId);
  return source?.writable ? lists.filter(list => list.writable && list.accountKey === source.accountKey) : [];
}

const marker = /(^|\s)([+@])(?:([\p{L}\p{N}_][\p{L}\p{N}_-]*)|\{([^{}\r\n]+)\})(?=$|\s)/gu;

export function facetToken({ prefix, name }) {
  if (/^[\p{L}\p{N}_][\p{L}\p{N}_-]*$/u.test(name)) return prefix + name;
  return /[{}\r\n]/.test(name) ? '' : `${prefix}{${name}}`;
}

export function facetSuggestions(value, caret, facets) {
  const fragment = value.slice(0, caret).match(/(?:^|\s)([+@])(?:\{([^{}\r\n]*)|([\p{L}\p{N}_-]*))$/u);
  if (!fragment) return null;
  const prefix = fragment[1];
  const query = (fragment[2] ?? fragment[3]).toLowerCase();
  const start = caret - fragment[0].trimStart().length;
  const rest = value.slice(caret);
  const end = caret + (fragment[2] !== undefined ? rest.match(/^[^{}\r\n]*\}/)?.[0].length ?? 0 : rest.match(/^[\p{L}\p{N}_-]*/u)[0].length);
  const choices = facets.filter(f => f.prefix === prefix && f.name.toLowerCase().startsWith(query) && facetToken(f)).slice(0, 6);
  return choices.length ? { start, end, choices } : null;
}

export function titleParts(title, { fallback = true } = {}) {
  const facets = new Map();
  const text = title.replace(marker, (_, space, prefix, plain, quoted) => {
    const name = (plain ?? quoted).trim();
    if (!name) return _;
    const key = prefix + name.toLowerCase();
    if (!facets.has(key)) facets.set(key, { key, prefix, name });
    return space ? ' ' : '';
  }).replace(/\s{2,}/g, ' ').trim();
  return { text: text || (fallback && facets.size ? title : ''), facets: [...facets.values()] };
}

export function taskParts(task) {
  const { text, facets } = titleParts(task.title);
  const index = new Map(facets.map(f => [f.key, { ...f, inline: true }]));
  for (const raw of task.syncedTags ?? []) {
    const name = raw.trim();
    if (!name) continue;
    const key = '@' + name.toLowerCase();
    const existing = index.get(key);
    if (existing?.synced) continue;
    index.set(key, { key, prefix: '@', name, synced: true, inline: !!existing?.inline });
  }
  return { text, facets: [...index.values()] };
}

export function facetIndex(tasks) {
  const index = new Map();
  for (const task of tasks) {
    for (const facet of taskParts(task).facets) {
      const current = index.get(facet.key) ?? { ...facet, count: 0 };
      if (!task.completed) current.count++;
      current.inline ||= facet.inline;
      current.synced ||= !!facet.synced;
      index.set(facet.key, current);
    }
  }
  return [...index.values()].sort((a, b) => a.name.localeCompare(b.name));
}

export function monthGrid(month) {
  const [year, index] = month.split('-').map(Number);
  const first = new Date(year, index - 1, 1, 12);
  const offset = (first.getDay() + 6) % 7;
  const length = new Date(year, index, 0, 12).getDate();
  return Array.from({ length: Math.ceil((offset + length) / 7) * 7 }, (_, i) => {
    const date = new Date(year, index - 1, 1 - offset + i, 12);
    return { key: dayKey(date), day: date.getDate(), date, outside: date.getMonth() !== index - 1 };
  });
}

export const stepStates = [
  { value: ' ', label: 'Open' }, { value: 'x', label: 'Done' }, { value: '!', label: 'Error' },
];

const stepLine = /^([\t ]*[-*+][\t ]+\[)([ xX!])(\][\t ]+)(\S.*)$/u;

export function checklist(notes) {
  return notes.split(/\r?\n/).flatMap((line, index) => {
    const match = line.match(stepLine);
    return match ? [{ index, state: match[2].toLowerCase(), text: match[4] }] : [];
  });
}

export function hasNewSteps(before, after) {
  const counts = new Map();
  for (const { text } of checklist(before)) counts.set(text, (counts.get(text) ?? 0) + 1);
  return checklist(after).some(({ text }) => {
    const remaining = counts.get(text) ?? 0;
    if (!remaining) return true;
    counts.set(text, remaining - 1);
    return false;
  });
}

export function setStep(notes, index, state) {
  if (!stepStates.some(s => s.value === state)) return notes;
  const pieces = notes.split(/(\r?\n)/);
  if (pieces[index * 2] !== undefined) {
    pieces[index * 2] = pieces[index * 2].replace(stepLine, (_, start, __, end, text) => `${start}${state}${end}${text}`);
  }
  return pieces.join('');
}

export function appendStep(notes, text) {
  const line = text.trim().replace(/\s*\r?\n\s*/g, ' ');
  if (!line) return notes;
  const newline = notes.match(/\r?\n/)?.[0] ?? '\n';
  return `${notes}${notes && !notes.endsWith('\n') ? newline : ''}- [ ] ${line}`;
}
