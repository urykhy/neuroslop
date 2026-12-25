"""Android yt-dlp adapter. Only normalized results cross the UI bridge."""
from contextvars import ContextVar
from datetime import datetime, timezone
import hashlib
from http.cookiejar import Cookie, DefaultCookiePolicy
from io import StringIO
import json
import math
import os
from pathlib import Path
import re
import socket
import ssl
import subprocess
import sys
from time import monotonic_ns
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ET
from zipfile import ZipFile
from network_timing import NetworkTiming, time_body
import ipv4_dns
import deno_profile
from player_cache import PlayerCache

VIDEO_ID = re.compile(r'[A-Za-z0-9_-]{11}\Z')
CHANNEL_ID = re.compile(r'UC[A-Za-z0-9_-]{22}\Z')
VERSION = re.compile(r'\d{4}\.\d{2}\.\d{2}\Z')
YOUTUBE = {'www.youtube.com', 'm.youtube.com', 'youtube.com', 'youtu.be'}
ARTWORK_HOSTS = {'i.ytimg.com', 'yt3.googleusercontent.com', 'yt3.ggpht.com'}
ATOM = {'a': 'http://www.w3.org/2005/Atom', 'yt': 'http://www.youtube.com/xml/schemas/2015'}
REPO = 'https://github.com/yt-dlp/yt-dlp/releases/download/'
MAX_ARCHIVE = 16 * 1024 * 1024
root = deno = None
player_cache = None
yt_dlp_ipv4 = ContextVar('yt_dlp_ipv4', default=False)
session_changes = ContextVar('session_changes', default=None)


def initialize(directory, bundled, executable, network_epoch=None):
    global root, deno, player_cache
    player_cache = PlayerCache(Path(bundled).parent / 'player-scripts')
    ipv4_dns.cache.network_epoch = network_epoch
    import certifi
    root = Path(directory)
    deno = Path(executable)
    root.mkdir(exist_ok=True)
    os.environ.update(HOME=str(root), DENO_DIR=str(root / 'deno'), SSL_CERT_FILE=certifi.where())
    os.environ['LD_LIBRARY_PATH'] = str(deno.parent)
    if not deno.is_file() or not os.access(deno, os.X_OK):
        raise RuntimeError('The Deno executable is missing from this APK.')
    try:
        probe = subprocess.run([deno, '--version'], capture_output=True, text=True, timeout=5, check=True)
        match = re.match(r'deno (\d+\.\d+\.\d+)', probe.stdout)
        deno_status = f'Deno {match[1]}' if match else 'Deno version unknown'
    except (OSError, subprocess.SubprocessError):
        deno_status = 'Deno failed to start'
    # Do not replace an active archive until the next process start. The
    # previous working archive and the APK copy remain available for rollback.
    pending = root / 'pending.zip'
    active = root / 'active.zip'
    previous = root / 'previous.zip'
    if pending.exists():
        if active.exists():
            active.replace(previous)
        pending.replace(active)
    for candidate in (active, previous, Path(bundled)):
        if not candidate.exists():
            continue
        sys.path.insert(0, str(candidate))
        try:
            from yt_dlp import YoutubeDL
            from yt_dlp.version import __version__
            return f'yt-dlp {__version__} · {deno_status}'
        except Exception:
            sys.path.pop(0)
            for name in list(sys.modules):
                if name.split('.')[0] in ('yt_dlp', 'yt_dlp_ejs', 'yt_dlp_plugins'):
                    sys.modules.pop(name, None)
            if candidate == active:
                active.unlink()
    raise RuntimeError('No usable yt-dlp runtime was found.')


def get(url, limit, timeout=15):
    with urlopen(Request(url, headers={'User-Agent': 'Daytube/0.1'}),
                 context=ssl.create_default_context(cafile=os.environ.get('SSL_CERT_FILE')),
                 timeout=timeout) as response:
        payload = response.read(limit + 1)
    if len(payload) > limit:
        raise ValueError('The server response exceeded the size limit.')
    return payload


def update():
    from yt_dlp.version import __version__
    release = json.loads(get('https://api.github.com/repos/yt-dlp/yt-dlp/releases/latest', 512 * 1024))
    tag = release['tag_name']
    if not VERSION.fullmatch(tag) or tag <= __version__:
        return f'yt-dlp {__version__} is up to date.'
    asset = next(a for a in release['assets'] if a['name'] == 'yt-dlp')
    url = f'{REPO}{tag}/yt-dlp'
    if asset['browser_download_url'] != url or not 0 < asset['size'] <= MAX_ARCHIVE:
        raise ValueError('Unexpected yt-dlp release asset.')
    digest = asset.get('digest') or ''
    if not re.fullmatch(r'sha256:[a-f0-9]{64}', digest):
        raise ValueError('The release did not include a SHA-256 digest.')
    sandbox = root / 'download.zip'
    try:
        data = get(url, MAX_ARCHIVE)
        if len(data) != asset['size'] or hashlib.sha256(data).hexdigest() != digest[7:]:
            raise ValueError('The update did not pass its integrity check.')
        sandbox.write_bytes(data)
        with ZipFile(sandbox) as archive:
            members = set(archive.namelist())
            if not {'yt_dlp/__init__.py', 'yt_dlp/version.py', 'yt_dlp_ejs/__init__.py'} <= members:
                raise ValueError('The update is not a standalone yt-dlp archive with EJS.')
        sandbox.replace(root / 'pending.zip')
    finally:
        sandbox.unlink(missing_ok=True)
    return f'yt-dlp {tag} is ready. It will install the next time Daytube starts from a stopped state. If needed, use Force stop in Android Settings, then reopen Daytube.'


def youtube_id(text):
    text = text.strip()
    if VIDEO_ID.fullmatch(text):
        return text
    for match in re.finditer(r'https://[^\s<>]+', text):
        try:
            url = urlsplit(match[0].rstrip('.,)'))
        except ValueError:
            continue
        if url.netloc not in YOUTUBE:
            continue
        segments = url.path.strip('/').split('/')
        if url.netloc == 'youtu.be' and len(segments) == 1:
            value = segments[0]
        elif url.path == '/watch':
            value = parse_qs(url.query).get('v', [''])[0]
        elif len(segments) == 2 and segments[0] in ('shorts', 'live'):
            value = segments[1]
        else:
            continue
        if VIDEO_ID.fullmatch(value):
            return value
    return None


