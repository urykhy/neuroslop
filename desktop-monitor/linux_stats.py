"""Linux collectors; paths and time can be supplied by tests."""

import fnmatch
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path

GIB = 1024**3


@dataclass(frozen=True)
class Meter:
    text: str
    percent: float
    warning: bool = False
    utilization: bool = True

    @property
    def level(self):
        if self.utilization and self.percent >= 90:
            return 'critical'
        if self.warning or (self.utilization and self.percent >= 70):
            return 'high'
        return 'normal'


@dataclass(frozen=True)
class NetworkRow:
    label: str
    rates: tuple[float, float] | None = None
    state: str = ""


def text(path, default=""):
    try:
        return path.read_text().strip()
    except OSError:
        return default


def unescape_mount(value):
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), value)


def mounts_from(raw, device_at=None):
    mounts = {}
    for line in raw.splitlines():
        fields = line.split()
        if len(fields) >= 6:
            path = unescape_mount(fields[4])
            mounts.setdefault(path, []).append(fields[2])
    result = {}
    for path, devices in mounts.items():
        if len(devices) > 1 and device_at:
            try:
                result[path] = device_at(path)
                continue
            except OSError:
                pass
        result[path] = devices[-1]
    return result


def device_at(path):
    dev = os.stat(path).st_dev
    return f"{os.major(dev)}:{os.minor(dev)}"


def disk_model(node):
    return text(node / 'model') or text(node / 'device/model')


def disk_sort_key(node):
    name = node.resolve().name
    if name.startswith('nvme'):
        return 0, name
    return {'0': 1, '1': 2}.get(text(node / 'queue/rotational'), 3), name


def short_disk_model(model, device):
    model = ' '.join(model.split())
    model = re.sub(r'\s+\d+(?:\.\d+)?\s*(?:GB|TB)$', '', model, flags=re.IGNORECASE)
    if re.fullmatch(r'INTEL SSD\S+', model, flags=re.IGNORECASE):
        return 'Intel SSD'
    model = re.sub(r'\bSSD\b', '', model, flags=re.IGNORECASE)
    model = ' '.join(model.split())
    # WD model numbers already include "WD"; skip the redundant vendor and SKU suffix.
    wd = re.fullmatch(r'WDC (WD\w+)(?:-\S+)?', model, flags=re.IGNORECASE)
    return wd[1] if wd else model or device


def excluded_disk_model(model, patterns):
    if not model or not patterns:
        return False
    names = (' '.join(model.split()).casefold(), short_disk_model(model, '').casefold())
    return any(fnmatch.fnmatchcase(name, pattern.casefold()) for pattern in patterns for name in names if name)


def disk_counters(raw):
    result = {}
    for line in raw.splitlines():
        f = line.split()
        if len(f) >= 14:
            try:
                result[f"{f[0]}:{f[1]}"] = (f[2], int(f[12]))
            except ValueError:
                continue
    return result


def disk_busy_rates(previous, current, elapsed):
    result = {}
    for dev, (name, busy) in current.items():
        old = previous.get(dev)
        if elapsed > 0 and old and old[0] == name and busy >= old[1]:
            result[dev] = min(100, (busy - old[1]) / elapsed / 10)
        else:
            result[dev] = None  # The device needs a new baseline.
    return result


def delta(previous, current):
    if previous is None or any(after < before for before, after in zip(previous, current)):
        return None
    return tuple(after - before for before, after in zip(previous, current))


def network_counters(raw, sys):
    result = {}
    for line in raw.splitlines():
        name, sep, values = line.rpartition(":")
        fields = values.split()
        if sep and len(fields) >= 16:
            name = name.strip()
            index = text(sys / "class/net" / name / "ifindex")
            if index:
                try:
                    result[name] = (index, int(fields[0]), int(fields[8]))
                except ValueError:
                    continue
    return result


def network_rate(patterns, previous, current, seconds):
    matches = [name for name in current if any(fnmatch.fnmatchcase(name, p) for p in patterns)]
    if not matches:
        return "disconnected", None
    rates = []
    if seconds > 0:
        for name in matches:
            index, rx, tx = current[name]
            old = previous.get(name)
            if old and old[0] == index and (change := delta(old[1:], (rx, tx))) is not None:
                rates.append(change)
    if not rates:
        return "sampling", None
    return "ok", tuple(sum(values) / seconds for values in zip(*rates))


