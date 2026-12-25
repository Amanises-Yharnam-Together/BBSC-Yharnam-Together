// SPDX-FileCopyrightText: Copyright 2026 shadPS4 Emulator Project
// SPDX-License-Identifier: GPL-2.0-or-later

#pragma once

// Calls of the game's own functions by address.
//
//   using SetFlag = Core::GuestFn<void(u64, s32, bool)>;
//   Core::GuestCast<SetFlag>(image_base + SetEventFlagOffset)(0, flag, true);
//   Core::GuestCast<void(u64)>(image_base + KillOffset)(character);
//
// Where the game's code runs natively (x86-64) GuestFn is the plain System V function pointer it
// always was, and GuestCast a reinterpret_cast. On Apple Silicon the game's code is x86-64 run by
// the runtime's CPU layer, so nothing may jump to it: there GuestFn holds the address and its call
// goes through the runtime (bb_plugin_call, bb_plugin.h). A host function's address (a test's
// stand-in) is called as it is.

#include <cstddef>
#include <cstring>
#include <span>
#include <type_traits>

#include "common/types.h"

#if defined(__x86_64__) || defined(_M_X64)
#define BB_GUEST_CODE_IS_NATIVE 1
#else
#define BB_GUEST_CODE_IS_NATIVE 0
#include "bb_plugin.h"
#endif

namespace Core {

#if BB_GUEST_CODE_IS_NATIVE

template <typename F>
struct GuestFnOf;
template <typename R, typename... A>
struct GuestFnOf<R(A...)> {
    using type = R PS4_SYSV_ABI (*)(A...);
};
template <typename R, typename... A>
struct GuestFnOf<R(A..., ...)> {
    using type = R PS4_SYSV_ABI (*)(A..., ...);
};
template <typename F>
using GuestFn = typename GuestFnOf<F>::type;

#else

namespace GuestCallDetail {

/// The arguments of one call as the System V ABI places them.
class Arguments {
public:
    template <typename T>
    void Add(const T& value) {
        static_assert(sizeof(T) <= 8 && std::is_trivially_copyable_v<T>,
                      "a value the System V ABI passes in one register");
        if constexpr (std::is_floating_point_v<T>) {
            if (call.vectors < 8) {
                std::memcpy(call.xmm[call.vectors++], &value, sizeof(value));
                return;
            }
            u64 slot = 0;
            std::memcpy(&slot, &value, sizeof(value));
            Push(slot);
        } else {
            u64 word = 0;
            if constexpr (std::is_enum_v<T>) {
                word = static_cast<u64>(static_cast<std::underlying_type_t<T>>(value));
            } else if constexpr (std::is_integral_v<T>) {
                word = static_cast<u64>(value); // sign-extended when signed, as compilers do
            } else {
                static_assert(std::is_pointer_v<T> || std::is_null_pointer_v<T>);
                word = reinterpret_cast<u64>(value);
            }
            if (integers < 6) {
                call.gpr[integers++] = word;
            } else {
                Push(word);
            }
        }
    }
    BbPluginCall& Finish() {
        call.stack = stack;
        return call;
    }

private:
    void Push(u64 word) {
        static_assert(sizeof(stack) / sizeof(stack[0]) == MaxStack);
        if (call.stack_count < MaxStack)
            stack[call.stack_count++] = word;
    }
    static constexpr int MaxStack = 16;
    BbPluginCall call{};
    u64 stack[MaxStack];
    int integers = 0;
};

template <typename R>
R Result(const BbPluginCall& call) {
    if constexpr (std::is_void_v<R>) {
        return;
    } else if constexpr (std::is_same_v<R, bool>) {
        return static_cast<u8>(call.rax) != 0;
    } else if constexpr (std::is_floating_point_v<R>) {
        R value;
        std::memcpy(&value, call.xmm0, sizeof(value));
        return value;
    } else if constexpr (std::is_pointer_v<R>) {
        return reinterpret_cast<R>(call.rax);
    } else {
        static_assert(std::is_integral_v<R> || std::is_enum_v<R>);
        return static_cast<R>(call.rax);
    }
}

/// A variadic argument after the default promotions.
template <typename T>
auto Promote(const T& value) {
    if constexpr (std::is_same_v<T, float>) {
        return static_cast<double>(value);
    } else if constexpr (std::is_integral_v<T> && sizeof(T) < sizeof(int)) {
        return static_cast<int>(value);
    } else {
        return std::decay_t<const T&>(value);
    }
}

} // namespace GuestCallDetail

/// The common part: an address that can be called. Trivially copyable and 8 bytes, so the game's
/// own calls pass it like the pointer it stands for.
class GuestAddress {
public:
    constexpr GuestAddress() = default;
    constexpr GuestAddress(std::nullptr_t) {}
    explicit operator bool() const {
        return address != 0;
    }
    bool operator==(std::nullptr_t) const {
        return address == 0;
    }
    bool operator==(const GuestAddress&) const = default;
    u64 Address() const {
        return address;
    }

protected:
    constexpr explicit GuestAddress(u64 address_) : address(address_) {}
    u64 address = 0;
};

template <typename F>
class GuestFn;

template <typename R, typename... A>
class GuestFn<R(A...)> : public GuestAddress {
public:
    using Native = R (*)(A...);
    using GuestAddress::GuestAddress;
    static GuestFn At(u64 address) {
        return GuestFn{address, 0};
    }
    /// A host function, or a lambda that captures nothing.
    template <typename H>
        requires std::is_convertible_v<H, Native>
    GuestFn(H host) : GuestAddress(reinterpret_cast<u64>(static_cast<Native>(host))) {}

