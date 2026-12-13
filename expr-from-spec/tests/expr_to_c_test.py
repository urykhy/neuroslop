import subprocess
import sys


def run(*args):
    return subprocess.run([sys.argv[1], *args], capture_output=True, text=True, check=False)


# This expression would fail on evaluation without input, but source inspection needs none.
valid = run('length(p.name) > 3')
if (valid.returncode != 0 or valid.stderr or 'int64_t expr_entry(void* context)' not in valid.stdout
        or 'expr_read_string_slot(context, 0, "p.name")' not in valid.stdout):
    raise SystemExit(f'Expected an entry point and a parameter read: {valid!r}')

invalid = run('1 +')
if invalid.returncode == 0 or invalid.stdout or 'byte 3' not in invalid.stderr:
    raise SystemExit(f'Expected a load diagnostic and no generated source: {invalid!r}')

usage = run()
if usage.returncode == 0 or usage.stdout or 'Usage: expr-to-c EXPRESSION' not in usage.stderr:
    raise SystemExit(f'Expected usage on stderr: {usage!r}')
