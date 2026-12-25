<script>
  import { onMount } from 'svelte';

  let { title, busy = false, oncancel, children, actions } = $props();
  let dialog;
  let backdropPress = false;

  onMount(() => {
    const element = dialog;
    function outside(e) {
      const rect = element.getBoundingClientRect();
      return e.target === element && (e.clientX < rect.left || e.clientX >= rect.right ||
        e.clientY < rect.top || e.clientY >= rect.bottom);
    }
    function down(e) { backdropPress = e.isPrimary && outside(e); }
    function up(e) {
      if (backdropPress && e.isPrimary && outside(e) && !busy) oncancel();
      backdropPress = false;
    }
    function reset() { backdropPress = false; }
    function back() { if (!busy) oncancel(); }
    element.addEventListener('pointerdown', down);
    element.addEventListener('pointerup', up);
    element.addEventListener('pointercancel', reset);
    window.addEventListener('daytube:back', back);
    element.showModal();
    element.querySelector('[data-dialog-focus]')?.focus();
    return () => {
      element.removeEventListener('pointerdown', down);
      element.removeEventListener('pointerup', up);
      element.removeEventListener('pointercancel', reset);
      window.removeEventListener('daytube:back', back);
      element.close();
    };
  });
</script>

<dialog bind:this={dialog} aria-label={title} aria-busy={busy} oncancel={e => { e.preventDefault(); if (!busy) oncancel(); }}>
  <h2>{title}</h2>
  <section class="body">{@render children()}</section>
  <footer>{@render actions()}</footer>
</dialog>

<style>
  dialog{box-sizing:border-box;width:min(440px,calc(100% - 24px));max-height:calc(100dvh - 24px);overflow:hidden;
    padding:0;border:1px solid #dfe4da;border-radius:15px;background:#fff;color:#252c23;
    box-shadow:0 12px 40px #18231830}
  dialog[open]{display:flex;flex-direction:column}
  dialog::backdrop{background:#20281fb0}
  h2{margin:0;padding:16px 16px 10px;font-size:19px}
  .body{min-height:0;overflow:auto;overscroll-behavior:contain;padding:0 16px 12px}
  footer{flex:none;padding:10px 16px 14px;border-top:1px solid var(--border);display:flex;justify-content:flex-end;flex-wrap:wrap;gap:8px}
</style>
