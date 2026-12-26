<script>
  import { tick } from 'svelte';
  import { CalendarDays, Check, ChevronDown, X } from 'lucide-svelte';
  import Calendar from './Calendar.svelte';
  import { formatDay } from './model.js';

  const id = $props.id();
  let { label, heading = label, value, options = [], placeholder = 'Choose a list', displayValue, color, disabled = false, compact = false, today, onchange } = $props();
  let dialog = $state(), open = $state(false), monthCursor = $state('');
  let backdropPointer;

  function backdrop(event) {
    const box = dialog.getBoundingClientRect();
    const outside = event.target === dialog && (event.clientX < box.left || event.clientX >= box.right ||
      event.clientY < box.top || event.clientY >= box.bottom);
    if (event.type === 'pointerdown') {
      backdropPointer = outside && event.button === 0 ? event.pointerId : undefined;
    } else if (event.pointerId === backdropPointer) {
      backdropPointer = undefined;
      if (event.type === 'pointerup' && outside) dialog.close();
    }
  }
  const selectedOption = $derived(options.find(o => o.value === value));
  const captionColor = $derived(color ?? selectedOption?.color);
  const caption = $derived(displayValue ?? (today ? (value ? formatDay(value) : 'No due date') : (selectedOption?.label ?? placeholder)));

  async function show() {
    if (open || disabled) return;
    monthCursor = today ? value || today : '';
    open = true;
    await tick();
    dialog.showModal();
  }

  function choose(choice) {
    dialog.close();
    if (value !== choice) onchange(choice);
  }
</script>

<button type="button" class="picker-trigger" class:compact {disabled} aria-label={label}
  aria-describedby={`${id}-value`} aria-haspopup="dialog" aria-expanded={open} onclick={show}>
  {#if captionColor}<i class="list-dot" style:--dot={captionColor} aria-hidden="true"></i>{/if}
  <span id={`${id}-value`} class="picker-value">{caption}</span>
  {#if !disabled}{#if today}<CalendarDays size={15} />{:else}<ChevronDown size={14} />{/if}{/if}
</button>

<dialog class="picker-dialog" bind:this={dialog} aria-labelledby={`${id}-title`} onclose={() => { open = false; backdropPointer = undefined; }}
  onpointerdown={backdrop} onpointerup={backdrop} onpointercancel={backdrop}>
  {#if open}
    <div class="editor">
      <div class="editor-header">
        <h2 id={`${id}-title`}>{heading}</h2>
        <button type="button" class="icon" aria-label="Close picker" onclick={() => dialog.close()}><X size={20} /></button>
      </div>
      <div class="editor-body">
        {#if today}
          <Calendar selected={value} {today} tasks={[]} {monthCursor} onselect={choose} onmonthchange={day => monthCursor = day} />
        {:else}
          <ul class="picker-options">
            {#each options as option (option.value)}
              <li><button type="button" class="picker-option" aria-pressed={option.value === value} onclick={() => choose(option.value)}>
                {#if option.color}
                  <span class="picker-list-label"><i class="list-dot" style:--dot={option.color} aria-hidden="true"></i>{option.label}</span>
                {:else}<span>{option.label}</span>{/if}
                {#if option.value === value}<Check size={17} aria-hidden="true" />{/if}
              </button></li>
            {/each}
          </ul>
        {/if}
      </div>
      {#if today && value}<div class="editor-actions"><button type="button" class="secondary" onclick={() => choose('')}>Clear due date</button></div>{/if}
    </div>
  {/if}
</dialog>
