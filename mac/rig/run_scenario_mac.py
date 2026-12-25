#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 shadPS4 Emulator Project
# SPDX-License-Identifier: GPL-2.0-or-later
"""tools/rig/run_scenario.py (BBSC's unattended co-op tests) with the macOS runtime.

The scenarios, suites, scripts, log checks and verdicts are the rig's own, unchanged. Only what is
Windows' own is replaced here: where the build and the game are, and how games and servers are
started, listed and stopped. This stops nothing it did not start: a server port or a game of
someone else's makes the run refuse instead.

  run_scenario_mac.py --mac-setup <savedata folder>   once: servers, role folders (saves copied)
  run_scenario_mac.py --engine port --ping 0 team-join   any of the rig's own command lines
  run_scenario_mac.py --mac-grab host lamp   a picture of a running game's screen

BB_MAC_RUNTIME   the runtime's folder (run.sh, out/bb-probe, out/gpu/libbbcoop.dylib)
BB_MAC_SHADNET   the server program (shadnet)
BB_MAC_GAME      the game's folder (eboot.bin at 1.09); only read
BB_ROOT          where the rig lives (default ~/Library/Caches/bbsc-mac/rig-root)
"""
import argparse
import atexit
import os
import pathlib
import re
import shutil
import signal
import subprocess
import sys
import time

if sys.version_info < (3, 12):  # the rig's own; macOS' /usr/bin/python3 is 3.9
    sys.exit(f"The rig needs Python 3.12 or newer (this is {sys.version.split()[0]}).")

REPO = pathlib.Path(__file__).resolve().parents[2]
CACHE = pathlib.Path.home() / "Library" / "Caches" / "bbsc-mac"
os.environ.setdefault("BB_ROOT", str(CACHE / "rig-root"))
sys.path[:0] = [str(REPO / "tools" / "rig"), str(REPO / "tools" / "re")]

import engines  # noqa: E402
import run_scenario as rig  # noqa: E402

BASH = next((path for path in ("/opt/homebrew/bin/bash", "/usr/local/bin/bash")
             if os.path.exists(path)), "bash")
SHADNET = pathlib.Path(os.environ.get("BB_MAC_SHADNET", CACHE / "coop" / "server" / "shadnet"))


class MacPort(engines.Port):
    """bloodborne-mac's runtime with libbbcoop, started through its run.sh."""

    # Measured: 3.4 GB resident for one game in the Cathedral Ward at 1080p, and some headroom (in
    # the runtime's low-memory mode: without it Metal pins 8 GB more for each game).
    commit_gb = 4.5

    def __init__(self, root: pathlib.Path = engines.BB_ROOT):
        super().__init__(root)
        self.home = pathlib.Path(os.environ.get("BB_MAC_RUNTIME", CACHE / "coop" / "runtime"))
        self.exe = self.home / "out" / "bb-probe"
        self.game_dir = pathlib.Path(os.environ.get("BB_MAC_GAME", self.rig / "game"))
        self.mods = pathlib.Path(os.environ.get("BB_RIG_MODS", self.rig / "mods"))
        self.backend_port = engines.BACKEND_PORT

    def command(self, role: str) -> list[str]:
        return [BASH, str(self.home / "run.sh")]

    def environment(self, role: str) -> dict[str, str]:
        env = super().environment(role)
        del env["BB_PROBE"]  # run.sh's own out/bb-probe
        folder = self.role_dir(role)
        env.update({
            "BB_COOP": "1",
            # run.sh names the game's own server itself (scripts/coop_env.py), on this port.
            "BB_COOP_BACKEND_PORT": str(self.backend_port),
            "BB_GPU_USER_DIR": str(self.user_dir(role)),
            "BB_CONFIG": str(folder / "bbport.ini"),
            "BB_TEST_TITLE": role,
            # Nothing on the player's screen or speakers, and no pad of theirs.
            "BB_BENCH_BACKGROUND": "1", "SDL_MAC_BACKGROUND_APP": "1", "BB_HIDDEN_WINDOW": "1",
            "BB_AUDIO": "none", "BB_PAD_FILE": str(folder / "pad"),
            # Two or three games on one Mac: 0 for the runtime's default.
            "BB_LOW_MEMORY": os.environ.get("BB_LOW_MEMORY", "1"),
            "BB_SCREEN_DUMP_TRIGGER": str(folder / "screen.trigger"),
            "BB_DUMP_DIR": str(folder / "grab"),
        })
        return env

    def missing(self) -> str | None:
        for path, what in ((self.exe, "runtime build"), (self.home / "run.sh", "runtime"),
                           (self.home / "out" / "gpu" / "libbbcoop.dylib", "co-op module"),
                           (self.game_dir / "eboot.bin", "game")):
            if not path.is_file():
                return f"no {what} at {path}"
        return None

    def prepare(self, role: str, backend_port: int = engines.BACKEND_PORT,
                ini: dict[str, str] | None = None):
        super().prepare(role, backend_port, ini)
        folder = self.role_dir(role)
        (folder / "grab").mkdir(exist_ok=True)
        (folder / "pad").write_text("", encoding="utf-8")
        self.backend_port = backend_port


