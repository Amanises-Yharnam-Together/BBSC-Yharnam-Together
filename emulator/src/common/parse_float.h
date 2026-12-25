// SPDX-FileCopyrightText: Copyright 2026 shadPS4 Emulator Project
// SPDX-License-Identifier: GPL-2.0-or-later

#pragma once

#include <charconv>

#if defined(__APPLE__)
#include <cerrno>
#include <cstdlib>
#include <string>
#include <xlocale.h>
#endif

namespace Common {

/// std::from_chars for float and double. Apple's C++ library has it from macOS 26 on only; before
/// that strtod in the C locale, held to what from_chars reads: no leading white space or '+', no
/// hexadecimal, `value` unchanged on an error.
template <typename Float>
std::from_chars_result ParseFloat(const char* first, const char* last, Float& value) {
#if defined(__APPLE__)
    const char* digits = first != last && *first == '-' ? first + 1 : first;
    const bool starts =
        digits != last && ((*digits >= '0' && *digits <= '9') || *digits == '.' || *digits == 'i' ||
                           *digits == 'I' || *digits == 'n' || *digits == 'N');
    if (!starts) {
        return {first, std::errc::invalid_argument};
    }
    std::string text{first, last}; // the number ends with the range
    const std::size_t sign = static_cast<std::size_t>(digits - first);
    if (text.size() > sign + 1 && text[sign] == '0' && (text[sign + 1] | 0x20) == 'x') {
        text.resize(sign + 1); // "0x10" is the number 0
    }
    char* end = nullptr;
    const int before = errno;
    errno = 0;
    Float parsed;
    if constexpr (sizeof(Float) == sizeof(float)) {
        parsed = strtof_l(text.c_str(), &end, nullptr);
    } else {
        parsed = strtod_l(text.c_str(), &end, nullptr);
    }
    const int error = errno;
    errno = before;
    if (end == text.c_str()) {
        return {first, std::errc::invalid_argument};
    }
    const char* const after = first + (end - text.c_str());
    if (error == ERANGE) {
        return {after, std::errc::result_out_of_range};
    }
    value = parsed;
    return {after, std::errc{}};
#else
    return std::from_chars(first, last, value);
#endif
}

} // namespace Common
