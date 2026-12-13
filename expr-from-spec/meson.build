project('expr', 'cpp', default_options : ['cpp_std=c++23'])

cpp = meson.get_compiler('cpp')
tcc = cpp.find_library('tcc')
glaze = dependency('glaze', required : false)
if not glaze.found()
  glaze = declare_dependency()
endif
if not cpp.has_header('glaze/json/generic.hpp', dependencies : glaze)
  error('Glaze header glaze/json/generic.hpp is missing. Install a compatible Glaze or fix the include path reported by its package.')
endif
engine_deps = [tcc, glaze]

engine_sources = files(
  'src/cache_plan.cpp',
  'src/calculator.cpp',
  'src/engine.cpp',
  'src/lexer.cpp',
  'src/parser.cpp',
  'src/tcc_program.cpp',
)
engine = static_library(
  'expr',
  engine_sources,
  dependencies : engine_deps,
)
engine_dep = declare_dependency(
  link_with : engine,
  dependencies : engine_deps,
)
boost_test = dependency('boost', modules : ['unit_test_framework'])

expr_to_c = executable(
  'expr-to-c',
  'src/expr_to_c.cpp',
  dependencies : engine_dep,
)
python = import('python').find_installation()
test('expr-to-c', python, args : [files('tests/expr_to_c_test.py'), expr_to_c])

smoke_test = executable(
  'expr_smoke_test',
  'tests/smoke_test.cpp',
  include_directories : include_directories('src'),
  dependencies : [engine_dep, boost_test],
)
test('smoke', smoke_test)

lexer_test = executable(
  'expr_lexer_test',
  'tests/lexer_test.cpp',
  include_directories : include_directories('src'),
  dependencies : [engine_dep, boost_test],
)
test('lexer', lexer_test)

parser_test = executable(
  'expr_parser_test',
  'tests/parser_test.cpp',
  include_directories : include_directories('src'),
  dependencies : [engine_dep, boost_test],
)
test('parser', parser_test)

tcc_program_test = executable(
  'expr_tcc_program_test',
  'tests/tcc_program_test.cpp',
  include_directories : include_directories('src'),
  dependencies : [engine_dep, boost_test],
)
test('tcc_program', tcc_program_test)

constant_test = executable(
  'expr_constant_test',
  'tests/constant_test.cpp',
  include_directories : include_directories('src'),
  dependencies : [engine_dep, boost_test],
)
test('constant', constant_test)

calculator_test = executable(
  'expr_calculator_test',
  'tests/calculator_test.cpp',
  include_directories : include_directories('src'),
  link_args : ['-Wl,--wrap=tcc_compile_string', '-Wl,--wrap=tcc_add_symbol'],
  dependencies : [engine_dep, boost_test, dependency('threads')],
)
test('calculator', calculator_test)

parameters_test = executable(
  'expr_parameters_test',
  'tests/parameters_test.cpp',
  include_directories : include_directories('src'),
  dependencies : [engine_dep, boost_test],
)
test('parameters', parameters_test)

arithmetic_test = executable(
  'expr_arithmetic_test',
  'tests/arithmetic_test.cpp',
  include_directories : include_directories('src'),
  dependencies : [engine_dep, boost_test],
)
test('arithmetic', arithmetic_test)

comparison_test = executable(
  'expr_comparison_test',
  'tests/comparison_test.cpp',
  include_directories : include_directories('src'),
  dependencies : [engine_dep, boost_test],
)
test('comparison', comparison_test)

grouping_test = executable(
  'expr_grouping_test',
  'tests/grouping_test.cpp',
  include_directories : include_directories('src'),
  dependencies : [engine_dep, boost_test],
)
test('grouping', grouping_test)

logical_test = executable(
  'expr_logical_test',
  'tests/logical_test.cpp',
  include_directories : include_directories('src'),
  dependencies : [engine_dep, boost_test],
)
test('logical', logical_test)

conditional_test = executable(
  'expr_conditional_test',
  'tests/conditional_test.cpp',
  include_directories : include_directories('src'),
  dependencies : [engine_dep, boost_test],
)
test('conditional', conditional_test)

double_literal_test = executable(
  'expr_double_literal_test',
  'tests/double_literal_test.cpp',
  include_directories : include_directories('src'),
  dependencies : [engine_dep, boost_test],
)
test('double_literal', double_literal_test)

mixed_numeric_test = executable(
  'expr_mixed_numeric_test',
  'tests/mixed_numeric_test.cpp',
  include_directories : include_directories('src'),
  dependencies : [engine_dep, boost_test],
)
test('mixed_numeric', mixed_numeric_test)

string_test = executable(
  'expr_string_test',
  'tests/string_test.cpp',
  include_directories : include_directories('src'),
  dependencies : [engine_dep, boost_test],
)
test('string', string_test)

if get_option('fuzz')
  subdir('tests/fuzz')
endif

benchmark_dep = dependency('benchmark', required : get_option('benchmarks'))
if benchmark_dep.found()
  executable(
    'benchmark_bin',
    'benchmarks/calculator_bench.cpp',
    include_directories : include_directories('src'),
    dependencies : [engine_dep, benchmark_dep],
  )
endif