def capacity(path, gib_limit, pct_limit, stat=os.statvfs):
    info = stat(path)
    available = info.f_bavail * info.f_frsize / GIB
    used = info.f_blocks - info.f_bfree
    total = used + info.f_bavail  # Exclude reserved blocks from user-visible capacity.
    free_pct = 100 * info.f_bavail / total if total else 0
    return available, 100 - free_pct, available < gib_limit or free_pct < pct_limit


def sensor_rows(sys=Path("/sys"), exclude=(), labels=None, hide=True):
    labels = labels or {}
    rows = []
    for hw in sorted((sys / "class/hwmon").glob("hwmon*")):
        chip = text(hw / "name", "unknown")
        device = (hw / "device").resolve().name
        if device == "device":
            device = hw.resolve().parent.parent.name
        for file in sorted(hw.glob("*_input")):
            channel = file.name.removesuffix("_input")
            if not channel.startswith(("fan", "temp")):
                continue
            label = text(hw / f"{channel}_label", channel)
            short = f"{chip}/{label}"
            key = f"{chip}@{device}/{label}"
            if any(fnmatch.fnmatchcase(item, p) for item in (key, short) for p in exclude):
                continue
            raw = text(file) if text(hw / f"{channel}_fault") != "1" else ""
            try:
                value = int(raw)
                valid = value >= 0 if channel.startswith("fan") else -100_000 <= value <= 200_000
            except ValueError:
                valid, value = False, 0
            if valid or not hide:
                rows.append(dict(id=key, short=short, chip=chip, channel=channel,
                                 device=device, label=labels.get(key, labels.get(short, label)),
                                 hw=hw, value=value if valid else None))
    return rows


def format_rate(value):
    # Compact display labels; the scale is still binary bytes per second.
    return f"{value / 1024**2:.1f} M" if value >= 1024**2 else f"{value / 1024:.1f} K"


def cpu_temperature(sys, selector):
    if not selector:
        return None
    chip, channel = selector.split('/')
    for hw in sorted((sys / "class/hwmon").glob("hwmon*")):
        if chip not in (hw.name, text(hw / "name")) or text(hw / f"{channel}_fault") == "1":
            continue
        try:
            value = int(text(hw / f"{channel}_input"))
        except ValueError:
            continue
        if -100_000 <= value <= 200_000:
            critical = text(hw / f"{channel}_crit")
            limit = int(critical) if critical.isdigit() and int(critical) > 0 else 100_000
            return Meter(f"Temp {value / 1000:.0f}°C", 100 * value / limit)
    return "Temp unavailable"


def swap_entries(proc):
    raw = text(proc / "swaps", None)
    if raw is None:
        return None
    entries = []
    for line in raw.splitlines():
        fields = line.split()
        if len(fields) >= 4 and all(value.isdigit() for value in fields[2:4]):
            path, kind, size, used = fields[:4]
            entries.append((unescape_mount(path), kind, int(used), int(size)))
    return entries


def zram_meters(entries, sys):
    if entries is None:
        return []  # Without the swap table we cannot distinguish swap from cache.
    active_swap = {}
    for path, kind, used, size in entries:
        if kind == "partition":
            active_swap[Path(os.path.realpath(path)).name] = (used, size)

    used_swap = total_swap = used_cache = total_cache = 0
    for dev in (sys / "block").glob("zram[0-9]*"):
        if dev.name in active_swap:
            used, size = active_swap[dev.name]
            used_swap += used
            total_swap += size
            continue
        size = text(dev / "disksize")
        stats = text(dev / "mm_stat").split()
        capacity = int(size) if size.isdigit() else 0
        if capacity and stats and stats[0].isdigit():
            used_cache += int(stats[0])  # Uncompressed data stored by a non-swap device.
            total_cache += capacity

    lines = []
    for label, used, total in (("ZRAM swap", used_swap, total_swap), ("ZRAM cache", used_cache, total_cache)):
        if total:
            percent = 100 * used / total
            lines.append(Meter(f"{label} {percent:.0f}%", percent))
    return lines


def top_processes(rows):
    """Rows are (PID, command, usage); omit zero usage and break ties by PID."""
    return sorted((row for row in rows if row[2] > 0), key=lambda row: (-row[2], row[0]))[:3]


