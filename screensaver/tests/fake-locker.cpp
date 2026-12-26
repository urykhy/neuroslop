// SPDX-License-Identifier: GPL-3.0-or-later
// Linked only into test-fake-lock. Never grabs input or starts a process.
#include "src/locker.h"
#include <cstdio>

void Locker::start(const char*) {
    std::puts("mock lock");
    std::fflush(stdout);
    group = 1;
}

bool Locker::active() { return group != 0; }
void Locker::wait() {}