class RuntimeLog:
    # Do not log raw yt-dlp messages: verbose lines may contain headers, URLs,
    # filesystem paths, queries, or session credentials. Keep only fixed labels.
    MISSING_URL = 'YouTube omitted stream URLs for some formats.'
    TOKEN_REQUIRED = 'Some formats require an additional token.'
    STAGES = (
        ('downloading webpage', 'Fetching the YouTube page.'),
        ('api json', 'Fetching YouTube API data.'),
        ('downloading player', 'Fetching the YouTube player.'),
        ('downloading m3u8', 'Reading the HLS manifest.'),
        ('error running deno', 'The Deno process failed.'),
        ('challenge solving failed', 'JavaScript processing failed; some formats may be missing.'),
        ('error solving', 'A JavaScript provider reported an error.'),
        ('solving js challenges', 'Running the YouTube player with the JavaScript runtime.'),
        ('missing a url', MISSING_URL),
        ('account cookies are no longer valid', 'yt-dlp reports that YouTube session cookies are no longer valid.'),
        ('sign in', 'YouTube asked for sign-in.'),
        ('not available', 'YouTube reports this video is unavailable.'),
        ('no supported javascript runtime', 'No supported JavaScript runtime was detected.'),
        ('no video formats', 'YouTube returned no playable formats.'),
        ('timed out', 'A YouTube request timed out.'),
        ('retrying', 'Retrying a YouTube request.'),
    )

    def __init__(self, collector, check=None, timing=None):
        self.collector = collector
        self.check = check
        self.timing = timing

    def record(self, message, level):
        if self.check:
            self.check()
        text = str(message).lower()
        if self.timing is not None and 'retrying' in text:
            self.timing.retries += 1
        status = re.search(r'http error ([1-5]\d\d)\b', text)
        if status:
            self.collector(f'YouTube request returned HTTP {status[1]}.')
        elif label := next((label for phrase, label in self.STAGES if phrase in text), None):
            self.collector(label)
        elif 'po token' in text and any(word in text for word in ('require', 'missing', 'not provided')):
            self.collector(self.TOKEN_REQUIRED)
        elif level != 'debug':
            self.collector(f'yt-dlp reported a {level}; raw details were omitted.')

    def debug(self, message):
        self.record(message, 'debug')

    def warning(self, message):
        self.record(message, 'warning')

    def error(self, message):
        self.record(message, 'failure')


class RequestTiming:
    """Time yt-dlp's transport without logging request details."""

    MAX_LOGGED_REQUESTS = 32

    def __init__(self, emit):
        self.emit = emit
        self.total = self.errors = self.timeouts = self.retries = 0

    @staticmethod
    def site(request):
        url = request if isinstance(request, str) else getattr(request, 'url', None)
        try:
            host = (urlsplit(url).hostname or '') if isinstance(url, str) else ''
        except ValueError:
            host = ''
        if host in YOUTUBE or host.endswith('.youtube.com'):
            return 'youtube'
        if host == 'googlevideo.com' or host.endswith('.googlevideo.com'):
            return 'media'
        return 'other'

    @staticmethod
    def failure(error):
        from yt_dlp.networking.exceptions import HTTPError, SSLError

        if isinstance(error, HTTPError):
            return f'outcome=http_error{RequestTiming.http_status(error.status)}'
        for _ in range(6):
            if isinstance(error, TimeoutError):
                return 'outcome=timeout'
            if isinstance(error, socket.gaierror):
                return 'outcome=dns_error'
            if isinstance(error, (ssl.SSLError, SSLError)):
                return 'outcome=tls_error'
            if isinstance(error, ConnectionError):
                return 'outcome=connection_error'
            error = getattr(error, 'cause', None) or error.__cause__
            if not isinstance(error, BaseException):
                break
        return 'outcome=request_error'

    @staticmethod
    def http_status(value):
        return f' status={value}' if type(value) is int and 100 <= value <= 599 else ''

    def wrap(self, open_request):
        def timed_request(request, *args, **kwargs):
            self.total += 1
            number = self.total
            logged = number <= self.MAX_LOGGED_REQUESTS
            if logged:
                self.emit(f'event=http_start http={number} site={self.site(request)}')
            phases = NetworkTiming() if logged else None
            start = monotonic_ns()
            try:
                if phases:
                    with phases:
                        response = open_request(request, *args, **kwargs)
                else:
                    response = open_request(request, *args, **kwargs)
            except Exception as error:
                elapsed = monotonic_ns() - start
                outcome = self.failure(error)
                self.errors += 1
                self.timeouts += outcome == 'outcome=timeout'
                if logged:
                    self.emit(f'event=http_end http={number} open_ms={elapsed // 1_000_000} {outcome}')
                    if detail := phases.summary(number, elapsed):
                        self.emit(detail)
                raise
            if logged:
                elapsed = monotonic_ns() - start
                status = self.http_status(getattr(response, 'status', None))
                self.emit(f'event=http_end http={number} open_ms={elapsed // 1_000_000} outcome=headers{status}')
                if detail := phases.summary(number, elapsed):
                    self.emit(detail)
                if phases.backend == 'urllib':
                    time_body(response, number, self.emit)
            return response
        return timed_request

    def summary(self, elapsed_ns):
        self.emit(f'event=extract_end duration_ms={elapsed_ns // 1_000_000} requests={self.total}'
                  f' request_errors={self.errors} timeouts={self.timeouts} retries={self.retries}'
                  f' omitted_requests={max(0, self.total - self.MAX_LOGGED_REQUESTS)}')


RUSSIAN_AGES = {
    unit: english for english, units in {
        'second': 'сек с секунду секунды секунд', 'minute': 'мин минуту минуты минут',
        'hour': 'ч час часа часов', 'day': 'д дн день дня дней', 'week': 'нед неделю недели недель',
        'month': 'мес месяц месяца месяцев', 'year': 'г л год года лет',
    }.items() for unit in units.split()
}


