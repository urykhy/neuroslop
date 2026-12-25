<script>
  import { duration, publishedLabel } from '../videoFormat.js';

  let { video, attached, disabled, isNew, onplay, liked, following, toggleLike, toggleFollow,
    copyButton, ignoreButton } = $props();
  const length = $derived(duration(video.duration));
</script>

<div class="video-row">
  <button class="video" {disabled} aria-expanded={attached} onclick={onplay}>
    <span class="thumb">
      <img src={video.image} alt="" loading="lazy" />
      {#if length}<span>{length}</span>{/if}
    </span>
    <span class="info">
      <strong>{video.title}</strong>
      <small>{[video.channel, publishedLabel(video)].filter(Boolean).join(' · ')}
        {#if video.subscription}<span class="tag">Subscription</span>{/if}
        {#if isNew}<span class="tag">New</span>{/if}
      </small>
    </span>
  </button>
  <div class="video-actions">
    {@render copyButton(video)}
    <button class="quiet" aria-label={`${liked ? 'Unlike' : 'Like'} ${video.title}`}
      onclick={() => toggleLike(video)}>{liked ? 'Unlike' : 'Like'}</button>
    {#if video.channelId && toggleFollow}
      <button class="quiet follow" aria-label={`${following ? 'Unfollow' : 'Follow'} ${video.channel}`}
        onclick={() => toggleFollow(video)}>{following ? 'Following' : 'Follow'}</button>
    {/if}
    {#if video.channelId}{@render ignoreButton?.(video)}{/if}
  </div>
</div>

<style>
  .video-row { display: flex; align-items: center; gap: 6px; padding: 8px; min-width: 0; }
  .video-actions { display: flex; gap: 2px; align-items: center; flex-wrap: wrap; justify-content: flex-end; }
  .video { display: flex; align-items: center; gap: 12px; text-align: left; border: 0; min-width: 0; flex: 1; padding: 2px; }
  .thumb {
    width: clamp(120px, 38%, 224px); aspect-ratio: 16/9; position: relative; flex: none;
    border-radius: 6px; background: var(--surface-muted); overflow: hidden;
  }
  .thumb img { width: 100%; height: 100%; object-fit: cover; display: block; }
  .thumb span {
    position: absolute; right: 3px; bottom: 3px; background: #222d21; color: white;
    font-size: 10px; padding: 1px 3px; border-radius: 3px;
  }
  strong { display: block; overflow-wrap: anywhere; }
  small .tag { margin-left: 4px; }
  @media (max-width: 600px) {
    .video-row { flex-wrap: wrap; }
    .video { flex-basis: 100%; }
    .video-actions { margin-left: auto; }
  }
</style>
