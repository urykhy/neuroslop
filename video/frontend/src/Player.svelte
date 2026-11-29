<script>
  import { onMount } from 'svelte';
  import videojs from 'video.js/core.es.js';
  import 'video.js/dist/video-js.css';
  import { api, playbackProblem, trackLabel } from './api.js';

  let { item, autoplay = false, onended, onprogress, onposition, onproblem, canFinish, source = null, hlsFactory = null } = $props();
  let video = $state();
  let problem = $state('');
  let note = $state('');
  let audioChoices = $state([]);
  let selectedAudio = $state('');
  let player;

  export function pause() {
    player?.pause();
  }

  function play() {
    note = '';
    (source?.profile === 'hls' ? player?.play() : video?.play())?.catch((error) => {
      if (error.name === 'NotAllowedError') note = 'Autoplay was blocked by your browser.';
      else if (error.name !== 'AbortError' && !problem) showError();
    });
  }

  function showError() {
    const media = item.media;
    const tracks = [media.video?.codec, ...media.audio.map(t => t.codec)].filter(Boolean).join(', ');
    const message = player?.error()?.code === 2 ? 'The media could not be loaded over the network.' : 'This browser could not play the original file.';
    problem = source ? 'The browser could not play the converted stream.'
      : `${message} Container: ${media.mime}; streams: ${tracks || 'unknown'}. The browser may not identify the failing codec.`;
    onproblem?.();
    note = '';
  }

  function selectAudio(event) {
    const list = player.audioTracks();
    const track = list[Number(event.currentTarget.value)];
    if (track) track.enabled = true;
  }

  onMount(() => {
    problem = source ? '' : playbackProblem(item.media, video);
    if (problem) { onproblem?.(); return; }
    const hls = source?.profile === 'hls';
    const url = source?.url ?? `/api/stream/${item.id}`;
    const offset = source?.offset ?? 0;
    // Direct media and the progressive WebM stream use native playback.
    if (!hls) video.src = url;
    const createPlayer = hls ? hlsFactory : videojs;
    player = createPlayer(video, { controls: true, preload: 'metadata', fluid: true,
      controlBar: { audioTrackButton: false }, html5: { nativeTextTracks: false } });
    const a = player.audioTracks();
    const refreshAudio = () => {
      audioChoices = Array.from({ length: a.length }, (_, i) => ({
        value: String(i), text: trackLabel(a[i], i),
      }));
      selectedAudio = String(Array.from({ length: a.length }, (_, i) => a[i]).findIndex(t => t.enabled));
    };
    for (const event of ['addtrack', 'removetrack', 'change']) a.addEventListener(event, refreshAudio);
    refreshAudio();
    player.on('loadedmetadata', () => {
      refreshAudio();
      const duration = player.duration();
      if (!source && item.position > 0 && Number.isFinite(duration) && item.position < duration) player.currentTime(item.position);
    });
    player.on('error', showError);
    for (const [i, track] of item.media.subtitles.entries()) {
      if (!track.supported) continue;
      const url = source ? `/api/converted_subtitle/${source.id}/${track.id}` : `/api/subtitle/${item.id}/${track.id}`;
      const remote = player.addRemoteTextTrack({ kind: 'subtitles', src: url,
        srclang: track.language || 'und', label: trackLabel(track, i) }, false);
      remote?.addEventListener?.('error', () => { note = `Could not load ${trackLabel(track, i)}.`; });
    }
    let played = false;
    let finished = false;
    let lastSave = -Infinity;
    let lastPosition = -1;
    let pending = Promise.resolve();
    let disposed = false;
    function save(ended = false) {
      const position = player.currentTime() + offset;
      if (!played || !Number.isFinite(position) || (position === lastPosition && !ended) || (finished && !ended)) return pending;
      lastSave = performance.now();
      lastPosition = position;
      pending = pending.then(() => api(`progress/${item.id}`, { position, finished: ended }, { keepalive: true }))
        .then(result => onprogress?.(item.id, result.watched, position, ended))
        .catch(() => { note = 'Could not save playback progress.'; });
      return pending;
    }
    player.on('playing', () => { played = true; finished = false; });
    player.on('timeupdate', () => {
      const position = player.currentTime() + offset;
      if (Number.isFinite(position)) onposition?.(position);
      if (!player.paused() && !player.seeking() && performance.now() - lastSave >= 10000) save();
    });
    player.on('pause', () => { if (!player.ended()) save(); });
    player.on('ended', async () => {
      if (canFinish && !(await canFinish())) return;
      if (disposed) return;
      finished = true;
      await save(true);
      if (!disposed) onended?.(item.id);
    });
    const onHide = () => save();
    window.addEventListener('pagehide', onHide);
    if (hls) player.src({ src: url, type: 'application/vnd.apple.mpegurl' });
    if (autoplay) {
      if (hls) player.ready(play);
      else if (video.readyState >= 2) play();
      else player.one('loadeddata', play);
    }
    return () => {
      disposed = true;
      window.removeEventListener('pagehide', onHide);
      save();
      for (const event of ['addtrack', 'removetrack', 'change']) a.removeEventListener(event, refreshAudio);
      player.dispose();
    };
  });
</script>

<div class="screen" class:blocked={!!problem}>
  <div data-vjs-player data-session={source?.id} hidden={!!problem}>
    <video bind:this={video} class="video-js vjs-big-play-centered" playsinline preload="metadata" aria-label={item.title}></video>
  </div>
  {#if problem}
    <div class="unsupported" role="status">
      <strong title={problem}>Video not supported or unavailable</strong>
      <p>{problem}</p>
    </div>
  {/if}
</div>
{#if note}
  <p class="subtle" role="status">{note}
    {#if note.startsWith('Autoplay')}<button class="small" onclick={play}>Play next</button>{/if}
  </p>
{/if}
{#if !problem && audioChoices.length > 1}
  <label class="track">Sound track <select value={selectedAudio} onchange={selectAudio}>
    {#each audioChoices as track (track.value)}<option value={track.value}>{track.text}</option>{/each}
  </select></label>
{:else if !source && !problem && item.media.audio.length > 1}
  <p class="subtle" title="Embedded audio track switching requires native browser support.">The browser does not expose the alternate audio tracks.</p>
{/if}
{#if item.media.subtitles.some(track => !track.supported)}
  <p class="subtle" title="Image subtitles cannot be converted to WebVTT as text.">Some embedded subtitles are not supported.</p>
{/if}