def normalize_age(text):
    if not isinstance(text, str):
        return text
    match = re.search(r'\b(\d{1,4})\s+([а-яё]+)\.?\s+назад\b', text.lower())
    if not match or not (unit := RUSSIAN_AGES.get(match[2])):
        return text
    count = int(match[1])
    return f'{count} {unit}{"" if count == 1 else "s"} ago'


def localized_dates(tool):
    # Adapt only these per-request extractors, never the global yt-dlp classes.
    for key in ('YoutubeSearch', 'YoutubeTab'):
        try:
            extractor = tool.get_info_extractor(key)
            parse = extractor._parse_time_text
        except (KeyError, AttributeError):
            continue  # A newer yt-dlp may use a different parser.
        extractor._parse_time_text = lambda text, *a, _parse=parse, **kw: _parse(normalize_age(text), *a, **kw)


class YouTubeCookiePolicy(DefaultCookiePolicy):
    def return_ok(self, cookie, request):
        # Preserve the exported secure flag but never send a session over HTTP.
        return request.type == 'https' and super().return_ok(cookie, request)


def observe_session(jar, changes):
    # Track only response mutations, not cookies synthesized by extractors.
    extract = jar.extract_cookies

    def receive(response, request):
        host = urlsplit(request.get_full_url()).hostname or ''
        if request.type != 'https' or not (host == 'youtube.com' or host.endswith('.youtube.com')):
            return extract(response, request)
        with jar._cookies_lock:
            before = {(c.domain, c.path, c.name): c for c in jar}
            result = extract(response, request)
            after = {(c.domain, c.path, c.name): c for c in jar}
            for key in before.keys() | after.keys():
                cookie = after.get(key)
                if cookie is before.get(key):
                    continue
                domain, path, name = key
                site = domain.removeprefix('.')
                if not (site == 'youtube.com' or site.endswith('.youtube.com')):
                    continue
                if host != site and not (domain.startswith('.') and host.endswith(domain)):
                    continue
                if cookie and (not cookie.value or cookie.value == '""'):
                    cookie = None  # Do not restore an old credential after a blank replacement.
                if cookie and name.startswith(('__Secure-', '__Host-')) and not cookie.secure:
                    continue
                if cookie and name.startswith('__Host-') and (domain.startswith('.') or path != '/'):
                    continue
                fields = [domain, str(domain.startswith('.')).upper(), path,
                          str(bool(cookie and cookie.secure)).upper(),
                          str(cookie.expires or 0) if cookie else '0', name, cookie.value if cookie else '']
                if not all(re.fullmatch(r'[!-~]*', field) for field in fields):
                    continue
                prefix = '#HttpOnly_' if cookie and any(k.lower() == 'httponly' for k in cookie._rest) else ''
                # Empty final field denotes an explicit removal by the cookie jar.
                changes[key] = prefix + '\t'.join(fields) + '\n'
            return result

    jar.extract_cookies = receive


def load_session(jar, session):
    jar.set_policy(YouTubeCookiePolicy(strict_ns_domain=DefaultCookiePolicy.DomainStrictNonDomain))
    if session.startswith('# Netscape HTTP Cookie File\n'):
        # Java validates and filters the export before storage. Load in memory
        # without configuring a writable yt-dlp cookie file.
        with StringIO(session) as source:
            jar.load(source)
        jar.clear_expired_cookies()
        changes = session_changes.get()
        if changes is not None:
            observe_session(jar, changes)
        return
    # WebView and pre-upgrade imports have no scope information. Keep these
    # host-only; do not infer a parent domain from a request header.
    for field in session.split(';'):
        name, sep, value = field.strip().partition('=')
        if sep and re.fullmatch(r'[!#$%&\x27*+.^_`|~0-9A-Za-z-]+', name) and not re.search(r'[\r\n\x00]', value):
            jar.set_cookie(Cookie(0, name, value, None, False,
                'www.youtube.com', False, False, '/', False, True, None, True, None, None, {}))


def downloader(cookie_header='', language='en', debug=None, check=None, request_timing=None, approximate_dates=False,
               cache_players=False, **options):
    from yt_dlp import YoutubeDL
    if yt_dlp_ipv4.get():
        ipv4_dns.install()
    extractor_args = {'youtube': {'lang': [language]}}
    if approximate_dates:
        extractor_args['youtubetab'] = {'approximate_date': ['true']}
    tool = YoutubeDL({
        'logger': RuntimeLog(debug or (lambda _: None), check, request_timing), 'quiet': True, 'noprogress': True,
        'verbose': debug is not None,
        'skip_download': True, 'noplaylist': True, 'cachedir': False,
        'socket_timeout': 12, 'extractor_retries': 1,
        'js_runtimes': {'deno': {'path': str(deno)}},
        'extractor_args': extractor_args,
        **({'source_address': '0.0.0.0'} if yt_dlp_ipv4.get() else {}),
        **options,
    })
    load_session(tool.cookiejar, cookie_header)
    if request_timing is not None:
        tool.urlopen = request_timing.wrap(tool.urlopen)
    if cache_players and player_cache is not None:
        # A cache hit must not appear as an HTTP request in startup diagnostics.
        tool.urlopen = player_cache.wrap(tool.urlopen, request_timing.emit if request_timing else lambda _: None)
    if approximate_dates and language == 'ru':
        localized_dates(tool)
    return tool


def thumbnail(video_id):
    return f'https://i.ytimg.com/vi/{video_id}/mqdefault.jpg'


def is_short_url(url):
    if not isinstance(url, str):
        return False
    try:
        link = urlsplit(url)
    except ValueError:
        return False
    return (link.scheme in ('http', 'https') and link.netloc in YOUTUBE
            and link.path.startswith('/shorts/') and bool(VIDEO_ID.fullmatch(link.path[8:].rstrip('/'))))


