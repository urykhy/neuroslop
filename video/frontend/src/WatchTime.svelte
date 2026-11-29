<script>
  import { watchedExact, watchedLabel } from './api.js';
  let { timestamp, now } = $props();
</script>

<details class="watch-time">
  <summary title={watchedExact(timestamp)}><time datetime={timestamp}>{watchedLabel(timestamp, now)}</time></summary>
  <span>{watchedExact(timestamp)}</span>
</details>
