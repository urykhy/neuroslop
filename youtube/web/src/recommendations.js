const limit = 20;
const nameKey = video => (video.channel || '').trim().toLowerCase();
const sameChannel = (video, current) => video.channelId && current.channelId
  ? video.channelId === current.channelId
  : !!nameKey(video) && nameKey(video) === nameKey(current);

// Only watch-page cards may enter this list. Keep the sidebar order within
// each group, even when the autoplay pick is not the first card.
export function recommendationsFor(current, picks, ignored, shouldSkip) {
  const cards = new Map();
  for (const video of [...(picks.sameChannel ?? []), ...(picks.otherChannels ?? [])]) {
    if (video?.id && video.id !== current.id && !cards.has(video.id)) cards.set(video.id, video);
  }
  const autoplay = picks.autoplay;
  if (autoplay?.id && autoplay.id !== current.id) {
    const card = cards.get(autoplay.id);
    cards.set(autoplay.id, card ? { ...card, isShort: card.isShort || autoplay.isShort } : autoplay);
  }
  const counts = { parsed: cards.size, ignored: 0, shorts: 0 };
  const same = [], others = [];
  let youtubeNext = null;
  for (const video of cards.values()) {
    if (ignored(video)) { counts.ignored++; continue; }
    if (shouldSkip(video)) { counts.shorts++; continue; }
    (sameChannel(video, current) ? same : others).push(video);
    if (video.id === autoplay?.id) youtubeNext = video;
  }
  const ranked = [...same, ...others];
  const visible = ranked.slice(0, limit);
  if (youtubeNext && !visible.includes(youtubeNext)) visible[limit - 1] = youtubeNext;
  const groups = { same: visible.filter(v => same.includes(v)), others: visible.filter(v => others.includes(v)) };
  return { groups, youtubeNext, counts: { ...counts, same: groups.same.length, others: groups.others.length } };
}

// Subscriptions supplement the sidebar, never the autoplay queue.
export function subscriptionPicks(current, videos, groups, eligible) {
  const seen = new Set([current?.id, ...groups.same.map(v => v.id), ...groups.others.map(v => v.id)]);
  const picks = [];
  for (const video of videos) {
    if (!video?.id || seen.has(video.id) || !eligible(video)) continue;
    seen.add(video.id);
    picks.push({ ...video, subscription: true });
    if (picks.length === 5) break;
  }
  return picks;
}

// Preserve the relative order of both feeds. The first three picks stay put.
export function mixSubscriptions(picks, uploads) {
  if (!uploads.length) return picks;
  const mixed = [];
  let index = 0;
  for (const [i, video] of picks.entries()) {
    mixed.push(video);
    if ((i + 1) % 3 === 0 && index < uploads.length) mixed.push(uploads[index++]);
  }
  return mixed.concat(uploads.slice(index));
}

export function mixedGroups(current, groups, uploads) {
  const same = [], others = [];
  for (const video of uploads) (sameChannel(video, current) ? same : others).push(video);
  return { same: mixSubscriptions(groups.same, same), others: mixSubscriptions(groups.others, others) };
}

export function nextRecommendation(suggestions, played) {
  if (!suggestions) return null;
  const { groups, youtubeNext } = suggestions;
  const video = [youtubeNext, ...groups.same, ...groups.others].find(v => v && !played.includes(v.id));
  return video ? { video, youtubeAutoplay: video === youtubeNext } : null;
}
