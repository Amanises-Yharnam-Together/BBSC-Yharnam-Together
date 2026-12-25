# Yharnam Together.app

The Mac's launcher for BBSC: one app to double-click, with the game's runtime
([bloodborne-mac](https://github.com/bloodborne-native/bloodborne-mac)), the co-op server
([mac/host](../host/README.md)) and this window. Unofficial: made by neither project.

```sh
cmake --install <the co-op runtime's build> --prefix "$STAGE"   # configured with -DBB_COOP_LIBRARY=.../libbbcoop.dylib
python3 mac/host/bundle.py "$SERVER"
mac/app/build.sh --runtime "$STAGE" --server "$SERVER" --out dist
```

It needs the Command Line Tools only (`swiftc`, `codesign`, `iconutil`) and signs ad hoc: a copy that was
downloaded has to be allowed once in System Settings > Privacy & Security.

| File | What |
|---|---|
| `ui/` | The window (SwiftUI). It decides nothing: every button is a command of `coop_app.py` |
| `coop_app.py` | The commands: a line of JSON in, JSON lines out. macOS' Python 3.9 or the runtime's own |
| `build.sh`, `Info.plist`, `icon.swift`, `CREDITS.txt` | The app |
| `tests/` | `test_coop_app.py`: the commands, with a stubbed game and server addresses on this Mac only. `test_app.py --stage DIR`: builds the app around a stubbed game and plays through its buttons |

The player's files are in `~/Library/Application Support/YharnamTogetherMac`: `user/` (saves, logs),
`player/` (ids; the secrets are files only the player can read), `server/`, `replaced-saves/` (what a
copied save replaced), `app.json` (the launcher's settings), `runtime/` (what the game unpacks,
and `bbport.ini`: the game's picture settings, which the Settings page and the game's F1 menu share. The page
writes it only while no game runs).

A secret or a password goes to `coop_app.py` over its standard input and never into an argument, an
answer, a log or the settings. A new account's recovery code is in `player/recovery-code.txt` until the
player has saved it.

Pictures of every page, without opening a window: `".../MacOS/YharnamTogether" --snapshot DIR`.
