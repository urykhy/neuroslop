export async function api(path, body, options = {}) {
  const response = await fetch(`/api/${path}`, body === undefined ? options : {
    ...options,
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  if (!response.ok) {
    const text = await response.text();
    const detail = new DOMParser().parseFromString(text, 'text/html').querySelector('#message')?.textContent?.trim();
    throw new Error(detail || `Request failed (${response.status})`);
  }
  return response.json();
}

const relative = new Intl.RelativeTimeFormat(undefined, { numeric: 'auto' });
const exact = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'long' });
export function watchedLabel(iso, now) {
  const elapsed = (new Date(iso).getTime() - now) / 1000;
  for (const [unit, seconds] of [['year', 31536000], ['month', 2592000], ['week', 604800], ['day', 86400], ['hour', 3600], ['minute', 60]]) {
    if (Math.abs(elapsed) >= seconds) return relative.format(Math.trunc(elapsed / seconds), unit);
  }
  return 'Just now';
}
export const watchedExact = (iso) => exact.format(new Date(iso));

export function playbackProblem(media, video) {
  if (media.error) return media.error;
  const mime = media.mime;
  const codec = media.video.codec;
  const videoCodecs = { h264: 'avc1.42E01E', hevc: 'hvc1.1.6.L93.B0', av1: 'av01.0.04M.08', vp8: 'vp8',
    vp9: mime === 'video/webm' ? 'vp9' : 'vp09.00.10.08', theora: 'theora', mpeg4: 'mp4v.20.8' };
  // Some Chromium versions can load Matroska even if they don't advertise this MIME type.
  if (mime === 'video/x-matroska') return '';
  if (!video.canPlayType(mime)) return `This browser does not advertise support for ${mime} (${codec}).`;
  if (videoCodecs[codec] && !video.canPlayType(`${mime}; codecs="${videoCodecs[codec]}"`)) {
    return `This browser does not advertise support for ${codec} video in ${mime}.`;
  }
  return '';
}

export const trackLabel = (track, i) => [track.label || (track.language && track.language !== 'und' ? track.language : `Track ${i + 1}`), track.codec].filter(Boolean).join(' · ');
export function episodeLabel(video) {
  if (video.episode == null) return '';
  const pad = (number) => String(number).padStart(2, '0');
  if (video.season != null) {
    const last = video.episode_end == null ? '' : `–E${pad(video.episode_end)}`;
    return `S${pad(video.season)}E${pad(video.episode)}${last}`;
  }
  return `#${video.episode}${video.episode_end == null ? '' : `–${video.episode_end}`}`;
}
