<script>
  let { name } = $props();
  const paths = {
    back: 'm10 6-6 6 6 6M4 12h16',
    reply: 'm9 5-6 6 6 6M3 11h10a6 6 0 0 1 6 6v2',
    'reply-all': 'm8 6-5 5 5 5m5-10-5 5 5 5m-5-5h7a6 6 0 0 1 6 6v2',
    forward: 'm15 5 6 6-6 6m6-6H11a6 6 0 0 0-6 6v2',
    mail: 'M3 6h18v12H3zM3 7l9 6 9-6',
    headers: 'M5 3h10l4 4v14H5zM14 3v5h5M8 12h8m-8 4h8',
    edit: 'm14 6 4 4M4 20l5-1L20 8a2 2 0 0 0 0-3l-1-1a2 2 0 0 0-3 0L5 15z',
    trash: 'M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13m-8 4v5m4-5v5',
    restore: 'M4 5v6h6m-6 0a8 8 0 1 1 2 7',
    sync: 'M20 4v5h-5M4 20v-5h5M4.5 9a8 8 0 0 1 13.2-3l2.3 3M4 15l2.3 3A8 8 0 0 0 19.5 15',
    clip: 'M8 13l6-6a3 3 0 0 1 4 4l-8 8a5 5 0 0 1-7-7l9-9m-7 12 8-8',
    file: 'M5 3h9l5 5v13H5zM14 3v5h5M8 13h8m-8 4h6',
    preview: 'M2 12s4-6 10-6 10 6 10 6-4 6-10 6-10-6-10-6zM15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0',
    download: 'M12 3v12m-4-4 4 4 4-4M4 16v4h16v-4',
    density: 'M4 7h16M4 12h16M4 17h16',
    thread: 'M3 4h15v11H3zM3 5l7.5 5L18 5m3 3v11H7',
    'expand-all': 'm7 9 5-5 5 5m-10 6 5 5 5-5',
    'collapse-all': 'm7 4 5 5 5-5m-10 16 5-5 5 5',
    stacked: 'M3 4h18v16H3zM3 10h18',
    'side-by-side': 'M3 4h18v16H3zM10 4v16',
    storage: 'M4 7a8 3 0 1 0 16 0 8 3 0 1 0-16 0v10a8 3 0 0 0 16 0V7M4 12a8 3 0 0 0 16 0',
    check: 'm5 12 5 5 9-10',
    send: 'm3 4 18 8-18 8 3-8zM6 12h15',
    close: 'm6 6 12 12M18 6 6 18'
  };
</script>

<svg class="reader-icon" aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none"
  stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">
  <path d={paths[name]} />
</svg>

<style>
  .reader-icon { display: block; flex: none; }
</style>
