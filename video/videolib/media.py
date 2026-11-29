import json
import math
import os
import re
import stat
import subprocess
from pathlib import Path

from .config import inside


FORMATS = 'mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,mpeg,mpegts,mpegvideo,ogg,asf,flv,srt,webvtt,ass'
TEXT_CODECS = {'subrip', 'ass', 'ssa', 'webvtt', 'mov_text', 'text'}
SIDE_EXT = {'.srt', '.vtt', '.ass', '.ssa'}
TYPE_BY_FORMAT = {'mov': 'video/mp4', 'avi': 'video/x-msvideo', 'mpeg': 'video/mpeg',
                  'mpegts': 'video/mp2t', 'ogg': 'video/ogg', 'asf': 'video/x-ms-asf', 'flv': 'video/x-flv'}
TYPE_BY_EXT = {'.mp4': 'video/mp4', '.m4v': 'video/mp4', '.mov': 'video/quicktime', '.webm': 'video/webm',
               '.mkv': 'video/x-matroska', '.avi': 'video/x-msvideo', '.ogv': 'video/ogg'}


class Media:
    def __init__(self, catalog):
        self.catalog = catalog

    def open_checked(self, path, identity=None):
        path = Path(path)
        try:
            actual = path.resolve(strict=True)
            if not inside(actual, self.catalog.config.roots):
                raise FileNotFoundError
            fd = os.open(actual, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except (OSError, RuntimeError) as exc:
            raise FileNotFoundError('Media is unavailable') from exc
        try:
            info = os.fstat(fd)
            opened = Path(os.readlink(f'/proc/self/fd/{fd}'))
            if (opened != actual or not stat.S_ISREG(info.st_mode)
                    or identity is not None and identity != (info.st_dev, info.st_ino)):
                raise FileNotFoundError('Media has changed; run Scan library')
            return os.fdopen(fd, 'rb')
        except BaseException:
            os.close(fd)
            raise

    def open_video(self, row):
        return self.open_checked(row['path'], (row['dev'], row['ino']))

    @staticmethod
    def signature(f):
        info = os.fstat(f.fileno())
        return f'{info.st_dev}:{info.st_ino}:{info.st_size}:{info.st_mtime_ns}:{info.st_ctime_ns}'

    @staticmethod
    def path_for(f):
        return f'/proc/self/fd/{f.fileno()}'

    def probe(self, row):
        with self.open_video(row) as source:
            signature = self.signature(source)
            if (cached := self.catalog.cached('probe-v4', signature)) is not None:
                return cached
            try:
                result = subprocess.run(['ffprobe', '-v', 'error', '-protocol_whitelist', 'file',
                                         '-format_whitelist', FORMATS, '-show_format', '-show_streams',
                                         '-of', 'json', self.path_for(source)], pass_fds=(source.fileno(),),
                                        capture_output=True, timeout=20, check=True)
                parsed = json.loads(result.stdout)
            except (subprocess.SubprocessError, OSError, ValueError):
                return {'mime': TYPE_BY_EXT.get(Path(row['path']).suffix.lower(), 'application/octet-stream'),
                        'format': '', 'video': None, 'audio': [], 'subtitles': [],
                        'error': 'Could not identify the media container or codecs with ffprobe.'}
        formats = parsed.get('format', {}).get('format_name', '')
        ext = Path(row['path']).suffix.lower()
        if formats.startswith('matroska'):
            mime = 'video/webm' if ext == '.webm' else 'video/x-matroska'
        elif formats.startswith('mov'):
            mime = 'video/quicktime' if ext == '.mov' else 'video/mp4'
        else:
            mime = TYPE_BY_FORMAT.get(formats.split(',')[0], TYPE_BY_EXT.get(ext, 'application/octet-stream'))
        video = None
        audio, subtitles = [], []
        for stream in parsed.get('streams', []):
            codec = stream.get('codec_name', 'unknown')
            tags = {k.lower(): v for k, v in stream.get('tags', {}).items()}
            track = {'codec': codec, 'language': tags.get('language', 'und'), 'label': tags.get('title'), 'index': stream['index']}
            match stream.get('codec_type'):
                case 'video' if not stream.get('disposition', {}).get('attached_pic') and video is None:
                    video = dict(track, width=stream.get('width'), height=stream.get('height'))
                case 'audio':
                    audio.append(dict(track, default=bool(stream.get('disposition', {}).get('default'))))
                case 'subtitle':
                    subtitles.append(dict(track, id=f'e{stream["index"]}', supported=codec in TEXT_CODECS))
        try:
            duration = float(parsed['format']['duration'])
        except (TypeError, ValueError, KeyError):
            duration = 0
        info = {'mime': mime, 'format': formats, 'video': video, 'audio': audio, 'subtitles': subtitles,
                'duration': duration if math.isfinite(duration) and duration > 0 else None,
                'error': None if video else 'No video track was found.'}
        self.catalog.cache('probe-v4', signature, info)
        return info

    def sidecars(self, row):
        path = Path(row['path'])
        try:
            candidates = sorted(path.parent.iterdir())
        except OSError:
            return []
        found = []
        for candidate in candidates:
            if candidate.suffix.lower() not in SIDE_EXT:
                continue
            if candidate.stem != path.stem and not candidate.stem.startswith(path.stem + '.'):
                continue
            try:
                with self.open_checked(candidate):
                    pass
            except FileNotFoundError:
                continue
            label = candidate.stem[len(path.stem):].lstrip('.') or 'External subtitles'
            lang = label.split('.')[0]
            found.append({'label': label, 'language': lang if re.fullmatch(r'[A-Za-z]{2,3}(?:-[A-Za-z]{2,8})?', lang) else 'und',
                          'id': f's{len(found)}', 'codec': candidate.suffix[1:], 'path': candidate, 'supported': True})
        return found

    def describe(self, row):
        info = self.probe(row)
        info['subtitles'] = info['subtitles'] + [{k: v for k, v in track.items() if k != 'path'} for track in self.sidecars(row)]
        return info

    def subtitle(self, row, track_id):
        if track_id.startswith('e'):
            track = next((t for t in self.probe(row)['subtitles'] if t['id'] == track_id and t['supported']), None)
            if track is None:
                raise FileNotFoundError('Subtitle track unavailable')
            source, mapping = self.open_video(row), f'0:{track["index"]}'
        else:
            track = next((t for t in self.sidecars(row) if t['id'] == track_id), None)
            if track is None:
                raise FileNotFoundError('Subtitle file unavailable')
            source, mapping = self.open_checked(track['path']), '0:s:0'
        with source:
            cache_key = f'{self.signature(source)}:{mapping}'
            if (cached := self.catalog.cached('webvtt-v1', cache_key)) is not None:
                return cached
            try:
                process = subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-protocol_whitelist', 'file',
                                          '-format_whitelist', FORMATS, '-i', self.path_for(source),
                                          '-map', mapping, '-c:s', 'webvtt', '-f', 'webvtt', 'pipe:1'],
                                         pass_fds=(source.fileno(),), capture_output=True, timeout=90, check=True)
            except (OSError, subprocess.SubprocessError) as exc:
                raise ValueError('Could not convert this subtitle track.') from exc
        result = process.stdout.decode('utf-8', errors='replace')
        self.catalog.cache('webvtt-v1', cache_key, result)
        return result
