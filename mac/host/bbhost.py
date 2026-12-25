#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 shadNet Project
# SPDX-License-Identifier: GPL-2.0-or-later
"""Hosting co-op from a Mac: what bbport/launcher/bbport_coop.py does on the host's Windows PC.

    bbhost.py start            starts the co-op server for this Mac's friends
    bbhost.py stop             stops the server that `start` started
    bbhost.py status           whether it runs and answers
    bbhost.py addresses        what friends type as Host's IP address
    bbhost.py check            asks every port, at each of this Mac's addresses
    bbhost.py firewall         whether macOS's firewall lets friends in (read only)
    bbhost.py account          this Mac's player id, made once
    bbhost.py client-config    the game's settings file (game, user folder, host, account)

Every command takes --json. The server's data (accounts, worlds, its key, its log) is in --data, by
default ~/Library/Application Support/YharnamTogetherMac/server; this Mac's player id is in
--player, by default .../YharnamTogetherMac/player. Both folders are for this user only.

Nobody registers an account: as in the Windows launcher, each player's PC makes a random id with a
random secret once, and the host's server makes its account at the first sign-in. Secrets are only
ever in files this user alone reads: never on a command line, in a log or in this tool's output.

Nothing here changes the firewall or any other setting of the Mac. Needs Python 3.9, nothing else.
"""
import argparse
import base64
import contextlib
import errno
import fcntl
import hashlib
import http.client
import ipaddress
import json
import os
import re
import secrets
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

SUPPORT = Path.home() / 'Library' / 'Application Support' / 'YharnamTogetherMac'
HERE = Path(__file__).resolve().parent

# A Windows game always calls these (bbport_coop.py): other ports are for tests on one Mac.
PORTS = {'tcp': 31313, 'link': 31314, 'webapi': 31315, 'backend': 20443}
PORT_KEYS = {'tcp': 'UnsecuredPort', 'link': 'MatchingUdpPort', 'webapi': 'WebApiPort', 'backend': 'BackendPort'}
PORT_NAMES = {'tcp': "TCP {} (shadNet's own, this Mac only)", 'link': "UDP {} (the games' link)",
              'webapi': 'TCP {} (summons and reports)', 'backend': "TCP {} (the game's online services)"}
FIREWALL = '/usr/libexec/ApplicationFirewall/socketfilterfw'


class Problem(Exception):
    """Something the player can read and act on."""


# --- files only this user reads -------------------------------------------------------------------

def private_folder(path):
    path = Path(path)
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    path.chmod(0o700)
    return path


