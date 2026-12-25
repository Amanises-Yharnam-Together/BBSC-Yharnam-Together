#!/bin/bash
# SPDX-FileCopyrightText: Copyright 2026 shadNet Project
# SPDX-License-Identifier: GPL-2.0-or-later
# Prints the release's VERSION.txt, as tools/make-release.ps1 writes it on Windows. The release is
# the BBSC tag this source is built from (the macOS port's commits come after it), never a choice:
# the server refuses the games of any other one.
set -euo pipefail
root="$(cd "$(dirname "$0")/../.." && pwd)"
tag="$(git -C "$root" describe --tags --abbrev=0 --match 'v[0-9]*.[0-9]*.[0-9]*')"
commit="$(git -C "$root" rev-parse HEAD)"
ported="$(git -C "$root" rev-list --count "$tag..HEAD")"
dirty=""
if [ -n "$(git -C "$root" status --porcelain --untracked-files=no)" ]; then
    dirty=" + uncommitted changes (test build)"
fi
echo "Yharnam Together: Bloodborne Seamless Co-op $tag (macOS $(uname -m), bloodborne-mac)"
echo "Commit: $commit$dirty ($tag and $ported commits since)"
echo "Built: $(date -u '+%Y-%m-%d %H:%M UTC')"
echo "Game: Bloodborne 1.09"
echo "Source: https://github.com/Amanises-Yharnam-Together/BBSC-Yharnam-Together"
