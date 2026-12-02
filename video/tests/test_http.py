import json
import shutil
import socket
import subprocess
import sys
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

from videolib.catalog import Catalog
from videolib.config import Config
from videolib.media import Media


PROJECT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which('ffmpeg') and (PROJECT / 'frontend/dist/index.html').is_file(),
                     'Requires ffmpeg and the built frontend')
class HTTPTests(unittest.TestCase):
    def test_embedded_text_subtitle_and_audio_probe(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            media_root = folder / 'media'
            media_root.mkdir()
            captions = folder / 'text.srt'
            captions.write_text('1\n00:00:00,000 --> 00:00:01,000\nEmbedded caption\n')
            video = media_root / 'Sample.mkv'
            subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'color=s=96x64:r=10',
                            '-f', 'lavfi', '-i', 'sine=440', '-f', 'lavfi', '-i', 'sine=880', '-i', str(captions),
                            '-t', '1', '-map', '0:v', '-map', '1:a', '-map', '2:a', '-map', '3:s',
                            '-c:v', 'libx264', '-c:a', 'aac', '-c:s', 'srt', '-metadata:s:a:1', 'language=eng',
                            '-disposition:a:0', '0', '-disposition:a:1', 'default',
                            str(video)], check=True)
            catalog = Catalog(Config((media_root,), folder / 'data'))
            catalog.scan()
            row = catalog.get(catalog.list()[0]['id'])
            media = Media(catalog)
            info = media.describe(row)
            self.assertEqual([track['language'] for track in info['audio']], ['und', 'eng'])
            self.assertEqual([track['default'] for track in info['audio']], [False, True])
            self.assertEqual(len(info['subtitles']), 1)
            self.assertIn('Embedded caption', media.subtitle(row, info['subtitles'][0]['id']))

    def test_manual_scan_media_bytes_captions_playback_state_and_host_validation(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            media = folder / 'media'
            media.mkdir()
            nested = media / 'Sci-Fi Archive' / 'Season One'
            nested.mkdir(parents=True)
            video = nested / 'Test Show S01E01.mp4'
            alternate = media / 'Catalog Alias'
            alternate.mkdir()
            (alternate / 'Shared Clip.mp4').symlink_to(video)
            subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'color=s=128x72:r=24',
                            '-t', '2', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-movflags', '+faststart', str(video)], check=True)
            sidecar = video.with_suffix('.en.srt')
            sidecar.write_text('1\n00:00:00,000 --> 00:00:01,000\nTest phrase\n')
            original = video.read_bytes(), video.stat().st_mtime_ns, sidecar.read_bytes(), sidecar.stat().st_mtime_ns
            outside = folder / 'private.mp4'
            outside.write_bytes(b'not in a media root')
            (media / 'outside.mp4').symlink_to(outside)
            with socket.socket() as allocated:
                allocated.bind(('127.0.0.1', 0))
                port = allocated.getsockname()[1]
            config = folder / 'config.yaml'
            config.write_text(f'# Original settings\nmedia_roots: [./media]\nport: {port}\ntranscoding:\n  enabled: true\n')
            base = f'http://127.0.0.1:{port}'
            opener = build_opener(ProxyHandler({}))

            def call(route, payload=None, headers=None):
                headers = dict(headers or {})
                if payload is not None:
                    headers['Content-Type'] = 'application/json'
                data = json.dumps(payload).encode() if payload is not None else None
                req = Request(base + route, data=data, headers=headers)
                with opener.open(req, timeout=4) as resp:
                    return resp.status, resp.headers, resp.read()

            def request_json(route, body=None):
                return json.loads(call('/api/' + route, body)[2])

            with (folder / 'server.log').open('w+') as log:
                process = subprocess.Popen([sys.executable, str(PROJECT / 'main.py'), '--config', str(config)],
                                           stdout=log, stderr=log)
                try:
                    for _ in range(100):
                        try:
                            _, headers, html = call('/')
                            self.assertIn(b'<title>Local Video Library</title>', html)
                            self.assertEqual(headers['Cache-Control'], 'no-cache')
                            break
                        except URLError:
                            if process.poll() is not None:
                                break
                            time.sleep(.05)
                    else:
                        self.fail('Server did not start')
                    if process.poll() is not None:
                        log.seek(0)
                        self.fail(log.read())
                    with self.assertRaises(HTTPError) as failed:
                        call('/api/videos', headers={'Host': 'unconfigured.example'})
                    self.assertEqual(failed.exception.code, 403)
                    self.assertEqual(request_json('videos'), [])
                    search = {'action': 'save', 'name': 'Direct clips', 'query': '72p -transcoding'}
                    self.assertEqual(request_json('saved_searches'), {'enabled': True, 'entries': []})
                    with self.assertRaises(HTTPError) as failed:
                        call('/api/save_search', search, {'Origin': 'https://other.site'})
                    self.assertEqual(failed.exception.code, 403)
                    expected = [{'name': 'Direct clips', 'query': '72p -transcoding'}]
                    self.assertEqual(request_json('save_search', search)['entries'], expected)
                    self.assertEqual(request_json('saved_searches')['entries'], expected)
                    text = config.read_text(encoding='utf-8')
                    self.assertIn('# Original settings\nmedia_roots: [./media]', text)
                    self.assertIn('saved_searches:', text)
                    self.assertEqual(request_json('save_search', {'action': 'delete', 'name': 'Direct clips'})['entries'], [])
                    status = request_json('status')
                    self.assertNotIn('enrich', status)
                    self.assertNotIn('enrichment_enabled', status)
                    with self.assertRaises(HTTPError) as failed:
                        call('/api/enrich', {})
                    self.assertEqual(failed.exception.code, 404)
                    with self.assertRaises(HTTPError) as failed:
                        call('/api/scan', {}, {'Origin': 'https://other.site'})
                    self.assertEqual(failed.exception.code, 403)
                    self.assertEqual(call('/api/scan', {})[0], 202)
                    for _ in range(60):
                        status = request_json('status')
                        if status['scan']['status'] != 'running':
                            break
                        time.sleep(.05)
                    self.assertEqual(status['scan']['status'], 'done', status)
                    rows = request_json('videos')
                    self.assertEqual(len(rows), 1)
                    video_id = rows[0]['id']
                    self.assertEqual(rows[0]['directory'], 'Sci-Fi Archive/Season One')
                    self.assertEqual(rows[0]['quality'], '72p · H.264')
                    self.assertEqual(rows[0]['playback'], 'direct')
                    self.assertEqual(rows[0]['disk_size'], video.stat().st_blocks * 512)
                    self.assertAlmostEqual(rows[0]['duration'], 2.0, places=2)
                    for query in ('Sci-Fi%20Archive/Season%20One%20h264', 'Catalog%20Alias/Shared%20Clip%2072p', '128x72%20x264'):
                        self.assertEqual([r['id'] for r in request_json('videos?q=' + query)], [video_id])
                    self.assertEqual(request_json('videos?q=transcoding'), [])
                    self.assertEqual(request_json('videos?q=72p%20-transcoding')[0]['id'], video_id)
                    self.assertEqual(request_json('videos?q=transcoding%2072p&caps=')[0]['playback'], 'transcoding')
                    self.assertEqual(request_json('videos?q=-transcoding&caps='), [])
                    detail = request_json(f'video/{video_id}')
                    self.assertEqual(detail['relative_path'], 'Sci-Fi Archive/Season One/Test Show S01E01.mp4')
                    self.assertIsNone(detail['watched'])
                    self.assertEqual(detail['media']['video']['codec'], 'h264', detail)
                    self.assertAlmostEqual(detail['media']['duration'], 2.0, places=2)
                    status, headers, content = call(f'/api/stream/{video_id}', headers={'Range': 'bytes=13-39'})
                    self.assertEqual(status, 206)
                    self.assertEqual(headers['Content-Range'], f'bytes 13-39/{len(original[0])}')
                    self.assertEqual(content, original[0][13:40])
                    self.assertEqual(call(f'/api/stream/{video_id}')[2], original[0])
                    with self.assertRaises(HTTPError) as failed:
                        call(f'/api/stream/{video_id}', headers={'Range': 'bytes=99999999-'})
                    self.assertEqual(failed.exception.code, 416)
                    caption_id = detail['media']['subtitles'][0]['id']
                    status, headers, captions = call(f'/api/subtitle/{video_id}/{caption_id}')
                    self.assertEqual(status, 200)
                    self.assertEqual(headers.get_content_type(), 'text/vtt')
                    self.assertIn(b'Test phrase', captions)
                    self.assertEqual(call(f'/api/subtitle/{video_id}/{caption_id}')[2], captions)
                    self.assertEqual(request_json(f'favorite/{video_id}', {'favorite': True}), {'favorite': True})
                    received = request_json(f'progress/{video_id}', {'position': 1.25})['watched']
                    self.assertEqual(request_json('videos?view=resume')[0]['watched'], received)
                    self.assertEqual(request_json(f'video/{video_id}')['position'], 1.25)
                    received = request_json(f'progress/{video_id}', {'position': 2, 'finished': True})['watched']
                    self.assertEqual(request_json('videos?view=resume'), [])
                    self.assertEqual(request_json(f'video/{video_id}')['watched'], received)

                    with self.assertRaises(HTTPError) as failed:
                        request_json(f'convert/{video_id}', {'profile': 'hls', 'audio': 99})
                    self.assertEqual(failed.exception.code, 422)
                    replacement = None
                    for profile in ('hls', 'webm'):
                        session = request_json(f'convert/{video_id}', {'profile': profile, 'offset': 0.25, 'replace': replacement})
                        token = session['id']
                        if replacement:
                            with self.assertRaises(HTTPError) as failed:
                                request_json(f'conversion/{replacement}')
                            self.assertEqual(failed.exception.code, 404)
                        with self.assertRaises(HTTPError) as failed:
                            request_json(f'convert/{video_id}', {'profile': profile})
                        self.assertEqual(failed.exception.code, 409)
                        for _ in range(100):
                            session = request_json(f'conversion/{token}')
                            if session['state'] != 'working':
                                break
                            time.sleep(.05)
                        self.assertEqual(session['state'], 'done', session)
                        self.assertEqual(session['offset'], .25)
                        _, headers, converted = call(session['url'])
                        if profile == 'hls':
                            self.assertIn(session['encoder'], ('h264_nvenc', 'libx264'))
                            self.assertEqual(headers.get_content_type(), 'application/vnd.apple.mpegurl')
                            self.assertIn(b'#EXT-X-START:TIME-OFFSET=0', converted)
                            self.assertIn(b'#EXT-X-ENDLIST', converted)
                            segment = next(line for line in converted.decode().splitlines() if line.endswith('.ts'))
                            self.assertEqual(call(f'/api/converted/{token}/{segment}')[2][0], 0x47)
                        else:
                            self.assertEqual(headers.get_content_type(), 'video/webm')
                            self.assertTrue(converted.startswith(b'\x1a\x45\xdf\xa3'))
                        shifted = call(f'/api/converted_subtitle/{token}/{caption_id}')[2]
                        self.assertIn(b'00:00:00.000 --> 00:00:00.750', shifted)
                        with self.assertRaises(HTTPError) as failed:
                            call(f'/api/converted/{token}/ffmpeg.log')
                        self.assertEqual(failed.exception.code, 404)
                        replacement = token
                    self.assertEqual(request_json(f'stop_conversion/{token}', {}), {'stopped': True})
                    self.assertEqual(list((folder / 'app-data').glob('conversion-*')), [])
                    self.assertEqual((video.read_bytes(), video.stat().st_mtime_ns, sidecar.read_bytes(), sidecar.stat().st_mtime_ns), original)
                    video.unlink()
                    video.symlink_to(outside)
                    with self.assertRaises(HTTPError) as failed:
                        call(f'/api/stream/{video_id}')
                    self.assertEqual(failed.exception.code, 404)
                finally:
                    process.terminate()
                    process.wait(timeout=8)