def write_private(path, text):
    """`text` in `path`, 0600 from its first byte, whole or not at all."""
    path = Path(path)
    part = path.with_name(f'.{path.name}.{os.getpid()}')
    with contextlib.suppress(FileNotFoundError):
        part.unlink()
    with os.fdopen(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w', encoding='utf-8') as out:
        out.write(text)
    os.replace(part, path)


def read_json(path):
    try:
        found = json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def write_json(path, value):
    write_private(path, json.dumps(value, indent=2) + '\n')


# --- the server's program and release ---------------------------------------------------------------

def find_server(given=None):
    """The server program: --server, BB_COOP_SERVER, or the one beside this folder (bundle.py's)."""
    choices = [given or os.environ.get('BB_COOP_SERVER'), HERE.parent / 'server' / 'shadnet']
    for choice in choices[:1] if choices[0] else choices[1:]:
        path = Path(choice).expanduser().resolve()
        if path.is_file() and os.access(path, os.X_OK):
            return path
    raise Problem('No co-op server program (shadnet) at {}. Build it with mac/host/build.sh, or name it '
                  'with --server.'.format(choices[0] or choices[1]))


def server_release(program):
    """The release the server says (VERSION.txt, where link_server.cpp looks), '' for a dev build."""
    for path in (program.parent.parent / 'VERSION.txt', program.parent / 'VERSION.txt'):
        with contextlib.suppress(OSError):
            first = path.read_text(encoding='utf-8').split('\n', 1)[0]
            found = re.search(r'v(\d+\.\d+\.\d+\S*)', first)
            return found.group(1) if found else ''
    return ''


def seed_file(program, name):
    """One of the server's own files: beside the program, or in this source tree."""
    source = HERE.parent.parent
    for path in (program.parent / name, source / 'tools' / 'release' / 'kit' / 'server' / name,
                 source / 'server' / name):
        if path.is_file():
            return path.read_text(encoding='utf-8')
    raise Problem(f'{name} is missing beside {program}')


def set_config(text, values):
    """shadnet.cfg's text with `values` in its [General] section; every other line stays."""
    lines, left = text.replace('\r\n', '\n').splitlines(), dict(values)
    if '[General]' not in lines:
        lines.insert(0, '[General]')
    for at, line in enumerate(lines):
        key = line.partition('=')[0].strip()
        if '=' in line and key in left:
            lines[at] = f'{key}={left.pop(key)}'
    at = lines.index('[General]') + 1
    lines[at:at] = [f'{key}={value}' for key, value in left.items()]
    return '\n'.join(lines) + '\n'


def prepare_data(data, program, listen, ports):
    """The server's folder: the release's shadnet.cfg the first time (the host's edits stay), with
    this start's address and ports."""
    private_folder(data)
    for name in ('worlds.cfg', 'scoreboards.cfg'):
        if not (data / name).is_file():
            write_private(data / name, seed_file(program, name))
    config = data / 'shadnet.cfg'
    text = config.read_text(encoding='utf-8') if config.is_file() else seed_file(program, 'shadnet.cfg')
    values = {'Host': listen, 'BackendFolder': 'backend'}
    values.update({PORT_KEYS[name]: port for name, port in ports.items()})
    write_private(config, set_config(text, values))
    notice = private_folder(data / 'backend') / 'notice.txt'  # the message of the day: the host's to write
    if not notice.exists():
        write_private(notice, '')
    private_folder(data / 'log')


# --- ports ------------------------------------------------------------------------------------------

def port_holder(name, port):
    """'program (pid)' of what holds a port, '' when this user cannot see it."""
    what = [f'-iUDP:{port}'] if name == 'link' else [f'-iTCP:{port}', '-sTCP:LISTEN']
    try:
        out = subprocess.run(['/usr/sbin/lsof', '-nP', '-Fpc', *what], capture_output=True, text=True,
                             timeout=15).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ''
    pid, held = '', []
    for line in out.splitlines():
        if line.startswith('p'):
            pid = line[1:]
        elif line.startswith('c'):
            held.append(f'{line[1:]} (process {pid})')
    return ', '.join(dict.fromkeys(held))


def port_taken(name, port, listen):
    """Whether another program has the port, at the address the server would use or on this Mac."""
    udp = name == 'link'
    addresses = ['127.0.0.1'] if name == 'tcp' else list(dict.fromkeys([listen, '127.0.0.1']))
    for address in addresses:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM if udp else socket.SOCK_STREAM) as probe:
            if not udp:  # as Qt binds: a connection just closed there does not count
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                probe.bind((address, port))
            except OSError as error:
                if error.errno == errno.EADDRNOTAVAIL:
                    raise Problem(f'{address} is not an address of this Mac: use 0.0.0.0 or one that '
                                  '`bbhost.py addresses` lists.') from None
                return True
    return not udp and tcp_answers('127.0.0.1', port)


def tcp_answers(address, port, timeout=1.0):
    try:
        with socket.create_connection((address, port), timeout=timeout):
            return True
    except OSError:
        return False


def link_key(address, port=PORTS['link'], timeout=3.0):
    """The co-op server's public key (64 hex digits) as it answers a game's first hello on its UDP
    port (server/coop/link_auth.h: a cookie, nothing kept on the server); '' for no answer."""
    head = b'\xff\xff\xff\xffSHLK'
    hello = head + bytes([1, 4]) + bytes(16 + 32 + 16)  # kind Hello, link version 4, no cookie yet
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as link:
        end = time.monotonic() + timeout
        try:
            link.connect((address, port))
            while time.monotonic() < end:
                link.settimeout(0.5)
                try:
                    link.send(hello)
                    answer = link.recv(2048)
                except (socket.timeout, ConnectionRefusedError):
                    time.sleep(0.05)
                    continue
                if len(answer) == 9 + 16 + 1 + 32 and answer[:9] == head + b'\x09':
                    return answer[26:].hex()
        except OSError:
            pass
    return ''


def http_get(address, port, path, timeout=3.0):
    """(status, body) straight from the server (never through the Mac's proxy), (0, '') for none."""
    call = http.client.HTTPConnection(address, port, timeout=timeout)
    try:
        call.request('GET', path)
        answer = call.getresponse()
        return answer.status, answer.read().decode('utf-8', 'replace')
    except (OSError, http.client.HTTPException):
        return 0, ''
    finally:
        call.close()


