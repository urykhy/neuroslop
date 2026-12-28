import hashlib
import json
import os
import re
import shutil
from concurrent.futures import CancelledError
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Event

from PIL import Image, ImageOps
from PIL.PngImagePlugin import PngInfo
from gi.repository import Gio, GLib
from catalog import Catalog, location_counts
import background
import geography
import sphere


FORMATS = {'.png', '.jpg', '.jpeg', '.bmp', '.webp', '.gif', '.tif', '.tiff'}
CACHE = Path(os.getenv('XDG_CACHE_HOME') or Path.home() / '.cache') / 'image-viewer'
CONFIG = Path(os.getenv('XDG_CONFIG_HOME') or Path.home() / '.config') / 'image-viewer'


SORTS = ('Name', 'Modified', 'File size', 'Dimensions')


def thumbnail_usage():
    """Count completed thumbnail files, excluding temporary files and links."""
    count = size = 0
    try:
        entries = os.scandir(CACHE)
    except FileNotFoundError:
        return 0, 0
    with entries:
        for entry in entries:
            if not entry.name.endswith('.png') or not entry.is_file(follow_symlinks=False):
                continue
            try:
                size += entry.stat(follow_symlinks=False).st_size
                count += 1
            except FileNotFoundError:
                continue  # The cache can be cleared during a scan.
    return count, size


def dimensions(path):
    with Image.open(path) as source:
        return source.size[::-1] if source.getexif().get(274) in (5, 6, 7, 8) else source.size


def image_files(folder, recursive=True, cancelled=None):
    """Yield direct files first, then descendants, without following directory links."""
    pending = [folder]
    while pending:
        if cancelled and cancelled.is_set():
            raise CancelledError()
        directory = pending.pop()
        children = []
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    if cancelled and cancelled.is_set():
                        raise CancelledError()
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            if recursive and Path(entry.path) != CACHE:
                                children.append(Path(entry.path))
                        elif os.path.splitext(entry.name)[1].lower() in FORMATS and entry.is_file():
                            stat = entry.stat()
                            yield (Path(entry.path), stat.st_mtime_ns, stat.st_size, stat.st_ino)
                    except OSError:
                        continue
        except OSError:
            if directory == folder:
                raise
        pending.extend(reversed(children))


def subdirectories(folder, first_only=False, cancelled=None):
    paths = []
    with os.scandir(folder) as entries:
        for entry in entries:
            if cancelled and cancelled.is_set():
                raise CancelledError()
            child = Path(entry.path)
            try:
                if child != CACHE and entry.is_dir(follow_symlinks=False) and next(image_files(child, cancelled=cancelled), None):
                    paths.append(child)
                    if first_only:
                        break
            except OSError:
                continue
    return sorted(paths, key=lambda p: (p.name.casefold(), p.name))


def has_subfolders(folder, cancelled=None):
    try:
        return bool(subdirectories(folder, first_only=True, cancelled=cancelled))
    except OSError:
        return False


def scan(folder, recursive=False, sort='Name', descending=False, cancelled=None, subfolders=None,
         sphere_filter=False, refresh=True):
    recursive = recursive or sphere_filter
    with Catalog(CACHE, FORMATS, cancelled) as index:
        items = list(index.files(folder, recursive, refresh, verify=sphere_filter or sort == 'Dimensions'))
        result = filter_and_sort(items, sort, descending, index, sphere_filter)
    if subfolders is not None:
        if recursive:
            children = set()
            for item in items:
                if cancelled and cancelled.is_set():
                    raise CancelledError()
                if item[0].parent != folder:
                    children.add(folder / item[0].relative_to(folder).parts[0])
            subfolders.extend(sorted(children, key=lambda p: (p.name.casefold(), p.name)))
        else:
            subfolders.extend(subdirectories(folder, cancelled=cancelled))
    return result


def directory_counts(root, cancelled, refresh=False):
    with Catalog(CACHE, FORMATS, cancelled) as index:
        return roll_up_counts(dict(index.listings(root, refresh=refresh, count_only=True)), root)


def roll_up_counts(counts, root):
    for folder in sorted(counts, key=lambda p: len(p.parts), reverse=True):
        if folder != root and folder.parent in counts:
            counts[folder.parent] += counts[folder]
    return counts


def match_counts(root, items):
    counts = {root: 0}
    for item in items:
        folder = item[0].parent
        counts[folder] = counts.get(folder, 0) + 1
    for folder in list(counts):
        while folder != root and folder.parent not in counts:
            folder = folder.parent
            counts[folder] = 0
    return roll_up_counts(counts, root)