def top_process_groups(groups):
    rows = [(name, count, total) for name, (count, total) in groups.items()]
    return sorted(rows, key=lambda row: (-row[2], row[0]))[:3]


FIREFOX_EXECUTABLES = {'firefox', 'firefox-bin', 'firefox-esr'}
FIREFOX_WORKERS = ('isolated web', 'web content', 'webextensions', 'privileged cont', 'plugin-containe')


def firefox_parent(pid, processes):
    seen = {pid}
    while True:
        parent, started, *_ = processes[pid]
        if parent in seen or parent not in processes:
            return None
        _, parent_started, key, *_ = processes[parent]
        if parent_started > started:  # Parent exited and its PID was reused during the scan.
            return None
        if key.casefold() in FIREFOX_EXECUTABLES:
            return key
        seen.add(parent)
        pid = parent


def process_swap_kib(directory):
    # VmSwap counts private anonymous swap across all devices, not just ZRAM.
    try:
        status = (directory / 'status').read_text(errors='replace')
    except OSError:
        return 0
    for line in status.splitlines():
        if line.startswith('VmSwap:'):
            fields = line.split()
            if len(fields) >= 2 and fields[1].isdecimal():
                return int(fields[1])
            break
    return 0


class ProcessUsage:
    def __init__(self, proc=Path('/proc'), clock=time.monotonic):
        self.proc, self.clock = proc, clock
        self.previous_time, self.previous = None, {}
        self.ticks = os.sysconf('SC_CLK_TCK')
        self.page_mib = os.sysconf('SC_PAGE_SIZE') / 1024**2

    def sample(self):
        now = self.clock()
        elapsed = now - self.previous_time if self.previous_time is not None else 0
        current, cpu, ram, swap, processes = {}, {}, {}, {}, {}
        for directory in self.proc.iterdir():
            if not directory.name.isdigit():
                continue
            try:
                stat = (directory / 'stat').read_text(errors='replace')
            except OSError:
                continue
            # comm can contain spaces and parentheses; the last ')' ends it.
            head, end, values = stat.rpartition(')')
            if not end or '(' not in head:
                continue
            fields = values.split()
            try:
                pid = int(directory.name)
                parent = int(fields[1])
                start = int(fields[19])
                ticks = int(fields[11]) + int(fields[12])
                rss = int(fields[21]) * self.page_mib
            except (ValueError, IndexError):
                continue
            name = head.split('(', 1)[1]
            current[pid] = (start, ticks)
            old_start, old_ticks = self.previous.get(pid, (None, ticks))
            delta = ticks - old_ticks if elapsed > 0 and old_start == start else 0
            swap_kib = process_swap_kib(directory)
            key = name
            if rss > 0 or delta > 0 or swap_kib > 0:
                # Browser workers can have a different comm but run the same binary.
                try:
                    key = (directory / 'exe').readlink().name.removesuffix(' (deleted)') or name
                except OSError:
                    pass
            processes[pid] = (parent, start, key, rss, delta, swap_kib)
        self.previous_time, self.previous = now, current
        for pid, (_, _, key, rss, delta, swap_kib) in processes.items():
            if rss <= 0 and delta <= 0 and swap_kib <= 0:
                continue
            # Sandboxing can hide /proc/PID/exe. Confirm the worker's browser
            # from its ancestry rather than grouping solely by an ambiguous name.
            if key.casefold().startswith(FIREFOX_WORKERS):
                key = firefox_parent(pid, processes) or key
            for groups, value in ((cpu, delta), (ram, rss), (swap, swap_kib)):
                if value > 0:
                    count, total = groups.get(key, (0, 0))
                    groups[key] = count + 1, total + value
        return {'CPU processes': [(name, count, 100 * ticks / (self.ticks * elapsed))
                                  for name, count, ticks in top_process_groups(cpu)] if elapsed > 0 else None,
                'RAM processes': top_process_groups(ram),
                'Swap processes': [(name, count, kib / 1024) for name, count, kib in top_process_groups(swap)]}


