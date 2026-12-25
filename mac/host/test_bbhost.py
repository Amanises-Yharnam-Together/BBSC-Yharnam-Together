#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 shadNet Project
# SPDX-License-Identifier: GPL-2.0-or-later
"""bbhost.py without a server: python3 test_bbhost.py (e2e.py has the server's own check)."""
import contextlib
import io
import json
import os
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import bbhost

IFCONFIG = """lo0: flags=8049<UP,LOOPBACK,RUNNING,MULTICAST> mtu 16384
\tinet 127.0.0.1 netmask 0xff000000
en0: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500
\tinet6 fe80::1%en0 prefixlen 64 secured scopeid 0xb
\tinet 192.168.1.20 netmask 0xffffff00 broadcast 192.168.1.255
en5: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500
\tinet 169.254.10.2 netmask 0xffff0000 broadcast 169.254.255.255
bridge100: flags=8a63<UP,BROADCAST,SMART,RUNNING,ALLMULTI,SIMPLEX,MULTICAST> mtu 1500
\tinet 192.168.64.1 netmask 0xffffff00 broadcast 192.168.64.255
utun4: flags=8051<UP,POINTOPOINT,RUNNING,MULTICAST> mtu 1280
\tinet 100.101.102.103 --> 100.101.102.103 netmask 0xffffffff
utun5: flags=8051<UP,POINTOPOINT,RUNNING,MULTICAST> mtu 1280
\tinet 10.8.0.2 --> 10.8.0.1 netmask 0xffffffff
feth4823: flags=8943<UP,BROADCAST,RUNNING,PROMISC,SIMPLEX,MULTICAST> mtu 2800
\tinet 172.24.1.5 netmask 0xffff0000 broadcast 172.24.255.255
"""


def mode(path):
    return stat.S_IMODE(os.stat(path).st_mode)


class Folder(unittest.TestCase):
    def setUp(self):
        held = tempfile.TemporaryDirectory()
        self.addCleanup(held.cleanup)
        self.folder = Path(held.name).resolve()


class Addresses(unittest.TestCase):
    def test_the_ones_friends_can_use_vpns_first(self):
        found = [(each['address'], each['kind']) for each in bbhost.own_addresses(IFCONFIG)]
        self.assertEqual(found, [('100.101.102.103', 'Tailscale'), ('172.24.1.5', 'ZeroTier'), ('10.8.0.2', 'VPN'),
                                 ('192.168.1.20', 'local network')])

    def test_the_text_says_what_to_type(self):
        text = bbhost.friends_text(bbhost.own_addresses(IFCONFIG), '1.5.0')
        self.assertIn('100.101.102.103', text)
        self.assertNotIn('need one VPN', text)
        alone = bbhost.friends_text([{'address': '192.168.1.20', 'kind': 'local network'}], '1.5.0')
        self.assertIn('need one VPN', alone)
        self.assertIn('no friend can join', bbhost.friends_text([], '1.5.0', '127.0.0.1'))


class Config(unittest.TestCase):
    def test_values_are_set_and_the_hosts_lines_stay(self):
        text = bbhost.set_config('# mine\r\n[General]\r\nHost=127.0.0.1\r\nAdminsList=me\r\n',
                                 {'Host': '0.0.0.0', 'BackendPort': 20443})
        self.assertEqual(text, '# mine\n[General]\nBackendPort=20443\nHost=0.0.0.0\nAdminsList=me\n')
        self.assertEqual(bbhost.set_config(text, {'Host': '0.0.0.0', 'BackendPort': 20443}), text)


