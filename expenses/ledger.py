import argparse
import contextlib
from datetime import datetime
from decimal import Decimal, InvalidOperation
from functools import lru_cache
import json
import logging
import os
from pathlib import Path
import re
import sqlite3
import subprocess
from tempfile import TemporaryDirectory
import threading
from urllib.parse import parse_qs
from uuid import UUID, uuid4

import cherrypy as cp
import pymorphy3
from PIL import Image, ImageChops, ImageFilter, ImageOps
import zxingcpp

from correction_memory import add_origins, recognition, record_review
from package_measure import ocr_package_size, package_size, validate_size, without_ocr_measure
from receipt_blocks import block_items, text_items
from receipt_layout import (header_geometry, layout_items, read_lines, recover_table,
                            repeated_price_table, single_tablet_item)
from receipt_split_columns import split_column_items
from verification_history import capture, recognition_quality, record_verification


ROOT = Path(__file__).resolve().parent
MAX_PHOTO = 20 * 1024 * 1024
CATEGORIES = ('Продукты', 'Дом', 'Здоровье', 'Другое')
WORDS = re.compile(r'[a-zа-я0-9]+', re.I)


@lru_cache(maxsize=1)
def morphology():
    return pymorphy3.MorphAnalyzer(lang='ru')


@lru_cache(maxsize=16384)
def lemma(word):
    return morphology().parse(word)[0].normal_form.replace('ё', 'е') if re.search('[а-я]', word) else word


def tokens(text):
    return WORDS.findall(text.lower().replace('ё', 'е'))


def fts_query(text):
    return ' AND '.join(f'("{w}"* OR "{lemma(w)}")' for w in tokens(text[:160])[:12])


def money(text):
    return int(Decimal(text.replace(',', '.')) * 100)


def parse_receipt(text):
    date = re.search(r'\b(\d{2}[./]\d{2}[./]\d{4}|\d{2}[./]\d{2}[./]\d{2})\s+(\d\d:\d\d)', text)
    stamp = ''
    if date:
        value = date[1].replace('/', '.')
        try:
            fmt = '%d.%m.%Y %H:%M' if len(value) == 10 else '%d.%m.%y %H:%M'
            stamp = datetime.strptime(f'{value} {date[2]}', fmt).isoformat(timespec='minutes')
        except ValueError:
            pass
    shop = ''
    for label, pattern in [('Перекрёсток', 'перекр[её]сток'), ('Пятёрочка', 'пят[её]рочка'),
                           ('Магнит', 'магнит'), ('Лента', r'\bлента\b'), ('Дикси', 'дикси')]:
        if re.search(pattern, text, re.I):
            shop = label
            break
    if not shop and (seller := re.search(r'(?im)^\s*(?:[оo0]{3}|ао)\s+["«“]([^"»“”\n]{2,80})["»“”]', text)):
        shop = seller[1].strip()
    total = re.search(r'(?im)^\W*итог(?:о)?\s*[:;]?[^\d\n]{0,20}(\d+[.,]\d{2})\b', text)
    if not total:
        # OCR often loses the short ИТОГ label. Require the exact discount heading
        # and a decimal amount on the next line, not a generic largest-number guess.
        total = re.search(r'(?im)^\W*скидка\s+на\s+чек[^\n]*\n[^\n]*?\b(\d+[.,]\d{2})\b', text)
    if not total:
        # A payment amount can only stand in for the total if no cash was used.
        total = re.search(r'(?im)\b0[.,]00\s+безналичн\w*:[ \t]*(\d+[.,]\d{2})[ \t]*$', text)
    if not total:
        total = re.search(r'(?im)\b0[.,]00\s+безналичн\w*:\s*\n\s*(\d+[.,]\d{2})[ \t]*$', text)
    items = []
    previous = ''
    for line in text.splitlines():
        line = line.strip()
        if re.search(r'(?i)скидка\s+на\s+чек|^\W*итог\s*[:;]|безналичн|комиссия за операцию', line):
            break
        prices = re.search(r'(\d+\s*[.,]\d{2})\s*[*xх×%]?\s*(\d+(?:[.,]\d+)?)\s*[^\w\n]*?(шт|ш[тп]|wt|ut|кг)\s+(\d+[.,]\d{2})\s*[|—.]*$', line, re.I)
        if prices and previous and re.search(r'[a-zа-я]{2}', previous, re.I):
            unit_price, quantity, line_total = money(prices[1].replace(' ', '')), prices[2].replace(',', '.'), money(prices[4])
            if abs(Decimal(quantity) * unit_price - line_total) <= 1:
                size = ocr_package_size(previous)
                items.append(dict(name=without_ocr_measure(previous, size), quantity=quantity, package_size=size,
                                  unit='кг' if prices[3].lower() == 'кг' else 'шт', unit_price=unit_price,
                                  total=line_total, category='Другое'))
        if line:
            previous = '' if prices or re.match(r'(?i)^ндс', line) else line
    blocks = text_items(text)
    return dict(shop=shop, purchased=stamp, total=money(total[1]) if total else None,
                items=blocks if blocks and len(blocks) >= len(items) else items)