def card(entry, approximate_dates=False):
    video_id = entry.get('id') or ''
    if not VIDEO_ID.fullmatch(video_id):
        return None
    channel_id = entry.get('channel_id') or ''
    published = entry.get('timestamp') or 0
    estimated = approximate_dates and bool(published)
    if not published and isinstance(entry.get('upload_date'), str):
        try:
            published = int(datetime.strptime(entry['upload_date'], '%Y%m%d').replace(tzinfo=timezone.utc).timestamp())
        except ValueError:
            pass
    return {'id': video_id, 'title': entry.get('title') or 'YouTube video',
            'channel': entry.get('channel') or entry.get('uploader') or '',
            'channelId': channel_id if CHANNEL_ID.fullmatch(channel_id) else '',
            'image': thumbnail(video_id), 'duration': entry.get('duration') or 0, 'published': published,
            'publishedEstimated': estimated,
            'isShort': any(is_short_url(entry.get(key)) for key in ('url', 'webpage_url', 'original_url'))}


def search(text, cookies, language='en', debug=None):
    value = youtube_id(text)
    if value:
        video = card({'id': value, 'title': 'Shared YouTube video', 'url': text.strip()})
        video['direct'] = True
        return [video]
    if not text.strip():
        return []
    with downloader(cookies, language, debug, extract_flat=True, approximate_dates=True) as tool:
        result = tool.extract_info('ytsearch18:' + text.strip()[:200], download=False)
    return [video for item in result.get('entries', []) if item and (video := card(item, approximate_dates=True))]


def page_login(data, config):
    logged_out = watch_field(data, 'responseContext', 'mainAppWebResponseContext', 'loggedOut')
    if isinstance(logged_out, bool):
        return 'signed_out' if logged_out else 'signed_in'
    logged_in = watch_field(config, 'LOGGED_IN')
    if isinstance(logged_in, bool):
        return 'signed_in' if logged_in else 'signed_out'
    return 'unknown'


def observe_home_login(tool, status):
    # Inspect the actual feed response, not a separate probe that might have a
    # different session. Do not retain the page, account details or headers.
    try:
        tab = tool.get_info_extractor('YoutubeTab')
        extract = tab._extract_data
    except (AttributeError, KeyError):
        return  # Keep discovery working if an updated runtime changes this hook.

    def observed(*args, **kwargs):
        response = extract(*args, **kwargs)
        if isinstance(response, tuple) and len(response) == 2:
            status['login'] = page_login(*response)
        return response

    tab._extract_data = observed


def discover(cookies, language):
    # :ytrec and :ytsubs redirect to a feed URL. Follow the redirect, but
    # stop at the individual video cards rather than resolving every video.
    options = dict(extract_flat='in_playlist', playlistend=18, extractor_retries=0, socket_timeout=5, approximate_dates=True)
    status = {'login': 'unknown', 'homeResult': 'error'}
    try:
        with downloader(cookies, language, **options) as tool:
            observe_home_login(tool, status)
            info = tool.extract_info(':ytrec', download=False)
            videos = [video for item in info.get('entries') or [] if item and (video := card(item, approximate_dates=True))]
        if videos:
            return {'source': 'recommended', 'videos': videos, 'login': status['login'], 'homeResult': 'ok'}
        status['homeResult'] = 'empty'
    except Exception:
        pass  # YouTube may not offer a home feed for this session.
    query = 'популярные видео этой недели' if language == 'ru' else 'popular videos this week'
    with downloader('', language, **options) as tool:
        info = tool.extract_info('ytsearch18:' + query, download=False)
        videos = [video for item in info.get('entries') or [] if item and (video := card(item, approximate_dates=True))]
    return {'source': 'explore', 'videos': videos, **status}


def subscriptions(cookies, language):
    if not cookies:
        return []
    with downloader(cookies, language, extract_flat='in_playlist', playlistend=25, extractor_retries=0,
                    socket_timeout=5, approximate_dates=True) as tool:
        info = tool.extract_info(':ytsubs', download=False)
        return [video for item in info.get('entries') or []
                if item and (video := card(item, approximate_dates=True)) and video['channelId']]


def watch_field(value, *path):
    for key in path:
        value = value.get(key) if isinstance(value, dict) else None
    return value


def watch_list(value, *path):
    result = watch_field(value, *path)
    return result if isinstance(result, list) else []


def watch_text(value):
    text = watch_field(value, 'content') or watch_field(value, 'simpleText')
    if isinstance(text, str):
        return text
    return ''.join(run['text'] for run in watch_list(value, 'runs') if isinstance(watch_field(run, 'text'), str))


def watch_duration(text):
    if not re.fullmatch(r'\d{1,3}(?::[0-5]\d){1,2}', text):
        return 0
    seconds = 0
    for part in text.split(':'):
        seconds = seconds * 60 + int(part)
    return seconds


def watch_card(entry):
    compact = watch_field(entry, 'compactVideoRenderer')
    if isinstance(compact, dict):
        byline = compact.get('shortBylineText') or compact.get('longBylineText')
        runs = watch_list(byline, 'runs')
        channel = watch_field(runs[0], 'navigationEndpoint', 'browseEndpoint', 'browseId') if runs else None
        return card({'id': compact.get('videoId') if isinstance(compact.get('videoId'), str) else '',
                     'title': watch_text(compact.get('title')), 'channel_id': channel if isinstance(channel, str) else '',
                     'channel': watch_text(byline), 'duration': watch_duration(watch_text(compact.get('lengthText'))),
                     'url': watch_page_url(compact.get('navigationEndpoint'))})

    lockup = watch_field(entry, 'lockupViewModel')
    if watch_field(lockup, 'contentType') != 'LOCKUP_CONTENT_TYPE_VIDEO':
        return None
    meta = watch_field(lockup, 'metadata', 'lockupMetadataViewModel')
    channel = watch_field(meta, 'image', 'decoratedAvatarViewModel', 'rendererContext', 'commandContext',
                          'onTap', 'innertubeCommand', 'browseEndpoint', 'browseId')
    rows = watch_list(meta, 'metadata', 'contentMetadataViewModel', 'metadataRows')
    parts = watch_list(rows[0], 'metadataParts') if rows else []
    author = watch_field(parts[0], 'text') if parts else None
    byline = watch_text(author)
    if not channel:
        # Some watch pages link the channel on the byline instead of the avatar.
        for run in watch_list(author, 'commandRuns'):
            channel = watch_field(run, 'onTap', 'innertubeCommand', 'browseEndpoint', 'browseId')
            if channel:
                break
    duration = 0
    for overlay in watch_list(lockup, 'contentImage', 'thumbnailViewModel', 'overlays'):
        for badge in watch_list(overlay, 'thumbnailBottomOverlayViewModel', 'badges'):
            text = watch_field(badge, 'thumbnailBadgeViewModel', 'text')
            if isinstance(text, str) and (duration := watch_duration(text)):
                break
        if duration:
            break
    return card({'id': lockup.get('contentId') if isinstance(lockup.get('contentId'), str) else '',
                 'title': watch_text(watch_field(meta, 'title')), 'channel_id': channel if isinstance(channel, str) else '',
                 'channel': byline, 'duration': duration,
                 'url': watch_page_url(watch_field(lockup, 'rendererContext', 'commandContext', 'onTap', 'innertubeCommand'))})


