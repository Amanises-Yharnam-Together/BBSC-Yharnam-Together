// SPDX-License-Identifier: GPL-2.0-or-later
// The module's log (BB_LOG_FILE) is its own, so the loader's exits that skip atexit (_exit, exec)
// flush it through this: upstream's bbgpu_log_flush (bbport/gpu/bbgpu.h) under a name the module
// exports. Bounded waits, so a crash handler may call it.
#include "common/logging/log.h"

extern "C" __attribute__((visibility("default"))) void bbcoop_log_flush(void) {
    Common::Log::Flush();
}
