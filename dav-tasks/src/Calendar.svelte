<script>
  import { ChevronLeft, ChevronRight } from 'lucide-svelte';
  import { dayKey, monthGrid } from './model.js';

  let { selected, today, tasks, onselect, monthCursor, onmonthchange } = $props();
  let anchor = $derived(monthCursor || selected || today);
  let month = $derived(anchor.slice(0, 7));
  let days = $derived(monthGrid(month));
  const monthFormat = new Intl.DateTimeFormat(undefined, { month: 'long', year: 'numeric' });
  const dayFormat = new Intl.DateTimeFormat(undefined, { dateStyle: 'full' });
  const weekdayFormat = new Intl.DateTimeFormat(undefined, { weekday: 'short' });
  const counts = $derived.by(() => {
    const counts = new Map();
    for (const task of tasks) {
      if (!task.due) continue;
      const tally = counts.get(task.due) ?? { open: 0, done: 0 };
      if (task.completed) tally.done++; else tally.open++;
      counts.set(task.due, tally);
    }
    return counts;
  });

  function move(delta) {
    const [year, month, day] = anchor.split('-').map(Number);
    const last = new Date(year, month + delta, 0, 12).getDate();
    (onmonthchange || onselect)(dayKey(new Date(year, month - 1 + delta, Math.min(day, last), 12)));
  }
</script>

<section class="calendar" aria-label="Due-date calendar">
  <div class="calendar-head">
    <h2>{monthFormat.format(new Date(`${month}-01T12:00:00`))}</h2>
    <div class="calendar-controls">
      <button type="button" class="secondary" onclick={() => onselect(today)}>Today</button>
      <button type="button" class="icon" aria-label="Previous month" onclick={() => move(-1)}><ChevronLeft size={18} /></button>
      <button type="button" class="icon" aria-label="Next month" onclick={() => move(1)}><ChevronRight size={18} /></button>
    </div>
  </div>
  <div class="calendar-grid">
    {#each days.slice(0, 7) as day (day.key)}
      <span class="weekday">{weekdayFormat.format(day.date)}</span>
    {/each}
    {#each days as day (day.key)}
      {@const tally = counts.get(day.key)}
      <button type="button" class="calendar-day" class:outside={day.outside} aria-pressed={day.key === selected} aria-current={day.key === today ? 'date' : undefined} data-date={day.key}
        aria-label={`${dayFormat.format(day.date)}${tally ? `, ${tally.open} open, ${tally.done} completed` : ''}`}
        onclick={() => onselect(day.key)}>
        <span>{day.day}</span>{#if tally}<small class:done-only={!tally.open}>{tally.open + tally.done}</small>{/if}
      </button>
    {/each}
  </div>
</section>
