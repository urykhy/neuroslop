"""Optional offline gazetteer. Only install() accesses the network."""

from collections import defaultdict
from concurrent.futures import CancelledError
from contextlib import closing, contextmanager
from functools import lru_cache
from io import TextIOWrapper
import json
from math import asin, cos, degrees, floor, radians, sin, sqrt
import os
from pathlib import Path
import re
import sqlite3
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, build_opener, getproxies, proxy_bypass_environment
from uuid import uuid4
from zipfile import BadZipFile, ZipFile

from gi.repository import Gio


DATABASE = Path(os.getenv('XDG_DATA_HOME') or Path.home() / '.local/share') / 'image-viewer/geography.db'
GEONAMES = 'https://download.geonames.org/export/dump/'
BOUNDARIES = ('https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/'
              'geojson/ne_10m_admin_0_countries.geojson')
EARTH_KM = 6371.009


def place_language():
    language = re.split(r'[_@.\-]', os.getenv('LANG', '').strip().lower(), maxsplit=1)[0]
    return 'ru' if language == 'ru' else 'en'


@lru_cache(maxsize=2)
def labels(language):
    # Keep translations separate from the user database so changing LANG doesn't
    # invalidate GPS tokens or require a new geographic download.
    try:
        with ZipFile(Path(__file__).with_name('place-names.zip')) as archive:
            return dict(row.split('\t', 1) for row in archive.read(language).decode().splitlines())
    except (OSError, BadZipFile, KeyError, ValueError):
        return {}


def check(cancel):
    if cancel and cancel.is_set():
        raise CancelledError()


def proxy_for(url):
    # Honor shell configuration (including no_proxy) before desktop settings.
    proxies = getproxies()
    if proxy_bypass_environment(urlsplit(url).netloc, proxies):
        return None
    proxy = proxies.get('https') or proxies.get('all') or proxies.get('http')
    if not proxy:
        choices = Gio.ProxyResolver.get_default().lookup(url, None)
        if not choices or choices[0] == 'direct://':
            return None
        proxy = choices[0]
    if '://' not in proxy:
        proxy = 'http://' + proxy
    if urlsplit(proxy).scheme != 'http':
        raise ValueError('This download requires an HTTP CONNECT proxy or a direct connection.')
    return proxy


def download(url, path, limit, cancel, report, label):
    check(cancel)
    report(label)
    proxy = proxy_for(url)
    opener = build_opener(ProxyHandler({'https': proxy} if proxy else {}))
    with opener.open(url, timeout=20) as response, path.open('wb') as output:
        size = response.headers.get('Content-Length', '')
        total = int(size) if size.isdecimal() else 0
        if total > limit:
            raise ValueError('Unexpected geographic download size')
        while chunk := response.read(128 * 1024):
            check(cancel)
            if output.tell() + len(chunk) > limit:
                raise ValueError('Unexpected geographic download size')
            output.write(chunk)
            report(label, output.tell(), total)
        if total and output.tell() != total:
            raise ValueError('Incomplete geographic download. Please retry.')


def install(cancel, report):
    """Build alongside the live database; failure never replaces a working copy."""
    DATABASE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with TemporaryDirectory(dir=DATABASE.parent) as tmp:
        folder = Path(tmp)
        download(BOUNDARIES, folder / 'countries.json', 32 << 20, cancel, report, '1/3 · Country boundaries')
        download(GEONAMES + 'countryInfo.txt', folder / 'codes.txt', 1 << 20, cancel, report, '2/3 · Country names')
        download(GEONAMES + 'cities1000.zip', folder / 'cities.zip', 48 << 20, cancel, report, '3/3 · Cities')
        check(cancel)
        report('Building the offline database…')
        countries = {}
        for line in (folder / 'codes.txt').read_text(encoding='utf-8').splitlines():
            if line and not line.startswith('#'):
                fields = line.split('\t')
                countries[fields[0]] = fields[4]
        if len(countries) < 200:
            raise ValueError('Incomplete country list')
        path = folder / 'geography.db'
        with ZipFile(folder / 'cities.zip') as archive, closing(sqlite3.connect(path)) as db:
            if archive.getinfo('cities1000.txt').file_size > 256 << 20:
                raise ValueError('Unexpected GeoNames archive size')
            features = json.loads((folder / 'countries.json').read_bytes())['features']
            with TextIOWrapper(archive.open('cities1000.txt'), encoding='utf-8') as cities:
                build(db, features, countries, cities, cancel)
            if (db.execute('SELECT count(*) FROM cities').fetchone()[0] < 100000 or
                    db.execute('SELECT count(DISTINCT code) FROM borders').fetchone()[0] < 180 or
                    db.execute('PRAGMA quick_check').fetchone()[0] != 'ok'):
                raise ValueError('Incomplete geographic database')
        check(cancel)
        os.replace(path, DATABASE)


