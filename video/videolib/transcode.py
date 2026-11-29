import logging
import math
import re
import shutil
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from .media import FORMATS


LOG = logging.getLogger(__name__)


class BusyError(Exception):
    pass


@dataclass
class Session:
    token: str
    video: dict
    profile: str
    offset: float
    audio: int | None
    video_track: int
    directory: Path
    encoder: str
    touched: float
    process: subprocess.Popen | None = None
    state: str = 'working'
    error: str | None = None
    note: str | None = None

    @property
    def entry(self):
        return 'index.m3u8' if self.profile == 'hls' else 'video.webm'

    def ready(self):
        path = self.directory / self.entry
        try:
            return path.stat().st_size > 0
        except FileNotFoundError:
            return False

    def describe(self):
        return {'id': self.token, 'profile': self.profile, 'offset': self.offset, 'state': self.state,
                'url': f'/api/converted/{self.token}/{self.entry}' if self.ready() and self.state in ('working', 'done') else None,
                'encoder': self.encoder, 'note': self.note, 'error': self.error}


class Transcoder:
    """One expiring conversion per server, with files isolated from the media roots."""

    def __init__(self, media, config):
        self.media = media
        self.settings = config.transcoding
        self.data = config.data
        self.session = None
        self.lock = threading.Lock()
        self.closed = False
        self.worker = None

    def command(self, job, source):
        args = ['ffmpeg', '-hide_banner', '-nostdin', '-loglevel', 'error', '-y',
                '-protocol_whitelist', 'file', '-format_whitelist', FORMATS]
        if job.offset:
            args += ['-ss', str(job.offset)]
        args += ['-readrate', '2', '-readrate_initial_burst', '8',
                 '-i', self.media.path_for(source), '-map', f'0:{job.video_track}']
        if job.audio is not None:
            args += ['-map', f'0:{job.audio}', '-ac', '2']
        # Limit height and preserve the decoded timestamps; VC-1 sources can report a misleading rate.
        max_height = 1080 if job.profile == 'hls' else 720
        args += ['-vf', f"scale=-2:'min({max_height},trunc(ih/2)*2)'", '-pix_fmt', 'yuv420p',
                 '-fps_mode', 'vfr', '-threads', '4', '-c:v', job.encoder]
        bitrate = self.settings.video_bitrate_kbps
        if job.profile == 'hls':
            args += ['-preset', 'p4' if job.encoder == 'h264_nvenc' else 'veryfast',
                     '-b:v', f'{bitrate}k', '-maxrate', f'{bitrate * 3 // 2}k', '-bufsize', f'{bitrate * 2}k',
                     '-force_key_frames', 'expr:gte(t,n_forced*2)', '-g', '120',
                     '-c:a', 'aac', '-b:a', '160k', '-f', 'hls', '-hls_time', '2',
                     '-hls_playlist_type', 'event', '-hls_flags', 'independent_segments+temp_file',
                     '-hls_segment_filename', 'segment-%06d.ts', job.entry]
        else:
            args += ['-deadline', 'realtime', '-cpu-used', '6', '-lag-in-frames', '0',
                     '-b:v', f'{min(bitrate, 2500)}k', '-c:a', 'libopus', '-b:a', '128k',
                     '-f', 'webm', '-live', '1', '-cluster_time_limit', '1000', '-flush_packets', '1', job.entry]
        return args

    def launch(self, job):
        with self.media.open_video(job.video) as source, (job.directory / 'ffmpeg.log').open('wb') as log:
            job.process = subprocess.Popen(self.command(job, source), cwd=job.directory,
                                           pass_fds=(source.fileno(),), stdout=subprocess.DEVNULL, stderr=log)

    def start(self, row, profile, offset, audio, replace):
        info = self.media.probe(row)
        if not info['video'] or info['error']:
            raise ValueError('Could not identify a video stream to convert.')
        if info['duration'] and offset >= info['duration']:
            raise ValueError('Start time must be before the end of the video.')
        if audio is None and info['audio']:
            primary = next((track for track in info['audio'] if track.get('default')), info['audio'][0])
            audio = primary['index']
        elif audio is not None and all(track['index'] != audio for track in info['audio']):
            raise ValueError('Unknown audio track.')
        with self.lock:
            if self.closed:
                raise BusyError('The conversion service is shutting down.')
            self.check()
            if self.session:
                if self.session.token != replace:
                    raise BusyError('Another conversion session is active. Try again after it stops.')
                self.remove(self.session)
            directory = Path(tempfile.mkdtemp(prefix='conversion-', dir=self.data))
            encoder = 'libvpx' if profile == 'webm' else ('h264_nvenc' if self.settings.h264_encoder == 'nvenc' else 'libx264')
            job = Session(uuid4().hex, row, profile, offset, audio, info['video']['index'], directory, encoder, time.monotonic())
            try:
                self.launch(job)
            except BaseException:
                shutil.rmtree(directory, ignore_errors=True)
                raise
            self.session = job
            if self.worker is None:
                self.worker = threading.Thread(target=self.monitor, name='transcode-monitor', daemon=True)
                self.worker.start()
            return job.describe()

    @staticmethod
    def kill(job):
        process = job.process
        if process and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()

    def remove(self, job):
        job.state = 'stopped'
        self.kill(job)
        self.session = None
        shutil.rmtree(job.directory, ignore_errors=True)

    def check(self):
        """Called with the lock held, including when a client polls progress."""
        job = self.session
        if job is None:
            return
        if time.monotonic() - job.touched > self.settings.idle_seconds:
            self.remove(job)
            return
        if job.state != 'working':
            return
        size = 0
        for path in job.directory.iterdir():
            try:
                size += path.stat().st_size
            except FileNotFoundError:
                continue  # A segment was published by atomic rename.
        if size > self.settings.cache_limit_mib * 1024 * 1024:
            self.kill(job)
            job.state, job.error = 'failed', 'The conversion cache limit was reached. Restart at a later position or raise the limit in YAML.'
            return
        result = job.process.poll()
        if result is None:
            return
        if result == 0 and job.ready():
            job.state = 'done'
            return
        with (job.directory / 'ffmpeg.log').open('rb') as log:
            log.seek(max(0, log.seek(0, 2) - 4096))
            LOG.warning('FFmpeg %s did not complete (exit %s): %s', job.encoder, result, log.read().decode(errors='replace'))
        if job.encoder == 'h264_nvenc' and not job.ready():
            for path in job.directory.iterdir():
                path.unlink()
            job.encoder = 'libx264'
            job.note = 'NVENC could not start; using software H.264 encoding.'
            try:
                self.launch(job)
                return
            except OSError:
                LOG.exception('Could not start software fallback')
        job.state, job.error = 'failed', 'FFmpeg could not convert this video. See the server log for details.'

    def monitor(self):
        while True:
            time.sleep(.25)
            with self.lock:
                if self.closed:
                    return
                try:
                    self.check()
                except OSError:
                    # FFmpeg can rename a temporary segment during a size check.
                    LOG.debug('Could not examine conversion files this cycle', exc_info=True)

    def get(self, token):
        with self.lock:
            job = self.session
            if not job or job.token != token:
                raise FileNotFoundError('Conversion session expired.')
            job.touched = time.monotonic()
            return job

    def status(self, token):
        job = self.get(token)
        with self.lock:
            try:
                self.check()
            except FileNotFoundError:
                pass
            return job.describe()

    def stop(self, token):
        with self.lock:
            if self.session and self.session.token == token:
                self.remove(self.session)

    def close(self):
        with self.lock:
            self.closed = True
            if self.session:
                self.remove(self.session)

    @staticmethod
    def watch_webm(job, source):
        with source:
            while job.state not in ('failed', 'stopped'):
                data = source.read(65536)
                if data:
                    yield data
                elif job.state == 'done':
                    return
                else:
                    time.sleep(.1)


def shift_webvtt(text, offset):
    """Shift FFmpeg-generated WebVTT cues to the conversion's relative timeline."""
    if not offset:
        return text

    def millis(stamp):
        total = 0
        for part in stamp.split(':'):
            total = 60 * total + float(part)
        return round(total * 1000)

    def timestamp(ms):
        seconds, fraction = divmod(ms, 1000)
        minutes, seconds = divmod(seconds, 60)
        hours, minutes = divmod(minutes, 60)
        return f'{hours:02}:{minutes:02}:{seconds:02}.{fraction:03}'

    blocks = []
    offset_ms = math.floor(offset * 1000)
    for block in re.split(r'\n\n+', text):
        match = re.search(r'(?m)^([\d:.]+) --> ([\d:.]+)', block)
        if match:
            start, end = (millis(stamp) - offset_ms for stamp in match.groups())
            if end <= 0:
                continue
            block = block[:match.start()] + f'{timestamp(max(0, start))} --> {timestamp(end)}' + block[match.end():]
        blocks.append(block)
    return '\n\n'.join(blocks) + '\n'