def watch_page_url(endpoint):
    path = watch_field(endpoint, 'commandMetadata', 'webCommandMetadata', 'url')
    return 'https://www.youtube.com' + path if isinstance(path, str) and path.startswith('/') else ''


def watch_autoplay(data, current_id, videos):
    watch = watch_field(data, 'contents', 'twoColumnWatchNextResults')
    overlay = watch_field(data, 'playerOverlays', 'playerOverlayRenderer', 'autoplay', 'playerOverlayAutoplayRenderer')
    endpoint = next((watch_field(item, 'autoplayVideo') for item in watch_list(watch, 'autoplay', 'autoplay', 'sets')
                     if watch_field(item, 'mode') == 'NORMAL' and watch_field(item, 'autoplayVideo', 'watchEndpoint', 'videoId')), None)
    overlay_id = watch_field(overlay, 'videoId')
    video_id = watch_field(endpoint, 'watchEndpoint', 'videoId') or overlay_id
    if not isinstance(video_id, str) or not VIDEO_ID.fullmatch(video_id) or video_id == current_id:
        return None
    match = videos.get(video_id)
    url = watch_page_url(endpoint)
    if match:
        return {**match, 'isShort': match['isShort'] or is_short_url(url)}
    # The countdown overlay can supply a card even when the sidebar omits this video.
    byline = watch_field(overlay, 'byline') if overlay_id == video_id else None
    runs = watch_list(byline, 'runs')
    channel = watch_field(runs[0], 'navigationEndpoint', 'browseEndpoint', 'browseId') if runs else None
    title = watch_text(watch_field(overlay, 'videoTitle')) if overlay_id == video_id else ''
    return card({'id': video_id, 'title': title or 'YouTube’s next video', 'channel': watch_text(byline),
                 'channel_id': channel if isinstance(channel, str) else '', 'url': url})


def watch_next_cards(html, video_id, channel_id, *, report_login=False):
    empty = {'sameChannel': [], 'otherChannels': [], 'autoplay': None}
    if report_login:
        empty['login'] = 'unknown'
    marker = re.search(r'''(?:\bytInitialData|window\["ytInitialData"\]|window\['ytInitialData'\])\s*=\s*(?=\{)''', html)
    if not marker:
        return empty
    try:
        data, _ = json.JSONDecoder().raw_decode(html, marker.end())
    except ValueError:
        return empty
    entries = watch_list(data, 'contents', 'twoColumnWatchNextResults', 'secondaryResults', 'secondaryResults', 'results')
    videos = {}
    for entry in entries:
        for item in watch_list(entry, 'itemSectionRenderer', 'contents') or [entry]:
            video = watch_card(item)
            if video and video['id'] != video_id:
                videos.setdefault(video['id'], video)
    same_channel = [video for video in videos.values() if channel_id and video['channelId'] == channel_id][:20]
    other_channels = [video for video in videos.values() if video['channelId'] and video['channelId'] != channel_id][:20]
    result = {'sameChannel': same_channel, 'otherChannels': other_channels, 'autoplay': watch_autoplay(data, video_id, videos)}
    if report_login:
        # A cookie header alone doesn't prove YouTube recognized a session.
        config = re.search(r'"LOGGED_IN"\s*:\s*(true|false)\b', html)
        result['login'] = page_login(data, {'LOGGED_IN': config[1] == 'true'} if config else {})
    return result


def watch_next(video_id, channel_id, language, cookies=''):
    if not VIDEO_ID.fullmatch(video_id) or (channel_id and not CHANNEL_ID.fullmatch(channel_id)):
        raise ValueError('Choose a valid YouTube video and channel.')
    url = 'https://www.youtube.com/watch?' + urlencode({'v': video_id, 'hl': language})

    def fetch(header):
        limit = 4 * 1024 * 1024
        with downloader(header, language, socket_timeout=5) as tool, tool.urlopen(url) as response:
            html = response.read(limit + 1)
        if len(html) > limit:
            raise ValueError('The recommendation page exceeded the size limit.')
        picks = watch_next_cards(html.decode('utf-8', errors='replace'), video_id, channel_id, report_login=True)
        picks['source'] = 'session' if header else 'public'
        return picks

    if cookies:
        try:
            picks = fetch(cookies)
            if picks['sameChannel'] or picks['otherChannels'] or picks['autoplay']:
                return picks
        except Exception:
            pass  # Retry with a fresh, signed-out cookie jar, never modifying the session.
    return fetch('')


