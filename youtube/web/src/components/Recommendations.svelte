<script>
  import { duration, publishedLabel } from '../videoFormat.js';
  import { mixedGroups } from '../recommendations.js';
  import RefreshButton from './RefreshButton.svelte';

  let { suggestions, current, next, loading, failed, onplay, copyButton, ignoreButton,
    subscriptions, loadingSubscriptions, refresh, refreshFailed, signedOut } = $props();
  const groups = $derived(mixedGroups(current, suggestions.groups, subscriptions));
</script>

<section class="up-next" aria-label="Up next">
  <div class="heading">
    <h2>Up next</h2>
    <RefreshButton label="Refresh Up next" busy={loading || loadingSubscriptions} {refresh} />
  </div>
  {#if refreshFailed}<p class="status" role="status">Couldn’t refresh all suggestions. Try again.</p>{/if}
  {#if signedOut}<p class="status">Showing public recommendations. Check your YouTube session.</p>{/if}
  {#if groups.same.length}{@render group('This channel', groups.same)}{/if}
  {#if groups.others.length}{@render group('Other channels', groups.others)}{/if}
  {#if !groups.same.length && !groups.others.length}
    <p class="status" role="status">{loading ? 'Loading recommendations…'
      : failed ? 'Couldn’t load YouTube recommendations.'
      : suggestions.counts.parsed ? 'No recommendations match your filters.' : 'No YouTube recommendations available for this video.'}</p>
  {/if}
</section>

{#snippet group(label, videos)}
  <h3>{label}</h3>
  <ul class="recommendation-list">
    {#each videos as video (video.id)}
      <li>
        <button class="suggestion-play" aria-label={'Play ' + video.title} onclick={() => onplay(video)}>
          <img src={video.image} alt="" loading="lazy" />
          <span>
            <small class="suggestion-source">{video.subscription ? 'Subscription' : next?.youtubeAutoplay && next.video.id === video.id ? 'YouTube’s next video' : 'Recommended by YouTube'}</small>
            <strong>{video.title}</strong>
            <small>{[video.channel, publishedLabel(video), duration(video.duration)].filter(Boolean).join(' · ')}</small>
          </span>
        </button>
        <div class="suggestion-actions">
          {@render copyButton(video)}
          {#if video.channelId}{@render ignoreButton(video)}{/if}
        </div>
      </li>
    {/each}
  </ul>
{/snippet}

<style>
  .up-next { background: var(--background); border-top: 1px solid var(--border); padding: 12px; }
  .heading { display: flex; align-items: center; justify-content: space-between; }
  h2 { margin: 0; }
  h3 { margin: 12px 0 4px; color: var(--accent); font-size: 14px; font-weight: 650; }
  .suggestion-source { font-size: 11px; color: var(--accent); margin: 0 0 3px; }
  .recommendation-list {
    margin: 0; padding: 0; list-style: none; display: grid; gap: 4px;
    grid-template-columns: repeat(auto-fit, minmax(min(100%, 340px), 1fr));
  }
  li { display: flex; align-items: center; gap: 6px; min-width: 0; }
  .suggestion-play {
    display: flex; align-items: center; text-align: left; gap: 8px; flex: 1; min-width: 0;
    padding: 5px; border-color: transparent; background: transparent;
  }
  .suggestion-actions { display: grid; }
  .suggestion-actions :global(.ignore) { background: transparent; padding-inline: 4px; }
  img { width: clamp(96px, 29%, 120px); flex: none; aspect-ratio: 16/9; object-fit: cover; border-radius: 4px; background: var(--accent-soft); }
  span { min-width: 0; }
  strong { display: block; overflow-wrap: anywhere; }
</style>
