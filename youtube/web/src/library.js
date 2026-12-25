const channelId = /^UC[A-Za-z0-9_-]{22}$/;
const videoId = /^[A-Za-z0-9_-]{11}$/;
const qualities = [0, 360, 480, 720, 1080, 1440, 2160];
const validators = {
  quality: value => qualities.includes(value), language: value => value === 'en' || value === 'ru',
  dubbed: value => typeof value === 'boolean', autoplay: value => typeof value === 'boolean',
  skipShorts: value => typeof value === 'boolean',
  followingOrder: value => Array.isArray(value) && value.every(id => typeof id === 'string' && channelId.test(id))
    && new Set(value).size === value.length,
  likeChannelOrder: value => Array.isArray(value) && value.every(key => typeof key === 'string'
    && (key.startsWith('id:') ? channelId.test(key.slice(3)) : key.startsWith('name:') && key.length <= 725))
    && new Set(value).size === value.length,
  streamMode: value => ['auto', 'single', 'separate', 'separateDirect', 'separateHls'].includes(value)
};

const sections = ['follows', 'ignored', 'likes', 'seen', 'prefs', 'progress'];
export const blank = () => ({ format: 'daytube', version: 1, follows: {}, ignored: {}, likes: {}, seen: {}, prefs: {}, progress: {} });
const text = (value, limit) => typeof value === 'string' ? value.slice(0, limit) : '';
const date = value => Number.isSafeInteger(value) && value >= 0 && value <= 8640000000000000;
const entries = obj => obj && typeof obj === 'object' && !Array.isArray(obj) ? Object.entries(obj) : [];

export function publication(...videos) {
  const dated = videos.filter(v => Number.isSafeInteger(v?.published) && v.published > 0 && date(v.published * 1000));
  const source = dated.find(v => v.publishedWithTime === true && v.publishedEstimated !== true)
    || dated.find(v => v.publishedEstimated !== true) || dated[0];
  if (!source) return {};
  const estimated = source.publishedEstimated === true;
  return { published: source.published, publishedWithTime: !estimated && source.publishedWithTime === true,
    ...(estimated ? { publishedEstimated: true } : {}) };
}

export function sanitize(input) {
  if (input?.format !== 'daytube' || input?.version !== 1) throw new Error('This is not a supported Daytube backup.');
  const result = blank();
  for (const section of ['follows', 'ignored']) {
    for (const [id, r] of entries(input[section])) {
      if (channelId.test(id) && date(r?.at) && typeof r.active === 'boolean') {
        result[section][id] = { at: r.at, active: r.active, name: r.active ? text(r.name, 240) || id : '' };
      }
    }
  }
  for (const [id, r] of entries(input.likes)) {
    if (!videoId.test(id) || !date(r?.at) || typeof r.active !== 'boolean') continue;
    const channel = typeof r.channelId === 'string' && channelId.test(r.channelId) ? r.channelId : '';
    result.likes[id] = { at: r.at, active: r.active, title: r.active ? text(r.title, 500) || 'YouTube video' : '',
      channelId: r.active ? channel : '', channel: r.active ? text(r.channel, 240) : '' };
    if (r.active && Number.isSafeInteger(r.duration) && r.duration > 0) result.likes[id].duration = r.duration;
    if (r.active) Object.assign(result.likes[id], publication(r));
  }
  for (const [id, at] of entries(input.seen)) if (videoId.test(id) && date(at)) result.seen[id] = at;
  for (const [id, record] of entries(input.progress)) {
    if (videoId.test(id) && date(record?.at) && record.at > 0 && date(record.positionMs)) {
      result.progress[id] = { at: record.at, positionMs: record.positionMs };
    }
  }
  for (const [key, r] of entries(input.prefs)) {
    if (Object.hasOwn(validators, key) && date(r?.at) && validators[key](r.value)) result.prefs[key] = { at: r.at, value: r.value };
  }
  return result;
}

export function merge(left, right) {
  const result = blank();
  for (const key of sections) {
    for (const id of [...new Set([...Object.keys(left[key]), ...Object.keys(right[key])])].sort()) {
      const a = left[key][id], b = right[key][id];
      const x = typeof a === 'number' ? a : a?.at ?? -1;
      const y = typeof b === 'number' ? b : b?.at ?? -1;
      // Deterministic tie break, including a deletion winning an exact timestamp tie.
      result[key][id] = x > y ? a : x < y ? b : key === 'progress' ? (a.positionMs <= b.positionMs ? a : b)
        : a?.active !== b?.active ? (a?.active === false ? a : b)
        : JSON.stringify(a) > JSON.stringify(b) ? a : b;
    }
  }
  const history = Object.entries(result.seen);
  const positions = Object.entries(result.progress);
  if (positions.length > 1500) {
    result.progress = Object.fromEntries(positions.sort((a, b) => b[1].at - a[1].at).slice(0, 1500));
  }
  if (history.length > 1500) {
    result.seen = Object.fromEntries(history.sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0])).slice(0, 1500));
  }
  return result;
}

export function same(a, b) {
  return sections.every(key => {
    const keys = Object.keys(a[key]);
    return keys.length === Object.keys(b[key]).length && keys.every(id => JSON.stringify(a[key][id]) === JSON.stringify(b[key][id]));
  });
}

export function migrate(channels, seen, prefs) {
  const result = blank();
  for (const c of channels || []) if (c?.id) result.follows[c.id] = { at: 1, active: true, name: c.name };
  for (const id of seen || []) result.seen[id] = 1;
  for (const [key, value] of Object.entries(prefs)) if (value !== null) result.prefs[key] = { at: 1, value };
  return sanitize(result);
}

export function orderedChannels(items, order = []) {
  const positions = new Map(order.map((id, i) => [id, i]));
  const rank = item => positions.get(item.key ?? item.id) ?? order.length;
  return [...items].sort((a, b) => rank(a) - rank(b));
}

export function groupLikes(records, metadata = [], followed = [], order = []) {
  const known = new Map(metadata.map(video => [video.id, video]));
  const liked = Object.entries(records).filter(([, item]) => item.active).sort((a, b) => b[1].at - a[1].at);
  const namesById = new Map(followed.map(channel => [channel.id, channel.name]));
  const idsByName = new Map();
  const nameKey = name => (name || '').trim().toLowerCase();
  function remember(id, name) {
    const key = nameKey(name);
    if (!id || !key) return;
    if (!namesById.has(id)) namesById.set(id, name);
    if (!idsByName.has(key)) idsByName.set(key, new Set());
    idsByName.get(key).add(id);
  }
  for (const channel of followed) remember(channel.id, channel.name);
  for (const [, item] of liked) remember(item.channelId, item.channel);
  for (const item of metadata) remember(item.channelId, item.channel);

  const groups = new Map();
  for (const [id, item] of liked) {
    const cached = known.get(id);
    const name = item.channel || cached?.channel;
    const aliases = idsByName.get(nameKey(name));
    const channelId = item.channelId || cached?.channelId || (aliases?.size === 1 ? [...aliases][0] : '');
    const channel = namesById.get(channelId) || name || 'Unknown channel';
    const key = channelId ? `id:${channelId}` : `name:${nameKey(name)}`;
    if (!groups.has(key)) groups.set(key, { key, name: channel, videos: [] });
    groups.get(key).videos.push({ ...item, id, channelId, channel, duration: item.duration || cached?.duration,
      ...publication(item, cached),
      image: `https://i.ytimg.com/vi/${id}/mqdefault.jpg` });
  }
  // Keep the most-recent-like order for channels not yet placed by the user.
  return orderedChannels(groups.values(), order);
}