def feed(channel_id, known_durations=(), detect_shorts=False):
    if not CHANNEL_ID.fullmatch(channel_id):
        raise ValueError('Invalid YouTube channel ID.')
    url = 'https://www.youtube.com/feeds/videos.xml?' + urlencode({'channel_id': channel_id})
    tree = ET.fromstring(get(url, 512 * 1024))
    cards = []
    for entry in tree.findall('a:entry', ATOM):
        video = card({'id': entry.findtext('yt:videoId', namespaces=ATOM),
                      'channel_id': channel_id, 'title': entry.findtext('a:title', namespaces=ATOM),
                      'channel': entry.findtext('a:author/a:name', namespaces=ATOM)})
        if video:
            published = entry.findtext('a:published', namespaces=ATOM)
            if published:
                try:
                    stamp = datetime.fromisoformat(published)
                    video['published'] = int(stamp.replace(tzinfo=stamp.tzinfo or timezone.utc).timestamp())
                    video['publishedWithTime'] = stamp.tzinfo is not None
                except ValueError:
                    pass
            cards.append(video)
    if any(video['id'] not in known_durations for video in cards):
        # The uploads playlist includes Shorts and past streams as well as regular videos.
        playlist = 'https://www.youtube.com/playlist?list=UU' + channel_id[2:]
        try:
            with downloader(extract_flat=True, noplaylist=False, playlistend=30,
                            extractor_retries=0, socket_timeout=5) as tool:
                info = tool.extract_info(playlist, download=False)
                durations = {entry['id']: entry['duration'] for entry in info.get('entries') or []
                             if entry and entry.get('id') and entry.get('duration')}
            for video in cards:
                video['duration'] = durations.get(video['id'], video['duration'])
        except Exception:
            pass  # Keep the RSS results when supplemental metadata is unavailable.
    if detect_shorts and cards:
        # RSS does not say whether an upload is a Short. Match against YouTube's
        # separate Shorts tab rather than guessing from the running time.
        try:
            with downloader(extract_flat=True, noplaylist=False, playlistend=30,
                            extractor_retries=0, socket_timeout=5) as tool:
                info = tool.extract_info(f'https://www.youtube.com/channel/{channel_id}/shorts', download=False)
                shorts = {entry.get('id') for entry in info.get('entries') or [] if entry}
            for video in cards:
                video['isShort'] = video['id'] in shorts
        except Exception:
            pass  # Unclassified uploads remain visible.
    return cards


def channel_artwork(info):
    banners = []
    for image in info.get('thumbnails') or []:
        if not (image.get('id') == 'banner_uncropped' or image.get('preference') == -10):
            continue
        url = urlsplit(image.get('url') or '')
        if url.scheme == 'https' and url.netloc in ARTWORK_HOSTS:
            banners.append(image)
    if not banners:
        return ''
    # Prefer a cropped banner close to the size needed for a tablet row.
    image = min(banners, key=lambda image: (not image.get('width'), abs((image.get('width') or 0) - 960)))
    return image['url']


def channel_preview(channel_id):
    if not CHANNEL_ID.fullmatch(channel_id):
        raise ValueError('Invalid YouTube channel ID.')
    with downloader(extract_flat=True, noplaylist=False, playlistend=1,
                    extractor_retries=0, socket_timeout=5) as tool:
        info = tool.extract_info(f'https://www.youtube.com/channel/{channel_id}/videos', download=False)
    entry = next((entry for entry in info.get('entries') or [] if entry), {})
    video_id = entry.get('id') or ''
    return {'banner': channel_artwork(info), 'latestId': video_id if VIDEO_ID.fullmatch(video_id) else ''}


def safe_stream(fmt):
    url = urlsplit(fmt.get('url') or '')
    host = url.hostname or ''
    return (url.scheme == 'https' and url.netloc == host and host.endswith('.googlevideo.com')
            and (fmt.get('protocol') or url.scheme) in {'https', 'm3u8', 'm3u8_native'} and not fmt.get('has_drm'))


def original_audio(fmt):
    note = (fmt.get('format_note') or '').lower()
    language = fmt.get('language') or ''
    if ('descriptive' in note or language.endswith('-desc') or 'dubbed' in note or 'auto-dub' in note
            or 'дубляж' in note):
        return -1
    if fmt.get('language_preference') == 10 or 'original' in note or 'оригинал' in note:
        return 2
    return 0


class StreamModeUnavailable(RuntimeError):
    pass


class NoCompatibleStreams(RuntimeError):
    pass


def format_counts(formats):
    counts = dict(previews=0, combined=0, video_only=0, audio_only=0, other=0)
    for fmt in formats:
        video = fmt.get('vcodec') not in (None, 'none') and bool(fmt.get('height'))
        audio = fmt.get('acodec') not in (None, 'none')
        if fmt.get('protocol') == 'mhtml' or fmt.get('ext') == 'mhtml':
            kind = 'previews'
        elif not safe_stream(fmt) or not (video or audio):
            kind = 'other'
        elif video:
            kind = 'combined' if audio else 'video_only'
        else:
            kind = 'audio_only'
        counts[kind] += 1
    return 'event=format_counts ' + ' '.join(f'{key}={value}' for key, value in counts.items())


def choose(formats, quality, dubbed=False, language='en', stream_mode='auto'):
    video_delivery = {'single': 'direct', 'separateDirect': 'direct', 'separateHls': 'hls'}
    if stream_mode not in ('auto', 'separate', *video_delivery):
        raise ValueError('Unknown playback stream mode.')
    formats = [f for f in formats if safe_stream(f)]

    def has_audio(f):
        return f.get('acodec') not in (None, 'none')

    def is_direct(f):
        return (f.get('protocol') or 'https') == 'https'

    # Short edge represents the same quality for portrait and landscape video.
    def height(f):
        return min(f['height'], f.get('width') or f['height'])

    def audio_rank(f):
        if dubbed:
            return (int((f.get('language') or '').split('-')[0] == language), original_audio(f))
        return (0, original_audio(f))
    audios = [f for f in formats if f.get('vcodec') == 'none' and has_audio(f)
              and (dubbed or original_audio(f) >= 0)]
    if stream_mode in ('separateDirect', 'separateHls'):
        # Compare video delivery while keeping the audio transport and ranking the same.
        audios = [f for f in audios if is_direct(f)]
    audio = max(audios, key=lambda f: (audio_rank(f), (f.get('acodec') or '').startswith('mp4a'), f.get('abr') or 0), default=None)
    videos = [f for f in formats if f.get('vcodec') not in (None, 'none') and f.get('height')
              and ((dubbed or original_audio(f) >= 0) if has_audio(f) else audio)]
    if stream_mode != 'auto':
        videos = [f for f in videos if has_audio(f) == (stream_mode == 'single') and (not quality or height(f) == quality)]
        if stream_mode in video_delivery:
            direct = video_delivery[stream_mode] == 'direct'
            videos = [f for f in videos if is_direct(f) == direct]
        if not videos:
            raise StreamModeUnavailable()
    if not videos:
        raise NoCompatibleStreams('No compatible video and audio streams were returned.')
    if not dubbed:
        known_original = [f for f in videos if original_audio(f if has_audio(f) else audio) == 2]
        videos = known_original or videos
    if quality and stream_mode == 'auto':
        lower = [f for f in videos if height(f) <= quality]
        videos = lower or [f for f in videos if height(f) == min(map(height, videos))]
    video = max(videos, key=lambda f: (height(f), audio_rank(f if has_audio(f) else audio), (f.get('vcodec') or '').startswith('avc1'),
                                       (f.get('dynamic_range') or 'SDR') == 'SDR', f.get('tbr') or 0))
    return height(video), video, None if has_audio(video) else audio


