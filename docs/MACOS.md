# Seamless co-op on a Mac

The co-op runs on Apple Silicon Macs, on [bloodborne-mac](https://github.com/bloodborne-native/bloodborne-mac)'s
runtime: a native port that translates the game's x86-64 code and draws with Metal. As on Windows, the
co-op is this repository's: `emulator/src/core/bloodborne_*`, `server/coop` and `bbport/gpu/bbcoop` are
compiled in, not copied. Everything that is only for the Mac is in `mac/`.

| Folder | What |
|---|---|
| `mac/CMakeLists.txt`, `mac/bbcoop`, `mac/bbnet` | `libbbcoop.dylib`: the co-op and the network libraries as one module that the runtime loads |
| `mac/host` | the server on a Mac: build, start and stop it, a folder that needs no Homebrew ([README](../mac/host/README.md)) |
| `mac/app` | `Yharnam Together.app`: the launcher ([README](../mac/app/README.md)) |
| `mac/rig` | `tools/rig` on a Mac: the same scenarios, two or three games on one computer |
| `mac/tests` | the co-op's unit tests, and tests of the hooks, memory and sockets on macOS |

## How it is wired

- The game's code is x86-64 and the module's is arm64, so neither can call the other directly. The
  game's calls into the module go through the runtime. The module's calls into the game go through
  `GuestFn` and `GuestCast` (`emulator/src/core/guest_call.h`), which on x86-64 are the plain
  function pointer they replace:

  ```cpp
  using SetFlag = GuestFn<void(u64, s32, bool)>; // not void PS4_SYSV_ABI (*)(u64, s32, bool)
  GuestCast<SetFlag>(image_base + PartyGhostSetEventFlagOffset)(0, flag, true);
  ```

  New code that calls the game has to do the same. A plain `reinterpret_cast` compiles, works on
  Windows and crashes on a Mac.
- A return address read from the game's stack goes through `GuestReturnAddress`. It is also the plain
  value on x86-64.
- Hooks: the runtime patches the game's code and calls the module (`mac/bbcoop/guest_hooks.cpp`). The
  sites are those of `bbport/patches/coop-sites.json`.
- The runtime has the co-op's screens and its loader. It keeps no code that knows the game's insides:
  that is all in the module.

## Build

Needed: an Apple Silicon Mac, Xcode's Command Line Tools, Homebrew's `cmake ninja qtbase qthttpserver`,
and a checkout of the runtime with the co-op's side of it: branch `coop-mac` of
[sh1ftmaker/bloodborne-runtime](https://github.com/sh1ftmaker/bloodborne-runtime/tree/coop-mac), a fork of
[bloodborne-native/bloodborne-runtime](https://github.com/bloodborne-native/bloodborne-runtime). `$RUNTIME` is
that folder.

```sh
git submodule update --init server/externals/protobuf
git clone --recursive --branch coop-mac https://github.com/sh1ftmaker/bloodborne-runtime.git "$RUNTIME"

# 1. The runtime's static libraries, once (its docs/BUILDING.md). DEPS is its deps folder for macos-arm64.
# 2. The module
cmake -S mac -B out/module -G Ninja -DBB_DEPS="$DEPS" -DBB_RUNTIME="$RUNTIME" -DBB_PRODUCTION=ON
cmake --build out/module
# 3. The runtime, with the module in it
cmake --preset macos-arm64 -S "$RUNTIME" -B out/runtime -DBB_DEPS="$DEPS" \
    -DBB_COOP_LIBRARY="$PWD/out/module/libbbcoop.dylib"
cmake --build out/runtime
cmake --install out/runtime --prefix out/stage
# 4. The server
mac/host/build.sh out/server
python3 mac/host/bundle.py out/server-bundle --build out/server
# 5. The app
mac/app/build.sh --runtime out/stage --server out/server-bundle --out dist
```

The app is signed ad hoc and not notarized. Nothing of the game is in it: the player chooses their own
copy, version 1.09.

## Tests

```sh
ctest --test-dir out/module           # without BB_PRODUCTION; BLOODBORNE_EBOOT=... adds those that read the game
mac/host/build.sh --tests out/server && ctest --test-dir out/server
python3 mac/host/test_bbhost.py
python3 mac/host/e2e.py               # two simulated games on 127.0.0.1
BB_RUNTIME_SOURCE="$RUNTIME" python3 mac/app/tests/test_coop_app.py
python3 mac/rig/run_scenario_mac.py --engine port team-join
```

## State

- Joining, travelling, bosses, wipes and leaving were played with two and three games on one Mac.
- Not tried yet: a Mac and a Windows PC in one team, two Macs in one team, the public server signed in.
- The runtime's co-op screens are v1.5.0's. What later versions change in `bbport/gpu/shim` has to be
  brought over there; what they change in the co-op itself comes with the module.
