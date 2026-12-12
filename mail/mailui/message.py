import hashlib
import re
from dataclasses import dataclass
from email import policy
from email.parser import BytesHeaderParser, BytesParser
from html import escape
from html.parser import HTMLParser


class MailHTML(HTMLParser):
    """Render a fixed tag set without attributes, links, images or remote resources."""

    tags = frozenset('p br div span blockquote pre code b strong i em u s ul ol li h1 h2 h3 h4 hr table tbody thead tr td th'.split())
    hidden = frozenset(('head', 'style', 'script', 'template', 'svg', 'math', 'iframe'))
    blocks = frozenset('p br div blockquote pre li h1 h2 h3 h4 hr tr td th'.split())

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.markup = []
        self.text = []
        self.skip = []

    def handle_starttag(self, tag, attrs):
        if tag in self.hidden:
            self.skip.append(tag)
        if not self.skip and tag in self.tags:
            self.markup.append(f'<{tag}>')
            if tag in self.blocks:
                self.text.append('\n')

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if self.skip:
            if self.skip[-1] == tag:
                self.skip.pop()
        elif tag in self.tags and tag not in ('br', 'hr'):
            self.markup.append(f'</{tag}>')
            if tag in self.blocks:
                self.text.append('\n')

    def handle_data(self, data):
        if not self.skip:
            self.text.append(data)
            self.markup.append(escape(data))


@dataclass
class Attachment:
    name: str
    mime: str
    data: bytes
    charset: str | None = None

    @property
    def pdf(self):
        return self.mime == 'application/pdf' or self.name.lower().endswith('.pdf')


def _text(part):
    if part is None:
        return ''
    try:
        return part.get_content()
    except (UnicodeError, LookupError, KeyError, ValueError):
        return (part.get_payload(decode=True) or b'').decode('utf-8', errors='replace')


def header_text(raw):
    boundary = re.search(rb'\r?\n\r?\n|\r\r', raw)
    candidate = raw[:boundary.start()] if boundary else raw
    # Preserve header order, duplicates and folding, and stop at any malformed body lines.
    message = BytesHeaderParser(policy=policy.default).parsebytes(candidate)
    decoded = '\n'.join(f'{name}: {value}' for name, value in message.raw_items())
    return decoded.encode('utf-8', errors='surrogateescape').decode('utf-8', errors='replace')


def thread_ids(raw):
    """Use reply headers, not subjects, to link retained messages."""
    boundary = re.search(rb'\r?\n\r?\n|\r\r', raw)
    headers = BytesHeaderParser(policy=policy.compat32).parsebytes(raw[:boundary.start()] if boundary else raw)
    tokens = []
    for field in ('Message-ID', 'References', 'In-Reply-To'):
        values = ' '.join(map(str, headers.get_all(field, [])))
        ids = re.findall(r'<([^<>\s@]{1,255}@[^<>\s@]{1,255})>', values)
        if ids:
            tokens.extend(ids[:1] if field == 'Message-ID' else [ids[0], *ids[-63:]])
    return list(dict.fromkeys(tokens))


def parse(raw):
    mail = BytesParser(policy=policy.default).parsebytes(raw)
    html = MailHTML()
    plain = _text(mail.get_body(preferencelist=('plain',)))
    try:
        html.feed(_text(mail.get_body(preferencelist=('html',))))
        html.close()
    except (ValueError, AssertionError):
        html = MailHTML()
    attachments = []
    for part in mail.walk():
        mime = part.get_content_type()
        if part.is_multipart():
            if mime != 'message/rfc822' or part.get_content_disposition() != 'attachment':
                continue
            payload = part.get_payload()[0].as_bytes(policy=policy.SMTP)
        else:
            if part.get_content_disposition() != 'attachment' and not part.get_filename() and mime != 'application/pdf':
                continue
            payload = part.get_payload(decode=True) or b''
        default_name = {'application/pdf': 'document.pdf', 'message/rfc822': 'attachment.eml'}.get(mime, 'attachment')
        name = str(part.get_filename() or default_name)
        attachments.append(Attachment(name, mime, payload, part.get_content_charset()))
    return {
        'subject': str(mail.get('Subject', '')),
        'sender': str(mail.get('From', '')),
        'recipients': ', '.join(str(v) for key in ('To', 'Cc', 'Bcc') for v in mail.get_all(key, [])),
        'body': plain or ''.join(html.text).strip(),
        'html': ''.join(html.markup),
    }, attachments


def fingerprint(raw):
    # Ignore differences in line endings but don't conflate unrelated mail with a shared Message-ID.
    return hashlib.sha256(raw.replace(b'\r\n', b'\n')).hexdigest()
