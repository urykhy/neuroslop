// SPDX-License-Identifier: GPL-3.0-or-later
#include "src/locker.h"
#include <fcntl.h>
#include <stdexcept>
#include <string_view>
#include <unistd.h>

int main(int argc, char** argv) {
    // Simulate Debian's fork-after-lock convention, never grab real input.
    if (argc == 2 && std::string_view(argv[1]) == "-f") {
        pid_t child = fork();
        if (child < 0) return 1;
        if (child) return 0;
        char byte;
        return read(STDIN_FILENO, &byte, 1) == 0 ? 0 : 1;
    }
    for (auto program : {"/nonexistent/xtrlock", "/bin/false", "/bin/true"}) {
        try {
            Locker locker;
            locker.start(program);
            locker.active();
            return 1; // Missing, failed, or no surviving child must not count as a lock.
        } catch (const std::runtime_error&) {
        }
    }
    int gate[2];
    if (pipe(gate) || dup2(gate[0], STDIN_FILENO) < 0) return 1;
    // Only the test parent keeps the write end open across exec.
    if (fcntl(gate[1], F_SETFD, FD_CLOEXEC) < 0) return 1;
    Locker locker;
    locker.start("/proc/self/exe");
    if (!locker.active()) return 1;
    close(gate[1]);
    locker.wait();
    return locker.active() ? 1 : 0;
}