def fiscal_qr(image):
    for code in zxingcpp.read_barcodes(image, formats=zxingcpp.BarcodeFormat.QRCode):
        fields = parse_qs(code.text)
        try:
            if not all(fields[key][0].isdigit() for key in ('fn', 'i', 'fp')) or fields['n'][0] != '1':
                continue
            stamp = fields['t'][0]
            if not re.fullmatch(r'\d{8}T(?:\d{4}|\d{6})', stamp) or not re.fullmatch(r'\d+[.,]\d{2}', fields['s'][0]):
                continue
            stamp = datetime.strptime(stamp[:13], '%Y%m%dT%H%M').isoformat(timespec='minutes')
            return dict(purchased=stamp, total=money(fields['s'][0]))
        except (KeyError, ValueError):
            continue
    return {}


def balances(items, total):
    if not items or total is None or any(i['total'] is None for i in items):
        return False
    return sum(i['total'] for i in items) == total


def footer_date(image, work, run):
    """Recover faint timestamps in the fiscal details beside the QR code."""
    w, h = image.size
    crop = ImageOps.grayscale(image.crop((0, min(h - 1, round(h * .8)), round(w * .6), h)))
    background = crop.filter(ImageFilter.GaussianBlur(max(2, w / 150)))
    ink = ImageChops.subtract(crop, background, offset=128).point(lambda v: 255 if v > 117 else 0)
    path = work / 'footer.png'
    ImageOps.expand(ink, 20, 255).save(path)
    return run([str(path), 'stdout', '-l', 'rus', '--psm', '6'])


