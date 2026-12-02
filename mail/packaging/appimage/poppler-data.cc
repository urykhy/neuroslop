#include <cstdlib>
#include <GlobalParams.h>

// This private Poppler API is compiled and linked against the same Debian libpoppler
// that runs the tools in the AppImage. The Debian tools have no data-dir option.
__attribute__((constructor)) static void setDataDir()
{
    if (const char *dir = std::getenv("MAILBOX_POPPLER_DATA")) {
        GlobalParamsIniter::setCustomDataDir(dir);
    }
}
