import argparse
import ipaddress
import math
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

import cherrypy
from cherrypy.lib.static import serve_file, serve_fileobj

from videolib.catalog import Catalog
from videolib.compatibility import DEFAULT_CAPS, PLAYBACK_TESTS
from videolib.config import Config
from videolib.jobs import Enrichment, Job
from videolib.media import Media
from videolib.saved_searches import SavedSearches
from videolib.transcode import BusyError, Transcoder, shift_webvtt


DIST = Path(__file__).resolve().parent / 'frontend' / 'dist'


def require_method(*methods):
    if cherrypy.request.method not in methods:
        cherrypy.response.headers['Allow'] = ', '.join(methods)
        raise cherrypy.HTTPError(405)


def check_host(names):
    try:
        value = cherrypy.request.headers.get('Host', '')
        host = urlsplit(f'//{value}')
        if host.netloc != value or host.username is not None or not host.hostname:
            raise ValueError
        if host.hostname.rstrip('.').lower() in names:
            return
        ipaddress.ip_address(host.hostname)
    except ValueError as exc:
        raise cherrypy.HTTPError(403, 'Use the server IP address or a hostname listed in YAML.') from exc


cherrypy.tools.lan_host = cherrypy.Tool('on_start_resource', check_host)


def mutation():
    require_method('POST')
    request = cherrypy.request
    origin = request.headers.get('Origin')
    if request.headers.get('Sec-Fetch-Site') == 'cross-site' or (origin and origin != f'{request.scheme}://{request.headers.get("Host")}'):
        raise cherrypy.HTTPError(403, 'Only same-origin requests can change app state.')
    if not isinstance(request.json, dict):
        raise cherrypy.HTTPError(400, 'Expected a JSON object.')
    return request.json


def browser_caps(value):
    if value is None:
        return DEFAULT_CAPS
    if not isinstance(value, str) or len(value) > 1024:
        raise cherrypy.HTTPError(400, 'Invalid browser capabilities.')
    return (PLAYBACK_TESTS.keys() | {'firefox'}) & set(value.split(','))