class Players(Folder):
    def player(self, machine='this mac'):
        return bbhost.Player(self.folder / 'player', machine=machine)

    def test_an_id_is_made_once_as_on_windows(self):
        first = self.player().account()
        self.assertRegex(first['account'], r'^p[0-9a-f]{14}$')
        secret = Path(first['password_file'])
        self.assertRegex(secret.read_text(), r'^[0-9a-f]{32}\n$')
        self.assertEqual((mode(secret), mode(secret.parent), mode(secret.parent / 'player.json')),
                         (0o600, 0o700, 0o600))
        self.assertNotIn(secret.read_text().strip(), (secret.parent / 'player.json').read_text())
        self.assertEqual(self.player().account(), first)

    def test_another_id_for_one_host_only(self):
        first = self.player().account()
        other = self.player().new_account('Host.example')
        self.assertNotEqual(other['account'], first['account'])
        self.assertEqual(self.player().account('host.example'), other)
        self.assertEqual(self.player().account(), first)
        self.assertEqual(self.player().account('another.example'), first)

    def test_a_folder_copied_to_another_mac_gets_its_own_id(self):
        first = self.player().account()
        self.player().keep_server_key('host', 'ab' * 32)
        copied = self.player('another mac')
        self.assertNotEqual(copied.account()['account'], first['account'])
        self.assertEqual(copied.server_key('host'), 'ab' * 32)

    def test_an_id_from_windows(self):
        account = self.player().use_account('p0123456789abcd', 'secret_1')
        self.assertEqual(account['account'], 'p0123456789abcd')
        self.assertEqual(self.player().account(), account)
        for bad in (('ab', 'x'), ('good_name', ''), ('good_name', 'a b'), ('name with space', 'x')):
            with self.assertRaises(bbhost.Problem):
                self.player().use_account(*bad)

    def test_a_servers_own_id_comes_and_goes(self):
        first = self.player().account()
        made = self.player().use_account('u0123456789abcd', 'server_secret', 'https://Play.example')
        self.assertEqual(self.player().server_accounts(),
                         {'https://play.example': ('u0123456789abcd', 'server_secret')})
        self.assertEqual(self.player().account(), first)
        self.player().forget_account('https://play.example')
        self.assertEqual(self.player().server_accounts(), {})
        self.assertFalse(Path(made['password_file']).exists())
        self.assertEqual(self.player().account('https://play.example'), first)

    def test_the_games_settings(self):
        game = self.folder / 'game'
        game.mkdir()
        out = self.folder / 'client.json'
        with self.assertRaises(bbhost.Problem):
            bbhost.client_config(self.player(), game, self.folder / 'user', '192.168.1.9', out, probe=False)
        (game / 'eboot.bin').write_bytes(b'')
        settings = bbhost.client_config(self.player(), game, self.folder / 'user', '192.168.1.9', out, probe=False)
        self.assertEqual(json.loads(out.read_text()), settings)
        self.assertEqual(mode(out), 0o600)
        secret = Path(settings['password_file']).read_text().strip()
        self.assertNotIn(secret, out.read_text())
        self.assertEqual((settings['host'], settings['link_key'], 'local_test' in settings),
                         ('192.168.1.9', '', False))
        local = bbhost.client_config(self.player(), game, self.folder / 'user', '127.0.0.1', out, probe=False)
        self.assertEqual(local['local_test'], '1')

    def test_another_server_key_is_refused(self):
        game = self.folder / 'game'
        game.mkdir()
        (game / 'eboot.bin').write_bytes(b'')

        def config():
            return bbhost.client_config(self.player(), game, self.folder / 'user', '192.168.1.9',
                                        self.folder / 'client.json')
        with mock.patch.object(bbhost, 'link_key', return_value='ab' * 32):
            self.assertEqual(config()['link_key'], 'ab' * 32)
            self.assertEqual(config()['link_key'], 'ab' * 32)
        with mock.patch.object(bbhost, 'link_key', return_value='cd' * 32), \
                self.assertRaisesRegex(bbhost.Problem, 'another key'):
            config()
        self.player().forget_server_key('192.168.1.9')
        with mock.patch.object(bbhost, 'link_key', return_value='cd' * 32):
            self.assertEqual(config()['link_key'], 'cd' * 32)


class Ports(unittest.TestCase):
    def test_a_taken_port_and_who_has_it(self):
        for name, kind in (('webapi', socket.SOCK_STREAM), ('link', socket.SOCK_DGRAM)):
            with socket.socket(socket.AF_INET, kind) as held:
                held.bind(('127.0.0.1', 0))
                if kind == socket.SOCK_STREAM:
                    held.listen(1)
                port = held.getsockname()[1]
                self.assertTrue(bbhost.port_taken(name, port, '127.0.0.1'))
                self.assertIn(str(os.getpid()), bbhost.port_holder(name, port))
            self.assertFalse(bbhost.port_taken(name, port, '127.0.0.1'))

    def test_an_address_of_another_computer(self):
        with self.assertRaisesRegex(bbhost.Problem, 'not an address of this Mac'):
            bbhost.port_taken('webapi', 1024, '192.0.2.1')


