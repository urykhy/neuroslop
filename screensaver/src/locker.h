// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include <sys/types.h>

// Observe the locker, never signal it. Closing the renderer cannot unlock X11.
class Locker {
public:
    void start(const char* executable = "/usr/bin/xtrlock");
    bool active();
    void wait();

private:
    pid_t group = 0;
};
