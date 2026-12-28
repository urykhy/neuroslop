"""One cooperative, low-priority metadata reader for opted-in bookmarks."""

import json
import os
import subprocess
import threading
import time
from concurrent.futures import CancelledError, ThreadPoolExecutor
from datetime import datetime

from gi.repository import GLib
from PIL import Image

from catalog import Catalog, HEADER_ERROR
import images
import geography
import sphere


def lower_priority():
    # Apply both settings to this Linux thread only, never the GTK or decode threads.
    tid = threading.get_native_id()
    try:
        os.setpriority(os.PRIO_PROCESS, tid, 15)
        subprocess.run(['ionice', '-c', '3', '-p', str(tid)], stderr=subprocess.DEVNULL, timeout=2)
    except (OSError, subprocess.TimeoutExpired):
        pass  # The cooperative pause also works without ionice.


def read_header(item):
    date = datetime.fromtimestamp(item[1] // 1_000_000_000)
    with Image.open(item[0]) as source:
        exif = source.getexif()
        extra = exif.get_ifd(34665)
        orientation = exif.get(274, 1)
        width, height = source.size[::-1] if orientation in (5, 6, 7, 8) else source.size
        details = {'orientation': orientation, 'gps': images.coordinates(exif.get_ifd(34853))}
        for key, tag in [('make', 271), ('camera', 272), ('lens', 42036), ('taken', 36867)]:
            value = extra.get(tag) or exif.get(tag)
            if value:
                details[key] = str(value).strip('\0 ')
        if 'taken' in details:
            try:
                date = datetime.strptime(details['taken'][:10], '%Y:%m:%d')
            except ValueError:
                pass
        return dict(year=date.year, month=date.month, width=width, height=height,
                    sphere=sphere.tagged(sphere.metadata(source)), details=json.dumps(details),
                    **images.gps_fields(details['gps']))


class Job:
    def __init__(self, root, rebuild=False):
        self.root = root
        self.rebuild = rebuild
        self.allowed = threading.Event()
        self.cancelled = threading.Event()
        self.total = self.done = self.errors = 0
        self.commits = 0
        self.discovering = True

    def cancel(self):
        self.cancelled.set()
        self.allowed.set()

    def is_set(self):
        # Catalog checks this token between directories, entries and stat calls.
        self.allowed.wait()
        return self.cancelled.is_set()

    def run(self, index_locations=True):
        if self.is_set():
            return
        with Catalog(images.CACHE, images.FORMATS, self, background=True) as index, geography.offline(index_locations) as resolver:
            if not index.db:
                raise OSError('Search index unavailable')
            todo = []
            last_commit = time.monotonic()

            def checkpoint():
                nonlocal last_commit
                if len(index.pending) < 64 and time.monotonic() - last_commit < 5 and self.allowed.is_set():
                    return
                index.flush()
                if not index.db:
                    raise OSError('Cannot save search index')
                self.commits += 1
                last_commit = time.monotonic()

            for _, files in index.listings(self.root, verify=True):
                if not index.db:
                    raise OSError('Search index unavailable')
                for item in files:
                    self.total += 1
                    if self.rebuild or item not in index.complete:
                        todo.append(item)
                    else:
                        meta = index.metadata.get(item)
                        if resolver and meta and meta.gps:
                            index.check()
                            token = resolver.token(meta.gps, meta.place)
                            if token != meta.place:
                                index.remember(item, place=token)
                                checkpoint()
                        self.done += 1
                        self.errors += index.complete[item]
                index.complete.clear()
                index.metadata.clear()
            self.discovering = False
            for item in todo:
                index.check()
                try:
                    values = read_header(item)
                except (FileNotFoundError, PermissionError):
                    # A moved file or temporarily offline disk is not a corrupt image.
                    self.errors += 1
                    self.done += 1
                    continue
                except (OSError, ValueError, SyntaxError, TypeError, ArithmeticError, Image.DecompressionBombError):
                    # Remember bad headers separately from photos with no EXIF.
                    values = dict(details=HEADER_ERROR, gps_known=True)
                    self.errors += 1
                if resolver and values.get('latitude') is not None:
                    values['place'] = resolver.token((values['latitude'], values['longitude']))
                index.remember(item, **values)
                index.metadata.pop(item, None)
                self.done += 1
                checkpoint()
                if self.cancelled.wait(.02):
                    raise CancelledError()
            index.flush()
            if not index.db:
                raise OSError('Cannot save search index')


class Indexer:
    idle_delay = 3
    interval = 30 * 60
    progress_interval = 5

    def __init__(self, viewer):
        self.viewer = viewer
        self.pool = ThreadPoolExecutor(max_workers=1, initializer=lower_priority)
        self.queue = []
        self.active = None
        self.paused = False
        self.next_check = {}
        self.timer = None
        self.periodic = None
        self.message = ''
        self.last_progress = self.seen_commits = 0
        self.resume_at = time.monotonic() + self.idle_delay

    def sync(self):
        roots = self.viewer.indexed
        self.queue = [job for job in self.queue if job.root in self.viewer.saved]
        self.next_check = {p: due for p, due in self.next_check.items() if p in roots}
        if self.active and self.active.root not in self.viewer.saved:
            self.active.cancel()
        for path in self.viewer.saved:
            if path in roots and path not in self.next_check:
                self.enqueue(path)
        if roots and not self.periodic:
            self.periodic = GLib.timeout_add_seconds(60, self.check_due)
        elif not roots and self.periodic:
            GLib.source_remove(self.periodic)
            self.periodic = None
        self.ensure_timer()

    def check_due(self):
        for root, due in list(self.next_check.items()):
            if time.monotonic() >= due:
                self.enqueue(root)
        return True

    def refresh_locations(self):
        if self.active:
            self.active.cancel()
            self.queue.insert(0, Job(self.active.root, self.active.rebuild))
        for root in self.viewer.indexed:
            if not any(job.root == root for job in self.queue):
                self.enqueue(root)

    def enqueue(self, path, now=False, rebuild=False):
        if self.active and self.active.root == path:
            if not rebuild and not self.active.cancelled.is_set():
                if now:
                    self.resume()
                return
            self.active.cancel()
        self.queue = [job for job in self.queue if job.root != path]
        job = Job(path, rebuild)
        if path in self.viewer.indexed:
            self.next_check[path] = float('inf')
        if now:
            if self.active and not self.active.cancelled.is_set():
                # Checkpoint the old job, then return to it after this request.
                self.active.cancel()
                self.queue.insert(0, Job(self.active.root, self.active.rebuild))
            self.queue.insert(0, job)
            self.resume()
        else:
            self.queue.append(job)
        self.ensure_timer()

    def remove(self, path):
        self.queue = [job for job in self.queue if job.root != path]
        if self.active and self.active.root == path:
            self.active.cancel()
        self.next_check.pop(path, None)

    def ensure_timer(self):
        if not self.timer and (self.queue or self.active):
            self.timer = GLib.timeout_add(250, self.tick)

    def activity(self):
        self.resume_at = time.monotonic() + self.idle_delay
        if self.active and not self.active.cancelled.is_set():
            self.active.allowed.clear()

    def resume(self):
        self.paused = False
        self.resume_at = 0

    def toggle_pause(self):
        if self.paused:
            self.resume()
        else:
            self.paused = True
            self.activity()

    def update_geography(self, job):
        viewer = self.viewer
        viewer.cache_usage.refresh_geography()
        if viewer.folder and (viewer.folder.is_relative_to(job.root) or job.root.is_relative_to(viewer.folder)):
            viewer.side.places.refresh(progressive=True)

    def tick(self):
        viewer = self.viewer
        now = time.monotonic()
        if self.active and self.future.done():
            job = self.active
            self.active = None
            if not job.cancelled.is_set():
                error = self.future.exception()
                result = str(error) if error else f'{job.done:,} checked · {job.errors:,} unreadable'
                self.message = f'{viewer.bookmark_names.get(job.root) or job.root.name}: {result}'
                if job.root in viewer.indexed:
                    self.next_check[job.root] = now + self.interval
            self.update_geography(job)
        player = viewer.player
        if viewer.busy or viewer.pending or viewer.side.count_cancel or (player.frame and not player.paused and not player.finished):
            self.activity()
        if not self.active and self.queue and not self.paused and now >= self.resume_at:
            self.active = self.queue.pop(0)
            self.last_progress = now
            self.seen_commits = 0
            self.future = self.pool.submit(self.active.run, viewer.index_locations)
        if (self.active and self.active.commits != self.seen_commits
                and now - self.last_progress >= self.progress_interval):
            self.seen_commits = self.active.commits
            self.last_progress = now
            self.update_geography(self.active)
        if self.active and not self.paused and now >= self.resume_at:
            self.active.allowed.set()
        viewer.cache_usage.update_index(self)
        if not (self.queue or self.active):
            self.timer = None
            return False
        return True

    def close(self):
        if self.periodic:
            GLib.source_remove(self.periodic)
        if self.timer:
            GLib.source_remove(self.timer)
        if self.active:
            self.active.cancel()
        self.pool.shutdown(wait=False, cancel_futures=True)
