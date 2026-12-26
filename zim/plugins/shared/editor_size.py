"""Keep the initial diagram editor and its footer on the parent's monitor."""


def size_editor(dialog, width, height):
    display = dialog.get_display()
    parent = dialog.get_transient_for().get_window()
    monitor = display.get_monitor_at_window(parent) if parent else display.get_primary_monitor()
    if monitor is not None:
        area = monitor.get_workarea()
        # Leave room for window decorations even on a short laptop screen.
        width = min(width, int(area.width * .94))
        height = min(height, int(area.height * .90))
    dialog.set_default_size(width, height)
    return width
