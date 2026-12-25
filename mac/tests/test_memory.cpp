// SPDX-License-Identifier: GPL-2.0-or-later
// The co-op code follows numbers in the game's memory that may be pointers, and asks first whether
// they can be read (MemoryManager::QueryProtection). Where macOS keeps its own libraries, from
// 0x180000000 on, are holes that cannot: a pair of 32-bit numbers of the game looks like that.
#include <mach/mach.h>
#include <mach/mach_vm.h>
#include <mach/shared_region.h>
#include <cstdio>

#include "core/memory.h"

namespace {

bool SaidToBeReadable(VAddr address) {
    void* start{};
    void* end{};
    u32 prot = 0;
    return Core::Memory::Instance()->QueryProtection(address, &start, &end, &prot) == 0 &&
           (prot & static_cast<u32>(Core::MemoryProt::CpuRead)) != 0;
}

bool IsReadable(VAddr address) {
    unsigned char byte = 0;
    mach_vm_size_t got = 0;
    return mach_vm_read_overwrite(mach_task_self(), address, 1,
                                  reinterpret_cast<mach_vm_address_t>(&byte), &got) == KERN_SUCCESS;
}

} // namespace

extern "C" __attribute__((visibility("default"))) int test_memory(int, char**) {
    int readable = 0, holes = 0, wrong = 0;
    for (VAddr at = SHARED_REGION_BASE_ARM64 + 1;
         at < SHARED_REGION_BASE_ARM64 + SHARED_REGION_SIZE_ARM64; at += 1 << 20) {
        const bool is = IsReadable(at);
        ++(is ? readable : holes);
        if (SaidToBeReadable(at) && !is && ++wrong <= 5) {
            std::printf("%#llx is said to be readable and is not\n",
                        static_cast<unsigned long long>(at));
        }
    }
    const int here = 0;
    if (!SaidToBeReadable(reinterpret_cast<VAddr>(&here))) {
        std::puts("this thread's stack is said not to be readable");
        ++wrong;
    }
    std::printf("memory: %d places readable, %d holes, %d wrong\n", readable, holes, wrong);
    return wrong == 0 && readable != 0 && holes != 0 ? 0 : 1;
}
