#!/bin/bash
# SPDX-FileCopyrightText: Copyright 2026 shadNet Project
# SPDX-License-Identifier: GPL-2.0-or-later
# Builds the co-op server (server/), its account tool and coop-check on macOS, out of the source
# tree, and its VERSION.txt, as tools/build-server.ps1 and make-release.ps1 do on Windows.
#   build.sh [--tests] [build folder]      BB_JOBS: compilers at once (4)
# Needs Xcode's command line tools and Homebrew's cmake, ninja, qtbase and qthttpserver, and the
# protobuf submodule: git submodule update --init server/externals/protobuf
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
root="$(cd "$here/../.." && pwd)"
tests=0
if [ "${1:-}" = "--tests" ]; then tests=1; shift; fi
out="${1:-$HOME/Library/Caches/bbsc-mac/server-build}"

if [ ! -f "$root/server/externals/protobuf/CMakeLists.txt" ]; then
    echo "No protobuf: run  git submodule update --init server/externals/protobuf" >&2
    exit 1
fi
launcher=()
if command -v ccache >/dev/null; then
    launcher=(-DCMAKE_C_COMPILER_LAUNCHER=ccache -DCMAKE_CXX_COMPILER_LAUNCHER=ccache)
fi
cmake -S "$root/server" -B "$out" -G Ninja -DCMAKE_BUILD_TYPE=Release -Wno-dev \
    -DCMAKE_PREFIX_PATH="${QT_ROOT:-$(brew --prefix)}" ${launcher[@]+"${launcher[@]}"} >"$out.configure.log" 2>&1 || {
    tail -20 "$out.configure.log" >&2
    exit 1
}
targets=(all)
if [ "$tests" = 1 ]; then
    # The test programs are EXCLUDE_FROM_ALL upstream.
    while read -r target; do targets+=("$target"); done < <(
        sed -n 's/.*add_executable(\(test_[a-z_]*\).*/\1/p' "$root/server/CMakeLists.txt")
fi
cmake --build "$out" --parallel "${BB_JOBS:-4}" --target "${targets[@]}" >"$out/build.log" 2>&1 || {
    grep -E "error:|FAILED|ninja: error" "$out/build.log" | head -20 >&2
    echo "BUILD FAILED (log: $out/build.log)" >&2
    exit 1
}
"$here/version.sh" >"$out/VERSION.txt"
echo "$out/shadnet: $(head -1 "$out/VERSION.txt")"
