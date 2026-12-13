import os
from pathlib import Path
import subprocess
import sys
import tempfile


mode, target, seed_path, work_path = sys.argv[1:]
work = Path(work_path)
work.mkdir(parents=True, exist_ok=True)
run = Path(tempfile.mkdtemp(prefix=f'{mode}-', dir=work))
artifacts = run / 'artifacts'
artifacts.mkdir()
command = [target, '-seed=1', '-max_len=1024', '-timeout=5', f'-artifact_prefix={artifacts}/']
if mode == 'replay':
    command += ['-runs=0', seed_path]
elif mode == 'mutate':
    corpus = run / 'corpus'
    corpus.mkdir()
    command += ['-max_total_time=3', str(corpus), seed_path]
else:
    raise SystemExit(f'Unknown fuzz mode: {mode}')

env = dict(os.environ, UBSAN_OPTIONS='halt_on_error=1', ASAN_OPTIONS='halt_on_error=1:detect_leaks=1')
print(' '.join(command), flush=True)
raise SystemExit(subprocess.run(command, env=env, check=False).returncode)