engines.ENGINES["port"] = MacPort()
SERVERS: list[subprocess.Popen] = []


def signal_group(process: subprocess.Popen, number: int):
    """A process started here with everything it started (each is its own group's leader)."""
    try:
        os.killpg(process.pid, number)
    except (ProcessLookupError, PermissionError):
        pass


def group_alive(process: subprocess.Popen) -> bool:
    process.poll()  # reaps the leader: a zombie would keep its group
    try:
        os.killpg(process.pid, 0)
    except (ProcessLookupError, PermissionError):
        return False
    return True


def stop_all(processes: list[subprocess.Popen], grace: float):
    running = [process for process in processes if group_alive(process)]
    for process in running:
        signal_group(process, signal.SIGTERM)
    deadline = time.time() + grace
    while time.time() < deadline and any(map(group_alive, running)):
        time.sleep(0.25)
    for process in running:
        if group_alive(process):
            signal_group(process, signal.SIGKILL)
    deadline = time.time() + 10
    while time.time() < deadline and any(map(group_alive, running)):
        time.sleep(0.25)


def own_groups() -> set[int]:
    return {game.pid for game in rig.LAUNCHED if group_alive(game)}


def games() -> tuple[list[int], list[int]]:
    """This run's games, and every other one on this Mac (someone playing)."""
    listing = subprocess.run(["ps", "-axo", "pid=,pgid=,comm="], capture_output=True,
                             text=True).stdout
    mine, others = [], []
    groups = own_groups()
    for line in listing.splitlines():
        pid, group, command = line.split(None, 2)
        if os.path.basename(command.strip()) == "bb-probe":
            (mine if int(group) in groups else others).append(int(pid))
    return mine, others


def stop_games():
    stop_all(rig.LAUNCHED, 10)
    rig.LAUNCHED.clear()


def stop_game(game: subprocess.Popen):
    """One game, at once, as a crash would."""
    signal_group(game, signal.SIGKILL)
    try:
        game.wait(timeout=20)
    except subprocess.TimeoutExpired:
        pass


def start_server(command: list[str], cwd: pathlib.Path, log: pathlib.Path | None):
    if command[0].endswith("shadnet.exe"):
        command = [str(cwd / "shadnet"), *command[1:]]
    env = dict(os.environ, SHADNET_BLOODBORNE_RE_TRACE="1", QT_FORCE_STDERR_LOGGING="1")
    if log is not None:
        log.parent.mkdir(parents=True, exist_ok=True)
    with open(log or os.devnull, "wb") as output:
        SERVERS.append(subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                        stdout=output, stderr=subprocess.STDOUT,
                                        start_new_session=True))


def stop_servers():
    stop_all(SERVERS, 5)
    SERVERS.clear()
    if held := rig.held_server_ports():
        print(f"  server ports held by something this run did not start: {held}")


def held_server_ports(netstat: str | None = None, open_ports: set[int] | None = None) -> str:
    if open_ports is None:
        open_ports = {port for port in (rig.SHADNET_PORT, rig.BACKEND_PORT) if rig.port_open(port)}
    return ", ".join(map(str, sorted(open_ports)))


def free_memory_gb() -> float:
    """What a new game can have without swapping: free, inactive, speculative and purgeable."""
    text = subprocess.run(["vm_stat"], capture_output=True, text=True).stdout
    page = int(re.search(r"page size of (\d+)", text).group(1))
    pages = {name: int(count) for name, count in re.findall(r"^(.+?):\s+(\d+)\.", text, re.M)}
    return page * sum(pages.get(f"Pages {name}", 0) for name in
                      ("free", "inactive", "speculative", "purgeable")) / 2**30


