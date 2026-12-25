"""Observe just the current yt-dlp transport call, without patching shared sockets."""
import http.client
import socket
import ssl
import sys
from time import monotonic_ns
from ipv4_dns import lookup_counts


class NetworkTiming:
    # urllib may connect lazily inside send(), or read a compressed body before
    # returning from urlopen(). Count nested phases only once.
    PHASES = {
        socket.getaddrinfo.__code__: 'dns',
        ssl.SSLSocket.do_handshake.__code__: 'tls',
        http.client.HTTPConnection.connect.__code__: 'other',
        http.client.HTTPSConnection.connect.__code__: 'other',
        http.client.HTTPConnection._tunnel.__code__: 'proxy',
        http.client.HTTPConnection.send.__code__: 'send',
        http.client.HTTPResponse.begin.__code__: 'headers',
        http.client.HTTPResponse.read.__code__: 'body',
    }

    def __init__(self):
        self.stack = []
        self.durations = {}
        self.connections = self.reused = self.attempts = 0
        self.backend = 'unknown'
        self.enabled = False
        self.lookups = {'hits': 0, 'misses': 0}

    def __enter__(self):
        self.token = lookup_counts.set(self.lookups)
        # Never replace a debugger/profiler or instrument another worker.
        if sys.getprofile() is None:
            self.enabled = True
            sys.setprofile(self.observe)
        return self

    def __exit__(self, *_):
        if self.enabled:
            sys.setprofile(None)
        lookup_counts.reset(self.token)

    def observe(self, frame, event, arg):
        if event.startswith('c_'):
            if getattr(arg, '__name__', '') != 'connect' or not isinstance(getattr(arg, '__self__', None), socket.socket):
                return
            phase = 'tcp'
            entering = event == 'c_call'
            if entering:
                self.attempts += 1
        else:
            code = frame.f_code
            entering = event == 'call'
            if entering and code.co_name == '_send':
                module = frame.f_globals.get('__name__')
                if module == 'yt_dlp.networking._urllib':
                    self.backend = 'urllib'
                elif module == 'yt_dlp.networking._requests':
                    self.backend = 'requests'
            if entering and code is http.client.HTTPConnection._send_request.__code__:
                self.connections += 1
                self.reused += frame.f_locals['self'].sock is not None
            phase = self.PHASES.get(code)
            if code.co_name == 'make_ssl_context' and frame.f_globals.get('__name__') == 'yt_dlp.networking._helper':
                phase = 'ssl_setup'
            if not phase:
                return
        now = monotonic_ns()
        if entering:
            self.stack.append([now, 0])
        elif self.stack:
            start, nested = self.stack.pop()
            if self.stack:
                self.stack[-1][1] += now - start
            if phase != 'other':
                self.durations[phase] = self.durations.get(phase, 0) + now - start - nested

    def summary(self, number, elapsed_ns):
        if not self.enabled or not (self.durations or self.backend != 'unknown'):
            return None
        other = max(0, elapsed_ns - sum(self.durations.values()))
        fields = [f'event=http_phases http={number} backend={self.backend} attempts={self.attempts}']
        if self.connections:
            fields.append(f'reused={self.reused}/{self.connections}')
        if any(self.lookups.values()):
            fields.append(f'dns_hits={self.lookups["hits"]} dns_misses={self.lookups["misses"]}')
        for phase in ('ssl_setup', 'dns', 'tcp', 'proxy', 'tls', 'send', 'headers', 'body'):
            if phase in self.durations:
                fields.append(f'{phase}_ms={self.durations[phase] // 1_000_000}')
        fields.append(f'other_ms={other // 1_000_000}')
        return ' '.join(fields)


def time_body(response, number, emit):
    """Measure subsequent reads separately; don't prefetch or change response identity."""
    read = response.read
    elapsed = size = 0

    def timed_read(*args, **kwargs):
        nonlocal elapsed, size
        start = monotonic_ns()
        try:
            data = read(*args, **kwargs)
        except Exception:
            del response.read
            emit(f'event=http_read http={number} read_ms={(elapsed + monotonic_ns() - start) // 1_000_000} bytes={size} failed=1')
            raise
        elapsed += monotonic_ns() - start
        size += len(data)
        if response.closed or not data or (not args and not kwargs):
            del response.read
            emit(f'event=http_read http={number} read_ms={elapsed // 1_000_000} bytes={size}')
        return data

    response.read = timed_read
