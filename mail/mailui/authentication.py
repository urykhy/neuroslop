import re
from email import policy
from email.errors import MessageError
from email.parser import BytesHeaderParser


METHODS = {'spf', 'dkim', 'dmarc', 'arc'}
RESULTS = {'pass', 'fail', 'softfail', 'hardfail', 'neutral', 'none', 'temperror', 'permerror', 'policy', 'bestguesspass'}
AUTH_SERVICE_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,252}\.?')
METHOD_RESULT = re.compile(r'^([a-z][a-z0-9_-]*)(?:/\d+)?\s*=\s*([a-z][a-z0-9_-]*)\b', re.IGNORECASE)


def _sections(value):
    """Split a result header on semicolons outside quoted strings and CFWS comments."""
    part = []
    depth = 0
    quoted = False
    escaped = False
    for char in value:
        if escaped:
            if not depth:
                part.append(char)
            escaped = False
        elif char == '\\' and (depth or quoted):
            escaped = True
            if not depth:
                part.append(char)
        elif depth:
            if char == '(':
                depth += 1
            elif char == ')':
                depth -= 1
        elif not quoted and char == '(':
            depth = 1
            part.append(' ')
        elif char == '"':
            quoted = not quoted
            part.append(char)
        elif not quoted and char == ';':
            yield ''.join(part).strip()
            part = []
        else:
            part.append(char)
    yield ''.join(part).strip()


def _reported(value):
    sections = iter(_sections(value))
    authority = next(sections).split()
    service = authority[0].strip('"') if authority else ''
    service = service.lower().rstrip('.') if AUTH_SERVICE_ID.fullmatch(service) else ''
    results = {}
    for section in sections:
        match = METHOD_RESULT.match(section)
        if not match:
            continue
        method, status = (field.lower() for field in match.groups())
        if method not in METHODS:
            continue
        reported = results.setdefault(method, [])
        status = status if status in RESULTS else 'unknown'
        if status not in reported:
            reported.append(status)
    return service, results


def _domains(mail, name):
    try:
        return {address.domain.lower().rstrip('.') for header in mail.get_all(name, [])
                for address in getattr(header, 'addresses', ()) if address.domain}
    except (AttributeError, IndexError, ValueError, MessageError):
        return set()


def summarize_authentication(raw, trusted_ids):
    mail = BytesHeaderParser(policy=policy.default).parsebytes(raw)
    headers = [(name.lower(), value) for name, value in mail.raw_items()]
    # Do not MIME-decode authserv-id: an encoded lookalike is not the receiver's raw ID.
    candidates = [_reported(value) for name, value in headers if name == 'authentication-results']
    # Use only the nearest matching receiver header, never combine it with downstream copies.
    trusted = next((entry for entry in candidates if entry[0] in trusted_ids), None)
    service, results = trusted or next((entry for entry in candidates if entry[1]), ('', {}))
    spf_header = next((value.strip().lower() for name, value in headers if name == 'received-spf'), '')
    spf_match = re.match(r'^([a-z][a-z0-9_-]*)\b', spf_header)
    spf = spf_match[1] if spf_match else ''
    received_spf = (spf if spf in RESULTS else 'unknown') if spf_header else None
    sender = _domains(mail, 'From')
    reply = _domains(mail, 'Reply-To')
    return {'authserv_id': service or None, 'trusted': trusted is not None, 'results': results,
            'received_spf': received_spf, 'dkim_signature_present': any(name == 'dkim-signature' and value.strip() for name, value in headers),
            'reply_to_mismatch': bool(sender and reply and sender.isdisjoint(reply))}
