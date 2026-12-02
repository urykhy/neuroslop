import re
from dataclasses import dataclass
from pathlib import Path

import yaml

from .saved_searches import KEY as SAVED_SEARCHES, validate_searches


def inside(path, roots):
    return any(path.is_relative_to(root) for root in roots)


@dataclass(frozen=True)
class ConversionConfig:
    enabled: bool = False
    h264_encoder: str = 'nvenc'
    video_bitrate_kbps: int = 5000
    cache_limit_mib: int = 4096
    idle_seconds: int = 90

    @classmethod
    def load(cls, raw):
        if not isinstance(raw, dict) or raw.keys() - cls.__dataclass_fields__.keys():
            raise ValueError('Invalid transcoding settings')
        config = cls(**raw)
        if type(config.enabled) is not bool or config.h264_encoder not in ('nvenc', 'software'):
            raise ValueError('Invalid transcoding.enabled or transcoding.h264_encoder')
        for value, low, high, name in (
            (config.video_bitrate_kbps, 500, 25000, 'video_bitrate_kbps'),
            (config.cache_limit_mib, 32, 65536, 'cache_limit_mib'),
            (config.idle_seconds, 20, 600, 'idle_seconds'),
        ):
            if type(value) is not int or not low <= value <= high:
                raise ValueError(f'transcoding.{name} must be between {low} and {high}')
        return config


@dataclass(frozen=True)
class Config:
    roots: tuple[Path, ...]
    data: Path
    host: str = '127.0.0.1'
    port: int = 8080
    auto_next: bool = True
    aliases: dict | None = None
    orders: dict | None = None
    allowed_hosts: tuple[str, ...] = ()
    transcoding: ConversionConfig = ConversionConfig()
    filename: Path | None = None
    title_overrides: dict[str, str] | None = None
    always_series: tuple[str, ...] = ()

    @classmethod
    def load(cls, filename):
        filename = Path(filename).resolve()
        with filename.open() as f:
            raw = yaml.safe_load(f)
        if not isinstance(raw, dict):
            raise ValueError('Expected a YAML mapping')
        raw.pop('enrichment', None)  # Accept existing configuration files; the feature no longer exists.
        allowed = {'media_roots', 'data_dir', 'host', 'port', 'auto_next',
                   'series_aliases', 'series_orders', 'allowed_hosts', 'transcoding', SAVED_SEARCHES,
                   'title_overrides', 'always_series'}
        if unknown := raw.keys() - allowed:
            raise ValueError(f'Unknown YAML settings: {sorted(unknown)}')

        def as_path(value):
            if not isinstance(value, str) or not value.strip():
                raise ValueError('Expected a nonempty path')
            return (filename.parent / Path(value).expanduser()).resolve()

        entries = raw.get('media_roots')
        if not isinstance(entries, list) or not entries:
            raise ValueError('media_roots must be a nonempty list of paths')
        roots = tuple(dict.fromkeys(map(as_path, entries)))
        data = as_path(raw.get('data_dir', 'app-data'))
        if inside(data, roots) or any(root.is_relative_to(data) for root in roots):
            raise ValueError('data_dir and media_roots must not overlap')
        host, port = raw.get('host', '127.0.0.1'), raw.get('port', 8080)
        auto = raw.get('auto_next', True)
        if not isinstance(host, str) or not host or type(port) is not int or not 1 <= port <= 65535:
            raise ValueError('Invalid host or port')
        if type(auto) is not bool:
            raise ValueError('auto_next must be a boolean')
        aliases, orders = raw.get('series_aliases', {}), raw.get('series_orders', {})
        if not isinstance(aliases, dict) or not all(isinstance(k, str) and isinstance(v, str) and v.strip() for k, v in aliases.items()):
            raise ValueError('series_aliases must map names to names')
        if not isinstance(orders, dict) or not all(isinstance(k, str) and isinstance(v, list) and all(isinstance(s, str) for s in v) for k, v in orders.items()):
            raise ValueError('series_orders must map names to filename lists')
        hosts = raw.get('allowed_hosts', [])
        if not isinstance(hosts, list) or any(not isinstance(h, str) or not re.fullmatch(r'[A-Za-z0-9.-]+', h) for h in hosts):
            raise ValueError('allowed_hosts must list hostnames without ports')
        filenames = [filename for group in orders.values() for filename in group]
        if len(set(filenames)) != len(filenames):
            raise ValueError('Each series_orders filename may be listed only once')
        conversion = ConversionConfig.load(raw.get('transcoding', {}))
        validate_searches(raw.get(SAVED_SEARCHES))
        overrides = raw.get('title_overrides', {})
        if not isinstance(overrides, dict) or not all(isinstance(k, str) and k.strip() and isinstance(v, str) and v.strip()
                                                       for k, v in overrides.items()):
            raise ValueError('title_overrides must map nonempty filenames or titles to titles')
        always_series = raw.get('always_series', [])
        if not isinstance(always_series, list) or not all(isinstance(name, str) and name.strip() for name in always_series):
            raise ValueError('always_series must list nonempty series names')
        return cls(roots, data, host=host, port=port, auto_next=auto, aliases=aliases, orders=orders,
                   allowed_hosts=tuple(hosts), transcoding=conversion, filename=filename,
                   title_overrides=overrides, always_series=tuple(name.strip() for name in always_series))
