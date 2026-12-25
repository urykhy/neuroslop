import assert from 'node:assert/strict';
import test from 'node:test';
import { blank, groupLikes, merge, migrate, publication, same, sanitize } from '../web/src/library.js';

test('resume sync honors newer rewinds and completion instead of the furthest position', () => {
  const record = (at, positionMs) => sanitize({ ...blank(), progress: { JMI_jWFLET0: { at, positionMs } } });
  const older = record(1, 120000), rewind = record(2, 30000), done = record(3, 0);
  assert.deepEqual(merge(rewind, older), rewind);
  assert.deepEqual(merge(older, rewind), rewind);
  assert.deepEqual(merge(rewind, done), done);
  assert.deepEqual(merge(done, record(3, 500)), done);
  assert.deepEqual(record(1, -3).progress, {});
  assert.deepEqual(record(1, 0.1).progress, {});
  assert.deepEqual(sanitize({ format: 'daytube', version: 1 }).progress, {});
});

test('resume sync retains the newest 1500 entries and no arbitrary metadata', () => {
  const input = blank();
  for (let i = 1; i <= 1501; i++) input.progress[String(i).padStart(11, '0')] = { at: i, positionMs: 2, extra: true };
  const { progress } = merge(sanitize(input), blank());
  assert.equal(Object.keys(progress).length, 1500);
  assert.equal(progress['00000000001'], undefined);
  assert.deepEqual(progress['00000001501'], { at: 1501, positionMs: 2 });
});

test('liked channel order survives backup and sync without changing video order', () => {
  const [a, b, c] = ['a', 'b', 'c'].map(letter => 'UC' + letter.repeat(22));
  const likes = {};
  for (const [at, channelId] of [a, b, b, c].entries()) likes[String(at).repeat(11)] = { active: true, at, channelId };
  const order = [`id:${a}`, `id:${b}`];
  const saved = sanitize({ ...blank(), likes, prefs: { likeChannelOrder: { at: 5, value: order } } });
  const synced = merge(blank(), saved);
  const groups = groupLikes(synced.likes, [], [], synced.prefs.likeChannelOrder.value);
  assert.deepEqual(groups.map(g => g.key), [...order, `id:${c}`]);
  assert.deepEqual(groups[1].videos.map(v => v.at), [2, 1]);
  const reset = merge(synced, { ...blank(), prefs: { likeChannelOrder: { at: 6, value: [] } } });
  assert.equal(groupLikes(reset.likes, [], [], reset.prefs.likeChannelOrder.value)[0].key, `id:${c}`);
  assert.deepEqual(sanitize({ ...blank(), prefs: { likeChannelOrder: { at: 7, value: ['invalid'] } } }).prefs, {});
});

test('prefers a known upload time over a date-only value', () => {
  const dateOnly = { published: 1718668800 };
  const precise = { published: 1718712000, publishedWithTime: true };
  assert.deepEqual(publication(dateOnly), { ...dateOnly, publishedWithTime: false });
  assert.deepEqual(publication(dateOnly, precise), precise);
  assert.deepEqual(publication({ published: Infinity }), {});
});

test('marks estimated search dates and prefers verified dates when cached', () => {
  const approximate = { published: 1718668800, publishedEstimated: true };
  const exact = { published: 1718712000 };
  assert.deepEqual(publication(approximate), { ...approximate, publishedWithTime: false });
  assert.deepEqual(publication(approximate, exact), { ...exact, publishedWithTime: false });
});

test('groups liked videos by channel ID, using cached metadata or a unique name for older likes', () => {
  const groups = groupLikes({
    first: { active: true, at: 4, channelId: 'nature', channel: 'Nature Channel' },
    second: { active: true, at: 3, channel: 'nature channel' },
    third: { active: true, at: 2 },
    fourth: { active: true, at: 1, channelId: 'wildlife', channel: 'Wildlife Channel' },
    removed: { active: false, at: 5, channelId: 'nature' },
  }, [{ id: 'third', channelId: 'wildlife', channel: 'Wildlife Channel', duration: 101 }]);
  assert.deepEqual(groups.map(group => [group.name, group.videos.map(video => video.id)]), [
    ['Nature Channel', ['first', 'second']], ['Wildlife Channel', ['third', 'fourth']],
  ]);
  assert.equal(groups[1].videos[0].duration, 101);
});

test('keeps distinct channels with the same name separate', () => {
  const groups = groupLikes({
    a: { active: true, at: 3, channelId: 'one', channel: 'Shared name' },
    b: { active: true, at: 2, channelId: 'two', channel: 'Shared name' },
    c: { active: true, at: 1, channel: 'Shared name' },
  });
  assert.deepEqual(groups.map(group => group.videos.map(video => video.id)), [['a'], ['b'], ['c']]);
});

const video = 'JMI_jWFLET0';
const channel = 'UCQtW2oz8ec8pHjjxawujNjg';

test('merges independent offline changes and keeps the newer record', () => {
  const local = migrate([{ id: channel, name: 'Nature' }], [], { quality: 720 });
  local.likes[video] = { at: 4, active: true, title: 'Nature', channelId: channel, channel: 'Nature' };
  const cloud = blank();
  cloud.prefs.quality = { at: 13, value: 1080 };
  cloud.seen[video] = 11;
  const result = merge(local, cloud);
  assert.equal(result.follows[channel].active, true);
  assert.equal(result.likes[video].active, true);
  assert.equal(result.prefs.quality.value, 1080);
  assert.equal(result.seen[video], 11);
  assert.ok(same(result, merge(cloud, local)));
});

test('unliking on one device wins over a stale like and resolves timestamp ties', () => {
  const local = blank();
  const cloud = blank();
  local.likes[video] = { at: 14, active: false, title: '', channelId: '', channel: '' };
  cloud.likes[video] = { at: 14, active: true, title: 'Nature', channelId: channel, channel: 'Nature' };
  assert.ok(same(merge(local, cloud), merge(cloud, local)));
  assert.equal(merge(local, cloud).likes[video].active, false);
});

test('ignored channels survive sync independently of follows and can be restored', () => {
  const original = migrate([{ id: channel, name: 'Nature' }], [], {});
  const hidden = sanitize({ ...original, ignored: { [channel]: { at: 2, active: true, name: 'Nature' } } });
  const restored = sanitize({ ...original, ignored: { [channel]: { at: 3, active: false } } });
  assert.equal(merge(original, hidden).ignored[channel].active, true);
  assert.equal(merge(hidden, restored).ignored[channel].active, false);
  assert.equal(merge(hidden, restored).follows[channel].active, true);
  const legacy = { ...original };
  delete legacy.ignored;
  assert.deepEqual(sanitize(legacy).ignored, {});
});

test('imports supported library data only', () => {
  assert.throws(() => sanitize({ version: 1 }), /not a supported Daytube backup/);
  const input = blank();
  input.likes[video] = { at: 21, active: true, title: 'Nature', channelId: channel, channel: 'Nature', url: 'https://other.invalid' };
  input.likes.notAVideo = { at: 13, active: true };
  input.prefs.language = { at: 13, value: 'ru' };
  input.cookies = 'private';
  const result = sanitize(input);
  assert.deepEqual(Object.keys(result.likes), [video]);
  assert.equal(result.likes[video].url, undefined);
  assert.equal(result.prefs.language.value, 'ru');
  assert.equal(result.cookies, undefined);
});
