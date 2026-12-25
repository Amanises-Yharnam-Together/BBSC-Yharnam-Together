#!/bin/bash
# SPDX-FileCopyrightText: Copyright 2026 shadNet Project
# SPDX-License-Identifier: GPL-2.0-or-later
# Makes "Yharnam Together.app" out of the staged runtime, the co-op server and this folder. Needs the
# Command Line Tools only; installs nothing. No game file goes in.
#   mac/app/build.sh --runtime DIR --server DIR --out DIR
#     --runtime  what `cmake --install <the co-op runtime's build> --prefix DIR` made (DIR/Contents)
#     --server   what mac/host/bundle.py made
#     --out      gets "Yharnam Together.app" (one that is there is replaced)
#   Contents/MacOS/               YharnamTogether (ui/*.swift), and the runtime's bb-probe, bash
#   Contents/Frameworks/          the runtime's libraries, and libbbcoop.dylib
#   Contents/Resources/game,python/  the runtime's
#   Contents/Resources/coop/      server/, host/ (bbhost.py), app/ (coop_app.py), VERSION.txt
#   Contents/Resources/licenses/
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
root="$(cd "$here/../.." && pwd)"
runtime="" server="" out=""
fail() { echo "build.sh: $*" >&2; exit 1; }
while [ $# -gt 0 ]; do
    [ $# -gt 1 ] || fail "$1 needs a folder"
    case $1 in
        --runtime) runtime=$2 ;;
        --server) server=$2 ;;
        --out) out=$2 ;;
        *) fail "unknown option $1 (--runtime DIR --server DIR --out DIR)" ;;
    esac
    shift 2
done
[ -n "$runtime" ] && [ -n "$server" ] && [ -n "$out" ] || fail "needs --runtime DIR --server DIR --out DIR"

# What must be there, before anything is made.
stage=$runtime/Contents
missing=""
for file in MacOS/bb-probe MacOS/bash Frameworks/libbbgpu.dylib Frameworks/libbbcoop.dylib \
    Frameworks/libMoltenVK.dylib Frameworks/libvulkan.1.dylib Resources/python/bin/python3 Resources/game/LICENSE \
    Resources/game/run.sh Resources/game/patches Resources/game/share/vulkan/icd.d/MoltenVK_icd.json \
    Resources/game/scripts/coop_env.py Resources/game/scripts/game_check.py Resources/game/scripts/coop/VERSION.txt; do
    [ -e "$stage/$file" ] || missing="$missing
  $stage/$file"
done
for file in VERSION.txt server/shadnet licenses; do
    [ -e "$server/$file" ] || missing="$missing
  $server/$file"
done
[ -z "$missing" ] || fail "missing:$missing"
"$stage/MacOS/bash" -c '((BASH_VERSINFO[0] * 100 + BASH_VERSINFO[1] >= 404))' ||
    fail "the runtime's bash is older than 4.4: run.sh needs a newer one"
grep -q 'BB_COOP' "$stage/Resources/game/run.sh" || fail "the runtime's run.sh knows no BB_COOP: it is not the co-op runtime"
# One release everywhere: the server refuses the games of any other one.
release() { sed -nE '1s/.* (v[0-9]+\.[0-9]+\.[0-9]+).*/\1/p' "$1"; }
version=$(release "$server/VERSION.txt")
[ -n "$version" ] || fail "no release in $server/VERSION.txt"
source_version=$("$here/../host/version.sh")
for each in "$(release "$stage/Resources/game/scripts/coop/VERSION.txt")" "$(release /dev/stdin <<< "$source_version")"; do
    [ "$each" = "$version" ] || fail "the server is $version, the runtime or this source is ${each:-unknown}"
done

work=$(mktemp -d "${TMPDIR:-/tmp}/yharnam-app.XXXXXX")
trap 'rm -rf "$work"' EXIT
app="$work/Yharnam Together.app"
mkdir -p "$app"
echo "The runtime and the server..."
cp -R "$stage" "$app/Contents"
resources=$app/Contents/Resources
mkdir -p "$resources/coop/host" "$resources/coop/app" "$resources/licenses"
cp -R "$server/server" "$resources/coop/server"
cp "$server/VERSION.txt" "$resources/coop/VERSION.txt"
cp "$here/../host/bbhost.py" "$resources/coop/host/"
cp "$here/coop_app.py" "$root/bbport/launcher/bbport_coop.py" "$root/bbport/launcher/bbport_auth.py" "$resources/coop/app/"
find "$app" \( -name __pycache__ -o -name .DS_Store \) -prune -exec rm -rf {} +

# Licences and credits: ours, then each part's own.
licenses=$resources/licenses
sed "s/@VERSION@/$version/" "$here/CREDITS.txt" > "$licenses/CREDITS.txt"
cp "$root/tools/release/kit/CREDITS.txt" "$licenses/Yharnam Together (Windows release) CREDITS.txt"
cp "$stage/Resources/game/LICENSE" "$licenses/GPL-3.0-or-later.txt"
cp "$root/server/LICENSES/GPL-2.0-or-later.txt" "$licenses/"
cp -R "$root/emulator/LICENSES" "$licenses/shadPS4 and the co-op module"
cp -R "$server/licenses" "$licenses/co-op server"
if [ -f "$stage/Resources/game/docs/CREDITS.md" ]; then
    cp "$stage/Resources/game/docs/CREDITS.md" "$licenses/bloodborne-mac CREDITS.md"