def ocr(path):
    def run(args):
        return subprocess.run(['tesseract', *args],
                              check=True, capture_output=True, text=True, timeout=90,
                              env={**os.environ, 'OMP_THREAD_LIMIT': os.environ.get('OMP_THREAD_LIMIT', '1')}).stdout

    with Image.open(path) as source, TemporaryDirectory(prefix='ledger-ocr-') as scratch:
        work = Path(scratch)
        if source.width * source.height > 32_000_000:
            raise ValueError('Photo exceeds 32 megapixels')
        image = ImageOps.exif_transpose(source)
        image.thumbnail((4500, 4500))
        original = path
        if source.size != image.size or source.getexif().get(274, 1) != 1:
            original = work / 'oriented.png'
            image.save(original)
        qr = fiscal_qr(image)
        gray = ImageOps.autocontrast(ImageOps.grayscale(image))
        prepared = work / 'prepared.png'
        gray.filter(ImageFilter.UnsharpMask(radius=1.5, percent=125, threshold=2)).save(prepared)
        for photo, name in ((original, 'plain'), (prepared, 'enhanced')):
            run([str(photo), str(work / name), '-l', 'rus+eng', '--psm', '4', 'txt', 'tsv'])
        plain, enhanced = ((work / f'{name}.txt').read_text() for name in ('plain', 'enhanced'))
        plain_page = page = read_lines((work / 'plain.tsv').read_text())
        if not header_geometry(page):
            page = read_lines((work / 'enhanced.tsv').read_text())
        try:
            positioned, name_text = layout_items(gray, page, work, run)
        except (subprocess.SubprocessError, OSError):
            logging.warning('Positional OCR failed for %s', path.name, exc_info=True)
            positioned, name_text = [], ''
        sparse = ''
        headline = parse_receipt(plain)
        alternate = parse_receipt(enhanced)
        if not all(headline[key] not in ('', None) for key in ('shop', 'total', 'purchased')):
            try:
                sparse = run([str(original), 'stdout', '-l', 'rus+eng', '--psm', '11'])
            except (subprocess.SubprocessError, OSError):
                logging.warning('Sparse OCR failed for %s', path.name)
        sparse_read = parse_receipt(sparse)
        block_rows, block_text, block_total = [], '', None
        known_total = qr.get('total') or headline['total'] or alternate['total'] or sparse_read['total']
        if not positioned:
            for source_text in (plain, enhanced):
                positioned = repeated_price_table(source_text, known_total)
                if positioned:
                    break
        if not positioned and not headline['items'] and not alternate['items']:
            try:
                positioned, name_text = single_tablet_item(gray, plain_page, sparse, known_total, work, run)
            except (subprocess.SubprocessError, OSError):
                logging.warning('Tablet OCR failed for %s', path.name, exc_info=True)
        text_candidates = [headline['items'], alternate['items']]
        reconciled = any(balances(rows, known_total) for rows in (positioned, *text_candidates))
        if not reconciled and known_total:
            try:
                recovered, raw = recover_table(gray, page, work, run, known_total, morphology().word_is_known)
                if recovered:
                    positioned, name_text = recovered, raw
                    reconciled = True
            except (subprocess.SubprocessError, OSError):
                logging.warning('Contrast table OCR failed for %s', path.name, exc_info=True)
        if not reconciled and not positioned:
            try:
                block_rows, block_text, block_total = block_items(gray, work, run, morphology().word_is_known)
            except (subprocess.SubprocessError, OSError):
                logging.warning('Item block OCR failed for %s', path.name, exc_info=True)
        split_rows, split_text = [], ''
        if not reconciled and not positioned and not balances(block_rows, known_total or block_total):
            try:
                split_rows, split_text = split_column_items(gray, work, run, morphology().word_is_known,
                                                            '\n'.join((plain, enhanced, sparse)), known_total)
            except (subprocess.SubprocessError, OSError):
                logging.warning('Split-column OCR failed for %s', path.name, exc_info=True)
            if block_rows and not split_rows:
                try:
                    rows, raw, total = block_items(gray, work, run, morphology().word_is_known, folded=True)
                    if balances(rows, known_total or total):
                        block_rows, block_text, block_total = rows, raw, total
                except (subprocess.SubprocessError, OSError):
                    logging.warning('Folded receipt OCR failed for %s', path.name, exc_info=True)
        date_text = ''
        if not (qr or headline['purchased'] or alternate['purchased'] or sparse_read['purchased']):
            try:
                date_text = footer_date(image, work, run)
            except (subprocess.SubprocessError, OSError):
                logging.warning('Footer OCR failed for %s', path.name, exc_info=True)
    result = headline
    text = plain + '\n\n--- Enhanced OCR ---\n' + enhanced
    for key in ('shop', 'total', 'purchased'):
        if result[key] in ('', None):
            result[key] = alternate[key]
    # Prefer an exact reconciliation to a longer but incomplete pass. On a
    # tie keep the positioned read, which also has package and warning data.
    result['items'] = max((positioned, *text_candidates), key=lambda rows: (balances(rows, known_total), len(rows)))
    if sparse:
        for key in ('shop', 'total', 'purchased'):
            if result[key] in ('', None):
                result[key] = sparse_read[key]
        if sparse_read['total'] is not None and f'{sparse_read["total"] / 100:.2f}' in plain:
            result['total'] = sparse_read['total']
        text += '\n\n--- Sparse OCR ---\n' + sparse
    if result['items'] is positioned and name_text:
        text = '--- Item column OCR ---\n' + name_text + '\n\n--- Full receipt OCR ---\n' + text
    if block_text:
        recovered = parse_receipt(block_text)
        for key in ('shop', 'total', 'purchased'):
            if result[key] in ('', None):
                result[key] = recovered[key]
        if block_total is not None and known_total is None:
            result['total'] = block_total
        if block_rows and (balances(block_rows, known_total or block_total) or len(block_rows) >= len(result['items'])):
            result['items'] = block_rows
        text = '--- Item block OCR ---\n' + block_text + '\n\n--- Full receipt OCR ---\n' + text
    if split_rows and (known_total is not None or len(split_rows) >= len(result['items'])):
        result['items'] = split_rows
        text = '--- Split-column OCR ---\n' + split_text + '\n\n--- Full receipt OCR ---\n' + text
    if date_text and not result['purchased']:
        result['purchased'] = parse_receipt(date_text)['purchased']
        text += '\n\n--- Footer OCR ---\n' + date_text
    result.update(qr)
    return result, text


