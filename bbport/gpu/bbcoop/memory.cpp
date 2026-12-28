// SPDX-License-Identifier: GPL-2.0-or-later
// bbport co-op: the MemoryManager queries of shadPS4 that the co-op code makes before it reads or
// writes game memory (core/memory.h), answered with what the guest sees: its mappings in the PS4
// range (the C runtime), the game's image segments (the loader) and, anywhere else (the guest
// threads' stacks), the host's own protection.

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <mutex>
#include <vector>
#ifdef _WIN32
#include <windows.h>
#else
#include <cerrno>
#include <fcntl.h>
#include <linux/fs.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/types.h>
#include <thread>
#include <unistd.h>
#endif
#include "bbcoop/bbcoop_internal.h"
#include "core/memory.h"

extern "C" const uint64_t* runtime_memory_generation(void);
extern "C" int runtime_memory_protection(uintptr_t address, uintptr_t* start, uintptr_t* end,
                                         uint32_t* prot);

namespace Core {
namespace {

constexpr u32 Read = static_cast<u32>(MemoryProt::CpuRead);
constexpr u32 Write = static_cast<u32>(MemoryProt::CpuWrite);
constexpr u32 Execute = static_cast<u32>(MemoryProt::CpuExec);

struct Region {
    uintptr_t start;
    uintptr_t end;
    u32 prot;
};

std::mutex segments_mutex;
std::vector<Region> segments;

bool FindIn(const std::vector<Region>& regions, uintptr_t address, Region& found) {
    const auto at = std::ranges::find_if(regions, [address](const Region& region) {
        return address >= region.start && address < region.end;
    });
    if (at == regions.end()) {
        return false;
    }
    found = *at;
    return true;
}

#ifdef _WIN32
bool HostRegion(uintptr_t address, Region& found) {
    MEMORY_BASIC_INFORMATION info{};
    if (VirtualQuery(reinterpret_cast<const void*>(address), &info, sizeof(info)) == 0 ||
        info.State != MEM_COMMIT || (info.Protect & (PAGE_GUARD | PAGE_NOACCESS)) != 0) {
        return false;
    }
    u32 prot = 0;
    switch (info.Protect & 0xff) {
    case PAGE_READONLY:
        prot = Read;
        break;
    case PAGE_READWRITE:
    case PAGE_WRITECOPY:
        prot = Read | Write;
        break;
    case PAGE_EXECUTE:
        prot = Execute;
        break;
    case PAGE_EXECUTE_READ:
        prot = Read | Execute;
        break;
    case PAGE_EXECUTE_READWRITE:
    case PAGE_EXECUTE_WRITECOPY:
        prot = Read | Write | Execute;
        break;
    default:
        return false;
    }
    const auto start = reinterpret_cast<uintptr_t>(info.BaseAddress);
    found = {start, start + info.RegionSize, prot};
    return true;
}
#else
// What the kernel says of one address, as VirtualQuery does on Windows: exact, and it costs about
// a microsecond however many mappings there are (Linux 6.11's PROCMAP_QUERY).
enum class Asked { Mapped, NotMapped, Unsupported };

Asked AskKernel(uintptr_t address, Region& found) {
#ifdef PROCMAP_QUERY
    static const int fd = open("/proc/self/maps", O_RDONLY | O_CLOEXEC);
    if (fd < 0) {
        return Asked::Unsupported;
    }
    procmap_query query{};
    query.size = sizeof(query);
    query.query_addr = address;
    int result{};
    do {
        result = ioctl(fd, PROCMAP_QUERY, &query);
    } while (result != 0 && errno == EINTR);
    if (result != 0) {
        return errno == ENOENT ? Asked::NotMapped : Asked::Unsupported;
    }
    found = {static_cast<uintptr_t>(query.vma_start), static_cast<uintptr_t>(query.vma_end),
             ((query.vma_flags & PROCMAP_QUERY_VMA_READABLE) ? Read : 0) |
                 ((query.vma_flags & PROCMAP_QUERY_VMA_WRITABLE) ? Write : 0) |
                 ((query.vma_flags & PROCMAP_QUERY_VMA_EXECUTABLE) ? Execute : 0)};
    return Asked::Mapped;
#else
    return Asked::Unsupported;
#endif
}

// Older kernels: /proc/self/maps, kept as a snapshot. Reading it costs tens of milliseconds in
// this process (thousands of mappings), and the co-op code asks from the game's main thread, so
// mincore() first says whether the page is mapped at all, and an old snapshot is read again on a
// worker thread.
std::vector<Region> ReadHostRegions() {
    std::vector<Region> regions;
    const int fd = open("/proc/self/maps", O_RDONLY | O_CLOEXEC);
    if (fd < 0) {
        return regions;
    }
    std::vector<char> text;
    size_t used = 0;
    for (;;) {
        if (text.size() - used < (64u << 10)) {
            text.resize(text.size() + (1u << 20));
        }
        const ssize_t got = read(fd, text.data() + used, text.size() - used);
        if (got < 0 && errno == EINTR) {
            continue;
        }
        if (got <= 0) {
            break;
        }
        used += static_cast<size_t>(got);
    }
    close(fd);
    const char* at = text.data();
    const char* const stop = at + used;
    const auto hex = [&](uintptr_t& value) {
        const char* const from = at;
        value = 0;
        for (; at < stop; ++at) {
            const char c = *at;
            unsigned digit;
            if (c >= '0' && c <= '9') {
                digit = static_cast<unsigned>(c - '0');
            } else if (c >= 'a' && c <= 'f') {
                digit = static_cast<unsigned>(c - 'a') + 10;
            } else {
                break;
            }
            value = (value << 4) | digit;
        }
        return at != from;
    };
    while (at < stop) {
        // "start-end perms ..."
        uintptr_t start{}, end{};
        if (hex(start) && at < stop && *at == '-' && (++at, hex(end)) && stop - at >= 4 &&
            *at == ' ') {
            regions.push_back({start, end,
                               (at[1] == 'r' ? Read : 0) | (at[2] == 'w' ? Write : 0) |
                                   (at[3] == 'x' ? Execute : 0)});
        }
        while (at < stop && *at != '\n') {
            ++at;
        }
        if (at < stop) {
            ++at;
        }
    }
    return regions;
}

bool HostPageMapped(uintptr_t address) {
    static const uintptr_t page = static_cast<uintptr_t>(sysconf(_SC_PAGESIZE));
    unsigned char in_core{};
    return mincore(reinterpret_cast<void*>(address & ~(page - 1)), 1, &in_core) == 0;
}

bool SnapshotRegion(uintptr_t address, Region& found) {
    using Clock = std::chrono::steady_clock;
    // Never destroyed: the worker thread may still run as the process ends.
    static std::mutex& mutex = *new std::mutex;
    static std::vector<Region>& regions = *new std::vector<Region>; // sorted by start
    static Clock::time_point read_at;
    static bool refreshing = false;
    static uintptr_t missed_page = 0;
    static Clock::time_point missed_at;
    constexpr auto RefreshAfter = std::chrono::seconds{2};
    constexpr auto MissedFor = std::chrono::seconds{1};
    const auto find = [&] {
        auto next = std::upper_bound(
            regions.begin(), regions.end(), address,
            [](uintptr_t value, const Region& region) { return value < region.start; });
        if (next == regions.begin() || address >= (--next)->end) {
            return false;
        }
        found = *next;
        return true;
    };
    if (!HostPageMapped(address)) {
        return false;
    }
    std::unique_lock lock{mutex};
    const auto now = Clock::now();
    if (find()) {
        if (now - read_at >= RefreshAfter && !refreshing) {
            refreshing = true;
            std::thread{[] {
                auto fresh = ReadHostRegions();
                std::scoped_lock update{mutex};
                if (!fresh.empty()) {
                    regions = std::move(fresh);
                    read_at = Clock::now();
                }
                refreshing = false;
            }}.detach();
        }
        return found.prot != 0;
    }
    const uintptr_t page = address >> 12;
    if (page == missed_page && now - missed_at < MissedFor) {
        return false;
    }
    auto fresh = ReadHostRegions();
    if (!fresh.empty()) {
        regions = std::move(fresh);
        read_at = Clock::now();
    }
    if (find()) {
        return found.prot != 0;
    }
    missed_page = page;
    missed_at = Clock::now();
    return false;
}

bool HostRegion(uintptr_t address, Region& found) {
    switch (AskKernel(address, found)) {
    case Asked::Mapped:
        return found.prot != 0;
    case Asked::NotMapped:
        return false;
    case Asked::Unsupported:
        break;
    }
    return SnapshotRegion(address, found);
}
#endif

} // namespace

void NoteImageSegment(uintptr_t start, u64 size, unsigned flags) {
    // ELF segment flags: 1 execute, 2 write, 4 read.
    const u32 prot =
        ((flags & 4) ? Read : 0) | ((flags & 2) ? Write : 0) | ((flags & 1) ? Execute : 0);
    std::scoped_lock lock{segments_mutex};
    segments.push_back({start, start + size, prot});
}

bool MemoryManager::IsValidMapping(VAddr virtual_addr, u64 size) {
    // The guest's pointers are 40-bit, its stacks and image included in this port.
    constexpr VAddr End = 0x100'0000'0000ULL;
    return virtual_addr != 0 && size <= End && virtual_addr <= End - size;
}

u64 MemoryManager::MappingGeneration() const {
    return __atomic_load_n(runtime_memory_generation(), __ATOMIC_ACQUIRE);
}

s32 MemoryManager::QueryProtection(VAddr addr, void** start, void** end, u32* prot, bool* guest) {
    Region found{};
    uintptr_t first{}, last{};
    u32 guest_prot{};
    bool known = false;
    if (runtime_memory_protection(addr, &first, &last, &guest_prot)) {
        found = {first, last, guest_prot};
        known = true;
    } else {
        std::scoped_lock lock{segments_mutex};
        known = FindIn(segments, addr, found);
    }
    if (guest) {
        *guest = known;
    }
    if (!known && !HostRegion(addr, found)) {
        return -1;
    }
    if (start) {
        *start = reinterpret_cast<void*>(found.start);
    }
    if (end) {
        *end = reinterpret_cast<void*>(found.end);
    }
    if (prot) {
        *prot = found.prot;
    }
    return 0;
}

} // namespace Core
