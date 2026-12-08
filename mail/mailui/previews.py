import json
import logging
import mimetypes
import os
import re
import subprocess
import tempfile
from codecs import BOM_UTF16_BE, BOM_UTF16_LE, BOM_UTF32_BE, BOM_UTF32_LE, BOM_UTF8
from io import BytesIO
from pathlib import Path
from xml.etree.ElementTree import SubElement, tostring
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile
from zlib import error as ZlibError

from defusedxml.common import DefusedXmlException
from defusedxml.ElementTree import fromstring
from openpyxl import DEFUSEDXML, load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from PIL import Image, UnidentifiedImageError

from .message import MailHTML


LOG = logging.getLogger('mailui.actions')
IMAGES = {'PNG': 'image/png', 'JPEG': 'image/jpeg', 'GIF': 'image/gif', 'WEBP': 'image/webp', 'BMP': 'image/bmp'}
HTML = {'text/html', 'application/xhtml+xml'}
HTML_SUFFIXES = ('.html', '.htm', '.xhtml')
TEXT = {'application/json', 'application/xml', 'image/svg+xml'}
MAX_TEXT = 1024 * 1024
MAX_INDEXED_TEXT_BYTES = 4 * MAX_TEXT
MAX_IMAGE = 20 * 1024 * 1024
MAX_PIXELS = 24_000_000
XLSX_MIME = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
MAX_XLSX = 8 * 1024 * 1024
MAX_XLSX_UNPACKED = 32 * 1024 * 1024
MAX_XLSX_ENTRIES = 1000
XLSX_ROWS, XLSX_COLUMNS, XLSX_CELL_CHARS = 100, 20, 512
OLE_SIGNATURE = b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1'
SPREADSHEET_NS = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
XLSX_STYLES = 'xl/styles.xml'


class PreviewError(Exception):
    pass


def preview_kind(name, mime):
    filename = name.strip().lower()
    if filename.endswith(HTML_SUFFIXES):
        # Some mailers send statements with arbitrary download MIME types.
        # Filename-based guesses still go through the HTML sanitizer.
        return 'html'
    if mime == XLSX_MIME or filename.endswith('.xlsx'):
        return 'xlsx'
    if mime == 'application/pdf' or filename.endswith('.pdf'):
        return 'pdf'
    candidates = (mime, mimetypes.guess_file_type(name)[0] or '') if mime == 'application/octet-stream' else (mime,)
    if any(value in HTML for value in candidates):
        return 'html'
    if any(value in IMAGES.values() for value in candidates):
        return 'image'
    if any(value.startswith('text/') or value in TEXT for value in candidates):
        return 'text'
    return None


def _decode_text(data, charset):
    if data.startswith((BOM_UTF32_BE, BOM_UTF32_LE)):
        return data.decode('utf-32', errors='replace')
    if data.startswith((BOM_UTF16_BE, BOM_UTF16_LE)):
        return data.decode('utf-16', errors='replace')
    if not data.startswith(BOM_UTF8) and charset:
        try:
            content = data.decode(charset, errors='replace')
            return re.sub(r'[\ud800-\udfff]', '\ufffd', content)
        except (LookupError, ValueError, TypeError):
            pass
    return data.decode('utf-8-sig', errors='replace')


def _read_html(content):
    html = MailHTML()
    try:
        html.feed(content)
        html.close()
    except (ValueError, AssertionError):
        raise PreviewError('Could not render this HTML file.') from None
    return html


def searchable_attachment_text(attachments):
    """Extract text from previewable text files and the visible parts of HTML files."""
    remaining = MAX_INDEXED_TEXT_BYTES
    parts = []
    for attachment in attachments:
        size = len(attachment.data)
        if not size or size > min(MAX_TEXT, remaining):
            continue
        kind = preview_kind(attachment.name, attachment.mime)
        if kind not in ('text', 'html'):
            continue
        remaining -= size
        content = _decode_text(attachment.data, attachment.charset)
        if kind == 'html':
            try:
                content = ''.join(_read_html(content).text)
            except PreviewError:
                continue
        parts.append(content)
    return '\n'.join(parts)