def add_guest(name: str):
    """One more role, from the guest's start. Its account is made at its first sign-in (link_server)."""
    source, target = rig.ENGINE.role_dir("guest"), rig.ENGINE.role_dir(name)
    if target.exists():
        print(f"{target} exists already")
        return
    shutil.copytree(source / "baseline", target / "baseline")
    rig.user_dir(name).mkdir(parents=True)
    shutil.copytree(target / "baseline" / "savedata", rig.ENGINE.saves(name))
    print(f"made {target}")


rig.games = games
rig.stoppable_games = lambda: games()[0]
rig.stop_games = rig.stop_lane_games = stop_games
rig.stop_game = stop_game
rig.stop_lane_strays = lambda roles: None  # a game's whole group is stopped above
rig.block_occupied_lanes = lambda: None
rig.start_server = start_server
rig.stop_servers = stop_servers
rig.held_server_ports = held_server_ports
rig.install_shadnet = lambda build, server=None: False  # --mac-setup copies it
rig.free_commit_gb = free_memory_gb
rig.background_window_options = lambda: {"start_new_session": True}
rig.add_guest = add_guest


SHADNET_CFG = """[General]
Host=127.0.0.1
UnsecuredPort={port}
MatchingUdpPort={udp}
WebApiPort={web}
StatsEnabled=false
Matching2Enabled=true
BloodborneSeamlessCoop=true
EmailValidated=false
AdminsList=
RegistrationSecretKey=
"""


def setup(savedata: pathlib.Path):
    """The rig's folders: rig-setup.ps1's and --setup's work. `savedata` is only read."""
    if not SHADNET.is_file():
        raise SystemExit(f"no server at {SHADNET} (BB_MAC_SHADNET)")
    if not (savedata / "1").is_dir():
        raise SystemExit(f"{savedata} is not a savedata folder (<user id>/<title id>/...)")
    server = rig.RIG / "server"
    # The program with the libraries and plugins beside it, as the server's own bundle has them.
    shutil.copytree(SHADNET.parent, server, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("*.db*", "*.cfg", "bloodborne_worlds", "*.log"))
    for name in ("scoreboards.cfg", "worlds.cfg"):
        shutil.copy2(REPO / "server" / name, server / name)
    if not (server / "shadnet.cfg").exists():
        (server / "shadnet.cfg").write_text(SHADNET_CFG.format(
            port=engines.SHADNET_PORT, udp=engines.SHADNET_PORT + 1, web=engines.WEBAPI_PORT),
            encoding="utf-8")
    port = engines.ENGINES["port"]
    for role in ("host", "guest"):
        if port.role_dir(role).exists():
            print(f"{role}: there already")
            continue
        port.saves(role).parent.mkdir(parents=True)
        shutil.copytree(savedata, port.saves(role))
        rig.save_baseline(role, port)
        print(f"{role}: made, saves copied")
    print(f"rig: {rig.RIG}")


def grab(role: str, name: str) -> int:
    """A picture of a running game's screen, overlays and all."""
    port = engines.ENGINES["port"]
    folder = port.role_dir(role)
    asked = time.time()
    (folder / "screen.trigger").touch()
    while time.time() < asked + 15:
        time.sleep(0.25)
        if raws := [raw for raw in (folder / "grab").glob("*.raw") if raw.stat().st_mtime >= asked]:
            time.sleep(0.4)  # the rest of the frame
            made = subprocess.run([sys.executable, str(port.home / "tools" / "raw2png.py"),
                                   str(raws[0])], capture_output=True, text=True, check=True)
            picture = folder / "grab" / f"{name}.png"
            shutil.move(made.stdout.strip().splitlines()[-1], picture)
            raws[0].unlink()
            print(picture)
            return 0
    print("no frame")
    return 1


def stop_everything():
    stop_games()
    stop_all(SERVERS, 5)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--mac-setup", type=pathlib.Path, metavar="SAVEDATA")
    parser.add_argument("--mac-grab", nargs=2, metavar=("ROLE", "NAME"))
    args, rest = parser.parse_known_args(argv)
    if args.mac_setup:
        setup(args.mac_setup)
        return 0
    if args.mac_grab:
        return grab(*args.mac_grab)
    atexit.register(stop_everything)
    for number in (signal.SIGTERM, signal.SIGHUP):  # a stopped run leaves nothing behind
        signal.signal(number, lambda *_: sys.exit(1))
    if "--engine" not in rest:
        rest = ["--engine", "port", *rest]
    return rig.main(rest)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
