<script>
  import { qualityOptions, streamModeOptions } from '../playbackOptions.js';

  let { quality, streamMode, dubbed, autoplay, skipShorts, openDialog, pref, setSkipShorts } = $props();
</script>

<section class="settings">
  <h2>Playback</h2>
  <button aria-haspopup="dialog" onclick={e => openDialog('quality', e.currentTarget, quality)}>
    Preferred quality: <strong class="trigger-value">{qualityOptions.find(([value]) => value === quality)?.[1]}</strong>
  </button>
  <p>In Auto stream mode, the player can pick a lower resolution when the preferred one is unavailable.</p>
  <button aria-haspopup="dialog" onclick={e => openDialog('streamMode', e.currentTarget, streamMode)}>
    Stream mode: <strong class="trigger-value">{streamModeOptions.find(([value]) => value === streamMode)?.[1]}</strong>
  </button>
  <p>Auto uses the usual playback settings. The other modes start newly opened videos at 0:00 and require the selected resolution when set. Both video delivery tests use separate, direct audio.</p>
  <label class="check"><input type="checkbox" checked={dubbed} onchange={e => pref('dubbed', e.currentTarget.checked)} /> Prefer dubbed audio when available</label>
  <label class="check"><input type="checkbox" checked={autoplay} onchange={e => pref('autoplay', e.currentTarget.checked)} /> Autoplay next video</label>
  <label class="check"><input type="checkbox" checked={skipShorts} onchange={e => setSkipShorts(e.currentTarget.checked)} /> Skip Shorts</label>
  <p>Hide detected Shorts in Search, Latest, and Up next, including autoplay. You can still open them from a link or Likes.</p>
</section>