class API:
    def __init__(self, config):
        self.catalog = Catalog(config)
        self.media = Media(self.catalog)
        self.config = config
        self.scan_job = Job(self.catalog.scan)
        self.enrich_job = Job(Enrichment(self.catalog).run)
        self.transcoder = Transcoder(self.media, config)
        self.searches = SavedSearches(config.filename)

    def row(self, video_id):
        try:
            return self.catalog.get(video_id)
        except FileNotFoundError as exc:
            raise cherrypy.NotFound() from exc

    @cherrypy.expose
    @cherrypy.tools.json_out()
    def status(self):
        require_method('GET', 'HEAD')
        return {'scan': self.scan_job.get(), 'enrich': self.enrich_job.get(), 'auto_next': self.config.auto_next,
                'enrichment_enabled': self.config.enrich, 'transcoding_enabled': self.config.transcoding.enabled,
                'playback_tests': PLAYBACK_TESTS}

    @cherrypy.expose
    @cherrypy.tools.json_out()
    @cherrypy.tools.json_in()
    def scan(self):
        mutation()
        if not self.scan_job.start():
            raise cherrypy.HTTPError(409, 'Scan already running.')
        cherrypy.response.status = 202
        return self.scan_job.get()

    @cherrypy.expose
    @cherrypy.tools.json_out()
    @cherrypy.tools.json_in()
    def enrich(self):
        mutation()
        if not self.config.enrich:
            raise cherrypy.HTTPError(403, 'Enrichment is disabled in YAML.')
        if not self.enrich_job.start():
            raise cherrypy.HTTPError(409, 'Enrichment already running.')
        cherrypy.response.status = 202
        return self.enrich_job.get()

    @cherrypy.expose
    @cherrypy.tools.json_out()
    def saved_searches(self):
        require_method('GET', 'HEAD')
        cherrypy.response.headers['Cache-Control'] = 'no-store'
        try:
            return self.searches.get()
        except OSError as exc:
            raise cherrypy.HTTPError(503, 'Could not read saved searches from the YAML configuration.') from exc
        except ValueError as exc:
            raise cherrypy.HTTPError(422, str(exc)) from exc

    @cherrypy.expose
    @cherrypy.tools.json_out()
    @cherrypy.tools.json_in()
    def save_search(self):
        payload = mutation()
        if self.config.filename is None:
            raise cherrypy.HTTPError(403, 'Saved searches require a YAML configuration file.')
        try:
            return self.searches.change(payload.get('action'), payload.get('name'), payload.get('query'))
        except OSError as exc:
            raise cherrypy.HTTPError(503, 'Could not save to YAML. Check that the server can update the configuration file and its directory.') from exc
        except ValueError as exc:
            raise cherrypy.HTTPError(422, str(exc)) from exc

    @cherrypy.expose
    @cherrypy.tools.json_out()
    def videos(self, q='', view='all', caps=None):
        require_method('GET', 'HEAD')
        if not isinstance(q, str) or view not in ('all', 'series', 'movies', 'favorites', 'resume'):
            raise cherrypy.HTTPError(400, 'Invalid search or view.')
        cherrypy.response.headers['Cache-Control'] = 'no-store'
        return self.catalog.list(q, view, browser_caps(caps))

    @cherrypy.expose
    @cherrypy.tools.json_out()
    def video(self, video_id, caps=None):
        require_method('GET', 'HEAD')
        supported = browser_caps(caps)
        cherrypy.response.headers['Cache-Control'] = 'no-store'
        row = self.row(video_id)
        try:
            probe = self.media.describe(row)
        except FileNotFoundError:
            probe = {'error': 'Video is unavailable. Check the media root and rescan.',
                     'mime': '', 'video': None, 'audio': [], 'subtitles': []}
        fields = ('id', 'filename', 'title', 'year', 'series', 'genre', 'season', 'episode',
                  'episode_end', 'favorite', 'position', 'watched', 'finished')
        data = self.catalog.public(row)
        _, relative_path = self.catalog.relative_source(row)
        return {**{k: data[k] for k in fields}, 'relative_path': relative_path, 'media': probe,
                **self.catalog.media_badges(row, supported, probe),
                **self.catalog.playback_group(row, supported)}

    @cherrypy.expose
    @cherrypy.tools.json_out()
    @cherrypy.tools.json_in()
    def favorite(self, video_id):
        payload = mutation()
        if type(payload.get('favorite')) is not bool:
            raise cherrypy.HTTPError(400, 'Expected a favorite boolean.')
        self.row(video_id)
        self.catalog.favorite(video_id, payload['favorite'])
        return {'favorite': payload['favorite']}

    @cherrypy.expose
    @cherrypy.tools.json_out()
    @cherrypy.tools.json_in()
    def progress(self, video_id):
        payload = mutation()
        seconds, finished = payload.get('position'), payload.get('finished', False)
        if type(seconds) not in (int, float) or not 0 <= seconds <= 31_536_000 or not math.isfinite(seconds) or type(finished) is not bool:
            raise cherrypy.HTTPError(400, 'Invalid playback position.')
        self.row(video_id)
        watched = datetime.now(timezone.utc).isoformat()
        self.catalog.progress(video_id, 0 if finished else seconds, finished, watched)
        return {'watched': watched}

    @cherrypy.expose
    def stream(self, video_id):
        require_method('GET', 'HEAD')
        row = self.row(video_id)
        try:
            mime = self.media.probe(row)['mime']
            source = self.media.open_video(row)
        except FileNotFoundError as exc:
            raise cherrypy.NotFound() from exc
        cherrypy.request.hooks.attach('on_end_request', source.close)
        cherrypy.response.stream = True
        cherrypy.response.headers['X-Content-Type-Options'] = 'nosniff'
        return serve_fileobj(source, content_type=mime)

    @cherrypy.expose
    @cherrypy.tools.json_out()
    @cherrypy.tools.json_in()
    def convert(self, video_id):
        payload = mutation()
        if not self.config.transcoding.enabled:
            raise cherrypy.HTTPError(403, 'Transcoding is disabled in YAML.')
        profile, offset = payload.get('profile'), payload.get('offset', 0)
        audio, replace = payload.get('audio'), payload.get('replace')
        if profile not in ('hls', 'webm') or type(offset) not in (int, float) or not 0 <= offset <= 31_536_000:
            raise cherrypy.HTTPError(400, 'Invalid conversion profile or start time.')
        if audio is not None and (type(audio) is not int or audio < 0) or replace is not None and not isinstance(replace, str):
            raise cherrypy.HTTPError(400, 'Invalid audio track or session.')
        try:
            result = self.transcoder.start(self.row(video_id), profile, round(offset, 3), audio, replace)
        except BusyError as exc:
            raise cherrypy.HTTPError(409, str(exc)) from exc
        except FileNotFoundError as exc:
            if exc.filename == 'ffmpeg':
                raise cherrypy.HTTPError(503, 'FFmpeg is not installed on the server.') from exc
            raise cherrypy.HTTPError(404, 'The video file is no longer available.') from exc
        except ValueError as exc:
            raise cherrypy.HTTPError(422, str(exc)) from exc
        cherrypy.response.status = 202
        return result

    @cherrypy.expose
    @cherrypy.tools.json_out()
    def conversion(self, token):
        require_method('GET', 'HEAD')
        cherrypy.response.headers['Cache-Control'] = 'no-store'
        try:
            return self.transcoder.status(token)
        except FileNotFoundError as exc:
            raise cherrypy.HTTPError(404, 'Conversion session expired.') from exc

    @cherrypy.expose
    @cherrypy.tools.json_out()
    @cherrypy.tools.json_in()
    def stop_conversion(self, token):
        mutation()
        self.transcoder.stop(token)
        return {'stopped': True}

    def conversion_session(self, token):
        try:
            return self.transcoder.get(token)
        except FileNotFoundError as exc:
            raise cherrypy.NotFound() from exc

    @cherrypy.expose
    def converted(self, token, asset):
        require_method('GET', 'HEAD')
        job = self.conversion_session(token)
        if job.state not in ('working', 'done'):
            raise cherrypy.NotFound()
        cherrypy.response.headers['Cache-Control'] = 'no-store'
        cherrypy.response.headers['X-Content-Type-Options'] = 'nosniff'
        with self.transcoder.lock:
            if job.profile == 'hls':
                if asset == 'index.m3u8':
                    try:
                        playlist = (job.directory / asset).read_text(encoding='utf-8')
                    except FileNotFoundError as exc:
                        raise cherrypy.NotFound() from exc
                    cherrypy.response.headers['Content-Type'] = 'application/vnd.apple.mpegurl'
                    # Start at the requested source offset, not the moving live edge.
                    return playlist.replace('#EXTM3U\n', '#EXTM3U\n#EXT-X-START:TIME-OFFSET=0,PRECISE=YES\n', 1).encode()
                if re.fullmatch(r'segment-\d{6}\.ts', asset):
                    return serve_file(str(job.directory / asset), content_type='video/mp2t')
                raise cherrypy.NotFound()
            if asset != 'video.webm':
                raise cherrypy.NotFound()
            try:
                source = (job.directory / asset).open('rb')
            except FileNotFoundError as exc:
                raise cherrypy.NotFound() from exc
        cherrypy.request.hooks.attach('on_end_request', source.close)
        cherrypy.response.headers['Content-Type'] = 'video/webm'
        cherrypy.response.stream = True
        return self.transcoder.watch_webm(job, source)

    def subtitle_response(self, row, track_id, offset=0):
        try:
            text = self.media.subtitle(row, track_id)
        except FileNotFoundError as exc:
            raise cherrypy.NotFound() from exc
        except ValueError as exc:
            raise cherrypy.HTTPError(422, str(exc)) from exc
        cherrypy.response.headers['Content-Type'] = 'text/vtt; charset=utf-8'
        cherrypy.response.headers['X-Content-Type-Options'] = 'nosniff'
        return shift_webvtt(text, offset).encode('utf-8')

    @cherrypy.expose
    def subtitle(self, video_id, track_id):
        require_method('GET', 'HEAD')
        return self.subtitle_response(self.row(video_id), track_id)

    @cherrypy.expose
    def converted_subtitle(self, token, track_id):
        require_method('GET', 'HEAD')
        job = self.conversion_session(token)
        return self.subtitle_response(job.video, track_id, job.offset)