class Store:
    def __init__(self, path):
        self.path = Path(path).resolve()
        self.photos = self.path / 'photos'
        self.photos.mkdir(parents=True, exist_ok=True)
        with self.db() as db:
            db.executescript('''
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS receipt (
                    id TEXT PRIMARY KEY, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    shop TEXT NOT NULL DEFAULT '', purchased TEXT NOT NULL DEFAULT '', total INTEGER,
                    items TEXT NOT NULL DEFAULT '[]', raw TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'pending', ext TEXT NOT NULL, error TEXT NOT NULL DEFAULT ''
                );
                CREATE VIRTUAL TABLE IF NOT EXISTS search USING fts5(id UNINDEXED, body);
                CREATE TABLE IF NOT EXISTS budget (category TEXT PRIMARY KEY, amount INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS deleted (id TEXT PRIMARY KEY);
                CREATE TABLE IF NOT EXISTS correction_example (
                    receipt_id TEXT NOT NULL REFERENCES receipt(id) ON DELETE CASCADE,
                    item_id TEXT NOT NULL, shop_key TEXT NOT NULL, source_key TEXT NOT NULL,
                    name TEXT NOT NULL, category TEXT NOT NULL, corrected INTEGER NOT NULL,
                    PRIMARY KEY (receipt_id, item_id)
                );
                CREATE INDEX IF NOT EXISTS correction_by_shop ON correction_example(shop_key, source_key);
                CREATE TABLE IF NOT EXISTS ocr_run (
                    id INTEGER PRIMARY KEY, receipt_id TEXT NOT NULL REFERENCES receipt(id) ON DELETE CASCADE,
                    captured TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, version TEXT NOT NULL,
                    original TEXT NOT NULL, raw TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS runs_by_receipt ON ocr_run(receipt_id, id);
                CREATE TABLE IF NOT EXISTS ocr_verification (
                    id INTEGER PRIMARY KEY, run_id INTEGER NOT NULL REFERENCES ocr_run(id) ON DELETE CASCADE,
                    verified TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, changes TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS reviews_by_run ON ocr_verification(run_id, id);
            ''')
            # Pre-existing drafts still contain untouched OCR names. On an already
            # approved legacy receipt, there is no trustworthy item-to-OCR mapping.
            db.execute('BEGIN IMMEDIATE')
            for row in db.execute("SELECT id, shop, purchased, total, items, raw FROM receipt WHERE status='review'").fetchall():
                items = json.loads(row['items'])
                if any(not item.get('ocr_id') for item in items):
                    items = add_origins(items)
                    db.execute('UPDATE receipt SET items=? WHERE id=?',
                               (json.dumps(items, ensure_ascii=False), row['id']))
                if not db.execute('SELECT 1 FROM ocr_run WHERE receipt_id=?', (row['id'],)).fetchone():
                    original = dict(shop=row['shop'], purchased=row['purchased'], total=row['total'], items=items)
                    capture(db, row['id'], original, row['raw'], version='legacy')

    @contextlib.contextmanager
    def db(self):
        db = sqlite3.connect(self.path / 'ledger.sqlite3', timeout=15)
        db.row_factory = sqlite3.Row
        try:
            db.execute('PRAGMA foreign_keys=ON')
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def serialize(row):
        value = dict(row)
        value['items'] = json.loads(value['items'])
        return value

    @staticmethod
    def public(receipt):
        return {**receipt, 'items': [{**{k: v for k, v in item.items() if k not in ('ocr_name', 'ocr_category')},
                                      'package_size': item.get('package_size', package_size(item['name']))}
                                     for item in receipt['items']]}

    def detail(self, rid):
        with self.db() as db:
            db.execute('BEGIN')
            row = db.execute('SELECT * FROM receipt WHERE id=?', (rid,)).fetchone()
            if not row:
                raise cp.HTTPError(404)
            value = self.serialize(row)
            hints, evidence = recognition(db, value)
            return {**self.public(value), 'suggestions': hints, 'recognition': evidence}

    def approve(self, db, row, payload):
        shop, purchased, total, items = validated(payload, json.loads(row['items']))
        offers = {}
        shown = payload.get('suggestions')
        if row['status'] == 'review' and isinstance(shown, dict) and shown and shop == row['shop']:
            # Only count hints delivered to this editor and still supported by
            # the database. Client fields cannot manufacture training labels.
            hints, _ = recognition(db, self.serialize(row))
            offers = {item_id: hint for item_id, hint in hints.items() if hint == shown.get(item_id)}
        record_verification(db, row['id'], dict(shop=shop, purchased=purchased, total=total, items=items), offers)
        db.execute("UPDATE receipt SET shop=?,purchased=?,total=?,items=?,status='approved',error='' WHERE id=?",
                   (shop, purchased, total, json.dumps(items, ensure_ascii=False), row['id']))
        record_review(db, row['id'], shop, items)
        self.index(db, row['id'])

    def merge_products(self, payload):
        def normalized(text):
            return text.strip().lower().replace('ё', 'е')

        def pack_key(pack):
            return (pack['amount'], pack['unit']) if pack else None

        try:
            rename = 'new_name' in payload
            target, unit = payload['new_name' if rename else 'target'], payload['unit']
            mixed = 'variants' in payload
            if mixed:
                # All selected variants, including the preferred name, have their own counts.
                if not rename:
                    raise ValueError
                sources = payload['variants']
            else:
                size = validate_size(payload['package_size'])
                # Older Android builds send a single source.
                sources = payload['sources'] if 'sources' in payload else [dict(name=payload['source'], count=payload['count'])]
            if (not isinstance(target, str) or not target.strip() or len(target.strip()) > 250 or not isinstance(unit, str)
                    or not isinstance(sources, list) or not sources):
                raise ValueError
            target = target.strip()
            target_key = normalized(target)
            expected = {}
            for entry in sources:
                name, count = entry['name'], entry['count']
                if not isinstance(name, str) or not name.strip() or type(count) is not int or count < 1:
                    raise ValueError
                pack = validate_size(entry['package_size']) if mixed else size
                key = (normalized(name), pack_key(pack))
                if (not rename and key[0] == target_key) or key in expected:
                    raise ValueError
                expected[key] = count
            sizes = {pack for _, pack in expected}
            result_size = validate_size(payload['result_size']) if 'result_size' in payload else None
            if mixed and len(sizes) < 2:
                raise ValueError
            if result_size and (not mixed or pack_key(result_size) not in sizes):
                raise ValueError
            destinations = {pack_key(result_size)} if result_size else sizes
        except (KeyError, TypeError, ValueError):
            raise cp.HTTPError(400, 'Invalid merge') from None

        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            changes = []
            found_target = False
            matched = dict.fromkeys(expected, 0)
            for row in db.execute("SELECT id, shop, items FROM receipt WHERE status='approved'"):
                items = json.loads(row['items'])
                changed = False
                for item in items:
                    if normalized(item.get('unit', '')) != normalized(unit):
                        continue
                    # Legacy receipts infer pack size from the old name.
                    pack = item['package_size'] if 'package_size' in item else package_size(item['name'])
                    key = (normalized(item['name']), pack_key(pack))
                    if key in expected:
                        item.update(name=target, package_size=result_size or pack)
                        matched[key] += 1
                        changed = True
                    elif key[1] not in destinations:
                        continue
                    elif rename and key[0] == target_key:
                        raise cp.HTTPError(409, 'This name is already in use. Select that product too or choose another name.')
                    elif item['name'] == target:
                        found_target = True
                if changed:
                    changes.append((row, items))
            if (not rename and not found_target) or matched != expected:
                raise cp.HTTPError(409, 'Products changed. Reopen the merge dialog.')
            for row, items in changes:
                db.execute('UPDATE receipt SET items=? WHERE id=?', (json.dumps(items, ensure_ascii=False), row['id']))
                record_review(db, row['id'], row['shop'], items)
                self.index(db, row['id'])
        return dict(merged=sum(matched.values()))

    def snapshot(self):
        with self.db() as db:
            db.execute('BEGIN')
            rows = db.execute('SELECT id, created, shop, purchased, total, items, status, error FROM receipt ORDER BY coalesce(nullif(purchased,\'\'), created) DESC')
            return dict(receipts=[self.public(self.serialize(row)) for row in rows], quality=recognition_quality(db),
                        budgets=dict(db.execute('SELECT category, amount FROM budget')), categories=CATEGORIES)

    def index(self, db, rid):
        row = db.execute('SELECT * FROM receipt WHERE id=?', (rid,)).fetchone()
        items = json.loads(row['items'])
        body = ' '.join([row['shop'], *(i['name'] for i in items), row['raw']])
        words = tokens(body)
        db.execute('DELETE FROM search WHERE id=?', (rid,))
        db.execute('INSERT INTO search VALUES (?,?)', (rid, ' '.join(words + [lemma(w) for w in words])))

    def ingest(self, rid, stream):
        # A retry returns success even if OCR already finished. The DB never references
        # an incomplete write; a crash between rename and commit can only leave an orphan.
        def exists(db):
            if db.execute('SELECT 1 FROM deleted WHERE id=?', (rid,)).fetchone():
                raise cp.HTTPError(410, 'Receipt was deleted')
            return db.execute('SELECT 1 FROM receipt WHERE id=?', (rid,)).fetchone() is not None

        with self.db() as db:
            db.execute('BEGIN')
            if exists(db):
                return
        data = stream.read(MAX_PHOTO + 1)
        if len(data) > MAX_PHOTO:
            raise cp.HTTPError(413, 'Photo exceeds 20 MiB')
        if data.startswith(b'\xff\xd8\xff'):
            ext = 'jpg'
        elif data.startswith(b'\x89PNG\r\n\x1a\n'):
            ext = 'png'
        else:
            raise cp.HTTPError(415, 'Use a JPEG or PNG photo')

        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            if exists(db):
                return
            temporary = self.photos / f'{rid}.part'
            try:
                with temporary.open('wb') as handle:
                    handle.write(data)
                    handle.flush()
                    os.fsync(handle.fileno())
                temporary.replace(self.photos / f'{rid}.{ext}')
                directory = os.open(self.photos, os.O_DIRECTORY)
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
                db.execute('INSERT INTO receipt(id, ext) VALUES (?,?)', (rid, ext))
            finally:
                temporary.unlink(missing_ok=True)

    def process_next(self, reader=ocr):
        with self.db() as db:
            row = db.execute("SELECT id, ext FROM receipt WHERE status='pending' ORDER BY created LIMIT 1").fetchone()
        if not row:
            return False
        rid = row['id']
        try:
            data, raw = reader(self.photos / f'{rid}.{row["ext"]}')
            items = add_origins(data['items'])
            with self.db() as db:
                changed = db.execute("UPDATE receipt SET shop=?, purchased=?, total=?, items=?, raw=?, status='review', error='' WHERE id=? AND status='pending'",
                                     (data['shop'], data['purchased'], data['total'], json.dumps(items, ensure_ascii=False), raw, rid))
                if changed.rowcount:
                    capture(db, rid, dict(data, items=items), raw)
                    self.index(db, rid)
        except Exception:
            logging.exception('OCR failed for %s', rid)
            with self.db() as db:
                db.execute("UPDATE receipt SET status='failed', error='Could not read the photo' WHERE id=? AND status='pending'", (rid,))
        return True


