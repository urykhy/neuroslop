import argparse
import logging
import os
from importlib import import_module
from pathlib import Path
from threading import Thread

import cherrypy
import yaml

from mailui.config import Settings
from mailui.server import Root, launch_browser, start_server
from mailui.services import Workers
from mailui.store import Store


def main():
    parser = argparse.ArgumentParser(description='Mailbox desktop mail client')
    parser.add_argument('--config', default='config.yaml', help='YAML config path')
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--headless', '--serve', action='store_true',
                       help='Run as a foreground service on the YAML server.host and server.port without opening a desktop window')
    modes.add_argument('--browser', action='store_true', help='Run the service and open the UI in the default browser')
    modes.add_argument('--sync-once', action='store_true', help='Run one IMAP poll and local retention without starting the UI')
    args = parser.parse_args()
    desktop = not (args.headless or args.browser or args.sync_once)
    os.umask(0o077)
    no_proxy = ','.join(filter(None, (os.environ.get('no_proxy') or os.environ.get('NO_PROXY'), '127.0.0.1')))
    os.environ['no_proxy'] = os.environ['NO_PROXY'] = no_proxy
    logging.basicConfig(level=logging.WARNING)
    if desktop:
        # Create normal GTK scrollbars, not overlay layers that can paint over editors.
        os.environ['GTK_OVERLAY_SCROLLING'] = '0'
        try:
            import webview
        except ModuleNotFoundError as exc:
            if exc.name != 'webview':
                raise
            parser.error('Desktop mode requires pywebview. Run `uv sync --locked --extra desktop` '
                         'and launch with `.venv/bin/python main.py`, or use --browser without GTK.')
        try:
            import_module('webview.platforms.gtk')
        except (ImportError, ValueError) as exc:
            parser.error(f'Cannot load the GTK desktop backend: {exc}. On Debian 13, install '
                         'python3-gi, gir1.2-gtk-3.0 and gir1.2-webkit2-4.1 and use a venv created with '
                         '`uv venv --python /usr/bin/python3.13 --system-site-packages`. '
                         'See README.md, or use --browser without GTK.')
    try:
        settings = Settings(args.config)
        logging.getLogger('mailui.imap').setLevel(settings.imap_log_level)
        for name in ('actions', 'retention', 'ocr'):
            logging.getLogger(f'mailui.{name}').setLevel(settings.log_level)
        store = Store(settings)
        workers = Workers(settings, store)
        if args.sync_once:
            return 0 if workers.run_sync() else 1
        store.maintain()
        root = Root(settings, store, workers, Path(__file__).resolve().parent / 'ui' / 'dist', desktop=desktop)
    except yaml.YAMLError:
        parser.error('Invalid YAML configuration')
    except FileNotFoundError:
        parser.error('Missing YAML configuration or frontend build. See README.md.')
    except ValueError as exc:
        parser.error(str(exc))
    try:
        if not desktop:
            cherrypy.engine.signals.subscribe()
            url = start_server(root, host=settings.server_host, port=settings.server_port)
        else:
            url = start_server(root)
        workers.start()
        if not desktop:
            print(url, flush=True)
            if args.browser:
                Thread(target=launch_browser, args=(url,), daemon=True).start()
            cherrypy.engine.block()
        else:
            from mailui.attachments import save_attachment

            window = webview.create_window('Mailbox', url, width=1280, height=800, min_size=(760, 520))

            root.api.native_save = lambda mid, ordinal: save_attachment(window, store, mid, ordinal)
            webview.start(gui='gtk', private_mode=True)
    finally:
        workers.close()
        cherrypy.engine.exit()


if __name__ == '__main__':
    raise SystemExit(main())
