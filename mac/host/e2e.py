#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 shadNet Project
# SPDX-License-Identifier: GPL-2.0-or-later
"""The co-op server end to end on this Mac alone, without Bloodborne: under half a minute.

    e2e.py [--server SHADNET] [--check COOP_CHECK] [--account-tool SHADNET_SAMPLE] [--keep]

Starts a server of its own on 127.0.0.1, on free ports and in a temporary folder (never the
player's server or data), with bbhost.py's own code. Two simulated games (coop_check.cpp, the
game's link code) then sign in, see each other, make a team, ready up, start the hunt, share a
kill and exchange game packets. Others are refused or warned as the release's build check has it.
"""
import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import bbhost

BUILD = Path.home() / 'Library' / 'Caches' / 'bbsc-mac' / 'server-build'
HERE = Path(__file__).resolve().parent
LOCAL = '127.0.0.1'


def program(given, name):
    """A program of the bundle (beside this folder) or of the build."""
    for path in ([Path(given)] if given else [HERE.parent / 'server' / name, BUILD / name]):
        if path.is_file():
            return path.resolve()
    sys.exit(f'No {name}: build it with mac/host/build.sh')


def free_ports():
    """Four free ports: held together, so that they differ."""
    held, ports = [], {}
    for name in bbhost.PORTS:
        each = socket.socket(socket.AF_INET, socket.SOCK_DGRAM if name == 'link' else socket.SOCK_STREAM)
        each.bind((LOCAL, 0))
        held.append(each)
        ports[name] = each.getsockname()[1]
    for each in held:
        each.close()
    return ports


class Game:
    """One coop-check, its events read as they come."""

    def __init__(self, check, port, player, *args, mode='link', build=(), seconds=25):
        fields = [part for field in build for part in ('--field', field)]
        self.events, self.changed = [], threading.Condition()
        self.process = subprocess.Popen(
            [str(check), '--server', LOCAL, '--port', str(port), '--mode', mode, '--id', player['account'],
             '--secret-file', player['password_file'], '--seconds', str(seconds), *fields, *args],
            stdout=subprocess.PIPE, text=True)
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self):
        for line in self.process.stdout:
            with self.changed:
                self.events.append(json.loads(line))
                self.changed.notify_all()

    def event(self, name):
        return next((each for each in self.events if each['event'] == name), None)

    def wait_for(self, name, seconds=15):
        with self.changed:
            self.changed.wait_for(lambda: self.event(name), timeout=seconds)
            return self.event(name)

    def end(self):
        """The exit code, once every line is read."""
        code = self.process.wait(timeout=60)
        self.reader.join(timeout=5)
        return code


class Report:
    def __init__(self):
        self.failed = 0

    def __call__(self, good, text, detail=''):
        self.failed += not good
        print(f'{"PASS" if good else "FAIL"}  {text}' + (f'\n        {detail}' if detail else ''), flush=True)
        return good


def quoted(event, field='text'):
    return ' / '.join(event[field].splitlines()) if event and event.get(field) else ''


