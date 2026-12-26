// SPDX-License-Identifier: GPL-3.0-or-later
#include "idle.h"
#include <gio/gio.h>
#include <X11/Xlib.h>
#include <X11/Xatom.h>
#include <X11/extensions/dpms.h>
#include <X11/extensions/scrnsaver.h>
#include <algorithm>
#include <chrono>
#include <memory>
#include <stdexcept>
#include <thread>

namespace {
bool playing() {
    g_autoptr(GDBusConnection) bus = g_bus_get_sync(G_BUS_TYPE_SESSION, nullptr, nullptr);
    if (!bus) return false;
    g_autoptr(GVariant) names = g_dbus_connection_call_sync(bus, "org.freedesktop.DBus",
        "/org/freedesktop/DBus", "org.freedesktop.DBus", "ListNames", nullptr,
        G_VARIANT_TYPE("(as)"), G_DBUS_CALL_FLAGS_NONE, 500, nullptr, nullptr);
    if (!names) return false;
    g_autoptr(GVariant) list = g_variant_get_child_value(names, 0);
    GVariantIter iter;
    g_variant_iter_init(&iter, list);
    const char* name;
    while (g_variant_iter_next(&iter, "&s", &name)) {
        if (!g_str_has_prefix(name, "org.mpris.MediaPlayer2.")) continue;
        g_autoptr(GVariant) reply = g_dbus_connection_call_sync(bus, name,
            "/org/mpris/MediaPlayer2", "org.freedesktop.DBus.Properties", "Get",
            g_variant_new("(ss)", "org.mpris.MediaPlayer2.Player", "PlaybackStatus"),
            G_VARIANT_TYPE("(v)"), G_DBUS_CALL_FLAGS_NO_AUTO_START, 500, nullptr, nullptr);
        if (!reply) continue;
        g_autoptr(GVariant) status = nullptr;
        g_variant_get(reply, "(v)", &status);
        if (g_variant_is_of_type(status, G_VARIANT_TYPE_STRING) &&
            g_str_equal(g_variant_get_string(status, nullptr), "Playing")) return true;
    }
    return false;
}

bool fullscreen(Display* display) {
    auto property = [display](Window window, const char* key, Atom type, unsigned long& count) {
        Atom actual;
        int format;
        unsigned long remaining;
        unsigned char* data = nullptr;
        count = 0;
        int result = XGetWindowProperty(display, window, XInternAtom(display, key, False),
            0, 256, False, type, &actual, &format, &count, &remaining, &data);
        if (result != Success || actual != type || format != 32) count = 0;
        return std::unique_ptr<unsigned long, decltype(&XFree)>(
            reinterpret_cast<unsigned long*>(data), XFree);
    };
    unsigned long count;
    auto active = property(DefaultRootWindow(display), "_NET_ACTIVE_WINDOW", XA_WINDOW, count);
    if (!count || !*active) return false;
    // The active window can disappear between the two synchronous queries.
    auto previous = XSetErrorHandler([](Display*, XErrorEvent*) { return 0; });
    auto states = property(*active, "_NET_WM_STATE", XA_ATOM, count);
    XSetErrorHandler(previous);
    Atom target = XInternAtom(display, "_NET_WM_STATE_FULLSCREEN", False);
    return count && std::find(states.get(), states.get() + count, target) != states.get() + count;
}
} // namespace

void watchIdle(IdleSettings settings, const std::function<void(const IdleMonitor&)>& activate) {
    using namespace std::chrono_literals;
    std::unique_ptr<Display, decltype(&XCloseDisplay)> connection(XOpenDisplay(nullptr), XCloseDisplay);
    Display* display = connection.get();
    int event, error;
    if (!display || !XScreenSaverQueryExtension(display, &event, &error))
        throw std::runtime_error("--daemon requires X11 with the MIT-SCREEN-SAVER extension");
    bool dpms = DPMSQueryExtension(display, &event, &error) && DPMSCapable(display);
    Window root = DefaultRootWindow(display);
    Atom owner = XInternAtom(display, "_DIGITAL_RAIN_DAEMON", False);
    Window token = XCreateSimpleWindow(display, root, 0, 0, 1, 1, 0, 0, 0);
    XGrabServer(display);
    bool running = XGetSelectionOwner(display, owner) != None;
    if (!running) XSetSelectionOwner(display, owner, token, CurrentTime);
    XUngrabServer(display);
    XFlush(display);
    if (running) throw std::runtime_error("Digital Rain is already watching this display");

    IdleMonitor monitor;
    monitor.idleSeconds = [&] {
        XScreenSaverInfo info{};
        if (!XScreenSaverQueryInfo(display, root, &info))
            throw std::runtime_error("Cannot read X11 idle time");
        return info.idle / 1000UL;
    };
    auto idle = [&] { return monitor.idleSeconds() >= settings.seconds; };
    monitor.displayOn = [&] {
        CARD16 power;
        BOOL enabled;
        return !dpms || !DPMSInfo(display, &power, &enabled) || !enabled || power == DPMSModeOn;
    };
    for (;;) {
        if (idle() && !(settings.fullscreen && fullscreen(display))
            && !(settings.media && playing()) && idle()) {
            activate(monitor);
            // A window-manager close may not count as input. Do not reopen in a loop.
            while (idle()) std::this_thread::sleep_for(500ms);
        }
        std::this_thread::sleep_for(500ms);
    }
}