def build(db, features, countries, cities, cancel=None):
    db.executescript('''
        CREATE TABLE version(id TEXT);
        CREATE TABLE borders(band INTEGER, west REAL, east REAL, code TEXT, name TEXT, aliases TEXT, edges TEXT);
        CREATE TABLE cities(id INTEGER PRIMARY KEY, code TEXT, name TEXT, aliases TEXT, lat REAL, lon REAL);
        CREATE VIRTUAL TABLE points USING rtree(id, west, east, south, north);
    ''')
    db.execute('INSERT INTO version VALUES (?)', (uuid4().hex,))
    for feature in features:
        check(cancel)
        props, geometry = feature['properties'], feature['geometry']
        code = props['ISO_A2_EH']
        if code == '-99':
            code = props['ADM0_A3']
        name = countries.get(code) or props['NAME_EN']
        aliases = '\n'.join(filter(None, (name, props['NAME_EN'], props.get('NAME_RU'), code))).casefold()
        polygons = geometry['coordinates']
        if geometry['type'] == 'Polygon':
            polygons = [polygons]
        elif geometry['type'] != 'MultiPolygon':
            raise ValueError('Unexpected country geometry')
        for polygon in polygons:
            # A horizontal ray only crosses edges in its latitude band. Include
            # interior rings so enclaves and lakes use the same even/odd test.
            bands = defaultdict(list)
            for ring in polygon:
                for (x, y), (xx, yy) in zip(ring, ring[1:]):
                    if not (-180 <= x <= 180 and -90 <= y <= 90):
                        raise ValueError('Invalid country coordinates')
                    if y != yy:
                        for band in range(floor(min(y, yy) * 4), floor(max(y, yy) * 4) + 1):
                            bands[band].append((x, y, xx, yy))
            for band, edges in bands.items():
                west = min(min(e[0], e[2]) for e in edges)
                east = max(max(e[0], e[2]) for e in edges)
                db.execute('INSERT INTO borders VALUES (?,?,?,?,?,?,?)',
                           (band, west, east, code, name, aliases, json.dumps(edges)))
    db.execute('CREATE INDEX bands ON borders(band)')
    for line in cities:
        check(cancel)
        fields = line.rstrip('\n').split('\t')
        number, name, ascii_name, other, lat, lon, kind, category, code = fields[:9]
        if kind != 'P' or category in ('PPLX', 'PPLH', 'PPLQ'):
            continue  # Avoid treating city districts or abandoned places as towns.
        lat, lon = float(lat), float(lon)
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError('Invalid city coordinates')
        names = '\n'.join(dict.fromkeys([name, ascii_name, *other.split(',')])).casefold()
        db.execute('INSERT INTO cities VALUES (?,?,?,?,?,?)', (int(number), code, name, names, lat, lon))
    db.execute('INSERT INTO points SELECT id,lon,lon,lat,lat FROM cities')
    db.commit()


def distance(lat, lon, y, x):
    a = sin(radians(y - lat) / 2)**2 + cos(radians(lat)) * cos(radians(y)) * sin(radians(x - lon) / 2)**2
    return 2 * EARTH_KM * asin(min(1, sqrt(a)))


class Resolver:
    def __init__(self, db):
        self.db = db
        self.language = place_language()
        self.version = db.execute('SELECT id FROM version').fetchone()[0]
        self.resolve = lru_cache(maxsize=2048)(self.lookup)
        self.edges = lru_cache(maxsize=48)(json.loads)
        self.names = lru_cache(maxsize=1024)(self.read_names)

    def token(self, gps, previous=None):
        if previous and previous.startswith(self.version + ':'):
            return previous
        country, city = self.resolve(*gps)
        return f'{self.version}:{country}:{city}'

    def city_id(self, gps, previous=None):
        return self.token(gps, previous).rsplit(':', 1)[1]

    def country_count(self, bands):
        # A country can span many latitude bands, each with a separate border ID.
        codes = set()
        ids = list(bands)
        for start in range(0, len(ids), 500):
            batch = ids[start:start + 500]
            params = ','.join('?' for _ in batch)
            rows = self.db.execute(f'SELECT DISTINCT code FROM borders WHERE rowid IN ({params})', batch)
            codes.update(code for code, in rows)
        return len(codes)

    def read_names(self, token):
        version, country, city = token.split(':')
        if version != self.version or country == '0':
            return {}
        code, name, aliases = self.db.execute('SELECT code,name,aliases FROM borders WHERE rowid=?', (country,)).fetchone()
        settlement = self.db.execute('SELECT name,aliases FROM cities WHERE id=?', (city,)).fetchone()
        names = labels(self.language)
        display = ''
        if settlement:
            display = names.get(city) or labels('en').get(city) or settlement[0]
        return dict(country=names.get(code, name), countries=aliases, city=display,
                    cities=settlement[1] if settlement else '')

    def lookup(self, lat, lon):
        rows = self.db.execute('''SELECT rowid,code,edges FROM borders
                                  WHERE band=? AND west<=? AND east>=?''', (floor(lat * 4), lon, lon))
        for country, code, edges in rows:
            inside = False
            for x, y, xx, yy in self.edges(edges):
                if (y > lat) != (yy > lat) and lon < x + (lat - y) * (xx - x) / (yy - y):
                    inside = not inside
            if inside:
                return country, self.nearest(code, lat, lon)
        return 0, 0

    def nearest(self, code, lat, lon):
        for km in (5, 20, 60):
            dy = degrees(km / EARTH_KM)
            dx = 180 if abs(lat) + dy >= 90 else degrees(asin(sin(radians(dy)) / cos(radians(lat))))
            centers = [lon]
            if lon + dx > 180:
                centers.append(lon - 360)
            if lon - dx < -180:
                centers.append(lon + 360)
            best = None
            for center in centers:
                rows = self.db.execute('''SELECT c.lat,c.lon,c.id FROM points p
                    JOIN cities c ON p.id=c.id WHERE p.east>=? AND p.west<=? AND p.north>=? AND p.south<=?
                    AND c.code=?''', (center - dx, center + dx, lat - dy, lat + dy, code))
                for y, x, number in rows:
                    d = distance(lat, lon, y, x)
                    if d <= km and (best is None or d < best[0]):
                        best = (d, number)
            if best:
                return best[1]
        return 0


@contextmanager
def offline(enabled=True):
    db = resolver = None
    try:
        if enabled and os.path.isfile(DATABASE):
            try:
                db = sqlite3.connect(DATABASE.absolute().as_uri() + '?mode=ro', uri=True)
                resolver = Resolver(db)
            except (sqlite3.Error, TypeError):
                pass
        yield resolver
    finally:
        if db:
            db.close()