def ask_ports(address, ports, own=True):
    """What answers at `address`, as a game would ask it: {port name: True or False}. `own`: this
    Mac's server, so its local port too."""
    found = {}
    if own:
        found['tcp'] = tcp_answers('127.0.0.1', ports['tcp'])
    found['link'] = bool(link_key(address, ports['link']))
    status, body = http_get(address, ports['webapi'], '/status')
    found['webapi'] = status == 200 and 'shadnet-webapi' in body
    # The game's first call (base64 text): it must be sent on to the address it used, not another one.
    status, body = http_get(address, ports['backend'], '/bb-eu/ss.info')
    with contextlib.suppress(ValueError):
        body = base64.b64decode(body).decode('utf-8', 'replace')
    found['backend'] = status == 200 and f'http://{address}:{ports["backend"]}' in body
    return found


# --- this Mac's addresses -----------------------------------------------------------------------------

# The address ranges bbport_coop.py knows (VPN_RANGES), and Hamachi's.
VPN_RANGES = (('Tailscale', ipaddress.IPv4Network('100.64.0.0/10')),
              ('Radmin VPN', ipaddress.IPv4Network('26.0.0.0/8')),
              ('Hamachi', ipaddress.IPv4Network('25.0.0.0/8')))


def address_kind(interface, address):
    """'Tailscale', 'ZeroTier', 'VPN', 'local network' or 'internet'; '' for one no friend can use
    (this Mac's own, one without a network, a virtual machine's)."""
    ip = ipaddress.IPv4Address(address)
    if ip.is_loopback or ip.is_link_local or re.match(r'(bridge\d{3}|vmenet|awdl|llw|ap\d)', interface):
        return ''
    if interface.startswith(('feth', 'zt')):  # ZeroTier's network cards on macOS
        return 'ZeroTier'
    if interface.startswith(('utun', 'tun', 'tap', 'ipsec', 'ppp', 'wg')):
        return next((name for name, network in VPN_RANGES if ip in network), 'VPN')
    return 'local network' if ip.is_private else 'internet'


def own_addresses(text=None):
    """[{'address', 'kind', 'interface'}] a friend may reach this Mac at, VPNs first."""
    if text is None:
        text = subprocess.run(['/sbin/ifconfig'], capture_output=True, text=True, timeout=15).stdout
    found, interface = [], ''
    for line in text.splitlines():
        head = re.match(r'(\S+): flags=', line)
        if head:
            interface = head.group(1)
            continue
        inet = re.match(r'\s+inet (\d+\.\d+\.\d+\.\d+)', line)
        kind = address_kind(interface, inet.group(1)) if inet else ''
        if kind:
            found.append({'address': inet.group(1), 'kind': kind, 'interface': interface})
    order = ('Tailscale', 'ZeroTier', 'Radmin VPN', 'Hamachi', 'VPN', 'local network', 'internet')
    return sorted(found, key=lambda each: order.index(each['kind']))


def friends_text(addresses, release, listen='0.0.0.0'):
    if listen == '127.0.0.1':
        return '  It listens on 127.0.0.1 only: no friend can join (start it without --listen for that).'
    lines = [f'A friend on Windows with Yharnam Together {release or "of this same release"}:',
             "  Co-op: Local (your own or a friend's server) -> Host's IP address: one of these -> PLAY",
             '  There is no account to make and nothing to start on their PC.']
    where = {'local network': 'for friends on the same Wi-Fi or network',
             'internet': 'for anyone; open the ports in the router if there is one'}
    for each in addresses:
        lines.append(f"    {each['address']:<16}{each['kind']}: "
                     + where.get(each['kind'], f"for friends in your {each['kind']} network"))
    if not addresses:
        lines.append('    (this Mac has no network address now)')
    if not any(each['kind'] not in where for each in addresses):
        lines += ['  Friends elsewhere need one VPN with this Mac: Tailscale or ZeroTier. (Radmin VPN, which the',
                  '  Windows launcher suggests, has no Mac version.) Without a VPN, the router must forward UDP 31314',
                  "  and TCP 31315 and 20443 to this Mac, and friends type the router's internet address."]
    return '\n'.join(lines)


# --- macOS's firewall (read only) -----------------------------------------------------------------------

