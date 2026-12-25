# Hosting co-op from a Mac

The co-op server (`server/`, shadNet) runs on a Mac as it does on the host's Windows PC. Friends on
Windows join with their unmodified Yharnam Together of the same release.

    mac/host/build.sh                    # builds the server (Homebrew: cmake ninja qtbase qthttpserver)
    mac/host/bbhost.py start --server ~/Library/Caches/bbsc-mac/server-build/shadnet
    mac/host/bbhost.py stop

`start` prints the address to give friends. In their launcher they choose **Local**, type it as
**Host's IP address** and press PLAY. They make no account: each PC has a random id, and the server
makes its account at the first sign-in.

| Command | |
| --- | --- |
| `start [--keep-awake]` | starts the server; says which program has a port that is taken |
| `stop` | stops the server that `start` started, and only that one |
| `status`, `check` | whether every port answers, here or at each of this Mac's addresses |
| `addresses` | what friends type |
| `firewall` | what macOS's firewall does with the server; it changes nothing |
| `account` | this Mac's player id, made once |
| `client-config --game G --user U` | the settings file of bloodborne-mac's `scripts/coop_env.py` |

All take `--json`. Data is in `~/Library/Application Support/YharnamTogetherMac`, for this user only:
`server/` (accounts, worlds, the server's key, `log/shadnet.log`), `player/` and `client.json`.

Friends reach UDP 31314 and TCP 31315 and 20443. TCP 31313 answers this Mac alone. Elsewhere than on
one network, use a VPN that every player has (Tailscale, ZeroTier), or forward those three ports in
the router: unlike the Windows launcher, nothing here asks the router by UPnP.

An app that starts the server needs `NSLocalNetworkUsageDescription`: macOS holds back the server's
UDP answers to the local network until the player allows that app (Apple TN3179). From Terminal it
needs nothing.

`bundle.py OUT` makes a folder with the server that needs no Homebrew.

## Checks

    mac/host/build.sh --tests && ctest --test-dir ~/Library/Caches/bbsc-mac/server-build -j4
    python3 mac/host/test_bbhost.py
    python3 mac/host/e2e.py              # two simulated games on 127.0.0.1, about 10 seconds
