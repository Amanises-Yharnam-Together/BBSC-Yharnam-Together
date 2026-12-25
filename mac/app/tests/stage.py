# SPDX-FileCopyrightText: Copyright 2026 shadNet Project
# SPDX-License-Identifier: GPL-2.0-or-later
"""A staged runtime for the app's tests: the runtime's real scripts (coop_env.py, game_check.py) around a
run.sh that plays no game, and a "game" of a few bytes. No window, no game file, nothing outside."""
import http.server
import json
import os
import shutil
import socket
import ssl
import struct
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CACHE = Path.home() / 'Library' / 'Caches' / 'bbsc-mac'
SERVER = Path(os.environ.get('BB_SERVER_BUNDLE', CACHE / 'server-bundle'))
RUNTIMES = [os.environ.get('BB_RUNTIME_SOURCE', ''), CACHE / 'wt' / 'rt-seams',
            ROOT.parent / 'bloodborne-mac' / 'runtime']
RUNTIME = next((Path(each) for each in RUNTIMES if each and (Path(each) / 'scripts' / 'coop_env.py').is_file()), None)
sys.path.insert(0, str(ROOT / 'mac' / 'host'))
import bbhost  # noqa: E402

LIBRARY_INTERFACE = 4  # of a game made into a library (coop_app.py, game_library)

# What the tests tell the stub to do is in <game folder>/act; what it saw goes to <user>/seen.json.
RUN_SH = r'''#!/usr/bin/env bash
[[ ${BB_COOP:-} == 1 && ${BB_PREBUILT:-} == 1 ]] || { echo 'Stub: not a co-op start' >&2; exit 1; }
act=$(cat "$BB_GAME_DIR/act" 2>/dev/null || echo quit)
mkdir -p "$(dirname "$BB_LOG_FILE")"
"$PYTHON" - <<'SEEN'
import json, os
keep = ('BB_', 'SHADPS4_', 'PYTHON')
seen = {key: value for key, value in os.environ.items() if key.startswith(keep)}
path = os.path.join(os.environ['BB_USER_DIR'], 'seen.json')
runs = json.load(open(path)) if os.path.exists(path) else []
json.dump(runs + [seen], open(path, 'w'))
SEEN
refused='[Lib.Net] <Error> (net) p2p_sockets.cpp:1 OnWelcome: Server link: the server refused this game: '
echo 'Stub: the game starts'
trap 'echo "Stub: asked to quit"; exit 0' TERM
case $act in
    quit) exit 0 ;;
    crash) echo "Stub: signed in as $BB_SHADNET_NPID with $BB_SHADNET_PASSWORD"; echo 'Runtime: fault in the guest'; exit 139 ;;
    error) echo 'Co-op: No dvdroot_ps4/event/common.emevd.dcx in the game: is it a complete dump?' >&2; exit 1 ;;
    taken) if [[ $("$PYTHON" -c 'import json,os;print(len(json.load(open(os.environ["BB_USER_DIR"]+"/seen.json"))))') == 1 ]]; then
               echo "${refused}address taken: another player has this address" >> "$BB_LOG_FILE"; while :; do sleep 0.1; done
           fi; exit 0 ;;
    signin) echo "${refused}account: sign in from the launcher first" >&2; while :; do sleep 0.1; done ;;
    refuse) echo "${refused}another build: update in the launcher" >&2; sleep 0.6; exit 0 ;;
    wait) while :; do sleep 0.1; done ;;
esac
'''


def sfo(version='01.09', title='CUSA03173'):
    keys = data = entries = b''
    for key, value in (('APP_VER', version), ('TITLE_ID', title)):
        text = value.encode() + b'\0'
        entries += struct.pack('<HHIII', len(keys), 0x0204, len(text), len(text), len(data))
        keys, data = keys + key.encode() + b'\0', data + text
    start = 20 + len(entries)
    return b'\0PSF' + struct.pack('<IIII', 0x101, start, start + len(keys), 2) + entries + keys + data


def make_game(folder, version='01.09', title='CUSA03173', code=b'the game'):
    """A folder that looks like a dump: param.sfo and an ELF that holds `code`."""
    folder = Path(folder)
    (folder / 'sce_sys').mkdir(parents=True)
    (folder / 'sce_sys' / 'param.sfo').write_bytes(sfo(version, title))
    at = 64 + 56
    header = struct.pack('<16sHHIQQQIHHHHHH', b'\x7fELF\x02\x01\x01', 2, 62, 1, 0, 64, 0, 0, 64, 56, 1, 0, 0, 0)
    (folder / 'eboot.bin').write_bytes(header + struct.pack('<IIQQQQQQ', 1, 5, at, 0, 0, len(code), len(code), 1) + code)
    return folder


