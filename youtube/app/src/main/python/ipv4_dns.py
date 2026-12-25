"""IPv4 lookups for yt-dlp's urllib connector only, never process-wide socket hooks."""
from collections import OrderedDict
from contextvars import ContextVar
from functools import wraps
import socket
from threading import Lock
from time import monotonic


lookup_counts = ContextVar('lookup_counts', default=None)


class IPv4Cache:
    def __init__(self):
        self.lock = Lock()
        self.network_epoch = None
        self.entries = OrderedDict()

    def lookup(self, address):
        counts = lookup_counts.get()
        epoch = self.network_epoch.get() if self.network_epoch is not None else 0
        key = (epoch, address)
        with self.lock:
            cached = self.entries.get(key)
            if cached and monotonic() < cached[0]:
                if counts is not None:
                    counts['hits'] += 1
                return cached[1]
        if counts is not None:
            counts['misses'] += 1
        # Don't hold the lock over a blocking DNS lookup. An in-flight answer
        # from a previous network can never match the new epoch.
        results = socket.getaddrinfo(*address, socket.AF_INET, socket.SOCK_STREAM)
        if not results:
            raise socket.gaierror('No IPv4 address available')
        with self.lock:
            self.entries[key] = (monotonic() + 60, results)
            self.entries.move_to_end(key)
            if len(self.entries) > 64:
                self.entries.popitem(last=False)
        return results


cache = IPv4Cache()
_install_lock = Lock()


def install():
    # yt-dlp normally calls getaddrinfo(AF_UNSPEC) and filters afterwards.
    # Keep its socket factories (including SOCKS), TLS and original hostnames.
    from yt_dlp.networking import _helper, _urllib
    with _install_lock:
        original = getattr(_urllib, 'create_connection', None)
        if not original or getattr(original, '_daytube_ipv4', False) or not hasattr(_helper, '_socket_connect'):
            return

        @wraps(original)
        def connect(address, timeout=socket._GLOBAL_DEFAULT_TIMEOUT, source_address=None,
                    *, _create_socket_func=_helper._socket_connect):
            if not source_address or source_address[0] != '0.0.0.0':
                return original(address, timeout, source_address, _create_socket_func=_create_socket_func)
            addresses = cache.lookup(address)
            for index, info in enumerate(addresses):
                try:
                    return _create_socket_func(info, timeout, source_address)
                except OSError:
                    if index == len(addresses) - 1:
                        raise

        connect._daytube_ipv4 = True
        _urllib.create_connection = connect
