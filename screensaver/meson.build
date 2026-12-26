project('digital-rain', 'cpp', version: '0.6.0', license: 'GPL-3.0-or-later',
  default_options: ['cpp_std=c++20', 'warning_level=3'])

glslc = find_program('glslc')
shaders = []
shader_groups = {
  'shared': ['fullscreen.vert', 'bloom.frag'],
  'matrix': ['rain.frag'],
}
foreach group, files : shader_groups
  foreach name : files
    shaders += custom_target(name, input: 'shaders' / group / name, output: name + '.h',
      depfile: name + '.d',
      command: [glslc, '-O', '-mfmt=c', '-MD', '-MF', '@DEPFILE@', '@INPUT@', '-o', '@OUTPUT@'])
  endforeach
endforeach

deps = [dependency('sdl3', version: '>=3.2'), dependency('x11'),
  dependency('xext'), dependency('xscrnsaver'), dependency('gio-2.0')]
sources = ['src/main.cpp', 'src/idle.cpp', 'src/gpu.cpp', 'src/matrix/matrix.cpp']
rain = executable('digital-rain', sources, 'src/locker.cpp', shaders,
  include_directories: include_directories('.'),
  dependencies: deps, install: true)
executable('test-fake-lock', sources, 'tests/fake-locker.cpp', shaders,
  include_directories: include_directories('.'), dependencies: deps, build_by_default: false)
test('reject early lock', rain, args: ['--daemon', '--idle', '10', '--xtrlock', '--lock-after', '9'],
  should_fail: true, env: ['DISPLAY='])
test('help', rain, args: ['--help'])
test('locker lifecycle', executable('test-locker', 'tests/locker.cpp', 'src/locker.cpp',
  include_directories: include_directories('.')), timeout: 5)
test('invalid option', rain, args: ['--unknown'], should_fail: true)
foreach args : [['--speed', 'nan'], ['--density', '0'], ['--glyph-size', '81'],
                ['--mode', 'unknown'], ['--mode', 'classic'], ['--classic'],
                ['--fps', '0'], ['--fps', '241'],
                ['--brightness', '1x'], ['--daemon', '--idle', '0'],
                ['--bloom', '2.1'], ['--bloom', '-1'], ['--lock-after', '0'],
                ['--daemon', '--inhibit', 'unknown']]
  test('reject ' + ' '.join(args), rain, args: args + ['--help'], should_fail: true)
endforeach
test('Matrix limits', rain, args: ['--mode', 'matrix', '--speed', '0.1', '--brightness', '2',
  '--density', '3', '--glyph-size', '10', '--help'])