class Firewall(unittest.TestCase):
    def state(self, **answers):
        def run(command, **_kw):
            return mock.Mock(stdout=answers.get(command[1].strip('-'), ''))
        with mock.patch.object(bbhost.subprocess, 'run', run):
            return bbhost.firewall_state('/x/shadnet')

    def test_states(self):
        self.assertIs(self.state(getglobalstate='Firewall is disabled. (State = 0)')['on'], False)
        on = 'Firewall is enabled. (State = 1)'
        self.assertEqual(self.state(getglobalstate=on, getappblocked='The file path you specified is not part of the '
                                    'firewall.')['server'], 'not asked yet')
        self.assertEqual(self.state(getglobalstate=on, getappblocked='Incoming connection to the application is '
                                    'permitted.')['server'], 'allowed')
        self.assertEqual(self.state(getglobalstate=on, getappblocked='Incoming connection to the application is '
                                    'blocked.')['server'], 'blocked')
        self.assertTrue(self.state(getglobalstate='Firewall is enabled. (State = 2)')['blocks_all'])
        self.assertIsNone(self.state()['on'])


class Processes(Folder):
    """Only what `start` started is ever stopped."""

    def other_program(self):
        other = subprocess.Popen(['/bin/sleep', '60'], start_new_session=True)
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        return other

    def test_a_number_that_is_another_programs_now(self):
        other = self.other_program()
        started = bbhost.processes()[other.pid][2]
        server = bbhost.Server(self.folder)
        for note in ({'pid': other.pid, 'started': started, 'program': '/x/shadnet'},
                     {'pid': other.pid, 'started': 'Thu Jan  1 00:00:00 1970', 'program': '/bin/sleep'},
                     {'pid': 'x', 'program': '/bin/sleep'}, {}):
            bbhost.write_json(server.note, note)
            self.assertEqual(server.ours()[1], [], note)
            self.assertEqual(server.stop(), 0)
        self.assertIsNone(other.poll())

    def test_ours_is_stopped(self):
        ours = subprocess.Popen(['/bin/sleep', '60'], start_new_session=True)
        server = bbhost.Server(self.folder)
        bbhost.write_json(server.note, {'pid': ours.pid, 'started': bbhost.processes()[ours.pid][2],
                                        'program': '/bin/sleep'})
        self.assertEqual(server.stop(), 1)
        self.assertEqual(ours.wait(timeout=5), -signal.SIGTERM)

    def test_a_start_that_fails_leaves_nothing_running(self):
        program = self.folder / 'shadnet'
        program.write_text('#!/bin/sh\nexec /bin/sleep 60\n')
        program.chmod(0o700)
        begun, real = [], subprocess.Popen

        def popen(*args, **kw):
            begun.append(real(*args, **kw))
            return begun[-1]
        with mock.patch.object(bbhost, 'processes', side_effect=[{}, PermissionError(1, 'ps')]), \
                mock.patch.object(bbhost, 'port_taken', return_value=False), \
                mock.patch.object(bbhost.subprocess, 'Popen', popen), self.assertRaises(PermissionError):
            bbhost.write_json(self.folder / 'server.json', {'pid': 1, 'program': '/x'})
            bbhost.Server(self.folder).start(program, '127.0.0.1')
        self.assertEqual([each.returncode for each in begun], [-signal.SIGKILL])

    def test_one_start_or_stop_at_a_time(self):
        server = bbhost.Server(self.folder)
        with server.alone(), self.assertRaisesRegex(bbhost.Problem, 'under way'):
            server.stop()

    def test_status_without_a_server(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = bbhost.main(['status', '--json', '--data', str(self.folder)])
        self.assertEqual((code, json.loads(out.getvalue())['running']), (1, False))


if __name__ == '__main__':
    sys.dont_write_bytecode = True
    unittest.main()
