<script>
  import { tick } from 'svelte';
  import { facetSuggestions, facetToken, titleParts } from './model.js';

  const id = $props.id();
  let { value = $bindable(''), facets, label, placeholder, required = false, readonly = false, expandable = false, hideFacets = false } = $props();
  let field = $state(), focused = $state(false), caret = $state(0), dismissed = $state(false), selected = $state(-1);
  const limit = 500;
  const maskTitle = $derived(hideFacets && (!focused || readonly));
  const displayTitle = $derived(maskTitle ? titleParts(value, { fallback: false }).text : value);
  const suggestions = $derived(focused && !readonly && !dismissed ? facetSuggestions(value, caret, facets) : null);
  const options = $derived(suggestions?.choices ?? []);

  function track(event, reset = false) {
    const next = event.currentTarget.selectionStart;
    if (reset || next !== caret) {
      caret = next;
      selected = -1;
      dismissed = false;
    }
  }

  function focus(event) {
    focused = true;
    track(event, true);
  }

  async function pick(facet) {
    if (!suggestions) return;
    const { start, end } = suggestions;
    const after = value.slice(end);
    const token = facetToken(facet);
    const insert = token + (/^\s/u.test(after) ? '' : ' ');
    const result = value.slice(0, start) + insert + after;
    if (result.length > limit) return;
    value = result;
    caret = start + insert.length;
    dismissed = true;
    await tick();
    field.focus();
    field.setSelectionRange(caret, caret);
  }

  function keydown(event) {
    if (!options.length || event.isComposing) return;
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      selected = selected < 0 ? (event.key === 'ArrowDown' ? 0 : options.length - 1) :
        (selected + (event.key === 'ArrowDown' ? 1 : -1) + options.length) % options.length;
    } else if (event.key === 'Enter' && options[selected]) {
      event.preventDefault();
      pick(options[selected]);
    } else if (event.key === 'Escape') {
      event.preventDefault();
      event.stopPropagation();
      dismissed = true;
    }
  }
</script>

<div class="title-autocomplete">
  {#if expandable}
    <textarea rows={focused ? 3 : 1} aria-label={label} aria-autocomplete="list"
      aria-controls={options.length ? `${id}-choices` : undefined} aria-activedescendant={options[selected] ? `${id}-option-${selected}` : undefined}
      {placeholder} {required} {readonly} maxlength={limit} autocomplete="off" bind:this={field} bind:value
      onfocus={focus} onblur={() => focused = false} oninput={event => track(event, true)} onselect={track} onclick={track} onkeyup={track} onkeydown={keydown}></textarea>
  {:else}
    <input role="combobox" aria-label={label} aria-autocomplete="list" aria-expanded={options.length > 0}
      aria-controls={options.length ? `${id}-choices` : undefined} aria-activedescendant={options[selected] ? `${id}-option-${selected}` : undefined}
      {placeholder} required={required && !maskTitle} {readonly} maxlength={limit} autocomplete="off" bind:this={field} bind:value={() => displayTitle, text => value = text}
      onfocus={focus} onblur={() => focused = false} oninput={event => track(event, true)} onselect={track} onclick={track} onkeyup={track} onkeydown={keydown} />
  {/if}
  {#if options.length}
    <div class="title-suggestions">
      <div class="title-suggestions-caption">{options[0].prefix === '+' ? 'Existing projects' : 'Existing tags · inserts into title'}</div>
      <ul role="listbox" id={`${id}-choices`} aria-label={options[0].prefix === '+' ? 'Existing projects' : 'Existing tags'}>
        {#each options as facet, index (facet.key)}
          <li role="option" id={`${id}-option-${index}`} aria-selected={selected === index}>
            <button type="button" tabindex="-1" onpointerdown={event => event.preventDefault()} onclick={() => pick(facet)}>{facet.prefix}{facet.name}</button>
          </li>
        {/each}
      </ul>
    </div>
  {/if}
</div>
