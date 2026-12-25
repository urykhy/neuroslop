const pending = new Map();
let sequence = 0;
const native = window.Daytube;

if (native) native.onmessage = ({ data }) => {
  const { id, result, error, progress, elapsed } = JSON.parse(data);
  const request = pending.get(id);
  if (!request) return;
  if (typeof progress === 'string') {
    request.onProgress?.(progress, elapsed);
    return;
  }
  pending.delete(id);
  if (error) request.reject(new Error(error));
  else request.resolve(result);
};

export const isAndroid = !!native;

export function notify(op, args) {
  native?.postMessage(JSON.stringify({ op, args }));
}

export function call(op, args = {}, onProgress) {
  if (!native) return Promise.reject(new Error('Open the Android app to use this feature.'));
  return new Promise((resolve, reject) => {
    const id = ++sequence;
    pending.set(id, { resolve, reject, onProgress });
    try { native.postMessage(JSON.stringify({ id, op, args })); }
    catch (error) { pending.delete(id); reject(error); }
  });
}
