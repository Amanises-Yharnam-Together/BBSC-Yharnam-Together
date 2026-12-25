// SPDX-License-Identifier: GPL-2.0-or-later
// Guest code hooks (core/cpu_patches.h) on Apple Silicon, in place of bbport/gpu/bbcoop's
// guest_hooks.cpp and the emulator's core/guest_hook.cpp: the game's code is run by the runtime's
// CPU layer, so instead of x86 trampolines the runtime installs the hooks (bb_plugin_hook,
// bb_plugin.h) and calls DispatchHook here with the game's registers. The runtime checks the
// bytes, that they are whole instructions and that none is relative.

#include <cstring>
#include <map>
#include <mutex>
#include <type_traits>
#include <vector>

#include "bb_plugin.h"
#include "common/logging/log.h"
#include "core/cpu_patches.h"
#include "core/guest_call.h"

namespace Core {
namespace {

constexpr size_t NearJumpBytes = 5;

/// One installed hook: the runtime keeps its address as the tag. Never freed: a thread may be in
/// the hook when it is taken out.
struct Hook {
    enum class Kind { Observe, Override, Result, Edit } kind;
    u64 tag;
    union {
        GuestCodeHook observe;
        GuestFunctionOverride override;
        GuestFunctionResult result;
        GuestRegisterEditHook edit;
    };
};

int DispatchHook(uint64_t tag, void* snapshot) {
    const auto& hook = *reinterpret_cast<const Hook*>(tag);
    auto* registers = static_cast<GuestRegisterSnapshot*>(snapshot);
    switch (hook.kind) {
    case Hook::Kind::Observe:
        hook.observe(hook.tag, registers);
        return 0;
    case Hook::Kind::Edit:
        hook.edit(hook.tag, registers);
        return 0;
    case Hook::Kind::Result:
        return hook.result(hook.tag, registers) ? 1 : 0;
    case Hook::Kind::Override:
        if (!hook.override(hook.tag, registers)) {
            return 0;
        }
        registers->rax = 0;
        return 1;
    }
    return 0;
}

struct Module {
    u8* end;
    /// Hooked instruction spans: first byte and length.
    std::map<const u8*, size_t> hooked;
};
std::mutex modules_mutex;
std::map<const u8*, Module> modules;

Module* ContainingModule(const u8* address) {
    auto next = modules.upper_bound(address);
    if (next == modules.begin()) {
        return nullptr;
    }
    auto& module = std::prev(next)->second;
    return address < module.end ? &module : nullptr;
}

bool OverlapsHook(const Module& module, const u8* begin, const u8* end) {
    // The spans never overlap each other, so only the last one starting before `end` can.
    auto next = module.hooked.lower_bound(end);
    if (next == module.hooked.begin()) {
        return false;
    }
    const auto& [start, length] = *std::prev(next);
    return start + length > begin;
}

bool Install(void* address, std::span<const u8> expected_instructions, const Hook& hook) {
    auto* code = static_cast<u8*>(address);
    std::scoped_lock lock{modules_mutex};
    auto* module = ContainingModule(code);
    if (module == nullptr) {
        LOG_ERROR(Core, "Guest code hook at {} refused: it is in no registered module ({} known)",
                  fmt::ptr(code), modules.size());
        return false;
    }
    if (hook.observe == nullptr) {
        LOG_ERROR(Core, "Guest code hook at {} refused: no function to call", fmt::ptr(code));
        return false;
    }
    if (expected_instructions.size() < NearJumpBytes ||
        expected_instructions.size() > static_cast<size_t>(module->end - code)) {
        LOG_ERROR(Core,
                  "Guest code hook at {} refused: {} bytes of instructions (at least {}, at most the "
                  "module's {} left)",
                  fmt::ptr(code), expected_instructions.size(), NearJumpBytes, module->end - code);
        return false;
    }
    if (OverlapsHook(*module, code, code + expected_instructions.size())) {
        LOG_ERROR(Core, "Guest code hook overlaps an existing hook at {}", fmt::ptr(code));
        return false;
    }
    auto* kept = new Hook{hook};
    if (!bb_plugin_hook(code, expected_instructions.data(), expected_instructions.size(),
                        reinterpret_cast<u64>(kept), DispatchHook)) {
        delete kept;
        LOG_ERROR(Core, "Guest code hook at {} refused (its bytes differ, or another hook overlaps)",
                  fmt::ptr(code));
        return false;
    }
    module->hooked.emplace(code, expected_instructions.size());
    return true;
}

} // namespace

void RegisterPatchModule(void* module_ptr, u64 module_size, void*, u64) {
    auto* start = static_cast<u8*>(module_ptr);
    std::scoped_lock lock{modules_mutex};
    modules[start] = Module{.end = start + module_size, .hooked = {}};
}

bool InstallGuestCodeHook(void* address, std::span<const u8> expected_instructions, u64 tag,
                          GuestCodeHook hook) {
    return Install(address, expected_instructions,
                   {.kind = Hook::Kind::Observe, .tag = tag, .observe = hook});
}

bool InstallGuestFunctionOverride(void* address, std::span<const u8> expected_instructions, u64 tag,
                                  GuestFunctionOverride hook) {
    return Install(address, expected_instructions,
                   {.kind = Hook::Kind::Override, .tag = tag, .override = hook});
}

bool InstallGuestFunctionResult(void* address, std::span<const u8> expected_instructions, u64 tag,
                                GuestFunctionResult hook) {
    return Install(address, expected_instructions,
                   {.kind = Hook::Kind::Result, .tag = tag, .result = hook});
}

bool InstallGuestRegisterEditHook(void* address, std::span<const u8> expected_instructions, u64 tag,
                                  GuestRegisterEditHook hook) {
    return Install(address, expected_instructions,
                   {.kind = Hook::Kind::Edit, .tag = tag, .edit = hook});
}

bool RemoveGuestCodeHook(void* address) {
    auto* code = static_cast<u8*>(address);
    std::scoped_lock lock{modules_mutex};
    auto* module = ContainingModule(code);
    if (module == nullptr || !module->hooked.contains(code) || !bb_plugin_unhook(code)) {
        return false;
    }
    module->hooked.erase(code);
    return true;
}

bool WriteGuestCode(u64 address, std::span<const u8> bytes) {
    if (bb_plugin_write_code(reinterpret_cast<void*>(address), bytes.data(), bytes.size())) {
        return true;
    }
    LOG_ERROR(Core, "Could not write {} bytes of the game's code at {:#x}", bytes.size(), address);
    return false;
}

} // namespace Core