MONTHS = {name: month for month, names in enumerate((
    'january jan январь января янв', 'february feb февраль февраля фев',
    'march mar март марта мар', 'april apr апрель апреля апр', 'may май мая',
    'june jun июнь июня июн', 'july jul июль июля июл', 'august aug август августа авг',
    'september sep sept сентябрь сентября сен сент', 'october oct октябрь октября окт',
    'november nov ноябрь ноября ноя', 'december dec декабрь декабря дек',
), 1) for name in names.split()}


def exif_month(exif, item):
    taken = exif.get_ifd(34665).get(36867) or exif.get(36867)
    if taken:
        try:
            date = datetime.strptime(str(taken)[:10], '%Y:%m:%d')
            return date.year, date.month
        except ValueError:
            pass
    date = datetime.fromtimestamp(item[1] // 1_000_000_000)
    return date.year, date.month


@lru_cache(maxsize=32768)
def capture_month(item):
    try:
        with Image.open(item[0]) as source:
            return exif_month(source.getexif(), item)
    except (OSError, ValueError, TypeError, SyntaxError, Image.DecompressionBombError):
        pass
    date = datetime.fromtimestamp(item[1] // 1_000_000_000)
    return date.year, date.month


def gps_fields(gps):
    lat, lon = gps or (None, None)
    return dict(gps_known=True, latitude=lat, longitude=lon)


def photo_location(index, item, resolver):
    meta = index.metadata.get(item)
    if not meta or not meta.gps_known:
        try:
            with Image.open(item[0]) as source:
                exif = source.getexif()
                gps = coordinates(exif.get_ifd(34853))
                year, month = exif_month(exif, item)
                w, h = source.size[::-1] if exif.get(274) in (5, 6, 7, 8) else source.size
                index.remember(item, year=year, month=month, width=w, height=h,
                               sphere=sphere.tagged(sphere.metadata(source)))
        except (OSError, ValueError, SyntaxError, TypeError, Image.DecompressionBombError):
            gps = None
        index.remember(item, **gps_fields(gps))
        meta = index.metadata[item]
    if not meta.gps or not resolver:
        return meta.gps, {}
    token = resolver.token(meta.gps, meta.place)
    if token != meta.place:
        index.remember(item, place=token)
    return meta.gps, resolver.names(token)


@lru_cache(maxsize=256)
def place_text(text):
    # Accept both the displayed “Rome, Italy” and space-separated names, and
    # let users type a multi-word place without remembering its hyphenation.
    return re.sub(r'[-‐‑–, ]+', ' ', text.replace('ё', 'е')).strip()


def geographic_stats():
    groups = location_counts(CACHE)
    tagged = resolved = untagged = 0
    countries, cities = set(), set()
    with geography.offline() as resolver:
        for has_gps, token, count in groups:
            if not has_gps:
                untagged += count
                continue
            tagged += count
            if not resolver or not token or not token.startswith(resolver.version + ':'):
                continue
            _, country, city = token.split(':')
            if country == '0':
                continue
            resolved += count
            countries.add(country)
            if city != '0':
                cities.add(city)
        country_count = resolver.country_count(countries) if resolver else 0
    return tagged, resolved, untagged, country_count, len(cities)


PLACES_LIMIT = 100


def top_places(folder, matches, cancelled, scan=False, *, cache_only=False):
    """Rank distinct GeoNames settlements, not spellings or country polygons."""
    with geography.offline() as resolver, Catalog(CACHE, FORMATS, cancelled, cache_only=cache_only) as index:
        if not resolver:
            return None
        allowed = set(matches) if matches is not None else None
        counts, names = {}, {}
        missing = 0
        for item in index.files(folder, cached=matches is not None, verify=scan):
            if allowed is not None and item not in allowed:
                continue
            meta = index.metadata.get(item)
            if not meta or not meta.gps_known:
                if not scan or cache_only:
                    missing += 1
                    continue
                photo_location(index, item, resolver)
                meta = index.metadata[item]
            if not meta.gps:
                continue
            token = resolver.token(meta.gps, meta.place)
            if token != meta.place and not cache_only:
                index.remember(item, place=token)
            city_id = resolver.city_id(meta.gps, token)
            if city_id == '0':
                continue
            if city_id not in names:
                place = resolver.names(token)
                names[city_id] = (place['city'], place['country'])
            counts[city_id] = counts.get(city_id, 0) + 1
        ranked = sorted(counts, key=lambda k: (-counts[k], names[k][0].casefold(), names[k][1], k))
        return [(key, *names[key], counts[key]) for key in ranked[:PLACES_LIMIT]], missing


def search(folder, query, sort='Name', descending=False, cancelled=None, sphere_filter=False,
           *, refresh=False, cached=False, locations=True, city_id=None):
    words = re.findall(r'(?:city:|country:)?"[^"]+"|\S+', query.casefold())
    terms, fields = [], []
    for word in words:
        prefix, _, value = word.partition(':')
        if (prefix in ('city', 'country') and value) or (prefix == 'gps' and value in ('yes', 'no')):
            fields.append((prefix, value.strip('"')))
        else:
            terms.append(word.strip('"'))
    month_word = next((t for t in terms if t.rstrip('.,') in MONTHS), None)
    month = year = None
    if month_word:
        month = MONTHS[month_word.rstrip('.,')]
        terms.remove(month_word)
        year_word = next((t for t in terms if len(t) == 4 and t.isdecimal()), None)
        if year_word:
            year = int(year_word)
            terms.remove(year_word)

    needs_names = city_id is not None or any(field != 'gps' for field, _ in fields)
    place_terms = {term: place_text(term) for term in terms}

    def matches(index, resolver):
        if needs_names and not resolver:
            return
        for item in index.files(folder, refresh=refresh, cached=cached,
                                verify=month or fields or resolver or sphere_filter or sort == 'Dimensions'):
            # Use paths first, so filename-only matches never need a header read.
            text = str(item[0].absolute()).casefold()
            missing = [term for term in terms if term not in text]
            if missing and not (locations and resolver):
                continue
            if city_id is not None:
                meta = index.metadata.get(item)
                if not meta or not meta.gps or resolver.city_id(meta.gps, meta.place) != city_id:
                    continue
            if fields or missing:
                gps, place = photo_location(index, item, resolver if needs_names or missing else None)
                city, country = place.get('cities', ''), place.get('countries', '')
                values = {'gps': 'yes' if gps else 'no', 'city': city, 'country': country}
                if any(value not in values[field].splitlines() for field, value in fields):
                    continue
                if missing:
                    city, country = place_text(city), place_text(country)
                    if any(not place_terms[term] or (place_terms[term] not in city and place_terms[term] not in country)
                           for term in missing):
                        continue
            if month:
                meta = index.metadata.get(item)
                if meta and meta.year is not None:
                    taken_year, taken_month = meta.year, meta.month
                else:
                    taken_year, taken_month = capture_month(item)
                    index.remember(item, year=taken_year, month=taken_month)
                if taken_month != month or (year is not None and taken_year != year):
                    continue
            yield item

    # First appearance in the globally sorted results ranks each directory by
    # its highest-ranked match. Insertion order also preserves the sort within it.
    groups = {}
    with Catalog(CACHE, FORMATS, cancelled) as index, geography.offline(needs_names or (locations and terms)) as resolver:
        for item in filter_and_sort(matches(index, resolver), sort, descending, index, sphere_filter):
            index.check()
            groups.setdefault(item[0].parent, []).append(item)
    return [item for group in groups.values() for item in group]


def filter_and_sort(items, sort, descending, index, sphere_filter):
    def matches(item):
        index.check()
        meta = index.metadata.get(item)
        if meta and meta.sphere is not None:
            return meta.sphere
        tagged = sphere.is_tagged(item)
        index.remember(item, sphere=tagged)
        return tagged

    if sphere_filter:
        items = filter(matches, items)

    def primary(item):
        index.check()
        if sort == 'Modified':
            return item[1]
        if sort == 'File size':
            return item[2]
        if sort == 'Dimensions':
            meta = index.metadata.get(item)
            if meta and meta.width is not None:
                return meta.width * meta.height
            try:
                w, h = dimensions(item[0])
            except (OSError, ValueError, Image.DecompressionBombError):
                w, h = -1, 1
            index.remember(item, width=w, height=h)
            return w * h
        return 0

    return sorted(items, key=lambda it: (primary(it), it[0].name.casefold(), str(it[0])), reverse=descending)


def coordinates(gps):
    def decimal(values, ref, positive, negative):
        d, m, s = map(float, values)
        if ref not in (positive, negative) or not (0 <= m < 60 and 0 <= s < 60 and d >= 0):
            raise ValueError
        return (d + m / 60 + s / 3600) * (-1 if ref == negative else 1)
    try:
        lat = decimal(gps[2], gps[1], 'N', 'S')
        lon = decimal(gps[4], gps[3], 'E', 'W')
        if abs(lat) <= 90 and abs(lon) <= 180:
            return lat, lon
    except (KeyError, ValueError, TypeError, ArithmeticError):
        pass


def details(path):
    stat = path.stat()
    with Image.open(path) as source:
        exif = source.getexif()
        w, h = source.size[::-1] if exif.get(274) in (5, 6, 7, 8) else source.size
        extra = exif.get_ifd(34665)
        gps = coordinates(exif.get_ifd(34853))
        rows = [('File', str(path)), ('Format', source.format), ('Dimensions', f'{w} × {h} px'),
                ('Size', f'{stat.st_size:,} bytes'),
                ('Modified', datetime.fromtimestamp(stat.st_mtime).strftime('%Y-%m-%d %H:%M:%S'))]
        if sphere.tagged(sphere.metadata(source)):
            rows.append(('Projection', 'Photo Sphere'))
        for tag, label, unit in [(271, 'Make', ''), (272, 'Camera', ''), (42036, 'Lens', ''),
                                 (36867, 'Taken', ''), (34855, 'ISO', ''), (33434, 'Exposure', ' s'),
                                 (33437, 'F-number', ''), (37386, 'Focal length', ' mm')]:
            value = extra.get(tag, exif.get(tag))
            if value is not None:
                rows.append((label, str(value).strip('\0 ') + unit))
    if gps:
        rows.append(('GPS', '%.6f, %.6f' % gps))
        with geography.offline() as resolver:
            if resolver:
                place = resolver.names(resolver.token(gps))
                if place:
                    near = f"Near {place['city']}, " if place['city'] else ''
                    rows.append(('Location', near + place['country']))
    return rows, gps


def rotated_path(path):
    return path.with_name(f'{path.stem}-rotated{path.suffix}')


def cropped_path(path):
    return path.with_name(f'{path.stem}-cropped{path.suffix}')


def save_rotation(item, turns, replace=False):
    if turns not in (1, 2, 3):
        raise ValueError('Choose a rotation first.')
    return save_edit(item, rotated_path(item[0]), replace, lambda image: image.rotate(-90 * turns, expand=True))


def save_crop(item, box, replace=False):
    def crop(image):
        left, top, right, bottom = box
        if not (0 <= left < right <= image.width and 0 <= top < bottom <= image.height):
            raise ValueError('The crop must be inside the image.')
        return image.crop(box)

    return save_edit(item, cropped_path(item[0]), replace, crop)


def save_edit(item, copy_path, replace, transform):
    path = item[0]

    def check_version():
        stat = path.stat()
        if (stat.st_mtime_ns, stat.st_size, stat.st_ino) != item[1:]:
            raise ValueError('The file changed on disk. Refresh before editing it.')
        if replace and path.is_symlink():
            raise ValueError('Use Save copy for a symbolic link.')
        return stat

    stat = check_version()
    target = path if replace else copy_path
    with Image.open(path) as source:
        fmt = source.format
        if fmt not in ('JPEG', 'PNG', 'WEBP', 'BMP') or getattr(source, 'is_animated', False):
            raise ValueError('Rotate and Crop support static JPEG, PNG, WebP and BMP images.')
        if source.width * source.height > 64_000_000:
            raise ValueError('Image exceeds 64 megapixels')
        edited = transform(ImageOps.exif_transpose(source))
        options = {}
        if fmt == 'JPEG':
            options.update(quality=95, subsampling=0)
        elif fmt == 'WEBP':
            options['lossless'] = True
        if fmt != 'BMP':
            if source.info.get('icc_profile'):
                options['icc_profile'] = source.info['icc_profile']
            exif = edited.getexif()
            if exif:
                exif.pop(274, None)
                for tag, value in ((256, edited.width), (257, edited.height)):
                    if tag in exif:
                        exif[tag] = value
                options['exif'] = exif.tobytes()
    with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        temp = Path(tmp.name)
    try:
        edited.save(temp, format=fmt, **options)
        if replace:
            temp.chmod(stat.st_mode & 0o777)
            check_version()
            os.replace(temp, path)
        else:
            # Publish only a fully written file, never overwrite a previous copy.
            os.link(temp, target)
    finally:
        temp.unlink(missing_ok=True)
    return target


def trash_groups(items):
    """Unknown capabilities are not permission to bypass Trash. Try GIO first."""
    normal, unavailable = [], []
    for item in items:
        file = Gio.File.new_for_path(str(item[0]))
        try:
            info = file.query_info('access::can-trash,access::can-delete',
                                   Gio.FileQueryInfoFlags.NOFOLLOW_SYMLINKS, None)
            if (info.has_attribute(Gio.FILE_ATTRIBUTE_ACCESS_CAN_TRASH)
                    and not info.get_attribute_boolean(Gio.FILE_ATTRIBUTE_ACCESS_CAN_TRASH)
                    and info.get_attribute_boolean(Gio.FILE_ATTRIBUTE_ACCESS_CAN_DELETE)):
                unavailable.append(item)
                continue
        except GLib.Error:
            pass
        normal.append(item)
    return normal, unavailable


def batch(action, items, target):
    changed, errors, unsupported = {}, [], []
    for item in items:
        path = item[0]
        dest = target / path.name if action in ('Move', 'Copy') else target
        try:
            if action in ('Trash', 'Delete permanently'):
                stat = path.stat()
                if (stat.st_mtime_ns, stat.st_size, stat.st_ino) != item[1:]:
                    raise ValueError('File changed since it was selected. Refresh and try again.')
            if action == 'Delete permanently':
                path.unlink()  # Never recursively delete a directory.
            else:
                operate(action, path, dest)
            if action != 'Copy':
                changed[path] = dest
        except Exception as exc:
            # Some mounts advertise Trash but reject the actual operation.
            if (action == 'Trash' and isinstance(exc, GLib.Error)
                    and exc.matches(Gio.io_error_quark(), Gio.IOErrorEnum.NOT_SUPPORTED)):
                unsupported.append(item)
            else:
                errors.append(f'{path}: {exc}')
    if changed:
        with Catalog(CACHE, FORMATS, None) as index:
            for item in items:
                if item[0] in changed:
                    index.relocate(item, changed[item[0]])
    return changed, errors, unsupported


def load_bookmarks():
    names = {}
    indexed = set()
    try:
        data = json.loads((CONFIG / 'bookmarks.json').read_text())
        if isinstance(data, list):
            for entry in data:
                # Original bookmarks are plain paths; only custom labels need a record.
                path, name = (entry.get('path'), entry.get('name')) if isinstance(entry, dict) else (entry, '')
                if isinstance(path, str) and path.startswith('/') and '\0' not in path:
                    names[Path(path)] = name.strip() if isinstance(name, str) and '\0' not in name else ''
                    if isinstance(entry, dict) and entry.get('index') is True:
                        indexed.add(Path(path))
    except (OSError, ValueError):
        pass
    return names, indexed


def bookmark_names():
    return load_bookmarks()[0]


def bookmarks():
    return list(bookmark_names())


def save_bookmarks(paths, names=None, indexed=()):
    names = names or {}
    records = []
    for path in paths:
        record = {'path': str(path)}
        if names.get(path):
            record['name'] = names[path]
        if path in indexed:
            record['index'] = True
        records.append(record if len(record) > 1 else str(path))
    save_setting('bookmarks.json', records)


def find_editor(preferred=''):
    if preferred:
        return shutil.which(os.path.expanduser(preferred))
    sibling = Path(__file__).resolve().parent.parent / 'image-editor' / 'image-editor.py'
    return shutil.which('image-editor') or shutil.which('image-editor.py') or shutil.which(str(sibling))


def preferences():
    settings = {'sort': 'Modified', 'descending': True, 'wheel': 'zoom', 'editor': '', 'auto_sphere': True,
                'sidebar_width': 196, 'sidebar_tab': 'Folders', 'background': background.DEFAULT.copy(),
                'locations': True, 'index_locations': True}
    try:
        value = json.loads((CONFIG / 'preferences.json').read_text())
        if isinstance(value, dict):
            settings['background'] = background.settings(value.get('background'))
            for key in ('locations', 'index_locations'):
                if isinstance(value.get(key), bool):
                    settings[key] = value[key]
            if value.get('sidebar_tab') in ('Bookmarks', 'Folders', 'Places'):
                settings['sidebar_tab'] = value['sidebar_tab']
            width = value.get('sidebar_width')
            if type(width) is int and width >= 0:
                settings['sidebar_width'] = width
            if value.get('sort') in SORTS:
                settings['sort'] = value['sort']
            if isinstance(value.get('descending'), bool):
                settings['descending'] = value['descending']
            if isinstance(value.get('auto_sphere'), bool):
                settings['auto_sphere'] = value['auto_sphere']
            if value.get('wheel') in ('zoom', 'browse'):
                settings['wheel'] = value['wheel']
            if isinstance(value.get('editor'), str) and '\0' not in value['editor']:
                settings['editor'] = value['editor']
    except (OSError, ValueError):
        pass
    return settings


def save_setting(name, value):
    CONFIG.mkdir(mode=0o700, parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=CONFIG, mode='w', delete=False) as tmp:
        json.dump(value, tmp, indent=2)
    os.replace(tmp.name, CONFIG / name)


@dataclass(frozen=True, eq=False)
class FolderPreview:
    # Identity keys keep old results out of the grid after a rescan.
    path: Path
    cancelled: Event | None = None

    def render(self):
        photos = []
        for item in image_files(self.path, cancelled=self.cancelled):
            try:
                w, h, data = decode(item, None)
                photos.append(Image.frombytes('RGBA', (w, h), data))
            except (OSError, ValueError, Image.DecompressionBombError):
                continue
            if len(photos) == 3:
                break
        if not photos:
            return None
        # Two-pixel gutters; a larger leading photo when there are three.
        cells = {
            1: [(0, 0, 160, 96)],
            2: [(0, 0, 79, 96), (81, 0, 79, 96)],
            3: [(0, 0, 96, 96), (98, 0, 62, 47), (98, 49, 62, 47)],
        }
        collage = Image.new('RGBA', (160, 96))
        for photo, (x, y, w, h) in zip(photos, cells[len(photos)]):
            collage.paste(ImageOps.fit(photo, (w, h)), (x, y))
        return (*collage.size, collage.tobytes())


THUMB_MAX = 512
THUMB_VERSION = 'cover-256x192-v1'


def thumbnail_bounds(width, height):
    # Keep the whole photo for the filmstrip, but give a center-cropped grid
    # tile enough pixels on both axes. Bound extreme panoramas and never enlarge.
    scale = min(1, THUMB_MAX / max(width, height), max(256 / width, 192 / height))
    return max(1, round(width * scale)), max(1, round(height * scale))


def decode(item, bounds):
    """Return RGBA bytes. Only thumbnails (bounds=None) persist across runs."""
    if isinstance(item, FolderPreview):
        return item.render()
    path = item[0]
    if not bounds:
        key = hashlib.sha256(os.fsencode(str(item))).hexdigest()
        cache = CACHE / (key + '.png')
        try:
            with Image.open(cache) as thumb:
                if (thumb.info.get('viewer-thumbnail') == THUMB_VERSION and
                        max(thumb.size) <= THUMB_MAX and thumb.mode == 'RGBA'):
                    return (*thumb.size, thumb.tobytes())
        except (OSError, ValueError):
            pass

    with Image.open(path) as source:
        if source.width * source.height > 64_000_000:
            raise ValueError('Image exceeds 64 megapixels')
        rotated = source.getexif().get(274) in (5, 6, 7, 8)
        size = bounds or thumbnail_bounds(*(source.size[::-1] if rotated else source.size))
        source.thumbnail(size[::-1] if rotated else size, Image.Resampling.LANCZOS,
                         reducing_gap=2 if bounds else 3)
        image = ImageOps.exif_transpose(source).convert('RGBA')
    if not bounds:
        try:
            CACHE.mkdir(mode=0o700, parents=True, exist_ok=True)
            info = PngInfo()
            info.add_text('viewer-thumbnail', THUMB_VERSION)
            with NamedTemporaryFile(dir=CACHE, delete=False) as tmp:
                image.save(tmp, 'PNG', pnginfo=info, compress_level=2)
            os.replace(tmp.name, cache)
        except OSError:
            pass  # A read-only cache must not prevent viewing.
    return (*image.size, image.tobytes())


def operate(action, path, target=None):
    file = Gio.File.new_for_path(str(path))
    if action == 'Trash':
        file.trash(None)
        return
    destination = Gio.File.new_for_path(str(target))
    flags = Gio.FileCopyFlags.NOFOLLOW_SYMLINKS
    if action == 'Copy':
        file.copy(destination, flags, None, None, None)
    elif action in ('Move', 'Rename'):
        file.move(destination, flags, None, None, None)
    else:
        raise ValueError(action)