def validated(payload, previous_items=()):
    def amount(value):
        if type(value) is not int or not 0 <= value <= 100_000_000_000:
            raise ValueError('Invalid amount')
        return value

    shop = payload['shop'].strip()[:160]
    if not shop or not re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}', payload['purchased']):
        raise ValueError('Enter the store, date, and time')
    purchased = datetime.fromisoformat(payload['purchased']).isoformat(timespec='minutes')
    total = amount(payload['total'])
    items = []
    originals = {item['ocr_id']: item for item in previous_items if item.get('ocr_id')}
    used = set()
    if len(payload['items']) > 500:
        raise ValueError('Too many items')
    for item in payload['items']:
        name = item['name'].strip()[:250]
        quantity = Decimal(str(item['quantity']).replace(',', '.'))
        if not name or not quantity.is_finite() or not 0 < quantity <= 100_000 or quantity.as_tuple().exponent < -6:
            raise ValueError('Enter the name and quantity of each item')
        confirmed = dict(name=name, quantity=str(quantity), unit=str(item.get('unit', ''))[:16],
                         unit_price=amount(item['unit_price']), total=amount(item['total']),
                         category=item['category'] if item['category'] in CATEGORIES else 'Другое',
                         package_size=validate_size(item['package_size']) if 'package_size' in item else package_size(name))
        item_id = item.get('ocr_id')
        if item_id is not None:
            if not isinstance(item_id, str) or item_id in used or item_id not in originals:
                raise ValueError('The receipt items changed. Reopen the receipt.')
            used.add(item_id)
            original = originals[item_id]
            confirmed.update({k: original[k] for k in ('ocr_id', 'ocr_name', 'ocr_category')})
        items.append(confirmed)
    if sum(i['total'] for i in items) > total:
        raise ValueError('The line-item total exceeds the receipt total')
    return shop, purchased, total, items


