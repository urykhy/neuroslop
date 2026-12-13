project('clipboard', version: '0.1.0', meson_version: '>=1.6')

python = import('python').find_installation('/usr/bin/python3', modules: ['gi', 'Xlib'])
app = files('src/clipboard')
install_data(app, install_dir: get_option('bindir'), install_mode: 'rwxr-xr-x')
foreach size : ['16x16', '24x24', '32x32', '48x48']
  icon_dir = 'icons/hicolor' / size / 'apps'
  install_data('data' / icon_dir / 'clipboard-tray.png',
    install_dir: get_option('datadir') / icon_dir)
endforeach
install_data('ICON-CREDITS.md', install_dir: get_option('datadir') / 'doc' / meson.project_name())

xvfb_run = find_program('xvfb-run', required: false)
if xvfb_run.found()
  test('X11 integration', xvfb_run,
    args: ['-a', python, files('tests/test_x11.py'), app], timeout: 30)
endif
