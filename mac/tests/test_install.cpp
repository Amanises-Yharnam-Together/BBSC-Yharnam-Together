// SPDX-License-Identifier: GPL-2.0-or-later
// Co-op installed over the game itself, without starting it: the runtime's own preparation and
// patches make the image, libbbcoop.dylib gets it as probe.c gives it, and every row of the co-op
// site table is then looked up in the image. The game is only read.
//   install-test libbbcoop.dylib GAME_DIR PATCHES_XML FPS WORK_DIR
#include <dlfcn.h>
#include <sys/mman.h>
#include <unistd.h>
#include <algorithm>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <map>
#include <string>
#include <vector>

#include "bb_plugin.h"
#include "core/bloodborne_patch_sites.h"
extern "C" {
#include "runtime_patches.h"
#include "runtime_prepare.h"
}
#include "runtime_api.h"

using namespace Core::Bloodborne;

namespace {

uint64_t Read64(const uint8_t*& p) {
    uint64_t value;
    std::memcpy(&value, p, 8);
    p += 8;
    return value;
}

// The options the runtime's co-op start adds, where this runtime has them.
template <typename Options>
void ForCoop(Options& options) {
    if constexpr (requires { options.coop; }) {
        options.coop = 1;
    }
}

// The table's "55 48 89 E5".
std::vector<uint8_t> HexBytes(std::string_view text) {
    std::vector<uint8_t> bytes;
    for (size_t i = 0; i + 1 < text.size();) {
        if (text[i] == ' ') {
            ++i;
            continue;
        }
        bytes.push_back(uint8_t(std::stoi(std::string{text.substr(i, 2)}, nullptr, 16)));
        i += 2;
    }
    return bytes;
}

std::string Hex(const uint8_t* bytes, size_t size) {
    std::string text;
    char pair[4];
    for (size_t i = 0; i < size; ++i) {
        std::snprintf(pair, sizeof(pair), i != 0 ? " %02X" : "%02X", bytes[i]);
        text += pair;
    }
    return text;
}

// Rows that stay the game's own: features a setting turns on, and the hook the channel table
// replaces (InstallSharedLoot reports it so).
bool LeftAlone(std::string_view feature) {
    const auto off = [](const char* name) {
        const char* value = std::getenv(name);
        return value == nullptr || *value == '\0' || std::string_view{value} == "0";
    };
    return feature == "map item sync" ||
           (feature == "send pace" && off("SHADPS4_BLOODBORNE_SEND_PACE")) ||
           (feature == "native packet trace" && off("SHADPS4_BLOODBORNE_PACKET_TRACE")) ||
           (feature == "item diagnostics" && off("SHADPS4_BLOODBORNE_RE_TRACE"));
}

bool Same(const std::vector<uint8_t>& wanted, const uint8_t* bytes) {
    return std::equal(wanted.begin(), wanted.end(), bytes);
}

} // namespace

