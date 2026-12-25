// SPDX-License-Identifier: GPL-2.0-or-later
// The runtime's side for the module's tests, beside its own CPU layer (bbcpu), hook engine and
// plugin interface: small stand-ins for the rest of what a module finds in bb-probe and libbbgpu.
#include <mach/mach.h>
#include <mach/mach_vm.h>
#include <mach/shared_region.h>
#include <pthread.h>
#include <sys/mman.h>
#include <unistd.h>
#include <atomic>
#include <cerrno>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>

extern "C" {
uint64_t bb_image_base;
volatile int runtime_restarting;

// Hook stubs near the code, as the runtime has them (within a jump's reach is only needed on x86).
void* bb_low_map(size_t size, int prot) {
    void* p = mmap(nullptr, size, prot, MAP_PRIVATE | MAP_ANON, -1, 0);
    return p == MAP_FAILED ? nullptr : p;
}
void* runtime_low_map(size_t size, int prot) {
    return bb_low_map(size, prot);
}
// As the runtime, which knows the game's memory only: nothing where macOS keeps its libraries.
int runtime_memory_protection(uintptr_t address, uintptr_t* start, uintptr_t* end, uint32_t* prot) {
    if (address >= SHARED_REGION_BASE_ARM64 &&
        address - SHARED_REGION_BASE_ARM64 < SHARED_REGION_SIZE_ARM64) {
        return 0;
    }
    mach_vm_address_t at = address;
    mach_vm_size_t size = 0;
    vm_region_basic_info_data_64_t info;
    mach_msg_type_number_t count = VM_REGION_BASIC_INFO_COUNT_64;
    mach_port_t object = MACH_PORT_NULL;
    if (mach_vm_region(mach_task_self(), &at, &size, VM_REGION_BASIC_INFO_64,
                       reinterpret_cast<vm_region_info_t>(&info), &count, &object) != KERN_SUCCESS ||
        at > address) {
        return 0;
    }
    *start = at;
    *end = at + size;
    *prot = static_cast<uint32_t>(info.protection);
    return 1;
}
const uint64_t* runtime_memory_generation(void) {
    static const uint64_t generation = 1;
    return &generation;
}
int32_t runtime_trophy_unlock_from_party(int32_t) {
    return 0;
}
int32_t runtime_thread_spawn(void** out, void* (*entry)(void*), void* argument, uint64_t,
                             const char*) {
    return pthread_create(reinterpret_cast<pthread_t*>(out), nullptr, entry, argument);
}
int32_t runtime_thread_join_spawned(void* thread, void** result) {
    return pthread_join(static_cast<pthread_t>(thread), result);
}
}

namespace Libraries::Kernel {
int* __Error() {
    return &errno;
}
int sceKernelUsleep(unsigned microseconds) {
    usleep(microseconds);
    return 0;
}
unsigned long long sceKernelGetProcessTime() {
    static const auto start = std::chrono::steady_clock::now();
    return std::chrono::duration_cast<std::chrono::microseconds>(std::chrono::steady_clock::now() -
                                                                 start)
        .count();
}
int sceKernelGetCompiledSdkVersion(int* version) {
    *version = 0x01750000;
    return 0;
}
} // namespace Libraries::Kernel
