<script>
  import ReaderIcon from './ReaderIcon.svelte';
  import { onMount } from 'svelte';

  let { title, close, busy = false, children } = $props();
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
    height = clamp(rect.height + dy, Math.min(320, available), available);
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
    if (gesture.action === 'horizontal') resizeHorizontal(gesture.rect, dx);
    else if (gesture.action === 'vertical') resizeVertical(gesture.rect, dy);
    else move(gesture.rect, dx, dy);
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

  function resizeKey(event, axis) {
    const vertical = axis === 'vertical';
    const grow = vertical ? 'ArrowDown' : 'ArrowRight';
    const shrink = vertical ? 'ArrowUp' : 'ArrowLeft';
    if (event.key !== grow && event.key !== shrink) return;
    event.preventDefault();
    const resize = vertical ? resizeVertical : resizeHorizontal;
    resize(panel.getBoundingClientRect(), event.key === grow ? 32 : -32);
  }

  function fitViewport() {
    // Re-anchor against the viewport so the window is still reachable after a shrink.
    left = null;
    top = null;
    gesture = null;
  }
</script>

<svelte:window onresize={fitViewport} />

<div class="modal compose-window editor-dialog" role="dialog" aria-label={title} bind:this={panel}
  style:left={left === null ? undefined : `${left}px`}
  style:top={top === null ? undefined : `${top}px`}
  style:right={left === null ? undefined : 'auto'}
  style:bottom={top === null ? undefined : 'auto'}
  style:width={width === null ? undefined : `${width}px`}
  style:height={height === null ? undefined : `${height}px`}
  style:--compose-max-width={left === null ? undefined : `calc(100vw - ${left + edge}px)`}
  style:--compose-max-height={top === null ? undefined : `calc(100vh - ${top + edge}px)`}>
  <button class="resize-handle resize-horizontal" type="button" aria-label="Resize compose horizontally" title="Drag or use Left and Right to resize"
    onpointerdown={(event) => start(event, 'horizontal')} onpointermove={update} onpointerup={end}
    onpointercancel={end} onlostpointercapture={end} onkeydown={(event) => resizeKey(event, 'horizontal')}></button>
  <button class="resize-handle resize-vertical" type="button" aria-label="Resize compose vertically" title="Drag or use Up and Down to resize"
    onpointerdown={(event) => start(event, 'vertical')} onpointermove={update} onpointerup={end}
    onpointercancel={end} onlostpointercapture={end} onkeydown={(event) => resizeKey(event, 'vertical')}></button>
  <header>
    <h2><button class="move-handle" type="button" aria-label={`Move ${title} window`} title="Drag or use arrow keys to move"
      onpointerdown={(event) => start(event, 'move')} onpointermove={update} onpointerup={end}
      onpointercancel={end} onlostpointercapture={end} onkeydown={moveKey}>{title}</button></h2>
    <button class="reader-button" type="button" disabled={busy} onclick={close}><ReaderIcon name="close" />Close</button>
  </header>
  <div class="compose-content">{@render children()}</div>
</div>

<style>
  .compose-window.modal {
    --initial-right: clamp(16px, calc((100vw - 540px) / 2), 72px);
    --initial-bottom: clamp(16px, 8vh, 64px);
    position: fixed;
    right: var(--initial-right);
    bottom: var(--initial-bottom);
    z-index: 3;
    width: 530px;
    max-width: var(--compose-max-width, calc(100vw - var(--initial-right) - 12px));
    max-height: var(--compose-max-height, calc(100vh - var(--initial-bottom) - 12px));
    padding-right: 20px;
    padding-bottom: 20px;
    border: 1px solid var(--border);
    display: flex;
    flex-direction: column;
    overflow: hidden;
  }
  header { flex: none; }
  .compose-content { display: flex; flex: 1; min-height: 0; overflow: auto; padding: 0 3px 3px; }
  .compose-content :global(form) { display: flex; flex-direction: column; flex: 1; min-width: 0; }
  .compose-content :global(form > :not(.compose-message-field)) { flex: none; }
  .compose-content :global(.compose-message-field) { display: flex; flex-direction: column; flex: auto; min-height: 6rem; }
  .compose-content :global(.compose-message-field textarea) { flex: auto; min-height: 4rem; resize: none; }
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
  .resize-handle {
    position: absolute;
    z-index: 1;
    padding: 0;
    border: 0;
    border-radius: 3px;
    background: var(--mist);
    touch-action: none;
  }
  .resize-horizontal { inset: 10px 0 10px auto; width: 9px; cursor: col-resize; }
  .resize-vertical { inset: auto 10px 0; height: 9px; cursor: row-resize; }
  .resize-handle:hover, .resize-handle:focus-visible { background: var(--accent-tint); }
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
