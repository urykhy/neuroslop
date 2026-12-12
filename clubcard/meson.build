project('clubcard-bench', 'cpp', meson_version: '>=0.60',
  default_options: ['cpp_std=c++20', 'buildtype=release', 'warning_level=3'])

xxhash = dependency('libxxhash', version: '>=0.8')
deps = [xxhash,
        dependency('benchmark', version: '>=1.9'),
        dependency('threads')]
marisa = dependency('marisa', required: get_option('marisa'), method: 'pkg-config')
cpp_args = []
if marisa.found()
  deps += [marisa]
  cpp_args += ['-DHAVE_MARISA=1']
endif

clubcard_bench = executable('clubcard_bench', 'benchmark.cpp',
  include_directories: include_directories('hopscotch-map/include', is_system: true),
  dependencies: deps, cpp_args: cpp_args)

test('exhaustive-input-validation', clubcard_bench,
  args: ['--benchmark_filter=(Clubcard|Cascade2017|RecSplitBitmap)/(U|Build)$', '--benchmark_min_time=0.01s'],
  workdir: meson.project_source_root())

recsplit_test = executable('recsplit_test', 'tests/recsplit_test.cpp',
  include_directories: include_directories('.'), dependencies: [xxhash])
test('recsplit-bitmap-boundaries', recsplit_test)
