import logging
import re
from pathlib import Path

from .message import parse


LOG = logging.getLogger(__name__)


def read_attachment(store, mid, ordinal):
    if type(mid) is not int or mid < 1 or type(ordinal) is not int or ordinal < 0:
        raise LookupError('Attachment is no longer available')
    _, attachments = parse(store.raw(mid))
    return attachments[ordinal]


def safe_filename(name):
    basename = re.split(r'[/\\]', name)[-1]
    basename = re.sub(r'[\x00-\x1f\x7f]', '_', basename).strip()
    return basename if basename and basename not in ('.', '..') else 'attachment'


def download_directory():
    from gi.repository import GLib

    configured = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_DOWNLOAD)
    for candidate in (configured, Path.home() / 'Downloads', Path.home(), Path.cwd()):
        if candidate and Path(candidate).is_dir():
            return str(candidate)
    return ''  # GTK accepts an empty string but not None.


def save_attachment(window, store, mid, ordinal):
    from webview import FileDialog

    try:
        attachment = read_attachment(store, mid, ordinal)
    except LookupError:
        return {'error': 'Attachment is no longer available.'}
    try:
        selected = window.create_file_dialog(FileDialog.SAVE, directory=download_directory(),
                                             save_filename=safe_filename(attachment.name))
        if not selected:
            return {'saved': False}
        # The pywebview GTK dialog does not confirm overwrites. Never silently replace a file.
        with Path(selected[0]).open('xb') as stream:
            stream.write(attachment.data)
    except FileExistsError:
        return {'error': 'A file with that name already exists. Choose a different name.'}
    except (OSError, TypeError, ValueError, RuntimeError) as exc:
        LOG.warning('Could not save attachment (%s)', type(exc).__name__)
        return {'error': 'Could not save the attachment. Choose a writable location and try again.'}
    return {'saved': True}