    R operator()(A... args) const {
        if (!bb_plugin_is_guest_code(address)) {
            return reinterpret_cast<Native>(address)(args...);
        }
        GuestCallDetail::Arguments arguments;
        (arguments.Add(args), ...);
        BbPluginCall& call = arguments.Finish();
        call.vectors = 0; // al: only a variadic function reads it
        bb_plugin_call(address, &call);
        return GuestCallDetail::Result<R>(call);
    }

private:
    GuestFn(u64 address_, int) : GuestAddress(address_) {}
};

/// A variadic function of the game (no host stand-in: the two ABIs pass its arguments apart).
template <typename R, typename... A>
class GuestFn<R(A..., ...)> : public GuestAddress {
public:
    using GuestAddress::GuestAddress;
    static GuestFn At(u64 address) {
        return GuestFn{address, 0};
    }
    template <typename... V>
    R operator()(A... args, const V&... more) const {
        GuestCallDetail::Arguments arguments;
        (arguments.Add(args), ...);
        (arguments.Add(GuestCallDetail::Promote(more)), ...);
        BbPluginCall& call = arguments.Finish(); // al: how many vector registers hold arguments
        bb_plugin_call(address, &call);
        return GuestCallDetail::Result<R>(call);
    }

private:
    GuestFn(u64 address_, int) : GuestAddress(address_) {}
};

#endif

namespace GuestCallDetail {
template <typename T>
struct CallableOf {
    using type = T; // a GuestFn already
};
template <typename T>
    requires std::is_function_v<T>
struct CallableOf<T> {
    using type = GuestFn<T>;
};
} // namespace GuestCallDetail

/// The game's function at `address` (a number or a pointer) as a GuestFn: F is the function's type
/// (`void(u64, s32)`) or a GuestFn.
template <typename F, typename Address>
auto GuestCast(Address address) {
    using Fn = typename GuestCallDetail::CallableOf<F>::type;
#if BB_GUEST_CODE_IS_NATIVE
    return reinterpret_cast<Fn>(address);
#else
    if constexpr (std::is_integral_v<Address>) {
        return Fn::At(static_cast<u64>(address));
    } else {
        return Fn::At(reinterpret_cast<u64>(address));
    }
#endif
}

/// The address a callback given by the game stands for, for the log or another function type.
template <typename Fn>
void* GuestPointer(Fn function) {
#if BB_GUEST_CODE_IS_NATIVE
    return reinterpret_cast<void*>(function);
#else
    return reinterpret_cast<void*>(function.Address());
#endif
}

/// Writes over the game's code (a byte patch, at the start or while the game runs). On Apple
/// Silicon the runtime also drops what its CPU layer made of the old bytes, and refuses a write
/// over a hook (logged). False: not written.
#if BB_GUEST_CODE_IS_NATIVE
inline bool WriteGuestCode(u64 address, std::span<const u8> bytes) {
    std::memcpy(reinterpret_cast<void*>(address), bytes.data(), bytes.size());
    return true;
}
#else
bool WriteGuestCode(u64 address, std::span<const u8> bytes); // mac/bbcoop/guest_hooks.cpp
#endif

/// The game's address for a return address read from its stack. On Apple Silicon a function of the
/// recompiled library leaves a token there instead (bb_plugin_return_address).
inline u64 GuestReturnAddress(u64 value) {
#if BB_GUEST_CODE_IS_NATIVE
    return value;
#else
    return bb_plugin_return_address(value);
#endif
}

} // namespace Core