def receipt_id(value):
    try:
        return str(UUID(value))
    except (ValueError, TypeError, AttributeError):
        raise cp.HTTPError(400, 'Invalid receipt ID') from None


class API:
    def __init__(self, store):
        self.store = store

    @cp.expose
    @cp.tools.json_out()
    def snapshot(self):
        cp.response.headers['Cache-Control'] = 'no-store'
        return self.store.snapshot()

    @cp.expose
    @cp.tools.json_out()
    def search(self, q=''):
        query = fts_query(q)
        with self.store.db() as db:
            return [r[0] for r in db.execute('SELECT id FROM search WHERE search MATCH ? ORDER BY rank', (query,))] if query else []

    @cp.expose
    @cp.tools.allow(methods=['POST'])
    @cp.tools.json_out()
    def upload(self, id=None):
        rid = receipt_id(id) if id else str(uuid4())
        if cp.request.headers.get('Content-Type', '').split(';')[0] not in ('image/jpeg', 'image/png'):
            raise cp.HTTPError(415, 'Expected a receipt photo')
        self.store.ingest(rid, cp.request.body)
        return dict(id=rid)

    @cp.expose
    @cp.tools.json_out()
    def receipt(self, id):
        cp.response.headers['Cache-Control'] = 'no-store'
        return self.store.detail(receipt_id(id))

    @cp.expose
    @cp.tools.allow(methods=['POST'])
    @cp.tools.json_in()
    @cp.tools.json_out()
    def change(self, id):
        rid = receipt_id(id)
        payload = cp.request.json
        action = payload.get('action') if isinstance(payload, dict) else None
        with self.store.db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM receipt WHERE id=?', (rid,)).fetchone()
            if not row:
                raise cp.HTTPError(404)
            if action == 'approve':
                try:
                    self.store.approve(db, row, payload)
                except (KeyError, ValueError, TypeError, AttributeError, InvalidOperation) as exc:
                    raise cp.HTTPError(400, str(exc)) from None
            elif action == 'retry' and row['status'] in ('failed', 'review'):
                db.execute("UPDATE receipt SET status='pending',error='' WHERE id=?", (rid,))
            elif action == 'delete':
                db.execute('INSERT INTO deleted VALUES (?)', (rid,))
                db.execute('DELETE FROM search WHERE id=?', (rid,))
                db.execute('DELETE FROM receipt WHERE id=?', (rid,))
            else:
                raise cp.HTTPError(400, 'Invalid action')
        if action == 'delete':
            (self.store.photos / f'{rid}.{row["ext"]}').unlink(missing_ok=True)
        return dict(ok=True)

    @cp.expose
    @cp.tools.allow(methods=['POST'])
    @cp.tools.json_in()
    @cp.tools.json_out()
    def merge_products(self):
        return self.store.merge_products(cp.request.json)

    @cp.expose
    @cp.tools.allow(methods=['POST'])
    @cp.tools.json_in()
    @cp.tools.json_out()
    def budget(self):
        body = cp.request.json
        if not isinstance(body, dict) or body.get('category') not in CATEGORIES or type(body.get('amount')) is not int or not 0 <= body['amount'] <= 100_000_000_000:
            raise cp.HTTPError(400, 'Invalid limit')
        with self.store.db() as db:
            db.execute('INSERT INTO budget VALUES (?,?) ON CONFLICT(category) DO UPDATE SET amount=excluded.amount', (body['category'], body['amount']))
        return dict(ok=True)

    @cp.expose
    @cp.tools.response_headers(headers=[('Cache-Control', 'no-store')])
    def photo(self, id):
        rid = receipt_id(id)
        with self.store.db() as db:
            row = db.execute('SELECT ext FROM receipt WHERE id=?', (rid,)).fetchone()
            if not row:
                raise cp.HTTPError(404)
        return cp.lib.static.serve_file(str(self.store.photos / f'{rid}.{row["ext"]}'), 'image/jpeg' if row['ext'] == 'jpg' else 'image/png')