def captions(info, language):
    selected = {}
    for auto, tracks in ((False, info.get('subtitles') or {}), (True, info.get('automatic_captions') or {})):
        for code, variants in tracks.items():
            if not re.fullmatch(r'[a-zA-Z]{2,3}(?:-[a-zA-Z0-9]{2,8}){0,3}', code):
                continue
            audio_language = code.removesuffix('-orig')
            if audio_language in selected:
                continue
            for variant in variants:
                url = urlsplit(variant.get('url') or '')
                host = url.hostname or ''
                if (variant.get('ext') != 'vtt' or url.scheme != 'https' or url.netloc != host
                        or not (host == 'www.youtube.com' or host.endswith('.googlevideo.com'))
                        or 'tlang' in parse_qs(url.query)):
                    continue
                selected[audio_language] = {'language': audio_language, 'url': url.geturl(),
                                            'label': audio_language + (' (auto)' if auto else '')}
                break
    ordered = sorted(selected.values(), key=lambda s: (s['language'].split('-')[0] != language, s['language']))
    return ordered[:16]


def stream_bitrate(video, audio):
    def rate(fmt, *keys):
        return next((value for key in keys if isinstance(value := fmt.get(key), (int, float))
                     and math.isfinite(value) and value > 0), 0)
    picture = rate(video, 'tbr', *(['vbr'] if audio else []))
    if audio is None:
        return picture
    sound = rate(audio, 'tbr', 'abr')
    return picture + sound if picture and sound else 0


def format_summary(fmt):
    # Never include arbitrary extractor text, URLs, or request headers.
    identifier = str(fmt.get('format_id', ''))
    if not re.fullmatch(r'[0-9]{1,6}(?:-[0-9]{1,3})?', identifier):
        identifier = 'unknown'
    protocol = fmt.get('protocol') or 'https'
    if protocol not in ('https', 'm3u8', 'm3u8_native'):
        protocol = 'unknown'

    def codec(key):
        value = fmt.get(key) or 'unknown'
        pattern = r'(?:avc1|av01|vp09|vp9|hvc1|hev1|mp4a|opus|vorbis|none)(?:\.[a-fA-F0-9MmHh]{1,8}){0,6}'
        return value if isinstance(value, str) and re.fullmatch(pattern, value) else 'unknown'

    return f'format={identifier} protocol={protocol} video={codec("vcodec")} audio={codec("acodec")}'


def resolve(video_id, quality, cookies, language='en', dubbed=False, debug=None, check=None, request_timing=None,
            stream_mode='auto'):
    try:
        return resolve_once(video_id, quality, cookies, language, dubbed, debug, check, request_timing, stream_mode)
    except NoCompatibleStreams:
        if not cookies or stream_mode != 'auto':
            raise
    # A stale session can leave yt-dlp with only preview images. Try a fresh
    # public downloader once, without changing the session used by other requests.
    if check:
        check()
    if debug:
        debug('event=public_retry reason=no_compatible_streams')
    return resolve_once(video_id, quality, '', language, dubbed, debug, check, request_timing, stream_mode)


def resolve_once(video_id, quality, cookies, language, dubbed, debug, check, request_timing, stream_mode):
    if not VIDEO_ID.fullmatch(video_id):
        raise ValueError('Choose a valid YouTube video.')
    if check:
        check()
    setup_start = monotonic_ns()
    with downloader(cookies, language, debug, check, request_timing=request_timing, cache_players=True, ignore_no_formats_error=True,
                    writesubtitles=True, writeautomaticsub=True) as tool:
        if request_timing is not None:
            deno_profile.attach(tool, request_timing.emit)
            request_timing.emit(f'event=setup_end duration_ms={(monotonic_ns() - setup_start) // 1_000_000}')
            request_timing.emit('event=extract_start')
        start = monotonic_ns()
        try:
            info = tool.extract_info(f'https://www.youtube.com/watch?v={video_id}', download=False, process=False)
        finally:
            if request_timing is not None:
                request_timing.summary(monotonic_ns() - start)
    if check:
        check()
    formats = info.get('formats') or []
    if debug:
        debug(f'yt-dlp returned {len(formats)} format candidates.')
        debug(format_counts(formats))
    selection_start = monotonic_ns()
    try:
        height, video, audio = choose(formats, quality, dubbed, language, stream_mode)
        subtitles = captions(info, language)
    except NoCompatibleStreams as error:
        if info.get('availability') not in (None, 'public', 'unlisted') or any(f.get('has_drm') for f in formats):
            raise RuntimeError('No compatible video and audio streams were returned.') from error
        raise
    finally:
        if request_timing is not None:
            request_timing.emit(f'event=selection_end duration_ms={(monotonic_ns() - selection_start) // 1_000_000}')
    if debug:
        debug(f'Selected {height}p and found {len(subtitles)} subtitle tracks.')
        debug(f'Video: {format_summary(video)}')
        if audio:
            debug(f'Audio: {format_summary(audio)}')
    def media(fmt):
        return {'url': fmt['url'], 'hls': (fmt.get('protocol') or '').startswith('m3u8')}
    return {**card(info), 'height': height, 'video': media(video), 'audio': media(audio) if audio else None,
            'subtitles': subtitles, 'bitrateKbps': stream_bitrate(video, audio)}


