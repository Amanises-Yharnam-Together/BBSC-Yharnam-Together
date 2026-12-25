// SPDX-License-Identifier: GPL-2.0-or-later
// The Mac runtime's online module interface (its gpu/bbnet/bbnet.h, ABI 2) over upstream's
// bbnet_glue.cpp: upstream's loader calls bbnet_configure and bbnet_register itself.

#include <csignal>
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>

#include "bbnet/bbnet.h"
#include "core/libraries/libs.h"

extern "C" void bbnet_configure(const char* app0, const char* serial, const char* title,
                                const char* app_ver);
extern "C" void bbnet_register(void);

namespace {
struct Symbol {
    std::string nid;
    u64 address;
};
std::vector<Symbol> symbols;
} // namespace

namespace Core::Loader {
void SymbolsResolver::AddSymbol(const char* nid, const char*, const char*, SymbolType, u64 address) {
    symbols.push_back({nid, address});
}
} // namespace Core::Loader

#define BBNET_EXPORT extern "C" __attribute__((visibility("default")))

BBNET_EXPORT int bbnet_init(const BbNetHost* host) {
    if (host == nullptr || host->abi != BBNET20_ABI_VERSION) {
        std::printf("Co-op: the runtime and the co-op module are from different versions\n");
        return -1;
    }
    // A send to a server that has gone is an error to handle, not the end of the game (macOS has no
    // MSG_NOSIGNAL, and OpenSSL writes with write()).
    struct sigaction pipe_action {};
    if (sigaction(SIGPIPE, nullptr, &pipe_action) == 0 && pipe_action.sa_handler == SIG_DFL) {
        std::signal(SIGPIPE, SIG_IGN);
    }
    bbnet_configure(host->app0, host->serial, host->title, host->app_ver);
    bbnet_register(); // starts the shadNet client too, as upstream (NpManager's RegisterLib)
    std::printf("Co-op: %zu network and PSN functions\n", symbols.size());
    return 0;
}

BBNET_EXPORT uintptr_t bbnet_resolve(const char* scoped_nid) {
    const char* hash = std::strchr(scoped_nid, '#');
    const size_t length = hash ? size_t(hash - scoped_nid) : std::strlen(scoped_nid);
    for (const auto& symbol : symbols) {
        if (symbol.nid.size() == length && !std::memcmp(symbol.nid.data(), scoped_nid, length)) {
            return uintptr_t(symbol.address);
        }
    }
    return 0;
}

// The co-op code is installed by bbcoop_install, once the image is patched; the session started
// with bbnet_init.
BBNET_EXPORT void bbnet_image_mapped(uint8_t*, uint64_t) {}
BBNET_EXPORT void bbnet_image_ready(uint64_t, uint64_t) {}
BBNET_EXPORT void bbnet_start(void) {}