def main():
    cli = argparse.ArgumentParser(description='Checklist receipt server')
    cli.add_argument('--host', default='127.0.0.1')
    cli.add_argument('--port', default=8080, type=int)
    cli.add_argument('--data', default=ROOT / 'data', type=Path)
    args = cli.parse_args()
    if not (ROOT / 'dist/index.html').is_file():
        cli.error('Build the Svelte UI first: npm run build')
    store = Store(args.data)
    stop = threading.Event()

    def run():
        while not stop.is_set():
            try:
                if not store.process_next():
                    stop.wait(1)
            except sqlite3.Error:
                logging.exception('OCR worker database error')
                stop.wait(1)

    worker = threading.Thread(target=run, daemon=True)
    cp.engine.subscribe('start', worker.start)
    cp.engine.subscribe('stop', stop.set)
    cp.config.update({'server.socket_host': args.host, 'server.socket_port': args.port,
                      'server.max_request_body_size': MAX_PHOTO + 1024 * 1024,
                      'request.show_tracebacks': False, 'tools.encode.on': True})
    root = type('Root', (), {})()
    root.api = API(store)
    cp.quickstart(root, '/', {'/': {'tools.staticdir.on': True, 'tools.staticdir.dir': str(ROOT / 'dist'),
                                    'tools.staticdir.index': 'index.html'}, '/api': {'tools.staticdir.on': False}})


if __name__ == '__main__':
    main()
