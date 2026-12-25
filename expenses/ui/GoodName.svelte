<script>
  import { goodHints } from './model.js';

  let { name = $bindable(), goods, shop, label, heading, category, choose } = $props();
  const id = $props.id();
  let open = $state(false), active = $state(-1);
  let hints = $derived(open ? goodHints(goods, name, shop) : []);

  function show() { open = true; active = -1; }
  function select(good) {
    open = false;
    if (good) choose(good);
  }
  function keys(event) {
    if (event.isComposing) return;
    const arrow = event.key === 'ArrowDown' || event.key === 'ArrowUp';
    if (arrow && !open) show();
    if (!hints.length) return;
    if (event.key === 'Escape') {
      event.stopPropagation(); // Leave the receipt editor open.
      open = false;
    } else if (event.key === 'Enter') {
      select(hints[active]);
    } else if (arrow) {
      if (event.key === 'ArrowDown') active = (active + 1) % hints.length;
      else active = active <= 0 ? hints.length - 1 : active - 1;
    } else return;
    event.preventDefault();
  }
</script>

<div class="good-name">
  <label><span class="item-number">{label}</span>
    <input bind:value={name} required maxlength="250" autocomplete="off" role="combobox"
      aria-autocomplete="list" aria-expanded={!!hints.length} aria-controls={id}
      aria-activedescendant={hints[active] ? `${id}-${active}` : undefined}
      onfocus={show} oninput={show} onblur={() => open = false} onkeydowncapture={keys}/>
  </label>
  {#if hints.length}
    <div class="hints" role="listbox" {id} aria-label={heading}>
      <small>{heading}</small>
      {#each hints as good, i}
        <button type="button" role="option" tabindex="-1" id={`${id}-${i}`} aria-selected={active === i}
          onmousedown={(e) => e.preventDefault()} onclick={() => select(good)}>
          <span>{good.name}</span><small>{category(good.category)}</small>
        </button>
      {/each}
    </div>
  {/if}
</div>

<style>
  .good-name { flex:1; min-width:0; position:relative }
  .hints { position:absolute; inset:calc(100% + 4px) 0 auto; z-index:3; background:var(--paper);
    border:1px solid var(--border); border-radius:9px; box-shadow:0 4px 14px #242b241a; padding:4px }
  small { color:var(--muted); font-size:11px }
  .hints > small { display:block; padding:4px 8px }
  button { display:flex; justify-content:space-between; align-items:center; gap:8px; width:100%; min-height:40px;
    padding:6px 8px; border-radius:6px; background:transparent; font-size:13px; text-align:left; overflow-wrap:anywhere }
  button:hover, button[aria-selected=true] { background:var(--light) }
</style>
