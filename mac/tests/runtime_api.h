/* SPDX-License-Identifier: GPL-2.0-or-later
 * bbcpu's function to name the game's code (the runtime's loader calls it), for the tests. */
#pragma once
#include <stddef.h>
#include <stdint.h>
#ifdef __cplusplus
extern "C"
#endif
void bbcpu_add_guest_code(uintptr_t start, size_t size);
