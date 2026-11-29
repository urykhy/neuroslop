<script>
  import ReaderIcon from './ReaderIcon.svelte';
  import { onMount } from 'svelte';

  let { title, variant, close, busy = false, children } = $props();
  let panel;
  let left = $state(null);
  let top = $state(null);
  let width = $state(null);
  let height = $state(null);
  let gesture;
  const edge = 12;

  export function focus() {
    panel?.querySelector('input')?.focus({ preventScroll: true });
  }

  onMount(focus);

  function clamp(number, min, max) {
    return Math.max(min, Math.min(max, number));
  }

  function move(rect, dx, dy) {
    left = clamp(rect.left + dx, edge, innerWidth - edge - rect.width);
    top = clamp(rect.top + dy, edge, innerHeight - edge - rect.height);
  }

  function resizeHorizontal(rect, dx) {
    const available = innerWidth - 2 * edge;
    width = clamp(rect.width + dx, Math.min(320, available), available);
    left = clamp(rect.left, edge, innerWidth - edge - width);
  }

  function resizeVertical(rect, dy) {
    const available = innerHeight - 2 * edge;
    height = clamp(rect.height + dy, Math.min(variant === 'search' ? 220 : 320, available), available);
    top = clamp(rect.top, edge, innerHeight - edge - height);
  }

  function start(event, action) {
    if (event.button !== 0 || gesture) return;
    gesture = { action, pointer: event.pointerId, x: event.clientX, y: event.clientY,
      rect: panel.getBoundingClientRect() };
    event.currentTarget.setPointerCapture(event.pointerId);
  }

  function update(event) {
    if (gesture?.pointer !== event.pointerId) return;
    const dx = event.clientX - gesture.x;
    const dy = event.clientY - gesture.y;
    if (gesture.action === 'resize') {
      resizeHorizontal(gesture.rect, dx);
      resizeVertical(gesture.rect, dy);
    } else move(gesture.rect, dx, dy);
  }

  function end(event) {
    if (gesture?.pointer === event.pointerId) gesture = null;
  }

  function moveKey(event) {
    const directions = { ArrowLeft: [-24, 0], ArrowRight: [24, 0], ArrowUp: [0, -24], ArrowDown: [0, 24] };
    if (!Object.hasOwn(directions, event.key)) return;
    event.preventDefault();
    move(panel.getBoundingClientRect(), ...directions[event.key]);
  }

  function resizeKey(event) {
    const horizontal = event.key === 'ArrowLeft' || event.key === 'ArrowRight';
    const vertical = event.key === 'ArrowUp' || event.key === 'ArrowDown';
    if (!horizontal && !vertical) return;
    event.preventDefault();
    const resize = horizontal ? resizeHorizontal : resizeVertical;
    resize(panel.getBoundingClientRect(), event.key === 'ArrowRight' || event.key === 'ArrowDown' ? 32 : -32);
  }

  function fitViewport() {
    // Re-anchor against the viewport so the window is still reachable after a shrink.
    left = null;
    top = null;
    gesture = null;
  }
</script>

<svelte:window onresize={fitViewport} />

