// SPDX-License-Identifier: GPL-3.0-or-later
#include "locker.h"
#include <cerrno>
#include <spawn.h>
#include <stdexcept>
#include <system_error>
#include <sys/prctl.h>
#include <sys/wait.h>
#include <unistd.h>

namespace {
bool finished(pid_t target, int flags) {
    int status;
    pid_t result;
    do {
        result = waitpid(target, &status, flags);
    } while (result < 0 && errno == EINTR);
    if (result < 0) throw std::system_error(errno, std::generic_category(), "monitoring xtrlock");
    if (!result) return false;
    if (!WIFEXITED(status) || WEXITSTATUS(status) != 0)
        throw std::runtime_error("xtrlock failed; do not assume the desktop is locked");
    return true;
}
} // namespace

void Locker::start(const char* executable) {
    // Debian xtrlock -f forks only after obtaining the grabs. Adopt its child
    // on Linux and wait only within its private process group, not SDL's.
    if (prctl(PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0) < 0)
        throw std::system_error(errno, std::generic_category(), "adopting xtrlock");
    posix_spawnattr_t attributes;
    int error = posix_spawnattr_init(&attributes);
    if (error) throw std::system_error(error, std::generic_category(), "spawn attributes");
    error = posix_spawnattr_setflags(&attributes, POSIX_SPAWN_SETPGROUP);
    if (!error) error = posix_spawnattr_setpgroup(&attributes, 0);
    char name[] = "xtrlock", flag[] = "-f";
    char* args[] = {name, flag, nullptr};
    pid_t launcher;
    if (!error) error = posix_spawn(&launcher, executable, nullptr, &attributes, args, environ);
    posix_spawnattr_destroy(&attributes);
    if (error) throw std::system_error(error, std::generic_category(), executable);
    finished(launcher, 0);
    group = launcher;
}

bool Locker::active() {
    if (group && finished(-group, WNOHANG)) group = 0;
    return group != 0;
}

void Locker::wait() {
    if (group) finished(-group, 0);
    group = 0;
}