def make_contents(contents):
    """The app's Contents folder, or a staged runtime's, with the stubs."""
    contents = Path(contents)
    game, programs = contents / 'Resources' / 'game', contents / 'MacOS'
    shutil.copytree(RUNTIME / 'scripts', game / 'scripts', ignore=shutil.ignore_patterns('__pycache__', 'macos', 'ios'))
    (game / 'patches').mkdir()
    (game / 'run.sh').write_text(RUN_SH, encoding='utf-8')
    header = game / 'recomp' / 'include' / 'recomp' / 'rc.h'
    header.parent.mkdir(parents=True)
    header.write_text(f'#pragma once\n#define BB_RECOMP_API_VERSION {LIBRARY_INTERFACE}u\n', encoding='utf-8')
    (contents / 'Frameworks').mkdir()
    (contents / 'Frameworks' / 'libbbcoop.dylib').write_bytes(b'')
    programs.mkdir()
    (programs / 'bash').symlink_to('/bin/bash')
    (programs / 'bb-probe').symlink_to('/usr/bin/true')
    know_the_sample(contents)
    (contents / 'Resources' / 'coop').mkdir()
    (contents / 'Resources' / 'coop' / 'server').symlink_to(SERVER / 'server')
    return contents


def know_the_sample(contents):
    """The one executable that game_check.py knows becomes make_game()'s."""
    scripts = contents / 'Resources' / 'game' / 'scripts'
    sys.path.insert(0, str(scripts))
    import game_check
    with tempfile.TemporaryDirectory() as folder:
        sample = game_check.image_sha256(make_game(Path(folder) / 'sample'))
    check = scripts / 'game_check.py'
    check.write_text(check.read_text(encoding='utf-8').replace(game_check.SUPPORTED_IMAGE, sample), encoding='utf-8')


def free_ports():
    held, ports = [], {}
    for name in bbhost.PORTS:
        each = socket.socket(socket.AF_INET, socket.SOCK_DGRAM if name == 'link' else socket.SOCK_STREAM)
        each.bind(('127.0.0.1', 0))
        held.append(each)
        ports[name] = each.getsockname()[1]
    for each in held:
        each.close()
    return ports


def private_home(home, **settings):
    """An app folder whose server listens on this Mac alone, on free ports."""
    bbhost.private_folder(home)
    test = {'listen': '127.0.0.1', 'ports': free_ports(), **settings.pop('test', {})}
    bbhost.write_json(Path(home) / 'app.json', {**settings, 'test': test})
    return test


def make_windows(folder, account='p0123456789abcd', secret='windowssecret0123456789abcdef', other='hostsecret0123456789abcdef'):
    """A Windows install: a save, a party file, a log, and an id with its secrets."""
    user = Path(folder) / 'user'
    (user / 'savedata' / '1' / 'CUSA03173' / 'SPRJ0005').mkdir(parents=True)
    (user / 'savedata' / '1' / 'CUSA03173' / 'SPRJ0005' / 'userdata0000').write_bytes(b'\0windows hunter\xff')
    (user / 'bloodborne_party_character_slot0.txt').write_text('party')
    (user / 'log').mkdir()
    (user / 'log' / 'console.txt').write_text('not a save')
    (user / 'coop.json').write_text(json.dumps({'account': account, 'password': secret, 'server_ids': {
        '26.1.2.3': ['p00000000000001', other], 'https://seamlesshunt.com': ['u1', 'publicsecret0123456']}}))
    return Path(folder)


PASSWORD = 'a long and fine password'


def issued_secret(age_days=0):
    return format(int(time.time() - age_days * 86400), '08x') + 'b' * 24


class PublicServer:
    """A stand-in for the public server on https://bb.localhost: its accounts (/bb/auth) and its directory of
    one shard, behind TLS that only a test trusts. `seen`: every request."""

    def __init__(self, folder, link_port=1):
        self.cert, key, config = (Path(folder) / name for name in ('cert.pem', 'key.pem', 'openssl.cnf'))
        config.write_text('[req]\ndistinguished_name=dn\nx509_extensions=ext\nprompt=no\n[dn]\nCN=bb.localhost\n'
                          '[ext]\nsubjectAltName=DNS:bb.localhost\nbasicConstraints=critical,CA:TRUE\n')
        subprocess.run(['/usr/bin/openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '2', '-config',
                        str(config), '-keyout', str(key), '-out', str(self.cert)], check=True, capture_output=True)
        self.seen, self.key, self.secret = [], 'ab' * 32, issued_secret()
        owner = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def reply(self, status, body):
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                owner.seen.append((self.path, None))
                shard = {'name': 'one', 'address': f'127.0.0.1:{link_port}', 'key': owner.key, 'players': 1,
                         'capacity': 100}
                self.reply(*{'/v1/shards': (200, {'shards': [shard]})}.get(self.path, (404, {})))

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])) or b'{}')
                owner.seen.append((self.path, body))
                account = {'id': 'u0123456789abcd', 'secret': owner.secret, 'name': body.get('name', '')}
                if self.path == '/bb/auth/challenge':
                    self.reply(200, {'challenge': 'c' * 72, 'bits': 4})
                elif self.path == '/bb/auth/sign-up':
                    self.reply(200, {**account, 'recovery_code': 'ABCD-EFGH-JKMN-PQRS-TVWX'})
                elif self.path == '/bb/auth/sign-in' and body.get('password') == PASSWORD:
                    self.reply(200, account)
                elif self.path == '/bb/auth/sign-in':
                    self.reply(401, {'error': 'wrong name or password'})
                else:
                    self.reply(200, {'signed_out': True})

        self.httpd = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(self.cert, key)
        self.httpd.socket = context.wrap_socket(self.httpd.socket, server_side=True)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.url = f'https://bb.localhost:{self.httpd.server_address[1]}'

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()
