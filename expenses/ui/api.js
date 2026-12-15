const bridge = window.LedgerNative;
export const native = Boolean(bridge);
const waiting = new Map();

window.ledgerReply = (id, status, body) => {
  const entry = waiting.get(id);
  if (!entry) return;
  waiting.delete(id);
  clearTimeout(entry.timer);
  if (status >= 200 && status < 300) {
    try { entry.resolve(JSON.parse(body)); } catch (error) {entry.reject(error);}
  } else {
    entry.reject(Object.assign(new Error(message(body, status)), {status}));
  }
};

function message(body, status) {
  if (!status) return 'Server unavailable';
  if (body.trim() && !body.trim().startsWith('<')) return body.trim();
  const doc = new DOMParser().parseFromString(body, 'text/html');
  return doc.querySelector('#message, p')?.textContent?.trim() || `Server error (${status})`;
}

export function api(path, body) {
  if (bridge) return new Promise((resolve, reject) => {
    const id = crypto.randomUUID();
    const timer = setTimeout(() => {waiting.delete(id); reject(new Error('Server unavailable'));}, 15000);
    waiting.set(id, {resolve, reject, timer});
    bridge.request(id, path, body === undefined ? '' : JSON.stringify(body));
  });
  return fetch(path, {cache:'no-store', signal:AbortSignal.timeout(12000), ...(body === undefined ? {} : {
    method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body),
  })}).then(async (response) => {
    if (!response.ok) throw Object.assign(new Error(message(await response.text(), response.status)), {status:response.status});
    return response.json();
  });
}

export const android = {
  server: () => bridge?.server() || '',
  configure: (url) => bridge?.configure(url) || '',
  capture: () => bridge?.capture(),
  queue: () => bridge ? JSON.parse(bridge.queue()) : [],
  discard: (id) => bridge?.discard(id) || '',
  retry: (id) => bridge?.retry(id),
  photo: (id) => bridge ? `/server-photo/${encodeURIComponent(id)}` : `/api/photo?id=${encodeURIComponent(id)}`,
};
