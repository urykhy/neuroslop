// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include <functional>

struct IdleSettings {
    unsigned seconds = 300;
    unsigned lockAfter = 0;
    bool fullscreen = true;
    bool media = false;
};

struct IdleMonitor {
    std::function<bool()> displayOn;
    std::function<unsigned long()> idleSeconds;
};
void watchIdle(IdleSettings settings, const std::function<void(const IdleMonitor&)>& activate);