class Root:
    def __init__(self, config):
        self.api = API(config)

    @cherrypy.expose
    def index(self):
        require_method('GET', 'HEAD')
        # Revalidate the page on reload so frontend rebuilds can replace its hashed asset references.
        cherrypy.response.headers['Cache-Control'] = 'no-cache'
        return serve_file(str(DIST / 'index.html'), content_type='text/html; charset=utf-8')


def mount(config):
    cherrypy.config.update({'environment': 'production', 'log.screen': True, 'server.socket_host': config.host,
                            'server.socket_port': config.port, 'server.max_request_body_size': 65_536})
    names = {h.rstrip('.').lower() for h in ('localhost', config.host, *config.allowed_hosts)}
    root = Root(config)
    cherrypy.engine.subscribe('stop', root.api.transcoder.close, priority=10)
    return cherrypy.tree.mount(root, '/', {
        '/': {'tools.lan_host.on': True, 'tools.lan_host.names': names},
        '/assets': {'tools.staticdir.on': True, 'tools.staticdir.dir': str(DIST / 'assets')},
    })


def main():
    parser = argparse.ArgumentParser(description='Local video library for a trusted LAN')
    parser.add_argument('--config', default='config.yaml', help='YAML configuration file')
    args = parser.parse_args()
    if not (DIST / 'index.html').is_file():
        parser.error('Build the frontend first: cd frontend && npm ci && npm run build')
    try:
        config = Config.load(args.config)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    mount(config)
    cherrypy.engine.start()
    cherrypy.engine.block()


if __name__ == '__main__':
    main()
