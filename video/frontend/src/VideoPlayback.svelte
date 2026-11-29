<script>
  import { onMount } from 'svelte';
  import Player from './Player.svelte';
  import { api, trackLabel } from './api.js';

  let { item, autoplay, enabled, onended, onprogress } = $props();
  let profile = $state('');
  let audio = $state(null);
  let profiles = $state([]);
  let job = $state(null);
  let busy = $state(false);
  let error = $state('');
  let position = $state(0);
  let jump = $state('');
  let hlsFactory = $state(null);
  let alive = false;
  let directAutoplay = $state(true);
  let directProblem = $state(false);
  let player = $state();
  const streamUrl = $derived(new URL(`/api/stream/${item.id}`, window.location.origin));
  const isAndroid = /\bAndroid\b/i.test(navigator.userAgent);
  const isChromium = /\bChrome\//i.test(navigator.userAgent);
  const isHttp = $derived(/^https?:$/.test(streamUrl.protocol));
  const intentUrl = $derived(isAndroid && isHttp
    ? `intent://${streamUrl.host}${streamUrl.pathname}#Intent;scheme=${streamUrl.protocol.slice(0, -1)};action=android.intent.action.VIEW;type=video%2F%2A;end`
    : '');
  const companionUrl = $derived.by(() => {
    if (!isHttp) return '';
    // Firefox on Android can also identify itself as desktop Firefox.
    const target = `play?server=${encodeURIComponent(streamUrl.origin)}&id=${encodeURIComponent(item.id)}`;
    return isAndroid && isChromium
      ? `intent://${target}#Intent;scheme=videolib;package=org.localvideolib.companion;end`
      : `videolib://${target}`;
  });

  function release(id) {
    return api(`stop_conversion/${id}`, {}, { keepalive: true }).catch(() => {});
  }

  onMount(() => {
    alive = true;
    position = item.position;
    audio = (item.media.audio.find(track => track.default) ?? item.media.audio[0])?.index ?? null;
    const video = document.createElement('video');
    const mp4 = 'video/mp4; codecs="avc1.42E01E, mp4a.40.2"';
    if (window.MediaSource?.isTypeSupported(mp4) ||
      (video.canPlayType(mp4) && video.canPlayType('application/vnd.apple.mpegurl'))) {
      profiles.push(['hls', 'H.264 / AAC (HLS)']);
    }
    if (video.canPlayType('video/webm; codecs="vp8, opus"')) profiles.push(['webm', 'VP8 / Opus (WebM)']);
    profile = profiles[0]?.[0] ?? '';
    const timer = setInterval(poll, 1000);
    const onHide = () => { if (job) release(job.id); };
    window.addEventListener('pagehide', onHide);
    return () => {
      alive = false;
      clearInterval(timer);
      window.removeEventListener('pagehide', onHide);
      onHide();
    };
  });

  async function poll() {
    const id = job?.id;
    if (!id || busy) return;
    try {
      const data = await api(`conversion/${id}`);
      if (alive && job?.id === id && !busy) job = data;
    } catch (e) {
      if (alive && job?.id === id && !busy) {
        error = e.message;
        job = null;
      }
    }
  }

  async function start(offset = position) {
    if (busy || !profile) return;
    error = '';
    if (!Number.isFinite(offset) || offset < 0 || (item.media.duration && offset >= item.media.duration)) {
      error = 'Enter a timestamp in seconds before the end of the video.';
      return;
    }
    const replace = job?.id;
    busy = true;
    try {
      if (profile === 'hls' && !hlsFactory) hlsFactory = (await import('video.js')).default;
      if (!alive) return;
      const data = await api(`convert/${item.id}`, { profile, audio, offset, replace });
      if (!alive) { release(data.id); return; }
      position = offset;
      directAutoplay = false;
      job = data;
    } catch (e) {
      if (alive) error = e.message;
    } finally {
      busy = false;
    }
  }

  async function stop() {
    if (!job || busy) return;
    const id = job.id;
    directAutoplay = false;
    job = null;
    await release(id);
  }

  async function canFinish(id) {
    try { return (await api(`conversion/${id}`)).state === 'done'; }
    catch { return false; }
  }

  function clock(seconds) {
    const whole = Math.floor(seconds);
    return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, '0')}`;
  }
</script>

{#if !job}
  <Player bind:this={player} {item} autoplay={directAutoplay && autoplay} {onended} {onprogress}
    onproblem={() => { directProblem = true; }} onposition={(value) => { position = value; }} />
{:else if job.url}
  {#key job.id}
    <Player bind:this={player} {item} source={job} {hlsFactory} autoplay {onended} {onprogress}
      canFinish={() => canFinish(job.id)} onposition={(value) => { position = value; }} />
  {/key}
{:else if job.state === 'working'}
  <p class="subtle" role="status">Preparing the converted stream…</p>
{/if}

<details class="playback-option" open={!!intentUrl}>
  <summary>External playback</summary>
  {#if companionUrl}
    <div class="external-actions">
      <a class="small" href={companionUrl} onclick={() => player?.pause()}>Open in Library Companion</a>
      {#if intentUrl}<a class="small" href={intentUrl} onclick={() => player?.pause()}>Open in Android player</a>{/if}
    </div>
    <p class="subtle">Install Library Companion on Android for shared Resume and auto-next.</p>
  {/if}
  <p class="subtle">You can also copy the original video URL into a player such as VLC (Open Network Stream).
    Other players won’t report progress to the library or follow its auto-next setting.</p>
  <label class="track">Original video URL
    <input class="stream-url" value={streamUrl.href} readonly onfocus={(event) => event.currentTarget.select()} />
  </label>
</details>

{#if enabled && item.media.video && profiles.length}
  <details class="playback-option" open={!!job || !!error || directProblem || item.playback === 'transcoding'}>
    <summary>Playback conversion</summary>
    <div class="conversion-controls">
      <label class="track">Output format <select bind:value={profile} disabled={busy}>
        {#each profiles as [id, label] (id)}<option value={id}>{label}</option>{/each}
      </select></label>
      {#if item.media.audio.length}
        <label class="track">Source sound track <select bind:value={audio} disabled={busy}>
          {#each item.media.audio as track, i (track.index)}<option value={track.index}>{trackLabel(track, i)}</option>{/each}
        </select></label>
      {/if}
      <div class="conversion-actions">
        <button class="small" disabled={busy} onclick={() => start()}>{job ? 'Restart with these settings' : 'Play with conversion'}</button>
        {#if job}<button class="small" disabled={busy} onclick={stop}>Stop conversion</button>{/if}
      </div>
      {#if job}
        <div class="conversion-actions">
          <label class="track">Jump to source time (seconds) <input type="number" min="0" step="0.001" bind:value={jump} /></label>
          <button class="small" disabled={busy || typeof jump !== 'number'} onclick={() => start(jump)}>Jump</button>
        </div>
        <p class="subtle">Source position: {clock(position)} · {job.encoder}
          {#if job.profile === 'webm'} · Use Jump to seek in WebM.{/if}
        </p>
        {#if job.note}<p class="subtle" role="status">{job.note}</p>{/if}
      {/if}
      {#if busy}<p class="subtle" role="status">Starting conversion…</p>{/if}
      {#if error || job?.error}<p class="subtle" role="alert">{error || job.error}</p>{/if}
    </div>
  </details>
{/if}
