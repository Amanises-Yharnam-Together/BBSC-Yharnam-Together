// SPDX-License-Identifier: GPL-2.0-or-later
// The runtime's plugin interface for tests without the game: no address is game code, so every
// GuestFn calls the test's stand-in as it is.
#include <cstdio>
#include <cstdlib>

#include "bb_plugin.h"

int bb_plugin_is_guest_code(uintptr_t) {
    return 0;
}

void bb_plugin_call(uintptr_t address, BbPluginCall*) {
    std::fprintf(stderr, "A test called the game's code at %#llx\n",
                 static_cast<unsigned long long>(address));
    std::abort();
}
