// SPDX-License-Identifier: GPL-2.0-or-later
// The module's way into the game's code: GuestFn and GuestCast (core/guest_call.h), the hook
// installers (mac/bbcoop/guest_hooks.cpp; upstream's bbport/tests/test_coop_hooks.cpp among the
// checks) and code writes, on x86-64 functions (guest_code.c) run by the runtime's CPU layer.
#include <sys/mman.h>
#include <array>
#include <atomic>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <iterator>
#include <thread>
#include <vector>

#include "bb_plugin.h"
#include "core/cpu_patches.h"
#include "core/guest_call.h"
#include "runtime_api.h"

using Core::GuestCast;
using Core::GuestFn;

static int failures;
#define CHECK(condition)                                                                           \
    do {                                                                                           \
        if (!(condition)) {                                                                        \
            std::printf("%s:%d: CHECK failed: %s\n", __FILE__, __LINE__, #condition);              \
            ++failures;                                                                            \
        }                                                                                          \
    } while (false)

namespace {

u64 guest_function;
u8* code;
size_t code_size;

template <typename F>
auto Guest(int which) {
    return GuestCast<F>(GuestCast<void*(int)>(guest_function)(which));
}
u8* GuestBytes(int which) {
    return static_cast<u8*>(GuestCast<void*(int)>(guest_function)(which));
}

enum class Colour : u8 { Red = 1, Blue = 200 };

void TestCalls() {
    CHECK(Guest<u64(u64, u64)>(0)(3, 4) == 7);
    CHECK(Guest<int(int)>(1)(5) == -5);
    CHECK(Guest<int(int)>(1)(-2000000000) == 2000000000);
    CHECK((Guest<u64(u64, u64, u64, u64, u64, u64, u64, u64, u64)>(2)(1, 2, 3, 4, 5, 6, 7, 8, 9) ==
           1 + 4 + 9 + 16 + 25 + 36 + 49 + 64 + 81));
    CHECK((Guest<s64(s8, u8, s16, u16, s32, u32, bool)>(3)(-100, 200, -30000, 60000, -2000000000,
                                                          4000000000u, true) ==
           -100 + 200 - 30000 + 60000 - 2000000000LL + 4000000000LL + 1000000));
    CHECK((Guest<s64(s8, Colour, s16, u16, s32, u32, bool)>(3)(0, Colour::Blue, 0, 0, 0, 0, false) ==
           200));
    CHECK((Guest<float(float, float, u32)>(4)(1.5f, -2.0f, 10) == 7.0f));
    CHECK((Guest<double(double, double, double, double, double, double, double, double, double,
                        double)>(5)(1, 2, 3, 4, 5, 6, 7, 8, 9, 10) ==
           1 + 6 + 20 + 42 + 72 - 10));
    CHECK((Guest<double(u64, float, s32, double, u8)>(6)(u64(-7), 0.5f, -3, 0.25, 255) == 245.75));
    CHECK(Guest<bool(u64)>(7)(5) && !Guest<bool(u64)>(7)(4));
    u32 word = 0;
    Guest<void(u32*, u32)>(8)(&word, 0x12345678);
    CHECK(word == 0x12345678);
    // Variadic: al is the count of vector registers, a float goes as a double.
    CHECK((Guest<u64(const char*, ...)>(12)("%f %d %f", 1.0f, 2, 3.0) == 2));
    CHECK((Guest<u64(const char*, ...)>(12)("%d", 2) == 0));
    CHECK((Guest<double(const char*, ...)>(13)("%f %f", 1.0f, 2.5f) == 2.5));
}

// What the module gives the game: callbacks and objects with a vtable (bloodborne_trade.cpp's
// GaitemStream).
struct Stream {
    const void* const* vtable;
    int reads = 0;
};
u64 PS4_SYSV_ABI Read(Stream* self, void* data, u32 size) {
    ++self->reads;
    std::memset(data, 0x5A, size);
    return size;
}
float PS4_SYSV_ABI Measure(Stream*, float a, double b) {
    return a * 2 + static_cast<float>(b);
}
u64 PS4_SYSV_ABI Eight(s32 a, u8 b, u64 c, s32 d, s16 e, u64 f, u8 g, s32 h) {
    return a == -1 && b == 2 && c == 0x1122334455667788 && d == -4 && e == -5 && f == 6 && g == 7 &&
                   h == -8
               ? 1
               : 0;
}

void TestHostFunctions() {
    int seen = 0;
    const auto callback = +[](u64 value, void* context) -> u64 {
        *static_cast<int*>(context) = static_cast<int>(value);
        return value * 2;
    };
    CHECK((Guest<u64(u64 (*)(u64, void*), u64, void*)>(9)(callback, 21, &seen) == 43 && seen == 21));

    static const std::array<const void*, 4> vtable{nullptr, nullptr,
                                                   reinterpret_cast<const void*>(&Read),
                                                   reinterpret_cast<const void*>(&Measure)};
    Stream stream{vtable.data()};
    std::array<u8, 8> data{};
    CHECK((Guest<u64(Stream*, void*, u32)>(10)(&stream, data.data(), 7) == 7 * 100 + 21));
    CHECK(stream.reads == 1 && data[6] == 0x5A && data[7] == 0);
    CHECK((Guest<u64(void*, u64)>(11)(reinterpret_cast<void*>(&Eight), 0x1122334455667788) == 1));

    // GuestFn on a function of ours, as the tests' stand-ins and the game's stored callbacks are.
    const GuestFn<u64(u64, void*)> ours = callback;
    CHECK(ours(4, &seen) == 8 && seen == 4);
    CHECK(ours != nullptr && !(GuestFn<void()>{}));
    // The address of a callback the game registered, kept as a number and called later.
    const auto stored = Core::GuestPointer(Guest<u64(u64, u64)>(0));
    CHECK((GuestCast<u64(u64, u64)>(stored)(20, 22) == 42));
}

using Function2 = u64(u64, u64);
u64 seen_tag, seen_rdi, seen_rsi;
int calls;

void PS4_SYSV_ABI Observe(u64 tag, const Core::GuestRegisterSnapshot* registers) {
    seen_tag = tag;
    seen_rdi = registers->rdi;
    seen_rsi = registers->rsi;
    ++calls;
}
void PS4_SYSV_ABI ReplaceFirst(u64, Core::GuestRegisterSnapshot* registers) {
    registers->rdi = 1000;
}
bool PS4_SYSV_ABI SkipOnSeven(u64, const Core::GuestRegisterSnapshot* registers) {
    return registers->rdi == 7;
}
bool PS4_SYSV_ABI NineOnSeven(u64, Core::GuestRegisterSnapshot* registers) {
    if (registers->rdi != 7) {
        return false;
    }
    registers->rax = 9;
    return true;
}

// Upstream's test_coop_hooks.cpp, but for what only its trampolines have (the jump's first byte).
void TestUpstreamsHookChecks() {
    u8 *const add = GuestBytes(16), *const plain = GuestBytes(17), *const answer = GuestBytes(18),
             *const chosen = GuestBytes(19), *const relative = GuestBytes(20);
    const std::array<u8, 6> add_bytes{0x48, 0x89, 0xf8, 0x48, 0x01, 0xf0};
    const std::array<u8, 5> answer_bytes{0xb8, 0x2a, 0x00, 0x00, 0x00};
    const std::array<u8, 7> relative_bytes{0x48, 0x8d, 0x05, 0x00, 0x00, 0x00, 0x00};
    CHECK(std::memcmp(add, add_bytes.data(), add_bytes.size()) == 0);
    CHECK(std::memcmp(answer, answer_bytes.data(), answer_bytes.size()) == 0);
    CHECK(std::memcmp(relative, relative_bytes.data(), relative_bytes.size()) == 0);
    const auto call = [](u8* f, u64 a, u64 b) { return GuestCast<Function2>(f)(a, b); };

    CHECK(Core::InstallGuestCodeHook(add, add_bytes, 0x1234, Observe));
    CHECK(call(add, 3, 4) == 7);
    CHECK(calls == 1 && seen_tag == 0x1234 && seen_rdi == 3 && seen_rsi == 4);
    CHECK(std::memcmp(add, add_bytes.data(), add_bytes.size()) != 0);

    CHECK(!Core::InstallGuestRegisterEditHook(add, add_bytes, 1, ReplaceFirst));
    CHECK(!Core::InstallGuestCodeHook(add + 3, std::span{add_bytes}.subspan(3), 1, Observe));

    CHECK(Core::InstallGuestRegisterEditHook(plain, add_bytes, 2, ReplaceFirst));
    CHECK(call(plain, 3, 4) == 1004);

    CHECK(Core::InstallGuestFunctionOverride(answer, answer_bytes, 3, SkipOnSeven));
    CHECK(call(answer, 7, 0) == 0);
    CHECK(call(answer, 8, 0) == 42);

    CHECK(Core::InstallGuestFunctionResult(chosen, answer_bytes, 7, NineOnSeven));
    CHECK(call(chosen, 7, 0) == 9);
    CHECK(call(chosen, 8, 0) == 42);

    CHECK(Core::RemoveGuestCodeHook(add));
    CHECK(std::memcmp(add, add_bytes.data(), add_bytes.size()) == 0);
    const int calls_before = calls;
    CHECK(call(add, 3, 4) == 7);
    CHECK(calls == calls_before);
    CHECK(!Core::RemoveGuestCodeHook(add));
    CHECK(!Core::RemoveGuestCodeHook(relative));
    CHECK(Core::InstallGuestCodeHook(add, add_bytes, 0x1234, Observe));
    CHECK(call(add, 3, 4) == 7);
    CHECK(calls == calls_before + 1);

    std::array<u8, 7> wrong = relative_bytes;
    wrong[0] = 0x90;
    CHECK(!Core::InstallGuestCodeHook(relative, wrong, 4, Observe));
    CHECK(!Core::InstallGuestCodeHook(relative, relative_bytes, 4, Observe));
    CHECK(std::memcmp(relative, relative_bytes.data(), relative_bytes.size()) == 0);
    CHECK(!Core::InstallGuestCodeHook(relative, std::span{relative_bytes}.first(4), 5, Observe));
    std::array<u8, 6> outside_code = add_bytes;
    CHECK(!Core::InstallGuestCodeHook(outside_code.data(), add_bytes, 6, Observe));

    // Written code runs at once; a write over a hook is refused.
    const std::array<u8, 1> thirteen{13};
    CHECK(!Core::WriteGuestCode(reinterpret_cast<u64>(answer) + 1, thirteen));
    CHECK(Core::RemoveGuestCodeHook(answer));
    CHECK(Core::WriteGuestCode(reinterpret_cast<u64>(answer) + 1, thirteen));
    CHECK(call(answer, 7, 0) == 13);
}

constexpr std::array<u8, 7> LeafBytes{0x55, 0x48, 0x89, 0xe5, 0x48, 0x89, 0xf8};
std::atomic<int> leaf_calls;
void PS4_SYSV_ABI LeafHook(u64, const Core::GuestRegisterSnapshot* registers) {
    ++leaf_calls;
    // The caller, by the return address on its stack: inside calls_leaf.
    u64 value = 0;
    std::memcpy(&value, reinterpret_cast<const void*>(registers->rsp), sizeof(value));
    const u64 caller = Core::GuestReturnAddress(value);
    const u64 calls_leaf = reinterpret_cast<u64>(GuestBytes(15));
    if (registers->rdi < 1000) {
        CHECK(caller > calls_leaf && caller < calls_leaf + 64);
    }
    // The game's functions from inside a hook, one of them hooked itself.
    CHECK((Guest<float(float, float, u32)>(4)(2.0f, 3.0f, 1) == 7.0f));
    if (registers->rdi != 0 && registers->rdi < 4) {
        CHECK(Guest<u64(u64)>(15)(registers->rdi - 1) == registers->rdi - 1 + 10);
    }
}

void TestInsideHooks() {
    CHECK(Core::InstallGuestCodeHook(GuestBytes(14), LeafBytes, 0, LeafHook));
    CHECK(Guest<u64(u64)>(15)(3) == 13);
    CHECK(leaf_calls == 4);
    // Several game threads at once.
    std::vector<std::thread> threads;
    std::atomic<int> wrong = 0;
    for (u64 t = 0; t < 4; ++t) {
        threads.emplace_back([&, t] {
            for (u64 i = 0; i < 20000; ++i) {
                wrong += Guest<u64(u64)>(15)(t * 100000 + i + 1000) != t * 100000 + i + 1010;
            }
        });
    }
    for (auto& thread : threads) {
        thread.join();
    }
    CHECK(wrong == 0 && leaf_calls == 4 + 80000);
}

} // namespace

// Arguments: this test's name, the x86-64 code.
extern "C" __attribute__((visibility("default"))) int test_guest_calls(int argc, char** argv) {
    if (argc < 2) {
        return 2;
    }
    std::ifstream file(argv[1], std::ios::binary);
    const std::vector<char> bytes{std::istreambuf_iterator<char>{file}, {}};
    CHECK(!bytes.empty());
    code_size = 1 << 16;
    code = static_cast<u8*>(
        mmap(nullptr, code_size, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANON, -1, 0));
    if (code == MAP_FAILED || bytes.empty() || bytes.size() > code_size) {
        return 1;
    }
    std::memcpy(code, bytes.data(), bytes.size());
    mprotect(code, code_size, PROT_READ | PROT_EXEC); // as the loader leaves the game's
    bbcpu_add_guest_code(reinterpret_cast<uintptr_t>(code), code_size);
    guest_function = reinterpret_cast<u64>(code);

    TestCalls();
    TestHostFunctions();
    // Not registered yet: refused, and the log says so.
    CHECK(!Core::InstallGuestCodeHook(GuestBytes(14), LeafBytes, 0, LeafHook));
    Core::RegisterPatchModule(code, code_size, nullptr, 0);
    TestUpstreamsHookChecks();
    TestInsideHooks();
    if (failures != 0) {
        std::printf("guest calls: %d check(s) failed\n", failures);
        return 1;
    }
    std::puts("guest calls: ok");
    return 0;
}