def play(check, ports, release, folder, report):
    link = ports['link']

    def player(name):
        # As every PC makes its own: a random id and secret, known to no server yet.
        return bbhost.Player(folder / name, machine=name).account()

    same = ('revision=mac-build', 'fps=60')
    leader, member = player('leader'), player('member')
    host = Game(check, link, leader, '--version', release, '--teammate', member['account'], mode='leader', build=same)
    linked = host.wait_for('linked')
    report(bool(linked), 'a new player signs in over UDP; the server makes the account')
    report(bool(host.wait_for('shadnet_answers')), "shadNet's TCP answers through the link")
    key = linked['server_key'] if linked else ''

    def link_only(name, *args, build=same, version=release, who=None, seconds=6):
        game = Game(check, link, who or player(name), '--version', version, *args, build=build, seconds=seconds)
        return game, game.end()

    # The build check, against the server and the leader's game (linked now).
    game, code = link_only('old-release', version='1.4.0')
    report(code == 1 and bool(game.event('refused')), 'a game of release 1.4.0 is refused',
           quoted(game.event('refused')))
    game, code = link_only('old-protocol', build=(*same, 'protocol=8'))
    report(code == 1 and bool(game.event('refused')), 'a game of co-op protocol 8 is refused',
           quoted(game.event('refused')))
    game, code = link_only('other-platform', build=(*same, 'platform=windows-x64'))
    report(code == 0 and not quoted(game.event('linked'), 'warning'),
           'a game that differs only in "platform" is accepted (v1.5.0 does not know that field: no warning)')
    # The account and the server's key.
    stranger = dict(player('stranger'), account=leader['account'])
    game, code = link_only('', who=stranger)
    report(code == 1 and bool(game.event('refused')), "another player's id with another secret is refused",
           quoted(game.event('refused')))
    game, code = link_only('pinned', '--server-key', key)
    report(code == 0, "a game that knows the server's key links")
    game, code = link_only('other-key', '--server-key', '11' * 32, seconds=3)
    report(code == 1 and bool(game.event('other_key')) and not game.event('linked'),
           "a game that expects another server's key does not")

    # The member has another revision: a Windows build of the same release beside the Mac's.
    guest = Game(check, link, member, '--version', release, '--teammate', leader['account'], mode='member',
                 build=('revision=windows-build', 'fps=60'))
    joined = guest.wait_for('linked')
    report('build' in quoted(joined, 'warning'), 'a game of another revision is accepted with a warning',
           quoted(joined, 'warning'))
    codes = host.end(), guest.end()
    for name, text in (('sees_teammate', 'both see each other in the lobby'), ('team_made', 'one makes a team'),
                       ('team_joined', 'the other joins it by the invite'), ('both_ready', 'both are ready'),
                       ('hunt_started', 'the leader starts: both get the hunt'),
                       ('in_world', "both are in the team's world"),
                       ('kill_shared', "the leader's kill reaches both"),
                       ('played', 'game packets reach both through the server')):
        games = {'team_made': (host,), 'team_joined': (guest,)}.get(name, (host, guest))
        found = [game.event(name) for game in games]
        detail = ''
        if name == 'played' and all(found):
            detail = ', '.join(f'{each["packets_received"]} received, {each["packets_lost"]} lost' for each in found)
        report(all(found), text, detail)
    for game in (host, guest):
        for each in game.events:
            if each['event'] in ('timed_out', 'refused', 'world_refused', 'lobby_notice'):
                print(f'        {each}')
    report(codes == (0, 0), 'both games end well')
    return leader


def account_tool(tool, port, player, report):
    """The account that the first hello made, signed in to with shadNet's own tool."""
    secret = Path(player['password_file']).read_text(encoding='utf-8')
    run = subprocess.run([str(tool), LOCAL, str(port), 'login', player['account'], '-'], input=secret,
                         capture_output=True, text=True, timeout=30)
    said = run.stdout + run.stderr
    good = run.returncode == 0 and '[login] OK' in said
    report(good and secret.strip() not in said, "shadNet's account tool signs in to that account",
           '' if good else said.replace(secret.strip(), '***')[-300:])


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--server')
    parser.add_argument('--check')
    parser.add_argument('--account-tool')
    parser.add_argument('--keep', action='store_true', help='keep the temporary folder (the log)')
    args = parser.parse_args()
    server_program, check = program(args.server, 'shadnet'), program(args.check, 'coop-check')
    tool = program(args.account_tool, 'shadnet-sample')
    release = bbhost.server_release(server_program)
    began, report = time.monotonic(), Report()
    folder = Path(tempfile.mkdtemp(prefix='bbhost-e2e-'))
    ports, server = free_ports(), bbhost.Server(folder / 'server')
    try:
        server.start(server_program, LOCAL, ports)
        report(bool(release), f'the server of release {release} starts on {LOCAL} and answers on every port')
        leader = play(check, ports, release, folder, report)
        account_tool(tool, ports['tcp'], leader, report)
        report(server.stop() == 2 and not server.ours()[1], 'the server and its watchdog stop')
        log = server.log.read_text(encoding='utf-8', errors='replace')
        secrets = [path.read_text(encoding='utf-8').strip() for path in folder.glob('*/password*')]
        report(len(secrets) > 3 and not any(secret in log for secret in secrets), "no secret is in the server's log")
        report('the worlds are on disk' in log, 'it wrote the worlds before it ended')
        loose = [str(path.relative_to(folder)) for path in folder.rglob('*') if os.lstat(path).st_mode & 0o077]
        report(not loose, 'only this user can read its files', ', '.join(loose))
    except bbhost.Problem as problem:
        report(False, str(problem))
    finally:
        server.stop()
        if args.keep or report.failed:
            print(f'Kept: {folder}')
        else:
            shutil.rmtree(folder)
    print(f'{"FAILED: " + str(report.failed) if report.failed else "all passed"} in {time.monotonic() - began:.0f} s')
    return 1 if report.failed else 0


if __name__ == '__main__':
    sys.exit(main())
