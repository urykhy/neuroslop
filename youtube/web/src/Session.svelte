<script>
  let error = $state('');
  const native = window.DaytubeSession;
  if (native) native.onmessage = ({ data }) => { error = data; };

  function send(command) {
    error = '';
    native?.postMessage(command);
  }
</script>

<main>
  <h1>YouTube session</h1>
  <div class="actions">
    <button onclick={() => send('close')}>Cancel</button>
    <button class="primary" onclick={() => send('use')}>Use this session</button>
  </div>
  {#if error}<p class="error" role="alert">{error}</p>
  {:else}<p>Sign in on YouTube below, then choose Use this session. Google may block embedded sign-in.</p>{/if}
</main>

<style>
  :global(body){margin:0;background:#f6f7f3;color:#252c23;font:14px/1.35 system-ui,sans-serif}
  main{padding:10px 12px;border-bottom:1px solid #dfe4da}
  h1{font-size:17px;margin:0 0 6px}
  p{margin:8px 0 0;color:#52604f}
  .error{color:#943b29}
  .actions{display:flex;gap:8px;flex-wrap:wrap}
  button{font:inherit;min-height:44px;padding:8px 11px;background:#fff;border:1px solid #cfd8cc;border-radius:8px;color:inherit}
  button:focus-visible{outline:2px solid #365b3c;outline-offset:2px}
  .primary{background:#365b3c;border-color:#365b3c;color:#fff;font-weight:650}
</style>
