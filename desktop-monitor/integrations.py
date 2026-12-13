"""Optional collectors. No network or subprocess work is done at import time."""

import csv
import fnmatch
import imaplib
import ipaddress
import json
import os
import re
import shutil
import socket
import ssl
import stat
import subprocess
import tempfile
import time
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from linux_stats import (Meter, disk_model, disk_sort_key, excluded_disk_model, sensor_rows, short_disk_model, text,
                         top_processes)


def command(args, timeout=3):
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=False)


def temperature(value):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if -100 <= value <= 200 else None


def smart_temperature(path, runner=command):
    flags = [] if path.startswith('/dev/nvme') else ['-n', 'standby']
    try:
        result = runner(['smartctl', '-j', *flags, '-A', path])
        # SMART health warning bits don't invalidate the reading. Command/open errors do.
        if result.returncode < 0 or result.returncode & 3:
            return None
        return temperature(json.loads(result.stdout).get('temperature', {}).get('current'))
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def hddtemp_readings(connect=socket.create_connection):
    """Optional legacy daemon, deliberately restricted to loopback."""
    try:
        with connect(('127.0.0.1', 7634), timeout=1) as sock:
            data = bytearray()
            try:
                while len(data) < 16384 and (chunk := sock.recv(4096)):
                    data.extend(chunk)
            except TimeoutError:
                pass
    except OSError:
        return {}
    readings = {}
    for path, _model, raw, unit in re.findall(r'\|(/dev/[^|]+)\|([^|]*)\|([^|]*)\|([CF])(?=\|)', data.decode(errors='replace')):
        value = temperature(raw) if unit == 'C' else temperature((float(raw) - 32) * 5 / 9) if raw.isdigit() else None
        if value is not None:
            readings[path] = value
    # A daemon may have been started with stable /dev/disk/by-id aliases.
    # Also index each reading by its current device path for sysfs lookups.
    for path, value in list(readings.items()):
        readings.setdefault(os.path.realpath(path), value)
    return readings


def compact_disk_label(label, width=15):
    return label if len(label) <= width else label[:width - 1].rstrip() + '…'


@dataclass(frozen=True)
class DiskTemperature:
    label: str
    celsius: float | None
    devices: tuple[str, ...] = ()  # Block-device numbers in /proc/diskstats.

    @property
    def reading(self):
        return f'{self.celsius:.0f}°C' if self.celsius is not None else '—'


@dataclass(frozen=True)
class DiskActivity:
    label: str
    percent: float | None = None
    status: str = ''

    @property
    def caption(self):
        value = f'{self.percent:.0f}% busy' if self.percent is not None else self.status
        return f'{self.label}: {value}'


def activity_devices(drive, nvme):
    # NVMe temperatures are per controller; activity is per block namespace.
    nodes = (node for node in drive.glob('nvme*n*')
             if re.fullmatch(r'nvme\d+(?:c\d+)?n\d+', node.name)) if nvme else (drive,)
    return tuple(sorted({dev for node in nodes if (dev := text(node / 'dev'))}))


def disk_utilization_rows(drives, rates):
    lines = []
    for drive in drives:
        if not isinstance(drive, DiskTemperature):
            lines.append(drive)  # Keep a loading or error message from discovery.
        elif not drive.devices or (rates is not None and not all(dev in rates for dev in drive.devices)):
            lines.append(DiskActivity(drive.label, status='unavailable'))
        elif rates is None or any(rates[dev] is None for dev in drive.devices):
            lines.append(DiskActivity(drive.label, status='sampling'))
        else:
            lines.append(DiskActivity(drive.label, max(rates[dev] for dev in drive.devices)))
    return lines


