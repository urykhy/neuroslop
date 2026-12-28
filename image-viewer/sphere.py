"""Local GPano projection with optional Vulkan compute and a Pillow fallback."""

import ctypes as ct
import os
import sys
import weakref
from functools import lru_cache
from math import atan2, cos, hypot, isfinite, pi, radians, sin, tan
from pathlib import Path
from xml.etree import ElementTree

import gi
from PIL import Image, ImageOps

gi.require_version('GdkPixbuf', '2.0')
from gi.repository import GdkPixbuf, GLib

MAX_FOV = 125


def metadata(source):
    raw = source.info.get('xmp') or source.info.get('XML:com.adobe.xmp')
    if not raw:
        # Older Pillow releases expose JPEG XMP only through the APP1 segments.
        prefix = b'http://ns.adobe.com/xap/1.0/\0'
        raw = next((data[len(prefix):] for tag, data in getattr(source, 'applist', ())
                    if tag == 'APP1' and data.startswith(prefix)), None)
    if not raw or len(raw) > 1024 * 1024:
        return {}
    try:
        xml = ElementTree.fromstring(raw)
    except (ElementTree.ParseError, ValueError, LookupError):
        return {}
    prefix = '{http://ns.google.com/photos/1.0/panorama/}'
    result = {}
    for node in xml.iter():
        for key, value in node.attrib.items():
            if key.startswith(prefix):
                result[key[len(prefix):]] = value
        if node.tag.startswith(prefix) and node.text:
            result[node.tag[len(prefix):]] = node.text.strip()
    return result


def tagged(data):
    projection = data.get('ProjectionType', '').strip().lower()
    if projection:
        return projection == 'equirectangular'
    return 'FullPanoWidthPixels' in data and 'FullPanoHeightPixels' in data


@lru_cache(maxsize=16384)
def is_tagged(item):
    """Cache only the header verdict, keyed by path, mtime, size and inode."""
    try:
        with Image.open(item[0]) as source:
            return tagged(metadata(source))
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return False


def load(path, *, repeat=True):
    with Image.open(path) as source:
        data = metadata(source)
        if data.get('ProjectionType', 'equirectangular').strip().lower() != 'equirectangular':
            raise ValueError('Only equirectangular panoramas are supported.')
        if not data and abs(source.width - 2 * source.height) > 2:
            raise ValueError('Choose a Google Photo Sphere or a 2:1 equirectangular image.')
        if source.width * source.height > 64_000_000 or getattr(source, 'is_animated', False):
            raise ValueError('Choose a still panorama up to 64 megapixels.')
        source.thumbnail((4096, 2048))
        photo = ImageOps.exif_transpose(source).convert('RGB')

    def number(key, default):
        value = float(data.get(key, default))
        if not isfinite(value):
            raise ValueError('Invalid panorama metadata')
        return value

    fw = number('FullPanoWidthPixels', photo.width)
    fh = number('FullPanoHeightPixels', photo.height)
    cw, ch = number('CroppedAreaImageWidthPixels', fw), number('CroppedAreaImageHeightPixels', fh)
    x, y = number('CroppedAreaLeftPixels', 0), number('CroppedAreaTopPixels', 0)
    if not (0 < cw <= fw and 0 < ch <= fh and 0 <= x <= fw - cw and 0 <= y <= fh - ch):
        raise ValueError('Invalid panorama crop dimensions')
    # Never allocate an unbounded canvas based on embedded metadata.
    width = max(2, round(min(4096, fw, fw / cw * photo.width)))
    height = width // 2
    size = max(1, round(width * (cw / fw))), max(1, round(height * (ch / fh)))
    if size != photo.size:
        photo = photo.resize(size, Image.Resampling.LANCZOS)
    texture = Image.new('RGB', (width, height))
    texture.paste(photo, (round(width * (x / fw)), round(height * (y / fh))))
    yaw = 360 * ((x + cw / 2) / fw - .5)
    if 'InitialViewHeadingDegrees' in data:
        yaw = number('InitialViewHeadingDegrees', 0) - number('PoseHeadingDegrees', 0)
    pitch = number('InitialViewPitchDegrees', 180 * (.5 - (y + ch / 2) / fh))
    return (repeated(texture) if repeat else texture), (yaw % 360, max(-90, min(90, pitch)), MAX_FOV)


def repeated(texture):
    # Only Pillow needs a second copy for interpolation across the seam.
    result = Image.new('RGB', (texture.width * 2, texture.height))
    result.paste(texture)
    result.paste(texture, (texture.width, 0))
    return result


