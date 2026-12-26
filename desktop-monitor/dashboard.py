#!/usr/bin/env python3
"""Fluxbox dashboard entry point; GTK is loaded only for the panel."""

import argparse
import math
import os
import re
import sys
import tomllib
from pathlib import Path

from linux_stats import sensor_rows

HERE = Path(__file__).resolve().parent
DEFAULTS = HERE / 'dashboard.toml'


def merge(base, overrides):
    for key, value in overrides.items():
        # A supplied interface table is the full list, including an empty table.
        if key != 'interfaces' and isinstance(base.get(key), dict) and isinstance(value, dict):
            merge(base[key], value)
        else:
            base[key] = value
    return base


def load_config(path):
    with DEFAULTS.open('rb') as file:
        cfg = tomllib.load(file)
    if path != DEFAULTS:
        with path.open('rb') as file:
            merge(cfg, tomllib.load(file))
    for key in ('background_image', 'wallpaper'):
        if name := cfg['appearance'].get(key):
            asset = Path(name).expanduser()
            asset = path.parent / asset
            if key == 'background_image' and asset.name == 'conky-background.png' and not asset.is_file():
                # Older configs pointed at the bundled image; use the built-in gradient instead.
                cfg['appearance'][key] = ''
            else:
                cfg['appearance'][key] = asset.resolve()
    for name in cfg['storage']['mounts']:
        if not isinstance(name, str) or not name.startswith('/') or os.path.normpath(name) != name:
            raise ValueError(f'not an absolute, normalized mount point: {name!r}')
    if cfg['storage']['temperature_backend'] not in ('hwmon', 'smartctl', 'hddtemp'):
        raise ValueError('storage.temperature_backend must be hwmon, smartctl, or hddtemp')
    patterns = cfg['storage']['exclude_models']
    if not isinstance(patterns, list) or not all(isinstance(pattern, str) and pattern for pattern in patterns):
        raise ValueError('storage.exclude_models must be a list of non-empty model names or globs')
    if cfg['mail']['security'] not in ('tls', 'starttls', 'plain'):
        raise ValueError('mail.security must be tls, starttls, or plain')
    if cfg['mail']['security'] == 'plain':
        from integrations import plain_imap_host
        plain_imap_host(cfg['mail']['host'])
    command = cfg['mail']['click_command']
    if (not isinstance(command, list)
            or not all(isinstance(arg, str) and '\0' not in arg for arg in command)
            or (command and not command[0].strip())):
        raise ValueError('mail.click_command must be an array of strings starting with a program, or an empty array')
    for value, maximum in ((cfg['weather']['latitude'], 90), (cfg['weather']['longitude'], 180)):
        if not -maximum <= value <= maximum:
            raise ValueError('weather coordinates are out of range')
    for value in (cfg['refresh_seconds'], cfg['weather']['refresh_seconds']):
        if not math.isfinite(value) or value < 1:
            raise ValueError('refresh_seconds must be finite and at least 1')
    if not isinstance(cfg['appearance'].get('compact', False), bool):
        raise ValueError('appearance.compact must be true or false')
    if not 0 <= cfg['appearance']['background_image_opacity'] <= 1:
        raise ValueError('appearance.background_image_opacity must be between 0 and 1')
    for key in ('graphics_max_mhz', 'memory_max_mhz'):
        if key in cfg['gpu']:
            value = cfg['gpu'][key]
            if type(value) is not int or value <= 0:
                raise ValueError(f'gpu.{key} must be a positive integer in MHz')
    limit = cfg['gpu'].get('temperature_max_celsius')
    if limit is not None and (type(limit) is not int or limit <= 0):
        raise ValueError('gpu.temperature_max_celsius must be a positive integer')
    sensor = cfg['cpu']['temperature_sensor']
    if not isinstance(sensor, str) or (sensor and not re.fullmatch(r'[\w.-]+/temp[1-9][0-9]*', sensor)):
        raise ValueError('cpu.temperature_sensor must be chip/tempN or empty')
    return cfg


def main():
    config_dir = Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config')
    user_config = config_dir / 'flux-dashboard/dashboard.toml'
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, default=user_config if user_config.exists() else DEFAULTS)
    parser.add_argument('--sensors', action='store_true', help='list discoverable sensor IDs, including excluded ones')
    parser.add_argument('--demo', action='store_true', help='show fixture values; do not contact services or drivers')
    args = parser.parse_args()
    try:
        cfg = load_config(args.config.expanduser().resolve())
        if args.sensors:
            for row in sensor_rows(hide=False):
                print(f"{row['id']}  {row['value'] if row['value'] is not None else 'unavailable'}")
            return 0
        from panel import run
        return run(cfg, args.demo)
    except (OSError, ValueError, ImportError, KeyError, TypeError) as error:
        print(f'flux-dashboard: {error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
