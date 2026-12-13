import io
import imaplib
import json
import socket
import subprocess
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from dashboard import DEFAULTS, load_config
from integrations import (DiskActivity, DiskTemperature, MailCounts, Weather, WeatherRow, disk_utilization_rows,
                          gpu, hardware, hddtemp_readings, mail, smart_temperature, temporary_weather_cache,
                          vram_processes, weather_icon)
from linux_stats import (GIB, LinuxStats, Meter, ProcessUsage, capacity, cpu_temperature, disk_busy_rates,
                         disk_counters, format_rate, mounts_from, network_rate)


class LinuxTests(unittest.TestCase):
    def test_sandboxed_firefox_workers_are_grouped_via_ancestry(self):
        with tempfile.TemporaryDirectory() as folder:
            proc = Path(folder)
            for pid, parent, start, name, pages in (
                (20, 1, 2, 'firefox-esr', 256), (21, 20, 3, 'forkserver', 0),
                (22, 21, 4, 'Isolated Web Co', 256), (23, 1, 5, 'Isolated Web Co', 256),
                (24, 20, 1, 'Isolated Web Co', 256),  # PID 20 is newer, so don't attach this row.
                (25, 20, 5, 'RDD Process', 0),
            ):
                path = proc / str(pid)
                path.mkdir()
                fields = ['0'] * 22
                fields[0], fields[1], fields[19], fields[21] = 'S', str(parent), str(start), str(pages)
                (path / 'stat').write_text(f'{pid} ({name}) ' + ' '.join(fields))
                if pid in (20, 22):
                    (path / 'status').write_text('VmSwap:\t1024 kB\n')
            usage = ProcessUsage(proc, iter((1, 2)).__next__)
            usage.ticks, usage.page_mib = 100, 1 / 256
            sample = usage.sample()
            self.assertEqual(sample['RAM processes'], [('Isolated Web Co', 2, 2), ('firefox-esr', 2, 2)])
            self.assertEqual(sample['Swap processes'], [('firefox-esr', 2, 2)])
            for pid in (20, 22, 23, 24):
                stat = proc / str(pid) / 'stat'
                head, _, tail = stat.read_text().rpartition(')')
                fields = tail.split()
                fields[11] = '25'
                stat.write_text(f'{head}) ' + ' '.join(fields))
            self.assertEqual(usage.sample()['CPU processes'], [('Isolated Web Co', 2, 50), ('firefox-esr', 2, 50)])

    def test_process_usage_ranks_rss_and_cpu_delta_and_ignores_reused_pid(self):
        with tempfile.TemporaryDirectory() as folder:
            proc = Path(folder)
            clock = iter((1, 3, 5)).__next__
            usage = ProcessUsage(proc, clock)
            usage.ticks, usage.page_mib = 100, 1 / 256

            def sample_pid(pid, name, ticks, pages, start=1):
                path = proc / str(pid)
                path.mkdir(exist_ok=True)
                fields = ['0'] * 22
                fields[0] = 'R'
                fields[11], fields[12], fields[19], fields[21] = map(str, (ticks, 2, start, pages))
                (path / 'stat').write_text(f'{pid} ({name}) ' + ' '.join(fields))

            names = ('browser', 'renderer', 'app ) worker', 'app ) worker', 'unrelated', 'worker', 'idle')
            for pid, name in enumerate(names, 1):
                sample_pid(pid, name, 100, 256 * pid if pid < 6 else 0)
                if pid in (1, 2, 5, 6, 7):
                    (proc / str(pid) / 'exe').symlink_to('/usr/bin/browser' + (' (deleted)' if pid == 5 else ''))
            warmup = usage.sample()
            self.assertIsNone(warmup['CPU processes'])
            expected_ram = [('browser', 3, 8), ('app ) worker', 2, 7)]
            self.assertEqual(warmup['RAM processes'], expected_ram)
            for pid, name in enumerate(names, 1):
                sample_pid(pid, name, 100 + (50 * pid if pid != 7 else 0), 256 * pid if pid < 6 else 0,
                           start=2 if pid == 5 else 1)
            sample = usage.sample()
            self.assertEqual(sample['CPU processes'], [('browser', 3, 225), ('app ) worker', 2, 175)])
            self.assertEqual(sample['RAM processes'], expected_ram)
            self.assertEqual(usage.sample()['CPU processes'], [])

    def test_swap_ranks_top_three_names_by_combined_usage(self):
        with tempfile.TemporaryDirectory() as folder:
            proc = Path(folder)
            for pid, (name, exe, swap) in enumerate((
                ('main', 'browser', '2048 kB'), ('worker', 'browser', '2048 kB'),
                ('idle', 'browser', '0 kB'), ('mailer', None, '3072 kB'),
                ('editor', None, '512 kB'), ('terminal', None, '512 kB'),
                ('missing', None, None), ('malformed', None, 'not a number'),
            ), 1):
                path = proc / str(pid)
                path.mkdir()
                (path / 'stat').write_text(f'{pid} ({name}) S' + ' 0' * 21)
                if exe:
                    (path / 'exe').symlink_to('/usr/bin/' + exe)
                if swap is not None:
                    (path / 'status').write_text(f'Name:\t{name}\nVmSwap:\t{swap}\n')
            usage = ProcessUsage(proc)
            sample = usage.sample()
            self.assertEqual(sample['Swap processes'], [('browser', 2, 4), ('mailer', 1, 3), ('editor', 1, 0.5)])
            self.assertEqual(sample['RAM processes'], [])
            for status in proc.glob('*/status'):
                status.unlink()
            self.assertEqual(usage.sample()['Swap processes'], [])

    def test_removed_background_asset_falls_back_to_builtin_gradient(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'dashboard.toml'
            path.write_text('[appearance]\nbackground_image = "conky-background.png"\n')
            self.assertEqual(load_config(path)['appearance']['background_image'], '')
            custom = path.parent / 'conky-background.png'
            custom.touch()
            self.assertEqual(load_config(path)['appearance']['background_image'], custom)

    def test_network_rate_uses_short_binary_units(self):
        self.assertEqual(format_rate(1536), '1.5 K')
        self.assertEqual(format_rate(2 * 1024**2), '2.0 M')

    def test_utilization_color_thresholds(self):
        self.assertEqual(Meter('load', 69).level, 'normal')
        self.assertEqual(Meter('load', 70).level, 'high')
        self.assertEqual(Meter('load', 89).level, 'high')
        self.assertEqual(Meter('load', 90).level, 'critical')
        self.assertEqual(Meter('low space', 60, warning=True).level, 'high')
        self.assertEqual(Meter('track', 99, utilization=False).level, 'normal')

    def test_zram_separates_swap_slots_and_non_swap_devices(self):
        with tempfile.TemporaryDirectory() as folder:
            sys = Path(folder)
            collector = LinuxStats(load_config(DEFAULTS), proc=sys, sys=sys)
            self.assertEqual(collector.memory(), ['Unavailable'])
            (sys / 'swaps').write_text('Filename Type Size Used Priority\n/dev/zram0 partition 8 2 100\n'
                                       '/swapfile file 32 12 10\n/other\\040swap file 8 6 5\n'
                                       '/dev/sda3 partition 40 40 5\n')
            for name, size, stats in (('zram0', '8192', '4096 800 1000'),
                                      ('zram1', '4096', '4096 800 1000'), ('zram2', '0', '0 0 0'),
                                      ('zram3', '12288', '0 0 0')):
                device = sys / 'block' / name
                device.mkdir(parents=True)
                (device / 'disksize').write_text(size)
                (device / 'mm_stat').write_text(stats)
            self.assertEqual(collector.memory(), [Meter('Swap file 45%', 45), Meter('ZRAM swap 25%', 25),
                                                  Meter('ZRAM cache 25%', 25)])
            (sys / 'swaps').write_text('Filename Type Size Used Priority\n/dev/zram0 partition 8 2 100\n')
            self.assertEqual(collector.memory()[0], 'Swap file off')

    def test_mount_names_and_overmount(self):
        raw = '10 1 8:1 / /u01 rw - ext4 /dev/sda1 rw\n11 1 8:2 / /hello\\040world rw - ext4 path rw\n'
        self.assertEqual(mounts_from(raw), {'/u01': '8:1', '/hello world': '8:2'})
        raw += '12 1 9:0 / /u01 rw - ext4 path rw\n'
        self.assertEqual(mounts_from(raw, lambda _: '9:0')['/u01'], '9:0')

    def test_capacity_warning_uses_available_and_either_threshold(self):
        info = SimpleNamespace(f_bavail=4, f_frsize=GIB, f_blocks=102, f_bfree=6)
        stat = lambda _: info
        self.assertEqual(capacity('/', 0, 0, stat), (4.0, 96.0, False))
        self.assertTrue(capacity('/', 5, 0, stat)[2])
        self.assertTrue(capacity('/', 0, 5, stat)[2])

    def test_space_accepts_luks_mount_and_reports_missing_mounts(self):
        with tempfile.TemporaryDirectory() as folder:
            proc = Path(folder)
            (proc / 'self').mkdir(parents=True)
            (proc / 'self/mountinfo').write_text('10 1 253:3 / / rw - ext4 /dev/dm-3 rw\n'
                                               '11 1 8:33 / /u01 rw - ext4 ignored rw\n')
            collector = LinuxStats(load_config(DEFAULTS), proc)
            with patch('linux_stats.capacity', return_value=(40, 50, False)) as fs:
                space = collector.storage()
            self.assertEqual(fs.call_count, 2)
            self.assertEqual(space, [Meter('/: 40 GiB free', 50), Meter('/u01: 40 GiB free', 50),
                                     ('/u02: not mounted', True), ('/u03: not mounted', True)])

    def test_load_bar_is_scaled_by_logical_cpus(self):
        with tempfile.TemporaryDirectory() as folder:
            proc = Path(folder)
            (proc / 'loadavg').write_text('3.00 2.00 1.00 1/100 10')
            with patch('linux_stats.os.cpu_count', return_value=4):
                self.assertIn(Meter('Load 3.00/2.00/1.00', 75), LinuxStats(load_config(DEFAULTS), proc).system())

    def test_cpu_temperature_follows_chip_and_temp7(self):
        with tempfile.TemporaryDirectory() as folder:
            sys = Path(folder)
            for index, chip, value in ((1, 'other-chip', 82000), (2, 'nct6793', 42000)):
                hw = sys / 'class/hwmon' / f'hwmon{index}'
                hw.mkdir(parents=True)
                (hw / 'name').write_text(chip)
                (hw / 'temp7_input').write_text(str(value))
                (hw / 'temp3_input').write_text('99000')
            self.assertEqual(cpu_temperature(sys, 'nct6793/temp7'), Meter('Temp 42°C', 42))
            (hw / 'temp7_crit').write_text('84000')
            self.assertEqual(cpu_temperature(sys, 'nct6793/temp7'), Meter('Temp 42°C', 50))
            (hw / 'temp7_fault').write_text('1')
            self.assertEqual(cpu_temperature(sys, 'nct6793/temp7'), 'Temp unavailable')

    def test_disk_busy_rates_use_elapsed_time_and_reset_baselines(self):
        previous = {'8:0': ('sda', 100), '8:16': ('sdb', 100), '8:32': ('sdc', 1500)}
        current = disk_counters('8 0 sda 1 0 4096 0 1 0 8192 0 0 1100 0\n'
                                '8 16 sdd 1 0 4096 0 1 0 8192 0 0 1200 0\n'
                                '8 32 sdc 1 0 4096 0 1 0 8192 0 0 1000 0')
        self.assertEqual(disk_busy_rates(previous, current, 2), {'8:0': 50, '8:16': None, '8:32': None})

    def test_used_space_skips_bind_mount_but_keeps_another_partition(self):
        cfg = load_config(DEFAULTS)
        cfg['storage']['mounts'] = ['/u02', '/u02', '/u03', '/u01']
        collector = LinuxStats(cfg)
        with (patch('linux_stats.mounts_from', return_value={'/u02': '8:1', '/u03': '8:1', '/u01': '8:2'}),
              patch('linux_stats.capacity', return_value=(40, 50, False)) as fs):
            space = collector.storage()
        self.assertEqual([call.args[0] for call in fs.call_args_list], ['/u02', '/u01'])
        self.assertEqual(space, [Meter('/u02: 40 GiB free', 50), Meter('/u01: 40 GiB free', 50)])

    def test_ppp_total_ignores_new_reset_and_non_vpn_links(self):
        previous = {'ppp-a': ('1', 10, 5), 'ppp-b': ('2', 10, 10), 'ppp-reset': ('5', 50, 50),
                    'ppp-old': ('3', 10, 10), 'eth0': ('6', 0, 0)}
        current = {'ppp-a': ('1', 110, 45), 'ppp-b': ('2', 90, 30), 'ppp-reset': ('5', 0, 1),
                   'ppp-old': ('4', 100, 100), 'ppp-new': ('7', 400, 900), 'eth0': ('6', 200, 200)}
        self.assertEqual(network_rate(['ppp-*'], previous, current, 2), ('ok', (90, 30)))
        self.assertEqual(network_rate(['ppp-*'], {}, current, 2), ('sampling', None))
        self.assertEqual(network_rate(['ppp-*'], current, {}, 2), ('disconnected', None))

    def test_nvme_composite_once_per_controller_and_sensor_filters(self):
        with tempfile.TemporaryDirectory() as folder:
            sys = Path(folder)
            (sys / 'class/nvme').mkdir(parents=True)
            (sys / 'class/hwmon').mkdir()
            for i in range(2):
                ctrl = sys / 'devices' / f'nvme{i}'
                hw = ctrl / 'hwmon' / f'hwmon{i}'
                hw.mkdir(parents=True)
                (ctrl / 'model').write_text('Samsung SSD 980 1TB' if i == 0 else '')
                (sys / 'class/nvme' / ctrl.name).symlink_to(ctrl)
                (sys / 'class/hwmon' / hw.name).symlink_to(hw)
                (hw / 'device').symlink_to(ctrl)
                if i == 0:
                    for name, dev in (('nvme0n1', '259:0'), ('nvme0n2', '259:1'), ('nvme0n1p1', '259:2')):
                        (ctrl / name).mkdir()
                        (ctrl / name / 'dev').write_text(dev)
                for name, value in {'name': 'nvme', 'temp1_label': 'Composite', 'temp1_input': '42000',
                                    'temp2_label': 'Sensor 1', 'temp2_input': '62000'}.items():
                    (hw / name).write_text(value)
            cfg = load_config(DEFAULTS)
            rows = hardware(cfg, sys)['Drive temperatures']
            self.assertEqual(rows, [DiskTemperature('Samsung 980', 42, ('259:0', '259:1')), DiskTemperature('nvme1', 42)])
            self.assertEqual(disk_utilization_rows(rows, {'259:0': 10, '259:1': 40, '259:2': 95}),
                             [DiskActivity('Samsung 980', 40), DiskActivity('nvme1', status='unavailable')])
            self.assertEqual(disk_utilization_rows(rows, {'259:0': None, '259:1': 40})[0],
                             DiskActivity('Samsung 980', status='sampling'))
            cfg['sensors']['exclude'] = ['nvme@nvme1/*']
            self.assertEqual(hardware(cfg, sys)['Drive temperatures'], rows[:1])

    def test_default_sensors_hide_unselected_channels(self):
        with tempfile.TemporaryDirectory() as folder:
            sys = Path(folder)
            hw = sys / 'class/hwmon/hwmon0'
            hw.mkdir(parents=True)
            for name, value in {'name': 'coretemp', 'temp1_label': 'Package id 0',
                                'temp1_input': '42000', 'temp2_label': 'Core 0',
                                'temp2_input': '40000', 'fan1_input': '500'}.items():
                (hw / name).write_text(value)
            fan_hw = hw.with_name('hwmon1')
            fan_hw.mkdir()
            for name, value in {'name': 'nct6793', 'fan1_input': '600', 'fan2_input': '700',
                                'fan3_input': '0'}.items():
                (fan_hw / name).write_text(value)
            sections = hardware(load_config(DEFAULTS), sys)
            self.assertEqual(sections['CPU sensors'], ['Package id 0: 42°C', 'CPU fan: 700 rpm', 'CHA fan: 600 rpm'])


class IntegrationsTests(unittest.TestCase):
    def test_vram_processes_include_graphics_and_sum_across_gpus(self):
        rows = '''# gpu pid type fb ccpm command
# Idx # C/G MB MB name
0 12 G 120 - compositor
1 12 G 30 - compositor
0 15 C 320 - ai worker
0 14 G 30 - browser
0 21 C 10 - other
2 - - - - -
'''
        runner = MagicMock(return_value=SimpleNamespace(returncode=0, stdout=rows))
        self.assertEqual(vram_processes(runner), [(15, 'ai worker', 320), (12, 'compositor', 150), (14, 'browser', 30)])
        runner.assert_called_once_with(['nvidia-smi', 'pmon', '-s', 'm', '-c', '1'])
        runner.return_value.stdout = '# gpu pid type fb command\n0 - - - -\n'
        self.assertEqual(vram_processes(runner), [])
        runner.return_value.returncode = 1
        self.assertIsNone(vram_processes(runner))

    def test_weather_icon_maps_night_and_precipitation_codes(self):
        self.assertEqual(weather_icon(0, is_day=False), 'weather-clear-night-symbolic')
        self.assertEqual(weather_icon(2, is_day=False), 'weather-few-clouds-night-symbolic')
        self.assertEqual(weather_icon(56), 'weather-showers-symbolic')
        self.assertEqual(weather_icon(77), 'weather-snow-symbolic')
        self.assertEqual(weather_icon(99), 'weather-storm-symbolic')
        self.assertIsNone(weather_icon(None))

    def test_weather_cache_skips_requests_until_expired_and_falls_back_offline(self):
        sample = {'timezone': 'UTC', 'current': {'weather_code': 1, 'temperature_2m': 8.3, 'is_day': 0,
                                                  'apparent_temperature': 5.2, 'precipitation': 0.3},
                  'daily': {'time': ['2025-08-01', '2025-08-02'], 'temperature_2m_min': [5, 6],
                            'temperature_2m_max': [9, 10], 'apparent_temperature_min': [0, 2],
                            'apparent_temperature_max': [7, 8], 'precipitation_sum': [0, 3.2], 'weather_code': [2, 61]}}
        with tempfile.TemporaryDirectory() as folder:
            cache = Path(folder) / 'weather.json'
            cfg = {'latitude': 1, 'longitude': 2, 'refresh_seconds': 1800}
            def weather_response(url, timeout):
                self.assertIn('temperature_unit=celsius', url)
                self.assertIn('timezone=auto', url)
                self.assertIn('apparent_temperature', url)
                self.assertIn('apparent_temperature_min%2Capparent_temperature_max', url)
                self.assertIn('precipitation_sum', url)
                self.assertNotIn('precipitation_probability_max', url)
                return io.BytesIO(json.dumps(sample).encode())
            start = datetime(2025, 8, 1, 12, tzinfo=timezone.utc).timestamp()
            lines = Weather(cfg, cache, weather_response, clock=lambda: start).fetch()['Weather']
            self.assertEqual([row.text for row in lines],
                             ['8°C / 5°C / 0.3 mm', 'Today: 5…9°C', 'Tomorrow: 6…10°C'])
            self.assertEqual(lines[0].details, ('Now', 'Mostly clear', '8°C', '5°C', '0.3 mm'))
            self.assertEqual(lines[1].secondary, '0…7°C / 0.0 mm')
            self.assertEqual(lines[2].secondary, '2…8°C / 3.2 mm')
            self.assertEqual(lines[1].details[-2:], ('0…7°C', '0.0 mm'))
            self.assertEqual(lines[2].details[-2:], ('2…8°C', '3.2 mm'))
            self.assertEqual([row.icon for row in lines], ['weather-few-clouds-night-symbolic',
                             'weather-few-clouds-symbolic', 'weather-showers-symbolic'])
            with patch('integrations.urlopen', side_effect=TimeoutError) as offline:
                self.assertEqual(Weather(cfg, cache, offline, clock=lambda: start + 1799).fetch()['Weather'], lines)
                offline.assert_not_called()
                cached = Weather(cfg, cache, offline, clock=lambda: start + 1800).fetch()['Weather']
                offline.assert_called_once()
                self.assertEqual(cached, ['Stale · last forecast', *lines])
                next_day = Weather(cfg, cache, offline, clock=lambda: start + 12 * 3600).fetch()['Weather']
                self.assertEqual(next_day[-2].text, 'Today: 6…10°C')
                self.assertEqual(next_day[-2].icon, 'weather-showers-symbolic')
                self.assertEqual(next_day[-2].secondary, '2…8°C / 3.2 mm')
                self.assertEqual(next_day[-1], WeatherRow('Tomorrow: —', details=('Tomorrow', '—', '—', '—', '—')))
                saved = json.loads(cache.read_text())
                del saved['forecast']['daily']['apparent_temperature_min']
                del saved['forecast']['daily']['precipitation_sum']
                cache.write_text(json.dumps(saved))
                offline.reset_mock()
                legacy = Weather(cfg, cache, offline, clock=lambda: start + 50).fetch()['Weather']
                offline.assert_called_once()
                self.assertEqual(legacy[-2].secondary, '')
                self.assertEqual(legacy[-2].details[-2:], ('—', '—'))
                changed = dict(cfg, latitude=2)
                self.assertEqual(Weather(changed, cache, offline, clock=lambda: start + 50).fetch()['Weather'], ['Unavailable'])

    def test_temporary_weather_cache_requires_private_directory(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            cache = temporary_weather_cache(root)
            self.assertEqual(cache.name, 'weather.json')
            self.assertEqual(cache.parent.stat().st_mode & 0o777, 0o700)
            self.assertEqual(temporary_weather_cache(root), cache)
            cache.parent.chmod(0o755)
            self.assertIsNone(temporary_weather_cache(root))

    def test_gpu_and_smart_without_executables(self):
        def fake_gpu(args):
            self.assertIn('memory.used', args[1])
            self.assertIn('clocks.max.memory', args[1])
            return subprocess.CompletedProcess(args, 0, '0, 18, 2560, 12288, 46, 1200, 3400, 75, 1800, 4004\n')
        sections = gpu(runner=fake_gpu)
        self.assertEqual(sections['NVIDIA'], [Meter('VRAM 21%', 100 * 2560 / 12288),
                                             Meter('Core 1200 MHz', 100 * 1200 / 1800),
                                             Meter('Mem 3400 MHz', 100 * 3400 / 4004)])
        temperature = Meter('Temp 46°C', 4600 / 94)
        self.assertEqual(sections['Temperature'], [Meter('Load 18%', 18), temperature, Meter('Fan 75%', 75)])
        self.assertEqual(gpu({'show_temperature': False}, runner=fake_gpu)['Temperature'],
                         [Meter('Load 18%', 18), Meter('Fan 75%', 75)])
        self.assertEqual(gpu({'show_fan': False}, runner=fake_gpu)['Temperature'], [Meter('Load 18%', 18), temperature])
        self.assertIn(Meter('Temp 46°C', 46), gpu({'temperature_max_celsius': 100}, runner=fake_gpu)['Temperature'])
        self.assertIn(Meter('Core 1200 MHz', 80), gpu({'graphics_max_mhz': 1500}, runner=fake_gpu)['NVIDIA'])
        def fake_smart(args):
            self.assertIn('standby', args)
            return subprocess.CompletedProcess(args, 8, '{"temperature":{"current":34}}')
        self.assertEqual(smart_temperature('/dev/sda', fake_smart), 34)

    def test_hddtemp_fragmented_read(self):
        client, server = socket.socketpair()
        with server:
            server.sendall(b'|/dev/sda|Example|32|C||/dev/sdb|Example 2|86|F|')
            server.shutdown(socket.SHUT_WR)
            self.assertEqual(hddtemp_readings(lambda *_, **_kw: client), {'/dev/sda': 32, '/dev/sdb': 30})

    def test_hddtemp_fills_missing_disk_sensors_with_one_daemon_read(self):
        with tempfile.TemporaryDirectory() as folder:
            sys = Path(folder)
            for name, model, rotational in (('sda', 'WDC WD40EZRZ-00G', '1'),
                                            ('sdb', 'WDC WD40EZRZ-00G', '1'),
                                            ('sdc', 'INTEL SSDSC2KW25', '0')):
                device = sys / 'block' / name / 'device'
                device.mkdir(parents=True)
                (device / 'model').write_text(model)
                (device.parent / 'dev').write_text({'sda': '8:0', 'sdb': '8:16', 'sdc': '8:32'}[name])
                queue = device.parent / 'queue'
                queue.mkdir()
                (queue / 'rotational').write_text(rotational)
            (sys / 'class/nvme/nvme0').mkdir(parents=True)
            (sys / 'class/nvme/nvme0/model').write_text('Samsung SSD 980 1TB')
            with patch('integrations.hddtemp_readings', return_value={
                '/dev/sda': 34, '/dev/sdb': 39, '/dev/sdc': 32, '/dev/nvme0': 41,
            }) as daemon:
                cfg = load_config(DEFAULTS)
                sections = hardware(cfg, sys)
                daemon.assert_called_once_with()
                cfg['storage']['exclude_models'] = ['intel ssd']
                filtered = hardware(cfg, sys)['Drive temperatures']
            self.assertEqual(sections['Drive temperatures'], [DiskTemperature('Samsung 980', 41),
                             DiskTemperature('Intel SSD', 32, ('8:32',)), DiskTemperature('WD40EZRZ #1', 34, ('8:0',)),
                             DiskTemperature('WD40EZRZ #2', 39, ('8:16',))])
            self.assertEqual(filtered, [row for row in sections['Drive temperatures'] if row.label != 'Intel SSD'])
            self.assertEqual(disk_utilization_rows(filtered, {'8:0': 0, '8:16': 18, '8:32': 66}),
                             [DiskActivity('Samsung 980', status='unavailable'), DiskActivity('WD40EZRZ #1', 0),
                              DiskActivity('WD40EZRZ #2', 18)])

    def test_imap_credentials_stay_out_of_results(self):
        settings = {'host': 'localhost', 'port': 993, 'security': 'tls', 'password_env': 'DASHBOARD_TEST_SECRET',
                    'user': 'me', 'mailbox': 'INBOX'}
        class FakeMail:
            def __init__(self, *args, **kwargs):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

            def login(self, user, secret):
                assert (user, secret) == ('me', 'test-secret')

            def status(self, mailbox, items):
                assert mailbox == 'INBOX' and 'UNSEEN' in items
                return 'OK', [b'INBOX (MESSAGES 42 UNSEEN 2)']

        with patch.dict('os.environ', {'DASHBOARD_TEST_SECRET': 'test-secret'}):
            self.assertEqual(mail(settings, tls_client=FakeMail), {'Mail': [MailCounts(2, 42)]})

    def test_plain_imap_uses_only_loopback_and_does_not_attempt_tls(self):
        settings = {'host': 'localhost', 'port': 143, 'security': 'plain', 'password_env': 'DASHBOARD_TEST_SECRET',
                    'user': 'me', 'mailbox': 'INBOX'}
        connect = MagicMock()
        client = connect.return_value.__enter__.return_value
        client.status.return_value = ('OK', [b'INBOX (MESSAGES 42 UNSEEN 2)'])
        with (patch.dict('os.environ', {'DASHBOARD_TEST_SECRET': 'test-secret'}),
              patch('integrations.ssl.create_default_context') as context):
            self.assertEqual(mail(settings, plain_client=connect), {'Mail': [MailCounts(2, 42)]})
            connect.assert_called_once_with('127.0.0.1', 143, timeout=4)
            client.login.assert_called_once_with('me', 'test-secret')
            client.starttls.assert_not_called()
            context.assert_not_called()
            connect.reset_mock()
            result = mail(dict(settings, host='192.0.2.1'), plain_client=connect)
            self.assertIn('loopback', result['Mail'][0])
            connect.assert_not_called()
            mail(dict(settings, host='::1'), plain_client=connect)
            connect.assert_called_once_with('::1', 143, timeout=4)

    def test_plain_imap_config_rejects_non_loopback_hosts(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'dashboard.toml'
            path.write_text('[mail]\nsecurity = "plain"\nhost = "mail.example.com"\n')
            with self.assertRaisesRegex(ValueError, 'loopback'):
                load_config(path)

    def test_mail_click_command_config(self):
        self.assertEqual(load_config(DEFAULTS)['mail']['click_command'], [])
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'dashboard.toml'
            path.write_text('[mail]\nclick_command = ["mail-client", "profile name"]\n')
            self.assertEqual(load_config(path)['mail']['click_command'], ['mail-client', 'profile name'])
            for value in ('"mail-client"', '[1]', '[" "]', '["mail-client", "\\u0000"]'):
                with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'mail.click_command'):
                    path.write_text(f'[mail]\nclick_command = {value}\n')
                    load_config(path)

    def test_starttls_failure_does_not_send_credentials(self):
        settings = {'host': 'localhost', 'port': 143, 'security': 'starttls',
                    'password_env': 'DASHBOARD_TEST_SECRET', 'user': 'me', 'mailbox': 'INBOX'}
        connect = MagicMock()
        client = connect.return_value.__enter__.return_value
        client.starttls.side_effect = imaplib.IMAP4.error('STARTTLS unavailable')
        with patch.dict('os.environ', {'DASHBOARD_TEST_SECRET': 'test-secret'}):
            self.assertEqual(mail(settings, plain_client=connect), {'Mail': ['Unavailable']})
        client.starttls.assert_called_once()
        client.login.assert_not_called()


if __name__ == '__main__':
    unittest.main()