def drive_temperatures(cfg, sys=Path('/sys'), rows=None, fallback=None):
    settings = cfg['sensors']
    if rows is None:
        rows = sensor_rows(sys, labels=settings.get('labels'), hide=False)
    if fallback is None:
        backend = cfg['storage']['temperature_backend']
        if backend == 'smartctl' and shutil.which('smartctl'):
            fallback = smart_temperature
        elif backend == 'hddtemp':
            daemon_readings = None

            def fallback(path):
                nonlocal daemon_readings
                if daemon_readings is None:
                    daemon_readings = hddtemp_readings()
                return daemon_readings.get(path)
    # NVMe temperatures are per controller, not per block namespace. drivetemp
    # sensors for ATA disks tend to sit below the same SCSI endpoint as the disk.
    sensors = [r for r in rows if r['chip'] in ('nvme', 'drivetemp') and r['channel'] == 'temp1']
    def excluded(sensor):
        return any(fnmatch.fnmatchcase(sensor[key], p) for key in ('id', 'short') for p in settings['exclude'])
    drives = list(sorted((sys / 'class/nvme').glob('nvme*')))
    drives += [p for p in sorted((sys / 'block').glob('sd*'))
               if p.name.startswith('sd') and (p / 'device').exists()]
    readings = []
    seen = set()
    excluded_models = cfg['storage'].get('exclude_models', ())
    for drive in drives:
        nvme = drive.name.startswith('nvme')
        dev_path = drive.resolve() if nvme else (drive / 'device').resolve()
        match = next((r for r in sensors if r['device'] == drive.name or dev_path in r['hw'].resolve().parents), None)
        if match:
            seen.add(match['hw'])
            if excluded(match):
                continue
        model = disk_model(drive)
        if excluded_disk_model(model, excluded_models):
            continue
        value = match['value'] / 1000 if match and match['value'] is not None else fallback('/dev/' + drive.name) if fallback else None
        if value is not None or nvme or not settings['hide_unavailable']:
            readings.append((disk_sort_key(drive), short_disk_model(model, drive.name), value, activity_devices(drive, nvme)))
    for sensor in sensors:
        if sensor['hw'] not in seen and sensor['value'] is not None and not excluded(sensor):
            group = 0 if sensor['chip'] == 'nvme' else 3
            readings.append(((group, sensor['device']), sensor['device'], sensor['value'] / 1000, ()))
    totals = Counter(label.casefold() for _, label, _, _ in readings)
    order = Counter()
    lines = []
    for _, label, value, devices in sorted(readings, key=lambda row: row[0]):
        short = compact_disk_label(label)
        key = label.casefold()
        if totals[key] > 1:
            order[key] += 1
            suffix = f' #{order[key]}'
            short = compact_disk_label(label, 15 - len(suffix)) + suffix
        lines.append(DiskTemperature(short, value, devices))
    return lines


def hardware(cfg, sys=Path('/sys')):
    options = cfg['sensors']
    rows = sensor_rows(sys, labels=options.get('labels'), hide=False)
    fans, temperatures = [], []
    for r in rows:
        if r['chip'] in ('nvme', 'drivetemp'):
            continue
        ids = r['id'], r['short']
        if any(fnmatch.fnmatchcase(key, p) for key in ids for p in options['exclude']):
            continue
        order = next((i for i, pattern in enumerate(options['include'])
                      if any(fnmatch.fnmatchcase(key, pattern) for key in ids)), None)
        if order is None:
            continue
        value = r['value']
        if value is None and options['hide_unavailable']:
            continue
        fan = r['channel'].startswith('fan')
        if value is None:
            value = 'unavailable'
        elif fan:
            value = f'{value} rpm'
        else:
            value = f'{value / 1000:.0f}°C'
        line = f"{r['label']}: {value}"
        if fan:
            fans.append((order, line))
        else:
            temperatures.append(line)
    fan_lines = [line for _, line in sorted(fans, key=lambda item: item[0])]
    return {'CPU sensors': [*temperatures, *fan_lines], 'Drive temperatures': drive_temperatures(cfg, sys, rows)}


GPU_FIELDS = ('index', 'utilization.gpu', 'memory.used', 'memory.total', 'temperature.gpu',
              'clocks.gr', 'clocks.mem', 'fan.speed', 'clocks.max.graphics', 'clocks.max.memory')
DEFAULT_GPU_TEMP_MAX_C = 94


