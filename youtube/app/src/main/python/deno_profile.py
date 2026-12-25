"""Timing only: leave Deno inputs, results and provider cache policy unchanged."""
from time import monotonic_ns


def elapsed(start):
    return (monotonic_ns() - start) // 1_000_000


def attach(tool, emit):
    # These private timing hooks are only verified for the bundled versions.
    from yt_dlp.version import __version__
    if __version__ != '2026.12.12':
        return
    ie = tool.get_info_extractor('Youtube')
    initialize = ie._real_initialize

    def initialize_provider():
        initialize()
        provider = ie._jsc_director.providers.get('Deno')
        if provider and getattr(provider, '_SCRIPT_VERSION', None) == '0.9.0':
            instrument(provider, emit)

    ie._real_initialize = initialize_provider


def instrument(provider, emit):
    prepare = provider._construct_stdin
    run = provider._run_js_runtime
    solve = provider._real_bulk_solve
    invocation = 0
    output_start = None

    def construct(*args, **kwargs):
        nonlocal invocation
        invocation += 1
        start = monotonic_ns()
        stdin = prepare(*args, **kwargs)
        emit(f'event=deno_prepare call={invocation} duration_ms={elapsed(start)}')
        return stdin

    def execute(stdin):
        nonlocal output_start
        start = monotonic_ns()
        try:
            stdout = run(stdin)
        except Exception:
            emit(f'event=deno_run call={invocation} duration_ms={elapsed(start)} outcome=failed')
            raise
        emit(f'event=deno_run call={invocation} duration_ms={elapsed(start)} outcome=ok')
        output_start = monotonic_ns()
        return stdout

    def batch(requests):
        nonlocal output_start
        output_start = None
        for result in solve(requests):
            if output_start is not None:
                emit(f'event=deno_output call={invocation} duration_ms={elapsed(output_start)}')
                output_start = None
            yield result

    provider._construct_stdin = construct
    provider._run_js_runtime = execute
    provider._real_bulk_solve = batch
