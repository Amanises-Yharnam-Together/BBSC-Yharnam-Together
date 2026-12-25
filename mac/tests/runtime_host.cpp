// SPDX-License-Identifier: GPL-2.0-or-later
// Loads a module as the runtime does, with the runtime's CPU layer behind it, and runs a function
// of it:
//   runtime-host MODULE.dylib FUNCTION [arguments...]
#include <dlfcn.h>
#include <cstdio>

int main(int argc, char** argv) {
    std::setvbuf(stdout, nullptr, _IOLBF, 0);
    if (argc < 3) {
        std::fprintf(stderr, "Usage: %s MODULE.dylib FUNCTION [arguments...]\n", argv[0]);
        return 2;
    }
    void* module = dlopen(argv[1], RTLD_NOW | RTLD_LOCAL);
    if (module == nullptr) {
        std::fprintf(stderr, "%s\n", dlerror());
        return 1;
    }
    auto* run = reinterpret_cast<int (*)(int, char**)>(dlsym(module, argv[2]));
    if (run == nullptr) {
        std::fprintf(stderr, "%s\n", dlerror());
        return 1;
    }
    return run(argc - 2, argv + 2);
}