def firewall_state(program):
    """{'on', 'blocks_all', 'server': 'allowed' | 'blocked' | 'not asked yet' | 'unknown', 'advice'}."""
    def ask(*what):
        try:
            return subprocess.run([FIREWALL, *what], capture_output=True, text=True, timeout=15).stdout.lower()
        except (OSError, subprocess.TimeoutExpired):
            return ''
    state = ask('--getglobalstate')
    on = None if 'state' not in state else 'disabled' not in state
    # State 2 is "block all incoming connections".
    block = ask('--getblockall') if on else ''
    blocks_all = bool(on) and ('state = 2' in state or 'enabled' in block)
    answer = ask('--getappblocked', str(program)) if on else ''
    server = 'unknown'
    if 'not part of the firewall' in answer:
        server = 'not asked yet'
    elif 'permitted' in answer or 'allow' in answer:
        server = 'allowed'
    elif 'block' in answer:
        server = 'blocked'
    where = 'System Settings > Network > Firewall > Options'
    if on is None:
        advice = f"The firewall's state cannot be read. If friends cannot join, look at {where}."
    elif not on:
        server, advice = 'allowed', 'The macOS firewall is off: it blocks nobody.'
    elif blocks_all:
        advice = f'The firewall blocks all incoming connections: turn that off in {where}, or no friend can join.'
    elif server == 'allowed':
        advice = 'The macOS firewall is on and lets friends reach the co-op server.'
    elif server == 'blocked':
        advice = f'The firewall blocks the co-op server: set "shadnet" to allow incoming connections in {where}.'
    else:
        advice = ('The macOS firewall is on. When macOS asks whether "shadnet" may accept incoming connections, '
                  f'press Allow (or add it in {where}).')
    return {'on': on, 'blocks_all': blocks_all, 'server': server, 'advice': advice}


# --- the server's process ---------------------------------------------------------------------------------

def processes():
    """{pid: (group, state, started, command)} of this user's processes."""
    out = subprocess.run(['/bin/ps', '-x', '-ww', '-o', 'pid=,pgid=,stat=,lstart=,command='], capture_output=True,
                         text=True, errors='replace', timeout=15, env={'LC_ALL': 'C'}).stdout
    found = {}
    for line in out.splitlines():
        parts = line.split(None, 8)
        if len(parts) == 9:
            found[int(parts[0])] = (int(parts[1]), parts[2], ' '.join(parts[3:8]), parts[8])
    return found


