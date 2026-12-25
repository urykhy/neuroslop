"""Measure Daytube's normal signed-out startup path on the Linux host."""

import argparse
from pathlib import Path
import shutil
from statistics import median
import subprocess
import sys
from time import perf_counter
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / 'app/build/runtime/assets/yt_dlp.zip'
PUBLIC_SAMPLE = 'jNQXAC9IVRw'
USER_AGENT = 'Mozilla/5.0 (Android) Daytube/0.1'


def open_stream(url):
    request = Request(url, headers={'User-Agent': USER_AGENT, 'Range': 'bytes=0-0'})
    with urlopen(request, timeout=10) as response:
        if not response.read(1):
            raise ValueError('Empty video response')


def decode_frame(ffmpeg, url):
    result = subprocess.run([ffmpeg, '-nostdin', '-v', 'error', '-nostats', '-progress', 'pipe:1',
                             '-rw_timeout', '10000000', '-user_agent', USER_AGENT,
                             '-i', url, '-map', '0:v:0', '-frames:v', '1', '-f', 'null', '-'],
                            check=True, timeout=20, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    if not any(int(line.split('=', 1)[1]) > 0 for line in result.stdout.splitlines() if line.startswith('frame=')):
        raise ValueError('FFmpeg did not report a decoded video frame')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--deno', default=shutil.which('deno') or ROOT / '.dev/daytube-host/package/deno', type=Path)
    parser.add_argument('--samples', type=int, choices=range(1, 11), default=3)
    args = parser.parse_args()
    if not ARCHIVE.is_file() or not args.deno.is_file():
        parser.error('Prepare the Android runtime archive and install a Linux Deno binary or pass --deno.')
    sys.path[:0] = [str(ROOT / 'app/src/main/python'), str(ARCHIVE)]
    import tube
    from yt_dlp.version import __version__

    tube.deno = args.deno.resolve()
    ffmpeg = shutil.which('ffmpeg')
    results = {'Resolve public video': [], 'HTTP open + first byte': [], 'FFmpeg fresh open + first frame': []}

    def measure(label, operation):
        start = perf_counter()
        try:
            result = operation()
        except Exception as error:
            reason = f'HTTP {error.code}' if isinstance(error, HTTPError) else type(error).__name__
            print(f'  {label}: unavailable ({reason})', flush=True)
            return None
        elapsed = (perf_counter() - start) * 1000
        results[label].append(elapsed)
        print(f'  {label}: {elapsed:.0f} ms', flush=True)
        return result

    print(f'Linux host only · yt-dlp {__version__} · signed out · one public video · {args.samples} samples', flush=True)
    for sample in range(1, args.samples + 1):
        print(f'Sample {sample}', flush=True)
        resolved = measure('Resolve public video', lambda: tube.resolve(PUBLIC_SAMPLE, 720, ''))
        if not resolved:
            continue
        url = resolved['video']['url']
        measure('HTTP open + first byte', lambda: open_stream(url))
        if ffmpeg:
            measure('FFmpeg fresh open + first frame', lambda: decode_frame(ffmpeg, url))
    print('Summary (independent phases; do not add them):')
    for label, samples in results.items():
        if samples:
            print(f'  {label}: median {median(samples):.0f} ms; {min(samples):.0f}–{max(samples):.0f} ms ({len(samples)}/{args.samples})')
        else:
            print(f'  {label}: no samples')
    return 0 if results['Resolve public video'] else 1


if __name__ == '__main__':
    sys.exit(main())
