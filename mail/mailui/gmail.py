import hashlib
import hmac
import json
import secrets
import time
from base64 import urlsafe_b64encode
from threading import Lock
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


TOKEN_URL = 'https://oauth2.googleapis.com/token'
AUTHORIZE_URL = 'https://accounts.google.com/o/oauth2/v2/auth'
USERINFO_URL = 'https://openidconnect.googleapis.com/v1/userinfo'
MAIL_SCOPE = 'https://mail.google.com/'


class GmailTokenError(Exception):
    """A safe, user-facing failure without raw OAuth responses or credentials."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def google_json(request, operation, *, proxy=None):
    handlers = [NoRedirect()]
    if proxy:
        # Both endpoints use HTTPS through a CONNECT tunnel; normal TLS checks apply.
        handlers.append(ProxyHandler({'https': proxy}))
    try:
        with build_opener(*handlers).open(request, timeout=20) as response:
            payload = json.loads(response.read(65_537))
    except HTTPError as exc:
        exc.close()
        raise GmailTokenError(f'Google rejected {operation} (HTTP {exc.code}).') from None
    except (ValueError, OSError):
        raise GmailTokenError(f'Could not read Google’s response for {operation}.') from None
    if not isinstance(payload, dict):
        raise GmailTokenError('Invalid Google response.')
    return payload


def token_request(form, operation, *, proxy=None):
    return google_json(Request(TOKEN_URL, data=urlencode(form).encode('ascii'),
                               headers={'Content-Type': 'application/x-www-form-urlencoded',
                                        'Accept': 'application/json'}), operation, proxy=proxy)


def valid_token(token):
    return isinstance(token, str) and bool(token) and token.isascii() and token.isprintable() and not any(c.isspace() for c in token)


def valid_proxy_url(url):
    if not valid_token(url):
        return False
    try:
        parsed = urlsplit(url)
        return (url.startswith('http://') and bool(parsed.hostname) and parsed.port != 0
                and parsed.path in ('', '/') and not parsed.query and not parsed.fragment)
    except ValueError:
        return False


class GmailAuthorization:
    def __init__(self, settings, on_connected):
        self.settings = settings
        self.on_connected = on_connected
        self.lock = Lock()
        self.attempt = None
        self.exchanging = False
        self.error = ''

    def status(self):
        with self.lock:
            if self.attempt and time.monotonic() >= self.attempt[0]:
                self.attempt = None
                self.error = 'Google sign-in timed out. Try again.'
            connected = bool(self.settings.imap['oauth'].get('refresh_token'))
            return {'connected': connected, 'pending': bool(self.attempt or self.exchanging), 'error': self.error}

    def begin(self, redirect_uri):
        account = self.settings.imap
        with self.lock:
            if self.exchanging:
                raise GmailTokenError('Google sign-in is finishing. Wait a moment before retrying.')
            state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
            self.attempt = (time.monotonic() + 300, state, verifier, redirect_uri)
            self.error = ''
        challenge = urlsafe_b64encode(hashlib.sha256(verifier.encode('ascii')).digest()).decode('ascii').rstrip('=')
        return AUTHORIZE_URL + '?' + urlencode({
            'client_id': account['oauth']['client_id'], 'redirect_uri': redirect_uri, 'response_type': 'code',
            'scope': f'{MAIL_SCOPE} openid email', 'login_hint': account['username'], 'access_type': 'offline',
            'prompt': 'consent', 'state': state, 'code_challenge': challenge, 'code_challenge_method': 'S256',
        })

    def finish(self, state, code, error):
        with self.lock:
            if (not self.attempt or not isinstance(state, str) or not state.isascii()
                    or not hmac.compare_digest(state, self.attempt[1]) or time.monotonic() >= self.attempt[0]):
                return False
            _, _, verifier, redirect_uri = self.attempt
            self.attempt = None
            self.exchanging = True
        try:
            if error or not valid_token(code):
                raise GmailTokenError('Google sign-in was cancelled or denied. You can try again in Mailbox.')
            account = self.settings.imap
            oauth = account['oauth']
            proxy = oauth.get('proxy')
            tokens = token_request({'grant_type': 'authorization_code', 'code': code, 'redirect_uri': redirect_uri,
                                    'code_verifier': verifier, 'client_id': oauth['client_id'],
                                    'client_secret': oauth['client_secret']}, 'the authorization code exchange', proxy=proxy)
            access, refresh, scope = (tokens.get(key) for key in ('access_token', 'refresh_token', 'scope'))
            if not valid_token(access) or str(tokens.get('token_type', '')).lower() != 'bearer' or not valid_token(refresh):
                raise GmailTokenError('Google did not return usable credentials for offline access.')
            if not isinstance(scope, str) or MAIL_SCOPE not in scope.split():
                raise GmailTokenError('Gmail access was not granted. Allow Gmail access when retrying.')
            profile = google_json(Request(USERINFO_URL, headers={'Authorization': f'Bearer {access}'}),
                                  'account verification', proxy=proxy)
            email = profile.get('email')
            if profile.get('email_verified') is not True or not isinstance(email, str) or email.casefold() != account['username'].casefold():
                raise GmailTokenError('Google authorized a different account. Select the account configured in Mailbox.')
            self.settings.save_gmail_refresh_token(refresh)
            self.on_connected()
            return True
        except GmailTokenError as exc:
            with self.lock:
                self.error = str(exc)
        except (OSError, ValueError):
            with self.lock:
                self.error = 'Could not save Gmail credentials. Check the local YAML configuration and restart if it changed.'
        finally:
            with self.lock:
                self.exchanging = False
        return False


class GmailAccessToken:
    def __init__(self, credentials):
        self.credentials = credentials
        self.lock = Lock()
        self.token = None
        self.valid_until = 0.0

    def invalidate(self, rejected_token):
        with self.lock:
            if self.token == rejected_token:
                self.token = None

    def get(self):
        with self.lock:
            return self._get()

    def _get(self):
        if not self.credentials.get('refresh_token'):
            raise GmailTokenError('Connect Gmail in the sidebar before sending or syncing.')
        if self.token and time.monotonic() < self.valid_until:
            return self.token
        form = {'grant_type': 'refresh_token', **{
            key: self.credentials[key] for key in ('client_id', 'client_secret', 'refresh_token')
        }}
        payload = token_request(form, 'the token refresh', proxy=self.credentials.get('proxy'))
        token, seconds = payload.get('access_token'), payload.get('expires_in')
        if (not valid_token(token) or type(seconds) is not int or seconds <= 0
                or str(payload.get('token_type', '')).lower() != 'bearer'):
            raise GmailTokenError('Invalid Google access token or expiry')
        self.token = token
        self.valid_until = time.monotonic() + max(0, seconds - 60)
        return token
