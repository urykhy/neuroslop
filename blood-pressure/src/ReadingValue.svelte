<script>
  import { readingFlag } from './model.js';
  let { value, display = value ?? '—', limits, t } = $props();
  const flag = $derived(readingFlag(value, limits));
</script>

<b class:high={flag === 'high'} class:low={flag === 'low'}>
  {display}{#if flag}<sup aria-hidden="true">{flag === 'high' ? '↑' : '↓'}</sup><span class="flag-description"> ({t(flag === 'high' ? 'Above your limit' : 'Below your limit')})</span>{/if}
</b>

<style>
  b { font: inherit; white-space: nowrap; }
  .high, .low { padding-inline: .14em; border-radius: .2em; box-decoration-break: clone; }
  .high { color: #932a24; background: #fbdad7; }
  .low { color: #204e92; background: #dceaff; }
  sup { margin-inline-start: .08em; font-size: .6em; line-height: 0; }
  .flag-description { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); white-space: nowrap; }
</style>