class Server:
    """The co-op server of one data folder."""

    def __init__(self, data):
        self.data = Path(data).expanduser().absolute()
        self.note = self.data / 'server.json'  # the server this tool started
        self.log = self.data / 'log' / 'shadnet.log'

    @contextlib.contextmanager
    def alone(self):
        """One start or stop of this folder at a time."""
        private_folder(self.data)
        with open(os.open(self.data / '.lock', os.O_WRONLY | os.O_CREAT, 0o600), 'w', encoding='utf-8') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise Problem('Another start or stop of this co-op server is under way: wait for it.') from None
            yield

    def ours(self):
        """(note, [pid...]) of what `start` started and still runs, the watchdog first. A process
        counts only when it is the program this tool started, in the group it started (and, for
        the watchdog, at the time it started it): never another one that got its number since."""
        note = read_json(self.note)
        pid, program = note.get('pid'), note.get('program')
        if not isinstance(pid, int) or not program:
            return note, []
        table = processes()
        found = []
        for each, (group, state, started, command) in table.items():
            if group != pid or state.startswith('Z') or not (command + ' ').startswith(program + ' '):
                continue
            if each != pid or started == note.get('started'):
                found.append(each)
        if pid in table and pid not in found and not table[pid][1].startswith('Z'):
            return note, []  # the number is another program's now, so its group is not ours either
        return note, sorted(found, key=lambda each: each != pid)

    def ports(self):
        """The ports of the running server, else those of shadnet.cfg, else the standard ones."""
        note = read_json(self.note)
        if note.get('ports'):
            return {name: int(note['ports'][name]) for name in PORTS}
        ports = dict(PORTS)
        with contextlib.suppress(OSError):
            for line in (self.data / 'shadnet.cfg').read_text(encoding='utf-8').splitlines():
                key, _, value = line.partition('=')
                for name, wanted in PORT_KEYS.items():
                    if key.strip() == wanted and value.strip().isdigit():
                        ports[name] = int(value)
        return ports

    def start(self, program, listen='0.0.0.0', ports=None, wait_s=20.0, keep_awake=False):
        """Starts the server and waits until every port answers. False when it ran already."""
        ports = {**PORTS, **(ports or {})}
        with self.alone():
            if self.ours()[1]:
                return False
            taken = [name for name, port in ports.items() if port_taken(name, port, listen)]
            if taken:
                said = []
                for name in taken:
                    holder = port_holder(name, ports[name])
                    said.append(f'  {PORT_NAMES[name].format(ports[name])}: '
                                + (f'used by {holder}' if holder else 'used by a program of another user'))
                raise Problem('The co-op server cannot start, its ports are taken:\n' + '\n'.join(said)
                              + '\nStop that program first (another co-op server on this Mac?), then start again.')
            prepare_data(self.data, program, listen, ports)
            with contextlib.suppress(OSError):
                os.replace(self.log, self.log.with_name('shadnet.prev.log'))
            env = {key: value for key, value in os.environ.items()
                   if key in ('HOME', 'PATH', 'TMPDIR', 'USER', 'LOGNAME', 'LANG', 'LC_ALL')}
            # As bbport_coop.py server_environment: the log on stderr, no line per request. Never
            # BB_RELEASE_VERSION: the server says its own VERSION.txt.
            env.update(SHADNET_HOME=str(self.data), QT_FORCE_STDERR_LOGGING='1', QT_LOGGING_RULES='*.debug=false')
            with open(os.open(self.log, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'w', encoding='utf-8') as out:
                watchdog = subprocess.Popen([str(program), '--watchdog'], cwd=self.data, env=env, stdout=out,
                                            stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                            start_new_session=True, umask=0o077)
            try:
                started = processes().get(watchdog.pid, (0, '', '', ''))[2]
                write_json(self.note, {'pid': watchdog.pid, 'started': started, 'program': str(program),
                                       'listen': listen, 'ports': ports, 'release': server_release(program)})
            except BaseException:  # without its note `stop` would not know it: end the group just made
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(watchdog.pid, signal.SIGKILL)
                watchdog.wait()
                raise
            address = '127.0.0.1' if listen == '0.0.0.0' else listen
            end = time.monotonic() + wait_s
            answers = {}
            while time.monotonic() < end and watchdog.poll() is None:
                # The local port first: until it is open nothing else answers either.
                if tcp_answers('127.0.0.1', ports['tcp'], 0.3):
                    answers = ask_ports(address, ports)
                    if all(answers.values()):
                        break
                time.sleep(0.2)
            if not answers or not all(answers.values()):
                silent = [PORT_NAMES[name].format(ports[name]) for name in ports if not answers.get(name)]
                self._stop()
                raise Problem('The co-op server did not start: no answer on ' + ', '.join(silent) + '.\n'
                              + self.log_problems())
            if keep_awake:  # until the server ends; no setting of the Mac changes
                subprocess.Popen(['/usr/bin/caffeinate', '-i', '-w', str(watchdog.pid)], stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            return True

    def log_problems(self):
        """The log's last warnings and errors, for the player."""
        try:
            lines = self.log.read_text(encoding='utf-8', errors='replace').splitlines()
        except OSError:
            lines = []
        said = [line for line in lines if re.search(r'  (CRIT| WARN|FATAL)  |dyld|Library not loaded', line)][-6:]
        return '\n'.join(said + [f'Its log: {self.log}'])

    def stop(self):
        """Stops what `start` started; the number of processes stopped."""
        with self.alone():
            return self._stop()

    def _stop(self, wait_s=20.0):
        # The watchdog first: stopped after its server, it would start that again. It holds nothing;
        # the server gets SIGTERM, on which it writes the worlds still queued.
        stopped, end = set(), time.monotonic() + wait_s
        while True:
            running = self.ours()[1]
            if not running:
                break
            late = time.monotonic() > end
            for pid in running:
                if late or pid not in stopped:
                    stopped.add(pid)
                    with contextlib.suppress(ProcessLookupError):
                        os.kill(pid, signal.SIGKILL if late else signal.SIGTERM)
            time.sleep(0.1)
        with contextlib.suppress(FileNotFoundError):
            self.note.unlink()
        return len(stopped)

    def state(self):
        note, pids = self.ours()
        ports = self.ports()
        found = {'running': bool(pids), 'ports': ports, 'data': str(self.data), 'log': str(self.log)}
        if pids:
            listen = note.get('listen', '0.0.0.0')
            address = '127.0.0.1' if listen == '0.0.0.0' else listen
            found.update(pid=note['pid'], release=note.get('release', ''), listen=listen,
                         answers=ask_ports(address, ports), server_key=link_key(address, ports['link']))
        return found


# --- this Mac's player ---------------------------------------------------------------------------------------

def valid_name(value):
    return bool(re.fullmatch(r'[A-Za-z0-9_-]{3,16}', value or ''))


def valid_secret(value):
    return bool(re.fullmatch(r'[A-Za-z0-9_-]{1,32}', value or ''))


def virtual_address(online_id):
    """The game's address for a player id (bbport_coop.virtual_address)."""
    value = 2166136261
    for byte in online_id.encode('utf-8'):
        value = ((value ^ byte) * 16777619) & 0xFFFFFFFF
    host = value & 0xFFFFFF
    if host & 0xFF in (0, 0xFF):
        host ^= 0x01
    return str(ipaddress.IPv4Address((10 << 24) | host))


def this_machine():
    """A short fingerprint of this Mac (bbport_coop.this_machine), '' when unknown."""
    try:
        out = subprocess.run(['/usr/sbin/ioreg', '-rd1', '-c', 'IOPlatformExpertDevice'], capture_output=True,
                             text=True, timeout=15).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ''
    found = re.search(r'"IOPlatformUUID" = "([^"]+)"', out)
    return hashlib.sha256(found.group(1).encode('utf-8')).hexdigest()[:16] if found else ''


class Player:
    """This Mac's player: the id and secret of bbport_coop.with_player_id, one for every host, another
    one for a host that refused it, and the hosts' keys. Secrets are in files of their own."""

    def __init__(self, folder, machine=None):
        self.folder = Path(folder).expanduser().absolute()
        self.file = self.folder / 'player.json'
        self.machine = this_machine() if machine is None else machine

    def _new(self, other_than=''):
        while True:
            account = 'p' + secrets.token_hex(7)
            if not other_than or virtual_address(account) != virtual_address(other_than):
                return account, secrets.token_hex(16)

    def _keep(self, saved, host, account, secret):
        private_folder(self.folder)
        name = 'password-' + hashlib.sha256(host.encode()).hexdigest()[:8] if host else 'password'
        write_private(self.folder / name, secret + '\n')
        entry = {'account': account, 'password_file': name}
        if host:
            saved.setdefault('servers', {})[host] = entry
        else:
            saved.update(entry)
        write_json(self.file, saved)

    def _good(self, entry):
        if not valid_name(entry.get('account')):
            return False
        try:
            path = self.folder / entry['password_file']
            path.chmod(0o600)
            return valid_secret(path.read_text(encoding='utf-8').strip())
        except (OSError, KeyError, TypeError):
            return False

    def account(self, host=''):
        """{'account', 'password_file'} for `host` ('': any), made the first time. A folder copied from
        another computer makes its own id: two games with one id push each other out."""
        saved = read_json(self.file)
        if saved.get('machine') and self.machine and saved['machine'] != self.machine:
            saved = {'server_keys': saved.get('server_keys', {})}
        host = host.strip().lower()
        entry = saved.get('servers', {}).get(host) if host else None
        if not entry or not self._good(entry):
            if not self._good(saved):
                saved['machine'] = self.machine
                self._keep(saved, '', *self._new())
            entry = saved
        return {'account': entry['account'], 'password_file': str(self.folder / entry['password_file'])}

    def new_account(self, host=''):
        """Another id: for `host` only (it answered "address taken" or "another player has this id"),
        else for every host (the teams and worlds of the old one stay with the old one)."""
        old = self.account(host)['account']
        self._keep(read_json(self.file), host.strip().lower(), *self._new(old))
        return self.account(host)

    def use_account(self, account, secret, host=''):
        """An id made elsewhere: the player's own from its Windows install, so its teams and worlds
        come along, or (with `host`) the one a server gave for itself alone."""
        if not valid_name(account) or not valid_secret(secret):
            raise Problem('An id is 3 to 16 letters, digits, - or _, and its secret 1 to 32 of them.')
        self.account()
        self._keep(read_json(self.file), host.strip().lower(), account, secret)
        return self.account(host)

    def server_accounts(self):
        """{host: (id, secret)} of the ids made for one server alone, as coop.json's server_ids."""
        found = {}
        for host, entry in read_json(self.file).get('servers', {}).items():
            if self._good(entry):
                found[host] = (entry['account'],
                               (self.folder / entry['password_file']).read_text(encoding='utf-8').strip())
        return found

    def forget_account(self, host):
        """The id made for `host` alone, and its secret, are gone (a sign-out)."""
        saved = read_json(self.file)
        entry = saved.get('servers', {}).pop(host.strip().lower(), None)
        if entry:
            write_json(self.file, saved)
            with contextlib.suppress(OSError, KeyError, TypeError):
                (self.folder / entry['password_file']).unlink()

    def server_key(self, host):
        return read_json(self.file).get('server_keys', {}).get(host.strip().lower(), '')

    def keep_server_key(self, host, key):
        self.account()
        saved = read_json(self.file)
        saved.setdefault('server_keys', {})[host.strip().lower()] = key
        write_json(self.file, saved)

    def forget_server_key(self, host):
        saved = read_json(self.file)
        if saved.get('server_keys', {}).pop(host.strip().lower(), None):
            write_json(self.file, saved)


def resolve_host(value):
    """The IPv4 address of a host as typed (an address or a name)."""
    value = (value or '').strip()
    try:
        return str(ipaddress.IPv4Address(value))
    except ValueError:
        pass
    if re.fullmatch(r'[A-Za-z0-9.-]{1,253}', value) and not re.fullmatch(r'[\d.]+', value):
        with contextlib.suppress(OSError, UnicodeError):
            return socket.gethostbyname(value)
    raise Problem(f"Can't find the host {value!r}: type the IP address the host gave you.")


def client_config(player, game, user, host, out, port=PORTS['link'], probe=True, extra=None):
    """Writes the settings file of bloodborne-mac's scripts/coop_env.py (0600) and returns it. The
    secret stays in its own file; the settings name it. With `probe` the host must answer, and its
    key is kept: another key later is refused, here and by the game (the first one is trusted, as
    the Windows launcher does). `host` '': this Mac hosts, at the address its friends use. `extra`:
    coop_env.py's optional settings (fps, hide_glow, data)."""
    game, user = Path(game).expanduser().resolve(), Path(user).expanduser().absolute()
    if not (game / 'eboot.bin').is_file():
        raise Problem(f'No Bloodborne game (eboot.bin) in {game}.')
    host = (host or '').strip()
    if not host:
        mine = own_addresses()
        if not mine:
            raise Problem('This Mac has no network address now: connect it, or turn the VPN on, first.')
        host = mine[0]['address']
    address = resolve_host(host)
    key = player.server_key(host)
    if probe:
        said = link_key(address, port)
        if not said:
            raise Problem(f'The co-op server at {address} does not answer on UDP {port}. Is it started, and is this '
                          'Mac in the same network or VPN? A firewall on the host may block it.')
        if key and said != key:
            raise Problem(f'The server at {host} answered with another key than the one kept for it: someone else may '
                          'be answering for it, or its host started it anew. If the host says so, run this again '
                          'with --forget-key.')
        key = said
        player.keep_server_key(host, key)
    settings = {'game': str(game), 'user': str(user), 'host': host, **player.account(host), 'link_key': key,
                **(extra or {})}
    if port != PORTS['link']:
        settings['link_port'] = str(port)
    if ipaddress.IPv4Address(address).is_loopback:
        settings['local_test'] = '1'  # one Mac alone: friends cannot use this address
    out = Path(out).expanduser().absolute()
    out.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    write_json(out, settings)
    return settings


# --- the commands -----------------------------------------------------------------------------------------------

def show(args, value, text):
    print(json.dumps(value) if args.json else text)


def answers_text(answers, ports):
    return '\n'.join(f'  {"answers " if ok else "NO ANSWER"} {PORT_NAMES[name].format(ports[name])}'
                     for name, ok in answers.items())


def run_start(args):
    program = find_server(args.server)
    release = server_release(program)
    if not release:
        print('Warning: no VERSION.txt beside the server: it says it is a dev build and refuses every '
              "release's game.", file=sys.stderr)
    ports = {name: getattr(args, name) for name in PORTS}
    if ports != PORTS and args.listen != '127.0.0.1':
        print('Warning: Windows games only call the usual ports (UDP 31314, TCP 31315 and 20443).', file=sys.stderr)
    server = Server(args.data)
    started = server.start(program, args.listen, ports, keep_awake=args.keep_awake)
    state = server.state()
    addresses = own_addresses() if state.get('listen') == '0.0.0.0' else \
        [each for each in own_addresses() if each['address'] == state.get('listen')]
    firewall = firewall_state(program)
    show(args, {**state, 'started': started, 'addresses': addresses, 'firewall': firewall},
         f'The co-op server {"runs" if started else "was running already"}: release {release or "dev"}, '
         f'process {state.get("pid")}.\n' + answers_text(state.get('answers', {}), state['ports']) + '\n'
         + friends_text(addresses, release, state.get('listen')) + '\n' + firewall['advice'])
    return 0


def run_stop(args):
    stopped = Server(args.data).stop()
    show(args, {'stopped': stopped}, 'The co-op server is stopped.' if stopped else
         'No co-op server that this tool started is running.')
    return 0


def run_status(args):
    state = Server(args.data).state()
    if not state['running']:
        show(args, state, 'The co-op server is not running.')
        return 1
    good = all(state['answers'].values())
    show(args, state, f'The co-op server runs: release {state["release"] or "dev"}, process {state["pid"]}.\n'
         + answers_text(state['answers'], state['ports']))
    return 0 if good else 1


def run_addresses(args):
    addresses = own_addresses()
    release = ''
    with contextlib.suppress(Problem):
        release = server_release(find_server(args.server))
    show(args, addresses, friends_text(addresses, release))
    return 0 if addresses else 1


def run_check(args):
    server = Server(args.data)
    state = server.state()
    if args.address:  # another host: what a friend's game needs of it
        address = resolve_host(args.address)
        found = {address: ask_ports(address, PORTS, own=False)}
        ports = PORTS
    else:
        if not state['running']:
            raise Problem('The co-op server is not running: start it first.')
        ports, listen = state['ports'], state['listen']
        where = ['127.0.0.1'] + [each['address'] for each in own_addresses()] if listen == '0.0.0.0' else [listen]
        found = {address: ask_ports(address, ports) for address in where}
    good = all(all(answers.values()) for answers in found.values())
    text = '\n'.join(f'{address}\n{answers_text(answers, ports)}' for address, answers in found.items())
    if not args.address:
        text += ('\nThis is this Mac asking itself: it cannot see whether a firewall, the VPN or a router stops a '
                 "friend's PC.")
    show(args, {'ok': good, 'answers': found}, text)
    return 0 if good else 1


def run_firewall(args):
    state = firewall_state(find_server(args.server))
    show(args, state, state['advice'])
    return 0


def run_account(args):
    player = Player(args.player)
    if args.id:
        if not args.password_stdin:
            raise Problem('--id takes its secret from standard input: add --password-stdin.')
        account = player.use_account(args.id, sys.stdin.readline().strip())
    else:
        account = player.new_account(args.host or '') if args.new else player.account(args.host or '')
    show(args, account, f"This Mac's player id: {account['account']}\nIts secret is in {account['password_file']} (only "
         'this user reads it).\nThe host\'s server makes its account at the first sign-in.')
    return 0


def run_client_config(args):
    player = Player(args.player)
    if args.forget_key and args.host:
        player.forget_server_key(args.host)
    settings = client_config(player, args.game, args.user, args.host, args.out, args.link, probe=not args.no_probe)
    show(args, {**settings, 'file': str(Path(args.out).expanduser().absolute())},
         f"Wrote {args.out}: {settings['account']} plays on {settings['host']}.")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command', required=True, metavar='COMMAND')

    def command(name, run, text):
        made = commands.add_parser(name, help=text, description=text)
        made.add_argument('--json', action='store_true', help='the answer as JSON')
        made.add_argument('--data', default=str(SUPPORT / 'server'), help="the server's folder")
        made.add_argument('--player', default=str(SUPPORT / 'player'), help="this Mac's player's folder")
        made.add_argument('--server', help='the server program (shadnet)')
        made.set_defaults(run=run)
        return made

    def with_ports(made):
        for name, port in PORTS.items():
            made.add_argument(f'--{name}-port', dest=name, type=int, default=port,
                              help=f'for tests on one Mac (default {port})')

    start = command('start', run_start, 'Start the co-op server for friends.')
    start.add_argument('--listen', default='0.0.0.0', help='the address it listens on (default: all; '
                       '127.0.0.1: this Mac only)')
    start.add_argument('--keep-awake', action='store_true', help='this Mac does not sleep by itself while it runs')
    with_ports(start)
    command('stop', run_stop, 'Stop the server that start started.')
    command('status', run_status, 'Whether it runs and answers.')
    command('addresses', run_addresses, "What friends type as Host's IP address.")
    command('check', run_check, "Ask every port at each of this Mac's addresses (or at --address).") \
        .add_argument('--address', help="another host's address")
    command('firewall', run_firewall, "Whether macOS's firewall lets friends in (read only).")
    account = command('account', run_account, "This Mac's player id, made once.")
    account.add_argument('--new', action='store_true', help='make another id (a host said "address taken")')
    account.add_argument('--host', help='only for this host')
    account.add_argument('--id', help="use this id (from the player's Windows install)")
    account.add_argument('--password-stdin', action='store_true', help='its secret is a line on standard input')
    config = command('client-config', run_client_config, "Write the game's settings file.")
    config.add_argument('--game', required=True, help='the Bloodborne 1.09 folder (with eboot.bin)')
    config.add_argument('--user', required=True, help="the game's user folder (saves, logs)")
    config.add_argument('--host', help="the host's address (default: this Mac hosts, at its own address)")
    config.add_argument('--out', default=str(SUPPORT / 'client.json'), help='the file to write')
    config.add_argument('--no-probe', action='store_true', help='do not ask the host whether it answers')
    config.add_argument('--forget-key', action='store_true', help='with --host: take the key it has now')
    config.add_argument('--link-port', dest='link', type=int, default=PORTS['link'], help='for tests on one Mac')
    args = parser.parse_args(argv)
    try:
        return args.run(args)
    except Problem as problem:
        if args.json:
            print(json.dumps({'error': str(problem)}))
        print(problem, file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