def vram_processes(runner=command):
    # pmon includes graphics and compute processes when supported by the driver.
    try:
        result = runner(['nvidia-smi', 'pmon', '-s', 'm', '-c', '1'])
        if result.returncode:
            return None
    except (OSError, subprocess.SubprocessError):
        return None
    columns, usage, names = None, Counter(), {}
    for line in result.stdout.splitlines():
        line = line.strip()
        if line.startswith('#'):
            header = line[1:].split()
            if {'pid', 'fb', 'command'} <= set(header) and header[-1] == 'command':
                columns = header
            continue
        if columns:
            values = line.split(maxsplit=len(columns) - 1)
            if len(values) != len(columns):
                continue
            row = dict(zip(columns, values))
            if row['pid'].isdigit() and row['fb'].isdigit():
                pid = int(row['pid'])
                usage[pid] += int(row['fb'])
                names[pid] = row['command']
    return top_processes((pid, names[pid], mib) for pid, mib in usage.items()) if columns else None


def clock_reading(label, current, maximum, override=None):
    if not current.isdigit():
        return None
    mhz = int(current)
    limit = override or (int(maximum) if maximum.isdigit() else 0)
    caption = f'{label} {mhz} MHz'
    return Meter(caption, 100 * mhz / limit) if limit else caption


def gpu(settings=None, runner=command):
    settings = settings or {}
    try:
        result = runner(['nvidia-smi', '--query-gpu=' + ','.join(GPU_FIELDS), '--format=csv,noheader,nounits'])
        if result.returncode:
            return {'NVIDIA': ['Unavailable'], 'Temperature': []}
    except (OSError, subprocess.SubprocessError):
        return {'NVIDIA': ['nvidia-smi unavailable'], 'Temperature': []}
    lines, cooling = [], []
    rows = [row for row in csv.reader(result.stdout.splitlines(), skipinitialspace=True)
            if len(row) == len(GPU_FIELDS)]
    for row in rows:
        index, util, used, total, temp, core, mem, fan, max_core, max_mem = (item.strip() for item in row)
        adapter = f'Adapter {int(index) + 1}' if index.isdigit() else 'Adapter'
        if len(rows) > 1:
            lines.append(adapter)
        if used.isdigit() and total.isdigit() and int(total):
            percent = 100 * int(used) / int(total)
            lines.append(Meter(f'VRAM {percent:.0f}%', percent))
        adapter_cooling = []
        if util.isdigit():
            adapter_cooling.append(Meter(f'Load {util}%', int(util)))
        if settings.get('show_temperature', True) and temp.isdigit():
            limit = settings.get('temperature_max_celsius', DEFAULT_GPU_TEMP_MAX_C)
            adapter_cooling.append(Meter(f'Temp {temp}°C', 100 * int(temp) / limit))
        if settings.get('show_fan', True) and fan.isdigit():
            adapter_cooling.append(Meter(f'Fan {fan}%', int(fan)))
        if adapter_cooling and len(rows) > 1:
            cooling.append(adapter)
        cooling.extend(adapter_cooling)
        for label, current, maximum, key in (
            ('Core', core, max_core, 'graphics_max_mhz'), ('Mem', mem, max_mem, 'memory_max_mhz'),
        ):
            reading = clock_reading(label, current, maximum, settings.get(key))
            if reading is not None:
                lines.append(reading)
    return {'NVIDIA': lines or (['—'] if cooling else ['Unavailable']), 'Temperature': cooling}


def plain_imap_host(host):
    # Pin localhost to a numeric address, rather than trusting its DNS mapping.
    if isinstance(host, str):
        if host.lower() == 'localhost':
            return '127.0.0.1'
        try:
            address = ipaddress.ip_address(host)
            if address.is_loopback:
                return str(address)
        except ValueError:
            pass
    raise ValueError('Plain IMAP requires localhost or a loopback IP address')


@dataclass(frozen=True)
class MailCounts:
    unseen: int
    total: int


