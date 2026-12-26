<script>
  import { onMount } from 'svelte';
  let { bridge, screen, server } = $props();
  let address = $state('');
  let invalid = $state(false);
  let busy = $state(false);
  let field = $state();

  // Each navigation mounts a fresh page with the last committed origin.
  onMount(() => {
    address = server;
    bridge.onmessage = () => {
      busy = false;
      invalid = true;
      field?.focus();
    };
  });

  function send(command) {
    if (busy) return;
    busy = true;
    bridge.postMessage(command);
  }
</script>

{#if screen === 'bar'}
  <header>
    <span dir="ltr">{server}</span>
    <button disabled={busy} onclick={() => send('edit')}>Server</button>
  </header>
{:else}
  <main>
    <small>Local Video Library</small>
    {#if screen === 'error'}
      <h1>Can’t reach the library</h1>
      <p>Check that the server is running and your phone is on the same network.</p>
      <section>
        <strong dir="ltr">{server}</strong>
        <footer>
          <button disabled={busy} onclick={() => send('edit')}>Change server</button>
          <button class="primary" disabled={busy} onclick={() => send('retry')}>Retry connection</button>
        </footer>
      </section>
    {:else}
      <h1>{server ? 'Change server' : 'Connect to your library'}</h1>
      <p>Enter the address of a library server you trust on your Wi-Fi network.</p>
      <form onsubmit={event => { event.preventDefault(); send('connect:' + address); }}>
        <label for="address">Server address</label>
        <input id="address" bind:this={field} bind:value={address} inputmode="url" enterkeyhint="go"
          placeholder="http://192.168.1.50:8080" autocapitalize="none" spellcheck="false"
          aria-invalid={invalid} aria-describedby="hint" oninput={() => invalid = false} />
        <div id="hint" role="alert">{invalid ? 'Use http:// or https:// with a host and optional port, without a path.' : ''}</div>
        <footer>
          {#if server}<button type="button" disabled={busy} onclick={() => send('cancel')}>Cancel</button>{/if}
          <button class="primary" disabled={busy}>Connect</button>
        </footer>
      </form>
    {/if}
  </main>
{/if}

<style>
  header, footer { display: flex; gap: 8px; align-items: center; }
  header { padding: 2px 12px; border-bottom: 1px solid var(--line); }
  header span { flex: 1; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; color: var(--muted); }
  main { max-width: 500px; margin: auto; padding: clamp(20px, 9vh, 80px) 18px 24px; }
  small { font-weight: 700; text-transform: uppercase; letter-spacing: .12em; color: var(--accent); }
  h1 { font: 500 clamp(36px, 10vw, 52px)/1.05 Georgia, serif; letter-spacing: -.04em; margin: 14px 0; }
  p { color: var(--muted); line-height: 1.5; margin: 0 0 24px; }
  form, section { padding: 18px; border-radius: 12px; border: 1px solid var(--line); background: var(--paper); overflow-wrap: anywhere; }
  label { font-weight: 600; }
  input { display: block; width: 100%; margin-top: 8px; font-size: 16px; padding: 12px; border: 1px solid #97ada8; border-radius: 7px; color: inherit; }
  #hint:not(:empty) { margin-top: 8px; color: #962e22; }
  footer { margin-top: 18px; justify-content: flex-end; flex-wrap: wrap; }
  button { min-height: 48px; padding: 0 14px; background: var(--soft); color: var(--hover); border: none; border-radius: 8px; font-weight: 600; }
  button.primary { color: white; background: var(--accent); }
  header button { background: transparent; }
</style>
