"""Bounded disk cache for YouTube's versioned, static player scripts only."""
from hashlib import sha256
from io import BytesIO
import re
from threading import Lock
from time import time


PLAYER = re.compile(
    r'https://www\.youtube\.com/s/player/[0-9a-fA-F]{8,64}/'
    r'(?:[\w-]+\.vflset/(?:[\w-]+/)?base|tv-player-[\w-]+\.vflset/tv-player-[\w-]+)\.js', re.ASCII)
MAX_SCRIPT = 8 * 1024 * 1024
MAX_CACHE = 24 * 1024 * 1024
MAX_AGE = 7 * 86400
_lock = Lock()


def lifetime(response):
    headers = response.headers
    mime = headers.get('Content-Type', '').partition(';')[0].strip().lower()
    if mime not in ('text/javascript', 'application/javascript', 'application/x-javascript'):
        return 0
    control = headers.get('Cache-Control', '').lower()
    if any(flag in control for flag in ('no-store', 'private', 'no-cache')):
        return 0
    if 'set-cookie' in headers or 'content-range' in headers:
        return 0
    match = re.search(r'\bmax-age\s*=\s*(\d+)', control)
    return min(MAX_AGE, int(match[1][:10])) if match else MAX_AGE


class PlayerCache:
    def __init__(self, directory):
        self.directory = directory
        # Reclaim the retired preprocessing cache on upgrade, leaving raw scripts intact.
        legacy = directory / 'prepared'
        if legacy.is_dir() and not legacy.is_symlink():
            try:
                self._clear(legacy)
                legacy.rmdir()
            except OSError:
                pass  # Cleanup must not prevent playback.

    def path(self, key):
        return self.directory / (sha256(key.encode()).hexdigest() + '.player')

    def clear(self):
        self._clear(self.directory)

    @staticmethod
    def _clear(directory):
        with _lock:
            for path in directory.glob('*.player'):
                path.unlink(missing_ok=True)
            (directory / 'pending').unlink(missing_ok=True)

    def load(self, path):
        with _lock:
            try:
                with path.open('rb') as stream:
                    expiry = int(stream.readline(16))
                    digest = stream.read(32)
                    data = stream.read(MAX_SCRIPT + 1)
                if expiry > time() and 0 < len(data) <= MAX_SCRIPT and sha256(data).digest() == digest:
                    return data
                path.unlink(missing_ok=True)
            except (OSError, ValueError):
                pass  # The OS may evict cache files at any time.
        return None

    def store(self, path, data, age):
        if not 0 < len(data) <= MAX_SCRIPT or data.lstrip().startswith(b'<'):
            return False
        header = f'{int(time()) + age}\n'.encode() + sha256(data).digest()
        with _lock:
            try:
                self.directory.mkdir(parents=True, exist_ok=True)
                files = []
                for existing in self.directory.glob('*.player'):
                    stat = existing.stat()
                    files.append((stat.st_mtime_ns, stat.st_size, existing))
                total = sum(size for _, size, _ in files) + len(header) + len(data)
                for _, size, old in sorted(files):
                    if total <= MAX_CACHE:
                        break
                    old.unlink(missing_ok=True)
                    total -= size
                pending = self.directory / 'pending'
                with pending.open('wb') as stream:
                    stream.write(header)
                    stream.write(data)
                pending.replace(path)
                return True
            except OSError:
                return False  # Cache failures must not prevent playback.


    def wrap(self, open_request, emit):
        from yt_dlp.networking.common import Response

        def cached(request, *args, **kwargs):
            url = request if isinstance(request, str) else getattr(request, 'url', '')
            if (not isinstance(url, str) or not PLAYER.fullmatch(url) or getattr(request, 'method', 'GET') != 'GET'
                    or getattr(request, 'data', None) is not None or 'Range' in getattr(request, 'headers', {})):
                return open_request(request, *args, **kwargs)
            path = self.path(url)
            data = self.load(path)
            if data is not None:
                emit(f'event=player_cache result=hit bytes={len(data)}')
                return Response(BytesIO(data), url, {'Content-Type': 'application/javascript; charset=utf-8'})

            emit('event=player_cache result=miss')
            response = open_request(request, *args, **kwargs)
            age = lifetime(response) if response.status == 200 and response.url == url else 0
            if not age:
                emit('event=player_cache result=skipped')
                return response

            # yt-dlp consumes scripts with a single read(). Never prefetch or
            # persist partial reads. Keep the existing transport/timing wrapper.
            read = response.read
            wrapped = 'read' in vars(response)

            def first_read(*a, **kw):
                if wrapped:
                    response.read = read
                else:
                    del response.read
                body = read(*a, **kw)
                if not a and not kw:
                    stored = self.store(path, body, age)
                    emit('event=player_cache result=stored' if stored else 'event=player_cache result=skipped')
                return body

            response.read = first_read
            return response

        return cached
