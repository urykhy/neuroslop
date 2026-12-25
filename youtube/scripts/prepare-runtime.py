"""Fetch pinned upstream artifacts for the arm64 Android build (no Termux app needed)."""
import hashlib
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from urllib.request import urlretrieve

BASE = 'https://packages.termux.dev/apt/termux-main/'
YTDLP = 'https://github.com/yt-dlp/yt-dlp/releases/download/2026.12.12/yt-dlp'


def fetch(url, digest, path):
    urlretrieve(url, path)
    with path.open('rb') as downloaded:
        if hashlib.file_digest(downloaded, 'sha256').hexdigest() != digest:
            raise ValueError(f'Unexpected checksum: {url}')


def extract(package, digest, member, output, scratch):
    deb = scratch / 'package.deb'
    fetch(BASE + package, digest, deb)
    subprocess.run(['dpkg-deb', '-x', deb, scratch], check=True)
    shutil.copyfile(scratch / 'data/data/com.termux/files/usr' / member, output)
    # Use Android's public system libz, not Termux's versioned copy.
    subprocess.run(['patchelf', '--replace-needed', 'libz.so.1', 'libz.so',
                    '--remove-rpath', output], check=True)


def main(output):
    assets = output / 'assets'
    native = output / 'jni/arm64-v8a'
    assets.mkdir(parents=True, exist_ok=True)
    native.mkdir(parents=True, exist_ok=True)
    fetch(YTDLP, '64dc23fcd1838b1c085d20b4e60c63add7d8847f93348f58f28dc91ddf9a07cf',
          assets / 'yt_dlp.zip')
    with tempfile.TemporaryDirectory() as temporary:
        scratch = Path(temporary)
        extract('pool/main/d/deno/deno_1:2.9.9_aarch64.deb',
                '85e3a79df11b1f55cfe9ddd5263818086fb0f77168bf243532e3fbd9575bd9f8',
                'bin/deno', native / 'libdeno.so', scratch)
        extract('pool/main/libs/libsqlite/libsqlite_3.55.0_aarch64.deb',
                '0c8374c392f60b43eb61437dae1b30d1a45807960a6b80f356a398b6b722ea3a',
                'lib/libsqlite3.so', native / 'libsqlite3.so', scratch)


if __name__ == '__main__':
    main(Path(sys.argv[1]))