def mail(settings, tls_client=imaplib.IMAP4_SSL, plain_client=imaplib.IMAP4):
    security, host = settings['security'], settings['host']
    if security == 'plain':
        try:
            host = plain_imap_host(host)
        except ValueError as error:
            return {'Mail': [str(error)]}
    elif security not in ('tls', 'starttls'):
        return {'Mail': ['Unsupported IMAP security mode']}
    secret = os.environ.get(settings['password_env'])
    if not secret:
        return {'Mail': ['Password environment variable not set']}
    try:
        context = ssl.create_default_context() if security != 'plain' else None
        tls = security == 'tls'
        create = tls_client if tls else plain_client
        args = {'ssl_context': context} if tls else {}
        with create(host, settings['port'], timeout=4, **args) as client:
            if security == 'starttls':
                client.starttls(ssl_context=context)
            client.login(settings['user'], secret)
            status, data = client.status(settings['mailbox'], '(MESSAGES UNSEEN)')
            if status == 'OK' and data and isinstance(data[0], bytes):
                counts = dict(re.findall(rb'(MESSAGES|UNSEEN) (\d+)', data[0]))
                if b'MESSAGES' in counts and b'UNSEEN' in counts:
                    return {'Mail': [MailCounts(int(counts[b'UNSEEN']), int(counts[b'MESSAGES']))]}
    except (OSError, imaplib.IMAP4.error):
        pass  # Don't put credentials or IMAP diagnostics in the panel/log.
    return {'Mail': ['Unavailable']}


def condition(code):
    if not isinstance(code, int):
        return 'Unknown conditions'
    if code in (0, 1, 2, 3):
        return ('Clear', 'Mostly clear', 'Partly cloudy', 'Overcast')[code]
    if code in (45, 48):
        return 'Fog'
    if 51 <= code <= 57:
        return 'Drizzle'
    if code in (61, 63, 65, 66, 67, 80, 81, 82):
        return 'Rain'
    if code in (71, 73, 75, 77, 85, 86):
        return 'Snow'
    return 'Thunderstorms' if code in (95, 96, 99) else 'Unknown conditions'


def weather_icon(code, is_day=True):
    name = {
        'Clear': 'clear', 'Mostly clear': 'few-clouds', 'Partly cloudy': 'few-clouds',
        'Overcast': 'overcast', 'Fog': 'fog', 'Drizzle': 'showers', 'Rain': 'showers',
        'Snow': 'snow', 'Thunderstorms': 'storm',
    }.get(condition(code))
    if not name:
        return None
    if not is_day and name in ('clear', 'few-clouds'):
        name += '-night'
    return f'weather-{name}-symbolic'


@dataclass(frozen=True)
class WeatherRow:
    text: str
    icon: str | None = None
    details: tuple[str, str, str, str, str] = ('', '', '', '', '')
    secondary: str = ''


CURRENT_WEATHER_FIELDS = ('temperature_2m', 'apparent_temperature', 'precipitation', 'weather_code', 'is_day')
DAILY_WEATHER_FIELDS = ('temperature_2m_min', 'temperature_2m_max', 'apparent_temperature_min',
                        'apparent_temperature_max', 'precipitation_sum', 'weather_code')