class PlaybackCancelled(BaseException):
    pass


def dispatch(operation, payload, cookies, progress=None, updates=None):
    args = json.loads(payload)
    token = yt_dlp_ipv4.set(args.get('forceIpv4') is True)
    changes = {} if updates is not None else None
    scope = session_changes.set(changes)
    try:
        return dispatch_request(operation, args, cookies, progress)
    finally:
        session_changes.reset(scope)
        yt_dlp_ipv4.reset(token)
        if changes:
            rows = ''.join(changes.values())
            if len(rows) <= 65536:
                updates.set(rows)


def network_benchmark(compare_dns=False):
    from statistics import median
    from yt_dlp.networking.exceptions import HTTPError, RequestError
    events, samples = [], []

    def record(line):
        events.append([(monotonic_ns() - start) // 1_000_000, line])

    with downloader(request_timing=RequestTiming(record)) as tool:
        start = monotonic_ns()
        for _ in range(3):
            before = monotonic_ns()
            try:
                with tool.urlopen('https://www.youtube.com/generate_204') as response:
                    if response.status == 204 and not response.read():
                        samples.append((monotonic_ns() - before) // 1_000_000)
            except RequestError as error:
                # The timing wrapper records the sanitized failure for each attempt.
                if isinstance(error, HTTPError):
                    error.response.close()
    if compare_dns:
        # Explicit diagnostic only. Bypass Daytube's cache and don't warm the
        # resolver before the HTTPS samples. The system may still cache answers.
        for label, family in [('ipv4', socket.AF_INET), ('automatic', socket.AF_UNSPEC)]:
            before = monotonic_ns()
            try:
                success = bool(socket.getaddrinfo('www.youtube.com', 443, family, socket.SOCK_STREAM))
            except OSError:
                success = False
            elapsed = (monotonic_ns() - before) // 1_000_000
            record(f'event=dns_test mode={label} duration_ms={elapsed} success={int(success)}')
    result = {'events': events, 'successes': len(samples), 'ipv4': yt_dlp_ipv4.get()}
    if samples:
        result.update(median=median(samples), fastest=min(samples), slowest=max(samples))
    return result


def resolve_failure(error):
    # Never forward exception text: yt-dlp errors can include signed URLs.
    text = str(error).lower().replace('’', "'")
    if 'not a bot' in text or 'confirm you\'re not' in text:
        return 'verification'
    if 'sign in' in text or 'login required' in text or 'login details are needed' in text:
        return 'sign_in'
    if any(phrase in text for phrase in ('no compatible video and audio', 'no video formats', 'requested format is not available')):
        return 'no_streams'
    if any(phrase in text for phrase in ('video unavailable', 'video is unavailable', 'private video', 'not available in your country')):
        return 'unavailable'
    if isinstance(error, (TimeoutError, ConnectionError, socket.gaierror)) or any(
            phrase in text for phrase in ('timed out', 'network is unreachable', 'temporary failure in name resolution')):
        return 'network'
    return 'unknown'


def dispatch_request(operation, args, cookies, progress):
    if operation in ('search', 'resolve'):
        lines = []
        notices = {}
        def check():
            if progress is not None and progress.isCancelled():
                raise PlaybackCancelled()
        def append(line):
            if line in (RuntimeLog.TOKEN_REQUIRED, RuntimeLog.MISSING_URL):
                notices[line] = notices.get(line, 0) + 1
                return
            if len(lines) < 40 and (not lines or lines[-1] != line):
                lines.append(line)
                if progress is not None:
                    progress.emit(line)
                else:
                    print('[Daytube yt-dlp]', line)
        debug = append if args.get('debug') is True else None
        language = 'ru' if args.get('language') == 'ru' else 'en'
        if debug:
            debug(f'Starting {operation} (YouTube language: {language}).')
            if yt_dlp_ipv4.get():
                debug('yt-dlp HTTP transport: IPv4 only.')
        try:
            if operation == 'search':
                result = search(args['query'], cookies, language, debug)
                if debug:
                    debug(f'Found {len(result)} results.')
            else:
                timing = RequestTiming(progress.trace) if debug and progress is not None else None
                result = resolve(args['id'], int(args['quality']), cookies, language,
                                 args.get('dubbed') is True, debug, check, timing, args.get('streamMode', 'auto'))
                if debug:
                    debug('Stream resolution complete.')
        except PlaybackCancelled:
            return 'null'
        except StreamModeUnavailable:
            if debug:
                debug('No streams matched the requested mode and resolution.')
            return json.dumps({'streamModeUnavailable': True})
        except Exception as error:
            if debug:
                RuntimeLog(append).error(error)
                debug(f'{operation.capitalize()} failed.')
            if operation == 'resolve':
                return json.dumps({'resolveFailure': resolve_failure(error)})
            raise
        finally:
            for label, count in notices.items():
                append(f'{label} (×{count})')
    elif operation == 'clearPlayerCache':
        player_cache.clear()
        result = True
    elif operation == 'networkBenchmark':
        result = network_benchmark(args.get('compareDns') is True)
    elif operation == 'discover':
        result = discover(cookies, 'ru' if args.get('language') == 'ru' else 'en')
    elif operation == 'subscriptions':
        result = subscriptions(cookies, 'ru' if args.get('language') == 'ru' else 'en')
    elif operation == 'watchNext':
        result = watch_next(args['id'], args['channelId'], 'ru' if args.get('language') == 'ru' else 'en', cookies)
    elif operation == 'feed':
        result = feed(args['channelId'], known_durations=args.get('knownDurations', []),
                      detect_shorts=args.get('skipShorts') is True)
    elif operation == 'channelPreview':
        result = channel_preview(args['channelId'])
    elif operation == 'update':
        result = update()
    else:
        raise ValueError('Unknown runtime request.')
    return json.dumps(result)