int main(int argc, char** argv) {
    std::setvbuf(stdout, nullptr, _IOLBF, 0);
    if (argc != 6) {
        std::fprintf(stderr, "Usage: %s libbbcoop.dylib GAME_DIR PATCHES_XML FPS WORK_DIR\n", argv[0]);
        return 2;
    }
    const std::string game = argv[2], work = argv[5];
    char error[1024];
    static BbBoot boot;
    if (bb_boot_prepare(game.c_str(), &boot, error, sizeof(error)) ||
        bb_boot_link(game.c_str(), &boot, error, sizeof(error))) {
        std::printf("Preparing the game: %s\n", error);
        return 1;
    }
    auto* image = static_cast<uint8_t*>(
        mmap(nullptr, boot.size, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANON, -1, 0));
    if (image == MAP_FAILED) {
        return 1;
    }
    std::memcpy(image, boot.image, boot.size);
    const auto base = reinterpret_cast<uint64_t>(image);
    for (size_t i = 0; i < boot.reloc_count; ++i) {
        const auto& reloc = boot.relocs[i];
        if (reloc.kind == 0) {
            const uint64_t value = base + reloc.value;
            std::memcpy(image + reloc.target, &value, 8);
        }
    }
    const std::string settings = work + "/bbport.ini", none = work + "/none";
    BbPatchOptions options{};
    options.xml = argv[3];
    options.settings = settings.c_str();
    options.game_dir = game.c_str();
    options.patches_dir = none.c_str();
    options.patches_config = none.c_str();
    options.fps = argv[4];
    options.app_version = "01.09";
    ForCoop(options);
    uint8_t* blob = nullptr;
    size_t blob_size = 0;
    if (bb_patches_build(&options, &blob, &blob_size, error, sizeof(error))) {
        std::printf("Patches: %s\n", error);
        return 1;
    }
    // BBPATCH2: base, count, then offset, length, bytes (probe.c's apply_patches; pointers are
    // left at the patches' base here).
    const uint8_t* p = blob + 16;
    std::map<uint64_t, size_t> patched;
    for (uint64_t count = Read64(p); count != 0; --count) {
        const uint64_t offset = Read64(p), length = Read64(p);
        std::memcpy(image + offset, p, length);
        patched[offset] = length;
        p += length;
    }

    void* module = dlopen(argv[1], RTLD_NOW | RTLD_LOCAL);
    if (module == nullptr) {
        std::printf("%s\n", dlerror());
        return 1;
    }
    const auto note = reinterpret_cast<void (*)(uint64_t, uint64_t, unsigned)>(
        dlsym(module, "bbcoop_note_segment"));
    const auto install = reinterpret_cast<void (*)(unsigned char*, uint64_t, void*, uint64_t,
                                                   const char*)>(dlsym(module, "bbcoop_install"));
    const auto flush = reinterpret_cast<void (*)()>(dlsym(module, "bbcoop_log_flush"));
    if (note == nullptr || install == nullptr || flush == nullptr) {
        std::printf("%s\n", dlerror());
        return 1;
    }
    for (size_t i = 0; i < boot.load_count; ++i) {
        note(base + boot.loads[i].vaddr, boot.loads[i].memsz, unsigned(boot.loads[i].flags));
    }
    install(image, boot.module_count != 0 ? boot.modules[0].base : boot.size, nullptr, 0,
            game.c_str());
    flush();

    // Every row: a hook stands (the runtime's jump to its stub), a patch is written, a called
    // function is the game's or hooked by another row.
    constexpr uint8_t Jump = 0xE9;
    int wrong = 0, hooks = 0, patches = 0, called = 0, left = 0;
    for (const CoopSite& site : CoopSites) {
        const uint8_t* at = image + site.offset;
        const auto original = HexBytes(site.original), written = HexBytes(site.patched);
        bool good = false;
        if (LeftAlone(site.feature)) {
            good = Same(original, at);
            left += good;
        } else if (site.kind == CoopSiteKind::Hook) {
            good = at[0] == Jump && original[0] != Jump;
            hooks += good;
        } else if (site.kind == CoopSiteKind::Patch) {
            good = Same(written, at);
            patches += good;
        } else {
            good = Same(original, at) || at[0] == Jump;
            called += good;
        }
        if (!good) {
            ++wrong;
            std::printf("not in place: %s (%s) at %#llx: %s, the game has %s\n",
                        std::string{site.name}.c_str(), std::string{site.feature}.c_str(),
                        static_cast<unsigned long long>(site.offset),
                        Hex(at, original.size()).c_str(), std::string{site.original}.c_str());
        }
        for (const auto& [offset, length] : patched) {
            if (offset < site.offset + original.size() && site.offset < offset + length) {
                std::printf("a game patch wrote here too: %s (%s) at %#llx\n",
                            std::string{site.name}.c_str(), std::string{site.feature}.c_str(),
                            static_cast<unsigned long long>(offset));
            }
        }
    }
    std::printf("install at %s: %d hooks, %d patches, %d called functions in place, %d left alone; "
                "%d wrong\n",
                argv[4], hooks, patches, called, left, wrong);
    // The rig's script (dev builds only) is read as the pad is first asked for it; a release build
    // says that it has none.
    if (std::getenv("SHADPS4_BLOODBORNE_AUTOPLAY") != nullptr) {
        const auto pad = reinterpret_cast<int (*)(uint32_t*, uint8_t*)>(dlsym(module, "bbcoop_autoplay_pad"));
        uint32_t buttons = 0;
        uint8_t sticks[4]{};
        const bool runs = pad != nullptr && pad(&buttons, sticks) != 0;
        flush();
        std::printf("autoplay: the script %s\n", runs ? "runs" : "does not run");
        wrong += runs == bool(BB_PRODUCTION);
    }
    std::fflush(stdout);
    _exit(wrong != 0); // the module's own threads are still running, as at the game's end
}