<div class={`modal floating-window ${variant}-window editor-dialog`} role="dialog" aria-label={title} bind:this={panel}
  style:left={left === null ? undefined : `${left}px`}
  style:top={top === null ? undefined : `${top}px`}
  style:right={left === null ? undefined : 'auto'}
  style:bottom={top === null ? undefined : 'auto'}
  style:width={width === null ? undefined : `${width}px`}
  style:height={height === null ? undefined : `${height}px`}
  style:--floating-max-width={left === null ? undefined : `calc(100vw - ${left + edge}px)`}
  style:--floating-max-height={top === null ? undefined : `calc(100vh - ${top + edge}px)`}>
  <button class="resize-grip" type="button" aria-label={`Resize ${title} window`} title="Drag or use the arrow keys to resize"
    onpointerdown={(event) => start(event, 'resize')} onpointermove={update} onpointerup={end}
    onpointercancel={end} onlostpointercapture={end} onkeydown={resizeKey}>
    <svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true">
      <path d="M14 3v11H3Z" fill="currentColor" />
    </svg>
  </button>
  <header>
    <h2><button class="move-handle" type="button" aria-label={`Move ${title} window`} title="Drag or use arrow keys to move"
      onpointerdown={(event) => start(event, 'move')} onpointermove={update} onpointerup={end}
      onpointercancel={end} onlostpointercapture={end} onkeydown={moveKey}>{title}</button></h2>
    <button class="reader-button" type="button" disabled={busy} onclick={close}><ReaderIcon name="close" />Close</button>
  </header>
  <div class="floating-content">{@render children()}</div>
</div>

<style>
  .floating-window.modal {
    --initial-right: clamp(16px, calc((100vw - 540px) / 2), 72px);
    --initial-bottom: clamp(16px, 8vh, 64px);
    position: fixed;
    right: var(--initial-right);
    bottom: var(--initial-bottom);
    z-index: 3;
    width: 530px;
    max-width: var(--floating-max-width, calc(100vw - var(--initial-right) - 12px));
    max-height: var(--floating-max-height, calc(100vh - var(--initial-bottom) - 12px));
    padding-right: 20px;
    padding-bottom: 20px;
    border: 1px solid var(--border);
    display: flex;
    flex-direction: column;
    overflow: hidden;
  }
  .floating-window:focus-within { z-index: 4; }
  .floating-window.search-window { top: var(--initial-bottom); bottom: auto; width: 460px; }
  header { flex: none; }
  .floating-content { display: flex; flex: 1; min-height: 0; overflow: auto; padding: 0 3px 3px; }
  .floating-content :global(form) { display: flex; flex-direction: column; flex: 1; min-width: 0; }
  .floating-content :global(form > :not(.editor-grow)) { flex: none; }
  .floating-content :global(.editor-grow) { display: flex; flex-direction: column; flex: auto; min-height: 6rem; }
  .floating-content :global(.editor-grow textarea) { flex: auto; min-height: 4rem; resize: none; }
  header h2 { flex: 1; }
  .move-handle {
    width: 100%;
    padding: 4px 0;
    border: 0;
    background: none;
    color: inherit;
    font: inherit;
    text-align: left;
    cursor: move;
    touch-action: none;
    user-select: none;
  }
  .resize-grip {
    position: absolute;
    z-index: 1;
    right: 0;
    bottom: 0;
    width: 24px;
    height: 24px;
    display: grid;
    place-items: center;
    padding: 0;
    border: 0;
    border-radius: 5px;
    background: transparent;
    color: var(--muted);
    cursor: nwse-resize;
    touch-action: none;
  }
  .resize-grip:hover, .resize-grip:focus-visible { background: var(--accent-tint); color: var(--accent-hover); }
  .resize-grip:focus-visible { outline-offset: -2px; }
  .compose-window :global(.compose-to-row) { display: flex; align-items: flex-end; gap: 8px; }
  .compose-window :global(.compose-to-row label) { flex: 1; min-width: 0; }
  .compose-window :global(.compose-address-tools) {
    display: inline-flex;
    flex: none;
    gap: 2px;
    padding: 2px;
    border: 1px solid var(--border);
    border-radius: 999px;
    background: var(--mist);
  }
  .compose-window :global(.compose-address-tools button) {
    min-width: 36px;
    padding: 4px 8px;
    border-radius: 999px;
    color: var(--muted);
    font-size: 12px;
    font-weight: 650;
  }
  .compose-window :global(.compose-address-tools button:hover) { background: var(--accent-tint); color: var(--ink); }
  .compose-window :global(.compose-address-tools button[aria-expanded='true']) { background: var(--accent); color: var(--surface); }
</style>
