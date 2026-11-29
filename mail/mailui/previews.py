import mimetypes
import os
import re
import subprocess
import tempfile
from io import BytesIO
from pathlib import Path

from PIL import Image, UnidentifiedImageError


IMAGES = {'PNG': 'image/png', 'JPEG': 'image/jpeg', 'GIF': 'image/gif', 'WEBP': 'image/webp', 'BMP': 'image/bmp'}
TEXT = {'application/json', 'application/xml', 'image/svg+xml'}
MAX_TEXT = 1024 * 1024
MAX_IMAGE = 20 * 1024 * 1024
MAX_PIXELS = 24_000_000


class PreviewError(Exception):
    pass


def preview_kind(name, mime):
    if mime == 'application/pdf' or name.lower().endswith('.pdf'):
        return 'pdf'
    candidates = (mime, mimetypes.guess_file_type(name)[0] or '') if mime == 'application/octet-stream' else (mime,)
    if any(value in IMAGES.values() for value in candidates):
        return 'image'
    if any(value.startswith('text/') or value in TEXT for value in candidates):
        return 'text'
    return None


def render_preview(attachment, settings, page):
    kind = preview_kind(attachment.name, attachment.mime)
    if not kind:
        raise PreviewError('This file type cannot be previewed. Download the attachment to open it.')
    if kind == 'pdf':
        return render_pdf(attachment.data, settings, page)
    if page != 1:
        raise PreviewError('This attachment has no additional pages.')
    if kind == 'text':
        if len(attachment.data) > MAX_TEXT:
            raise PreviewError('This text file is too large to preview. Download it instead.')
        encoding = 'utf-16' if attachment.data.startswith((b'\xff\xfe', b'\xfe\xff')) else 'utf-8-sig'
        return attachment.data.decode(encoding, errors='replace').encode(), 'text/plain; charset=utf-8', None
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