def render_preview(attachment, settings, page):
    kind = preview_kind(attachment.name, attachment.mime)
    if not kind:
        raise PreviewError('This file type cannot be previewed. Download the attachment to open it.')
    if kind == 'pdf':
        return render_pdf(attachment.data, settings, page)
    if kind == 'xlsx':
        return render_xlsx(attachment.data, page)
    if page != 1:
        raise PreviewError('This attachment has no additional pages.')
    if kind in ('text', 'html'):
        if len(attachment.data) > MAX_TEXT:
            raise PreviewError('This text file is too large to preview. Download it instead.')
        content = _decode_text(attachment.data, attachment.charset)
        if kind == 'html':
            content = ''.join(_read_html(content).markup).strip()
        # Serve as inert text even for sanitized HTML fragments; only the UI renders them.
        return content.encode(), 'text/plain; charset=utf-8', None
    if len(attachment.data) > MAX_IMAGE:
        raise PreviewError('This image is too large to preview. Download it instead.')
    try:
        with Image.open(BytesIO(attachment.data), formats=list(IMAGES)) as image:
            if image.width * image.height > MAX_PIXELS:
                raise PreviewError('This image is too large to preview. Download it instead.')
            mime = IMAGES[image.format]
    except (Image.DecompressionBombError, UnidentifiedImageError, ValueError, OSError):
        raise PreviewError('This image could not be previewed.') from None
    return attachment.data, mime, None


def _repair_empty_xlsx_fills(source, repaired):
    # Some spreadsheet exporters write <fill/> instead of an explicit no-fill
    # pattern. openpyxl rejects it; preserve the fill index and all other styles.
    with ZipFile(source) as original:
        if XLSX_STYLES not in original.namelist():
            return False
        styles = fromstring(original.read(XLSX_STYLES))
        empty_fills = [fill for fill in styles.findall(f'{SPREADSHEET_NS}fills/{SPREADSHEET_NS}fill') if not len(fill)]
        if not empty_fills:
            return False
        for fill in empty_fills:
            SubElement(fill, f'{SPREADSHEET_NS}patternFill', {'patternType': 'none'})
        with ZipFile(repaired, 'w', compression=ZIP_DEFLATED) as archive:
            for name in original.namelist():
                archive.writestr(name, tostring(styles, encoding='utf-8') if name == XLSX_STYLES else original.read(name))
    repaired.seek(0)
    return True


