if cpp.get_id() != 'clang'
  error('-Dfuzz=true requires Clang with the compiler-rt libFuzzer, ASan and UBSan runtimes')
endif

fuzz_link = ['-fsanitize=fuzzer,address,undefined']
fuzz_compile = ['-fsanitize=fuzzer-no-link,address,undefined', '-fno-sanitize-recover=all']
if not cpp.links('''
  #include <cstddef>
  extern "C" int LLVMFuzzerTestOneInput(const unsigned char*, std::size_t) { return 0; }
  ''', args : fuzz_link, name : 'libFuzzer with ASan and UBSan')
  error('Clang compiler-rt must include the libFuzzer, ASan and UBSan runtimes')
endif

fuzz_engine = static_library(
  'expr_fuzz_engine',
  engine_sources,
  dependencies : engine_deps,
  cpp_args : fuzz_compile,
)

foreach target : ['frontend', 'fixed_execution', 'expression_execution']
  fuzz_target = executable(
    'fuzz_' + target,
    target + '.cpp',
    include_directories : include_directories('../../src'),
    link_with : fuzz_engine,
    dependencies : engine_deps,
    cpp_args : fuzz_compile,
    link_args : fuzz_link,
  )
  foreach mode : ['replay', 'mutate']
    test(
      'fuzz-' + target + '-' + mode,
      python,
      args : [files('run_fuzz.py'), mode, fuzz_target,
              meson.current_source_dir() / 'seeds' / target, meson.current_build_dir() / 'work' / target],
      suite : 'fuzz',
      timeout : 40,
    )
  endforeach
endforeach
