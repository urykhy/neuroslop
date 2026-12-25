"""Install the Daytube toolchain into .dev on a Linux x86-64 build host."""

import argparse
import hashlib
import os
from pathlib import Path
import platform
import shutil
import subprocess
import tempfile
from urllib.request import urlopen
from zipfile import ZipFile


GRADLE = ('https://downloads.gradle.org/distributions/gradle-8.11.1-bin.zip',
          'f397b287023acdba1e9f6fc5ea72d22dd63669d59ed4a289a29b1a76eee151c6')
COMMAND_TOOLS = ('https://dl.google.com/android/repository/commandlinetools-linux-15859902_latest.zip',
                 '4e4c464f145a7512b57d088ac6c278c03c9eea610886b35a5e0804e74eedf583')
PATCHELF = ('https://files.pythonhosted.org/packages/7e/19/f7821ef31aab01fa7dc8ebe697ece88ec4f7a0fdd3155dab2dfee4b00e5c/'
            'patchelf-0.17.2.4-py3-none-manylinux1_x86_64.manylinux_2_5_x86_64.musllinux_1_1_x86_64.whl',
            'd9b35ebfada70c02679ad036407d9724ffe1255122ba4ac5e4be5868618a5689')
SDK_PACKAGES = {
    'platform-tools': ('platform-tools/adb', 'platform-tools/package.xml'),
    'platforms;android-35': ('platforms/android-35/android.jar', 'platforms/android-35/package.xml'),
    'build-tools;35.0.0': ('build-tools/35.0.0/apksigner', 'build-tools/35.0.0/package.xml'),
}


def download(artifact, destination):
    url, expected = artifact
    print(f'Downloading {url.rsplit("/", 1)[-1]}', flush=True)
    digest = hashlib.sha256()
    with urlopen(url, timeout=60) as response, destination.open('wb') as output:
        while chunk := response.read(1024 * 1024):
            output.write(chunk)
            digest.update(chunk)
    if digest.hexdigest() != expected:
        raise ValueError(f'Checksum mismatch for {url}')


def install_zip(artifact, unpacked_name, target):
    if target.exists():
        raise ValueError(f'{target} exists but is incomplete. Move it aside and rerun bootstrap.')
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as temp:
        scratch = Path(temp)
        archive = scratch / 'download.zip'
        download(artifact, archive)
        subprocess.run(['unzip', '-q', archive, '-d', scratch], check=True)
        (scratch / unpacked_name).rename(target)


def install_patchelf(dev):
    binary = dev / 'daytube-tools/bin/patchelf'
    if os.access(binary, os.X_OK):
        return
    binary.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=binary.parent) as temp:
        wheel = Path(temp) / 'patchelf.whl'
        download(PATCHELF, wheel)
        with ZipFile(wheel) as archive:
            member, = [name for name in archive.namelist() if name.endswith('.data/scripts/patchelf')]
            executable = Path(temp) / 'patchelf'
            executable.write_bytes(archive.read(member))
        executable.chmod(0o755)
        subprocess.run([executable, '--version'], check=True)
        executable.replace(binary)


def bootstrap(dev, accept_licenses):
    if platform.system() != 'Linux' or platform.machine() != 'x86_64':
        raise ValueError('This bootstrap supports Linux x86-64 hosts. Use a manually installed toolchain on other hosts.')
    required = ('java', 'javac', 'node', 'npm', 'unzip', 'dpkg-deb')
    missing = [command for command in required if not shutil.which(command)]
    if missing:
        raise ValueError('Install these host prerequisites first: ' + ', '.join(missing))

    dev.mkdir(parents=True, exist_ok=True)
    (dev / 'gradle').mkdir(exist_ok=True)
    gradle = dev / 'gradle-8.11.1'
    if not os.access(gradle / 'bin/gradle', os.X_OK):
        install_zip(GRADLE, gradle.name, gradle)
    install_patchelf(dev)

    sdk = dev / 'android-sdk'
    tools = sdk / 'cmdline-tools/latest'
    manager = tools / 'bin/sdkmanager'
    if not os.access(manager, os.X_OK):
        install_zip(COMMAND_TOOLS, 'cmdline-tools', tools)
    packages = [package for package, files in SDK_PACKAGES.items() if not all((sdk / file).is_file() for file in files)]
    if packages:
        env = {**os.environ, 'ANDROID_HOME': str(sdk), 'ANDROID_SDK_ROOT': str(sdk),
               'ANDROID_USER_HOME': str(dev / 'android-user')}
        command = [manager, f'--sdk_root={sdk}', *packages]
        print('Installing Android SDK packages. Review any Android license prompts.', flush=True)
        subprocess.run(command, env=env, check=True, text=True, input='y\n' * 100 if accept_licenses else None)
        if any(not (sdk / file).is_file() for package in packages for file in SDK_PACKAGES[package]):
            raise ValueError('SDK install is incomplete. Review and accept any required license prompts, then retry.')
    print(f'Toolchain ready in {dev}. Run task build to create the APK.', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dev-dir', type=Path, default=Path(__file__).resolve().parents[1] / '.dev')
    parser.add_argument('--accept-android-licenses', action='store_true',
                        help='Accept Android SDK license prompts non-interactively, after reviewing the terms.')
    args = parser.parse_args()
    try:
        bootstrap(args.dev_dir.resolve(), args.accept_android_licenses)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f'Bootstrap failed: {error}\n')
