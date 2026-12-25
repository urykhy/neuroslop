<script>
  import { onDestroy } from 'svelte';

  let { items, save, children, position = () => {} } = $props();
  let list;
  let drag = $state(null);
  let frame;
  let announcement = $state('');
  const key = item => item.key ?? item.id;

  function move(from, to) {
    if (from === to || to < 0 || to >= items.length) return;
    const keys = items.map(key);
    keys.splice(to, 0, ...keys.splice(from, 1));
    announcement = `${items[from].name}, position ${to + 1} of ${items.length}`;
    save(keys);
    position();
  }

  function cancel() {
    cancelAnimationFrame(frame);
    drag = null;
    position();
  }
  onDestroy(cancel);

  function update() {
    const { from, centers, y, start } = drag;
    const delta = y + window.scrollY - start;
    const center = centers[from] + delta;
    drag.offset = Math.max(centers[0], Math.min(centers.at(-1), center)) - centers[from];
    let to = from;
    while (to > 0 && center < (centers[to] + centers[to - 1]) / 2) to--;
    while (to < centers.length - 1 && center > (centers[to] + centers[to + 1]) / 2) to++;
    drag.to = to;
    position();
  }

  function scroll() {
    if (!drag) return;
    const edge = 56;
    const speed = drag.y < edge ? drag.y - edge : Math.max(0, drag.y - innerHeight + edge);
    if (!speed) return;
    const before = window.scrollY;
    window.scrollBy(0, Math.sign(speed) * Math.min(14, Math.ceil(Math.abs(speed) / 4)));
    if (before === window.scrollY) return;
    update();
    frame = requestAnimationFrame(scroll);
  }

  function start(event, from) {
    if (drag || items.length < 2 || !event.isPrimary || event.button !== 0) return;
    event.currentTarget.setPointerCapture(event.pointerId);
    // Expanded Likes groups and wrapped channel names have different heights.
    const centers = Array.from(list.children, row => {
      const rect = row.querySelector('.grip').getBoundingClientRect();
      return rect.top + rect.height / 2;
    });
    const step = list.children[from].getBoundingClientRect().height + parseFloat(getComputedStyle(list).rowGap);
    drag = { pointer: event.pointerId, from, to: from, step, centers, y: event.clientY,
      start: event.clientY + window.scrollY, offset: 0, keys: items.map(key) };
  }

  function track(event) {
    if (event.pointerId !== drag?.pointer) return;
    drag.y = event.clientY;
    update();
    cancelAnimationFrame(frame);
    frame = requestAnimationFrame(scroll);
  }

  function finish(event) {
    if (event.pointerId !== drag?.pointer) return;
    const { from, to, keys } = drag;
    cancel();
    // A sync may have replaced the list while this pointer was down.
    if (keys.length === items.length && items.every((item, i) => key(item) === keys[i])) move(from, to);
  }

  function offset(i) {
    if (!drag) return 0;
    if (i === drag.from) return drag.offset;
    if (i > drag.from && i <= drag.to) return -drag.step;
    if (i < drag.from && i >= drag.to) return drag.step;
    return 0;
  }

  function keyboard(event, i) {
    if (event.key === 'Escape') cancel();
    if (drag || !['ArrowUp', 'ArrowDown'].includes(event.key)) return;
    event.preventDefault();
    move(i, i + (event.key === 'ArrowUp' ? -1 : 1));
  }
</script>

<ul bind:this={list}>
  {#each items as item, i (key(item))}
    {#snippet grip()}
      <button class="grip" disabled={items.length < 2} aria-label={`Reorder ${item.name}`} aria-keyshortcuts="ArrowUp ArrowDown"
        onpointerdown={e => start(e, i)} onpointermove={track} onpointerup={finish}
        onlostpointercapture={e => { if (drag?.pointer === e.pointerId) cancel(); }}
        onpointercancel={cancel} onkeydown={e => keyboard(e, i)}>
        <svg width="22" height="24" viewBox="0 0 22 24" fill="currentColor" aria-hidden="true">
          {#each [5, 12, 19] as y}<circle cx="7" cy={y} r="2"/><circle cx="15" cy={y} r="2"/>{/each}
        </svg>
      </button>
    {/snippet}
    <li class={{ dragging: drag?.from === i }} style:transform={drag ? `translateY(${offset(i)}px)` : undefined}>
      {@render children(item, grip)}
    </li>
  {/each}
</ul>
<span aria-live="polite">{announcement}</span>

<style>
  ul{list-style:none;padding:0;margin:10px 0;display:grid;grid-template-columns:minmax(0,1fr);gap:8px;overflow-anchor:none}
  li{position:relative;min-width:0}
  .grip{display:grid;place-items:center;touch-action:none;user-select:none;cursor:grab;color:inherit;background:transparent;border:none;padding:0;width:var(--touch-target);height:var(--touch-target);flex:none}
  .grip:disabled{opacity:.35;touch-action:auto;cursor:default}
  .grip:focus-visible{outline:2px solid currentColor}
  .dragging{z-index:1;background:#eef5eb;border-radius:12px;outline:2px solid #789375;box-shadow:0 4px 12px #203b2626}
  .dragging :global(.grip){cursor:grabbing}
  span{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}
</style>