def project(texture, bounds, yaw, pitch, fov):
    width, height = bounds
    scale = min(1, 1600 / width, 1000 / height)
    w, h = max(1, round(width * scale)), max(1, round(height * scale))
    focal = w / (2 * tan(radians(fov / 2)))
    c, s = cos(radians(pitch)), sin(radians(pitch))
    period = texture.width // 2

    def ray(i, j):
        x, y = (i - w / 2) / focal, (h / 2 - j) / focal
        z = c - y * s
        u = (.5 + yaw / 360 + atan2(x, z) / (2 * pi)) % 1
        v = .5 - atan2(s + y * c, hypot(x, z)) / pi
        return u * period, v * texture.height

    step = 18
    xs = [*range(0, w, step), w]
    top = [ray(x, 0) for x in xs]
    mesh = []
    for y in range(0, h, step):
        bottom = min(y + step, h)
        row = [ray(x, bottom) for x in xs]
        for i, x in enumerate(xs[:-1]):
            quad = top[i], row[i], row[i + 1], top[i + 1]
            us = [u for u, v in quad]
            if max(us) - min(us) > period / 2:
                quad = [(u + period if u < period / 2 else u, v) for u, v in quad]
            mesh.append(((x, y, xs[i + 1], bottom), tuple(n for corner in quad for n in corner)))
        top = row
    image = texture.transform((w, h), Image.Transform.MESH, mesh, Image.Resampling.BILINEAR)
    return w, h, image.tobytes()


@lru_cache(maxsize=1)
def vulkan_library():
    if sys.byteorder != 'little':
        return None
    try:
        lib = ct.CDLL(str(Path(__file__).resolve().with_name('_sphere_vk.so')))
        lib.sphere_create.argtypes = [ct.c_int, ct.c_int, ct.c_char_p, ct.c_size_t, ct.c_int]
        lib.sphere_create.restype = ct.c_void_p
        lib.sphere_render.argtypes = [ct.c_void_p, ct.c_int, ct.c_int] + [ct.c_float] * 4
        lib.sphere_render.restype = ct.c_void_p
        lib.sphere_destroy.argtypes = [ct.c_void_p]
        lib.sphere_destroy.restype = None
        return lib
    except (OSError, AttributeError):
        return None


class VulkanProjection:
    @classmethod
    def create(cls, texture):
        mode = os.getenv('IMAGE_VIEWER_SPHERE', 'auto')
        if mode == 'cpu':
            return None
        lib = vulkan_library()
        if not lib:
            return None
        w, h = texture.size
        pixels = texture.convert('RGBA').tobytes()
        handle = lib.sphere_create(w, h, pixels, len(pixels), mode == 'vulkan')
        return cls(lib, handle) if handle else None

    def __init__(self, lib, handle):
        self.lib = lib
        self.handle = handle
        # A queued worker retains the projection until its last dispatch finishes.
        weakref.finalize(self, lib.sphere_destroy, handle)

    def project(self, bounds, yaw, pitch, fov):
        width, height = bounds
        scale = min(1, 3840 / max(bounds), 2160 / min(bounds))
        w, h = max(1, round(width * scale)), max(1, round(height * scale))
        focal = w / (2 * tan(radians(fov / 2)))
        ptr = self.lib.sphere_render(self.handle, w, h, (yaw % 360) / 360,
                                     cos(radians(pitch)), sin(radians(pitch)), focal)
        if not ptr:
            return None
        # Copy before reusing the mapped buffer for another frame.
        return w, h, ct.string_at(ptr, w * h * 4)


class SphereView:
    def __init__(self, item):
        self.item = item
        self.texture = self.frame = self.rendered = None
        self.gpu = None
        self.pending = False
        self.yaw, self.pitch, self.fov = self.initial = (0, 0, MAX_FOV)

    def drag(self, dx, dy, width):
        self.yaw = (self.yaw - dx * self.fov / width) % 360
        self.pitch = max(-90, min(90, self.pitch + dy * self.fov / width))

    def zoom(self, factor):
        if factor:
            self.fov = max(25, min(MAX_FOV, self.fov / factor))
        else:
            self.yaw, self.pitch, self.fov = self.initial

    def prepare(self):
        texture, initial = load(self.item[0], repeat=False)
        gpu = VulkanProjection.create(texture)
        return (texture if gpu else repeated(texture)), initial, gpu

    def render(self, state):
        result = self.gpu.project(*state) if self.gpu else None
        if result is None:
            if self.gpu:
                self.gpu = None
                self.texture = repeated(self.texture)
            result = project(self.texture, *state)
        w, h, data = result
        channels = 4 if self.gpu else 3
        return GdkPixbuf.Pixbuf.new_from_bytes(GLib.Bytes.new(data), GdkPixbuf.Colorspace.RGB,
                                              channels == 4, 8, w, h, w * channels)

    def request_frame(self, viewer):
        # Coalesce pointer events: at most one projection can be in flight.
        state = (viewer.bounds, self.yaw, self.pitch, self.fov)
        if self.pending or self.rendered == state:
            return self.frame
        self.pending = True

        def ready(future):
            if viewer.sphere is not self:
                return
            self.pending = False
            if future.exception():
                viewer.toggle_sphere()
                viewer.error(future.exception())
                return
            if self.texture is None:
                self.texture, self.initial, self.gpu = future.result()
                self.zoom(0)
            else:
                self.frame = future.result()
                self.rendered = state
            viewer.update_sphere_status()
            viewer.canvas.queue_draw()

        if self.texture is None:
            viewer.submit(self.prepare, ready)
        else:
            viewer.submit(lambda: self.render(state), ready)
        return self.frame