fi
if [ -d "$stage/Resources/game/licenses" ]; then
    cp -R "$stage/Resources/game/licenses" "$licenses/the runtime's libraries"
fi
{ echo "Made from:"; echo "$source_version"; echo; echo "Its server:"; cat "$server/VERSION.txt"; echo
    echo "The runtime is another project's, with changes for the co-op (docs/MACOS.md). Whoever gives you this app owes"
    echo "you the source of both (GPL): ask them."; } > "$licenses/SOURCE.txt"

echo "The window..."
swiftc -swift-version 5 -parse-as-library -O -target arm64-apple-macos15.0 "$here"/ui/*.swift -o "$app/Contents/MacOS/YharnamTogether"
swiftc -O "$here/icon.swift" -o "$work/icon"
"$work/icon" "$work/AppIcon.iconset"
iconutil -c icns "$work/AppIcon.iconset" -o "$resources/AppIcon.icns"

# Every program and library inside, longest path first: what is inside is signed before what holds it.
find "$app" -type f \( -perm -u+x -o -name '*.dylib' -o -name '*.so' \) -print0 | while IFS= read -r -d '' file; do
    case $(file -b "$file") in *Mach-O*) printf '%s\n' "$file" ;; esac
done | awk '{ print length($0) "\t" $0 }' | sort -rn | cut -f2- > "$work/programs"

# The oldest macOS that all of it runs on, and nothing that points at this Mac's own folders.
minimum=15.0
while IFS= read -r file; do
    needs=$(otool -arch arm64 -l "$file" | awk '$1 == "minos" { print $2; exit } $1 == "version" && old { print $2; exit }
                                    /LC_VERSION_MIN_MACOSX/ { old = 1 }')
    minimum=$(printf '%s\n%s\n' "$minimum" "${needs:-0}" | sort -t. -k1,1n -k2,2n | tail -1)
    otool -arch arm64 -l "$file" | awk '/cmd LC_RPATH/ { getline; getline; sub(/^ *path /, ""); sub(/ \(offset [0-9]+\)$/, ""); print }' |
        grep '^/' | while IFS= read -r path; do install_name_tool -delete_rpath "$path" "$file" 2>/dev/null; done || true
    case ${file#"$app/Contents/"} in # debug symbols: as the runtime's packaging/macos.sh
        MacOS/bb-*|Frameworks/*|Resources/game/*) strip -S -x "$file" 2>/dev/null || fail "could not strip $file" ;;
    esac
    own=$(otool -arch arm64 -D "$file" | tail -n +2)
    outside=$(otool -arch arm64 -L "$file" | awk '/^\t/ { print $1 }' | grep -v '^@\|^/usr/lib/\|^/System/' | grep -vxF "${own:-@}" || true)
    [ -z "$outside" ] || fail "${file#"$app/"} needs what a player's Mac does not have: $outside"
done < "$work/programs"

number=$(sed -nE 's/.* and ([0-9]+) commits.*/\1/p' <<< "$source_version")
sed -e "s/@VERSION@/${version#v}/" -e "s/@BUILD@/${version#v}.${number:-0}/" -e "s/@MINIMUM@/$minimum/" \
    "$here/Info.plist" > "$app/Contents/Info.plist"
plutil -lint -s "$app/Contents/Info.plist"

echo "Signing (ad hoc)..."
while IFS= read -r file; do
    [ "$file" = "$app/Contents/MacOS/YharnamTogether" ] || codesign --force --sign - "$file" 2>> "$work/codesign.log" ||
        { cat "$work/codesign.log" >&2; fail "could not sign $file"; }
done < "$work/programs"
codesign --force --sign - "$app" 2>> "$work/codesign.log" || { cat "$work/codesign.log" >&2; fail "could not sign the app"; }
codesign --verify --strict --deep "$app"

# Not wrong for the one who builds, but not to be given away: the name of their account is in it.
named=$(while IFS= read -r file; do
    if LC_ALL=C grep -qF "$HOME/" "$file"; then echo "  ${file#"$app/Contents/"}"; fi
done < "$work/programs")
[ -z "$named" ] || echo "Note: these still name your home folder ($HOME). Before you give the app to others, build them with
-ffile-prefix-map=\$HOME=. or in a folder outside it:
$named"

mkdir -p "$out"
target="$out/Yharnam Together.app"
if [ -e "$target" ]; then
    # Only one of ours is replaced.
    [ "$(plutil -extract CFBundleIdentifier raw "$target/Contents/Info.plist" 2>/dev/null)" = unofficial.yharnam-together-mac ] ||
        fail "$target is something else: not replaced"
    rm -rf "$target"
fi
mv "$app" "$target"
echo "$target ($(du -sh "$target" | cut -f1 | tr -d ' '), ${version#v}, macOS $minimum or later)"
