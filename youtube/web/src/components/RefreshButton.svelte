<script>
  let { label, busy, refresh } = $props();
</script>

<button class="quiet" aria-label={label} title={label} aria-busy={busy} disabled={busy} onclick={() => refresh()}>
  <svg width="20" height="20" viewBox="0 0 24 24" stroke="currentColor" stroke-width="2" fill="none" aria-hidden="true">
    <path d="M20 5v6h-6M20 11a8 8 0 1 0-2 6" />
  </svg>
</button>

<style>
  button { display: grid; place-items: center; width: var(--touch-target); background: transparent; flex: none; }
  @media (prefers-reduced-motion: no-preference) {
    button:disabled svg { animation: spin 1s linear infinite; }
    @keyframes spin { to { transform: rotate(360deg); } }
  }
</style>