def render_xlsx(data, sheet_number):
    too_large = 'This spreadsheet is too large to preview. Download it instead.'
    if not DEFUSEDXML:
        raise PreviewError('Safe spreadsheet parsing is unavailable. Download this file instead.')
    if len(data) > MAX_XLSX:
        raise PreviewError(too_large)
    if data.startswith(OLE_SIGNATURE):
        raise PreviewError('This file is an older Excel workbook or an encrypted workbook. '
                           'Save an unencrypted .xlsx copy to preview it.')
    stage = 'ZIP archive'
    try:
        with BytesIO(data) as source, BytesIO() as repaired:
            with ZipFile(source) as archive:
                entries = archive.infolist()
                if len(entries) > MAX_XLSX_ENTRIES or sum(entry.file_size for entry in entries) > MAX_XLSX_UNPACKED:
                    raise PreviewError(too_large)
                if (len({entry.filename for entry in entries}) != len(entries)
                        or any(entry.flag_bits & 1 or entry.compress_type not in (ZIP_STORED, ZIP_DEFLATED)
                               for entry in entries)):
                    raise PreviewError('This spreadsheet uses an unsupported ZIP format. Download it instead.')
                if '[Content_Types].xml' not in archive.namelist():
                    raise PreviewError('This ZIP file does not contain an Excel .xlsx workbook.')
            source.seek(0)
            stage = 'workbook metadata'
            options = {'read_only': True, 'data_only': True, 'keep_links': False, 'keep_vba': False}
            try:
                book = load_workbook(source, **options)
            except TypeError:
                if not _repair_empty_xlsx_fills(source, repaired):
                    raise
                book = load_workbook(repaired, **options)
                LOG.debug('XLSX preview recovered after normalizing empty fill styles')
            try:
                sheets = book.worksheets
                if not 1 <= sheet_number <= len(sheets):
                    raise PreviewError('That worksheet is not available in the preview.')
                sheet = sheets[sheet_number - 1]
                stage = 'worksheet cells'
                limited = (sheet.max_row or 0) > XLSX_ROWS or (sheet.max_column or 0) > XLSX_COLUMNS
                # Dimensions may be missing or wrong. Read only the bounded window,
                # plus one row and column to detect additional data.
                sheet.reset_dimensions()
                rows = []
                for i, values in enumerate(sheet.iter_rows(min_row=1, min_col=1, max_row=XLSX_ROWS + 1,
                                                          max_col=XLSX_COLUMNS + 1, values_only=True)):
                    if i == XLSX_ROWS:
                        limited |= any(value is not None for value in values)
                        break
                    limited |= values[-1] is not None
                    row = []
                    for value in values[:XLSX_COLUMNS]:
                        text = '' if value is None else str(value)
                        if len(text) > XLSX_CELL_CHARS:
                            text = text[:XLSX_CELL_CHARS] + '…'
                            limited = True
                        row.append(text)
                    while row and not row[-1]:
                        row.pop()
                    rows.append(row)
                while rows and not rows[-1]:
                    rows.pop()
                preview = {'sheets': [s.title for s in sheets], 'rows': rows, 'limited': limited}
            finally:
                book.close()
    except (BadZipFile, InvalidFileException, DefusedXmlException, SyntaxError, ZlibError,
            LookupError, OSError, TypeError, ValueError, AttributeError, StopIteration, NotImplementedError) as exc:
        LOG.debug('XLSX preview failed at %s (%s)', stage, type(exc).__name__)
        if stage == 'ZIP archive' and isinstance(exc, BadZipFile):
            raise PreviewError('This file is not a readable .xlsx archive. It may be mislabeled or damaged.') from None
        raise PreviewError('Could not read this spreadsheet. If it opens in Excel or LibreOffice, '
                           'try saving a new .xlsx copy.') from None
    return json.dumps(preview).encode(), 'application/json', None


def render_pdf(data, settings, page):
    if len(data) > settings.ocr_mb * 1024 * 1024:
        raise PreviewError('This PDF is too large to preview. Download it instead.')
    with tempfile.TemporaryDirectory(prefix='mail-preview-') as folder:
        source = Path(folder) / 'file.pdf'
        source.write_bytes(data)
        prefix = Path(folder) / 'page'

        def poppler(*args):
            return subprocess.run(args, env={**os.environ, 'LC_ALL': 'C'}, timeout=15,
                                  capture_output=True, check=True).stdout

        try:
            info = poppler('pdfinfo', str(source)).decode('ascii', errors='replace')
            count = re.search(r'^Pages:\s*(\d+)\s*$', info, re.MULTILINE)
            if not count or int(count.group(1)) < 1:
                raise PreviewError('Could not determine the number of PDF pages.')
            total = min(int(count.group(1)), settings.ocr_pages)
            if not 1 <= page <= total:
                raise PreviewError('That PDF page is not available in the preview.')
            poppler('pdftoppm', '-f', str(page), '-l', str(page), '-scale-to', '1400', '-singlefile', '-png', str(source), str(prefix))
            return prefix.with_suffix('.png').read_bytes(), 'image/png', (total, int(count.group(1)))
        except FileNotFoundError:
            raise PreviewError('PDF preview requires Debian’s poppler-utils package.') from None
        except (OSError, subprocess.SubprocessError):
            raise PreviewError('Could not render this PDF. It may be damaged or password-protected.') from None
