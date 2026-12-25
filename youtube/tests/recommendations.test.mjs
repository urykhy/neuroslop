import assert from 'node:assert/strict';
import test from 'node:test';
import { mixedGroups, mixSubscriptions, nextRecommendation, recommendationsFor, subscriptionPicks } from '../web/src/recommendations.js';

const video = (id, channelId = 'a') => ({ id, channelId });
const current = video('current');

test('Home mixes recent account uploads after every third pick without reordering either feed', () => {
  const home = Array.from({ length: 7 }, (_, i) => video(`home${i}`));
  const feed = [home[6], video('new'), video('older')];
  const extras = subscriptionPicks(null, feed, { same: [], others: home }, () => true);
  const mixed = mixSubscriptions(home, extras);
  assert.deepEqual(mixed.map(v => v.id), ['home0', 'home1', 'home2', 'new', 'home3', 'home4', 'home5', 'older', 'home6']);
  assert.equal(mixed[3].subscription, true);
  assert.equal(home.length, 7);
});

test('subscription uploads stay in their matching Up next group, outside autoplay', () => {
  const groups = { same: [video('pick')], others: [video('other', 'b')] };
  const mixed = mixedGroups(current, groups, [video('recent', 'b'), video('own')]);
  assert.deepEqual(mixed.same.map(v => v.id), ['pick', 'own']);
  assert.deepEqual(mixed.others.map(v => v.id), ['other', 'recent']);
  assert.equal(nextRecommendation({ groups }, ['pick', 'other']), null);
});

test('subscription picks exclude duplicates, ignored channels and Shorts without changing autoplay', () => {
  const picks = select({ sameChannel: [video('one')], otherChannels: [video('two', 'b')] });
  const feed = [current, video('one'), video('two'), video('ignored', 'blocked'), { ...video('clip'), isShort: true },
    video('first'), video('first'), ...Array.from({ length: 6 }, (_, i) => video(String(i)))];
  const selected = subscriptionPicks(current, feed, picks.groups, v => !v.isShort && v.channelId !== 'blocked');
  assert.deepEqual(selected.map(v => v.id), ['first', '0', '1', '2', '3']);
  assert.equal(nextRecommendation(picks, ['one', 'two']), null);
});
const select = picks => recommendationsFor(current, picks, v => v.channelId === 'ignored', v => v.isShort);

test('empty watch page has no local fallback or autoplay', () => {
  const result = select({});
  assert.deepEqual(result.groups, { same: [], others: [] });
  assert.equal(nextRecommendation(result, []), null);
});

test('keeps sidebar rank, including multiple videos from one channel, independently of autoplay', () => {
  const same = video('same'), first = video('first', 'b'), second = video('second', 'b');
  const result = select({ sameChannel: [current, same, same], otherChannels: [first, second], autoplay: second });
  assert.deepEqual(result.groups.same, [same]);
  assert.deepEqual(result.groups.others.map(v => v.id), ['first', 'second']);
  assert.equal(nextRecommendation(result, []).video.id, 'second');
  assert.equal(nextRecommendation(result, ['second']).video.id, 'same');
  assert.equal(nextRecommendation(result, ['same', 'first', 'second']), null);
});

test('filters before limiting and includes a standalone autoplay pick in the 20', () => {
  const cards = Array.from({ length: 23 }, (_, i) => video(String(i)));
  const autoplay = video('next', 'b');
  const result = select({ sameChannel: [video('hidden', 'ignored'), ...cards], autoplay });
  assert.deepEqual(result.groups.same, cards.slice(0, 19));
  assert.deepEqual(result.groups.others, [autoplay]);
  assert.equal(result.counts.ignored, 1);
});

test('an autoplay overlay cannot bypass ignored channels or Shorts filtering', () => {
  const result = select({ otherChannels: [video('hidden', 'ignored'), { ...video('clip'), isShort: true }],
    autoplay: { id: 'hidden' } });
  assert.deepEqual(result.counts, { parsed: 2, ignored: 1, shorts: 1, same: 0, others: 0 });
  assert.equal(nextRecommendation(result, []), null);
});