class LinuxStats:
    def __init__(self, config, proc=Path("/proc"), sys=Path("/sys"), clock=time.monotonic):
        self.cfg, self.proc, self.sys, self.clock = config, proc, sys, clock
        self.previous_time = None
        self.previous_disks, self.previous_net = {}, {}
        self.previous_cpu = None

    def system(self):
        lines = [os.uname().release]
        up = text(self.proc / "uptime").split()
        if up:
            minutes = int(float(up[0])) // 60
            lines.append(f"Up {minutes // 1440}d {minutes // 60 % 24}h {minutes % 60}m")
        load = text(self.proc / "loadavg").split()[:3]
        if load:
            percent = 100 * float(load[0]) / (os.cpu_count() or 1)
            lines.append(Meter("Load " + "/".join(load), percent))
        return lines

    def cpu(self):
        lines = []
        stat = text(self.proc / "stat").splitlines()
        if stat and stat[0].startswith("cpu "):
            ticks = list(map(int, stat[0].split()[1:9]))
            curr = (sum(ticks), sum(ticks[3:5]))
            change = delta(self.previous_cpu, curr)
            self.previous_cpu = curr
            if change and change[0]:
                percent = 100 * (1 - change[1] / change[0])
                lines.append(Meter(f"Load {percent:.0f}%", percent))
        if not lines:
            lines.append("Sampling…")
        temperature = cpu_temperature(self.sys, self.cfg['cpu']['temperature_sensor'])
        if temperature is not None:
            lines.append(temperature)
        return lines

    def memory(self):
        mem = {}
        for line in text(self.proc / "meminfo").splitlines():
            key, _, rest = line.partition(":")
            fields = rest.split()
            if fields and fields[0].isdigit():
                mem[key] = int(fields[0])
        lines = []
        if mem.get("MemTotal") and "MemAvailable" in mem:
            percent = 100 * (mem["MemTotal"] - mem["MemAvailable"]) / mem["MemTotal"]
            lines.append(Meter(f"RAM {percent:.0f}%", percent))
        swaps = swap_entries(self.proc)
        if swaps is not None:
            files = [(used, size) for _, kind, used, size in swaps if kind == "file"]
            size = sum(size for _, size in files)
            if size:
                percent = 100 * sum(used for used, _ in files) / size
                lines.append(Meter(f"Swap file {percent:.0f}%", percent))
            else:
                lines.append("Swap file off")
        lines.extend(zram_meters(swaps, self.sys))
        return lines or ["Unavailable"]

    def storage(self):
        config = self.cfg["storage"]
        configured = list(dict.fromkeys(config["mounts"]))
        mounted = mounts_from(text(self.proc / "self/mountinfo"), device_at)
        space = []
        shown_filesystems = set()
        for path in configured:
            if path not in mounted:
                space.append((f"{path}: not mounted", True))
                continue
            filesystem = mounted[path]
            if filesystem in shown_filesystems:
                continue
            shown_filesystems.add(filesystem)
            limits = config.get("warnings", {}).get(path, {})
            try:
                free, used, warning = capacity(path, limits.get("gib", config["warn_below_gib"]),
                                               limits.get("percent", config["warn_below_percent"]))
                amount = f"{free:.1f}" if free < 10 else f"{free:.0f}"
                reading = f"LOW {amount} GiB" if warning else f"{amount} GiB free"
                space.append(Meter(f"{path}: {reading}", used, warning))
            except OSError:
                space.append(f"{path}: unavailable")
        return space

    def sample(self):
        now = self.clock()
        elapsed = now - self.previous_time if self.previous_time is not None else 0
        disks = disk_counters(text(self.proc / "diskstats"))
        net = network_counters(text(self.proc / "net/dev"), self.sys)
        config = self.cfg["network"]
        networks = []
        interfaces = [(name, [pattern]) for name, pattern in config.get("interfaces", {}).items()]
        for label, patterns in [*interfaces, ("VPN", config["vpn_patterns"])]:
            state, rates = network_rate(patterns, self.previous_net, net, elapsed)
            networks.append(NetworkRow(label, rates, state))
        sections = {"Kernel": self.system(), "CPU": self.cpu(), "Memory": self.memory(),
                    "Free space": self.storage(), "Disk busy": disk_busy_rates(self.previous_disks, disks, elapsed),
                    "Network": networks}
        self.previous_time, self.previous_disks, self.previous_net = now, disks, net
        return sections