def weather_lines(data, timestamp=None):
    current, daily = data['current'], data['daily']
    code = current['weather_code']
    temperature = f"{current['temperature_2m']:.0f}°C"
    apparent, amount = current.get('apparent_temperature'), current.get('precipitation')
    feels = f'{apparent:.0f}°C' if apparent is not None else '—'
    precip = f'{amount:.1f} mm' if amount is not None else '—'
    lines = [WeatherRow(f'{temperature} / {feels} / {precip}', weather_icon(code, current.get('is_day', 1)),
                        ('Now', condition(code), temperature, feels, precip))]
    def daily_value(field, index):
        series = daily.get(field) or []
        return series[index] if index < len(series) else None

    values = zip(daily['time'], daily['temperature_2m_min'], daily['temperature_2m_max'])
    days = {date.fromisoformat(day): (i, low, high)
            for i, (day, low, high) in enumerate(values)}
    if len(days) < 2:
        raise ValueError('incomplete forecast')
    today = min(days)
    if timestamp is not None:
        # Forecasts roll over in the forecast location's timezone, even if the
        # user is running the panel elsewhere or relying on a stale cache.
        try:
            zone = ZoneInfo(data.get('timezone') or 'UTC')
        except ZoneInfoNotFoundError:
            zone = timezone(timedelta(seconds=data.get('utc_offset_seconds', 0)))
        today = datetime.fromtimestamp(timestamp, zone).date()
    for offset, label in enumerate(('Today', 'Tomorrow')):
        forecast = days.get(today + timedelta(days=offset))
        if forecast is None:
            lines.append(WeatherRow(f'{label}: —', details=(label, '—', '—', '—', '—')))
            continue
        index, low, high = forecast
        temperature = f'{low:.0f}…{high:.0f}°C'
        apparent_low = daily_value('apparent_temperature_min', index)
        apparent_high = daily_value('apparent_temperature_max', index)
        feels = f'{apparent_low:.0f}…{apparent_high:.0f}°C' if None not in (apparent_low, apparent_high) else '—'
        total = daily_value('precipitation_sum', index)
        amount = f'{total:.1f} mm' if total is not None else '—'
        code = daily_value('weather_code', index)
        lines.append(WeatherRow(f'{label}: {temperature}', weather_icon(code),
                                (label, condition(code) if code is not None else '—', temperature, feels, amount),
                                f'{feels} / {amount}' if feels != '—' or total is not None else ''))
    return lines


def temporary_weather_cache(root=Path('/tmp')):
    uid = os.getuid()
    directory = root / f'flux-dashboard-{uid}'
    try:
        directory.mkdir(mode=0o700, exist_ok=True)
        entry = directory.lstat()
    except OSError:
        return None
    # Do not use a directory another user could have planted in /tmp.
    if not stat.S_ISDIR(entry.st_mode) or entry.st_uid != uid or entry.st_mode & 0o077:
        return None
    return directory / 'weather.json'


class Weather:
    def __init__(self, cfg, cache, opener=urlopen, clock=time.time):
        self.cfg, self.cache, self.opener, self.clock = cfg, cache, opener, clock

    def load(self, coords):
        if self.cache is not None:
            try:
                saved = json.loads(self.cache.read_text())
                if saved['coordinates'] == coords:
                    forecast = saved['forecast']
                    complete = (all(field in forecast['current'] for field in CURRENT_WEATHER_FIELDS)
                                and all(field in forecast['daily'] for field in DAILY_WEATHER_FIELDS))
                    # Older forecasts still work offline but should not delay a refresh for the new fields.
                    return weather_lines(forecast, self.clock()), saved.get('fetched_at') if complete else None
            except (OSError, KeyError, ValueError, TypeError):
                pass
        return None, None

    def fetch(self):
        coords = [self.cfg['latitude'], self.cfg['longitude']]
        cached, fetched_at = self.load(coords)
        if cached and isinstance(fetched_at, (int, float)):
            if 0 <= self.clock() - fetched_at < self.cfg['refresh_seconds']:
                return {'Weather': cached}
        params = dict(latitude=coords[0], longitude=coords[1], timezone='auto', forecast_days=2,
                      temperature_unit='celsius', precipitation_unit='mm',
                      current=','.join(CURRENT_WEATHER_FIELDS), daily=','.join(DAILY_WEATHER_FIELDS))
        try:
            with self.opener('https://api.open-meteo.com/v1/forecast?' + urlencode(params), timeout=5) as response:
                data = json.loads(response.read(256 * 1024))
            lines = weather_lines(data)
            self.save({'coordinates': coords, 'forecast': data, 'fetched_at': self.clock()})
            return {'Weather': lines}
        except (OSError, KeyError, ValueError, TypeError):
            if cached:
                return {'Weather': ['Stale · last forecast', *cached]}
        return {'Weather': ['Unavailable']}

    def save(self, data):
        if self.cache is None:
            return
        name = None
        try:
            self.cache.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(mode='w', dir=self.cache.parent, delete=False) as output:
                name = output.name
                json.dump(data, output)
            os.replace(name, self.cache)
        except OSError:
            pass
        finally:
            if name is not None:
                try:
                    Path(name).unlink(missing_ok=True)
                except OSError:
                    pass
