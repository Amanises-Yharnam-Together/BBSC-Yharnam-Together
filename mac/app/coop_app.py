#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 shadNet Project
# SPDX-License-Identifier: GPL-2.0-or-later
"""What the buttons of Yharnam Together.app do. The window (mac/app/ui) only shows its answers.

    coop_app.py COMMAND [--home DIR] [--contents DIR]  < request.json

The request is one line of JSON on standard input ({} for none), so that nothing the player typed is
ever an argument. The answer is one line of JSON; `play` answers with one line for each thing that
happens. A failure is {"error": "words for the player"} and exit code 1.

    state                                    everything the window shows
    set {game, mode, friend, fps, hide_glow} keeps settings (any of them), answers as state
    picture {aspect_ratio, output_res, ...}  the game's own picture settings (any of them; {reset: true}: all
                                             as at first), answers with all of them
    host-start, host-stop                    this Mac's co-op server
    join-check {friend, trust_new_key}       whether a friend's server can be reached
    sign-in, sign-up {name, password}        the public server's account; sign-out {}
    recovery-code-saved                      the player has kept the new account's recovery code
    saves-look {source}                      what a Windows install holds
    saves-copy {source, replace}             copies its saves here
    account-copy {source}                    plays with its player id from now on
    play, stop {force}                       the game

It joins what others wrote: the server and the player's id are mac/host/bbhost.py, the public server
BBSC's bbport/launcher/{bbport_auth,bbport_coop}.py, the game's checks and environment the runtime's
scripts/{coop_env,game_check}.py. Works with macOS' own Python 3.9.

--home (~/Library/Application Support/YharnamTogetherMac) holds user/ (saves, logs), server/, player/,
runtime/ and app.json, all for this user only. Secrets (the player's, a sign-in's) are in files of
their own in player/; every line this program prints has them taken out of its words besides.
"""
import argparse
import contextlib
import fcntl
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
# In the app everything is beside this file or in host/; in BBSC's source tree it is where it lives.
for folder in (HERE.parent.parent / 'bbport' / 'launcher', HERE.parent / 'host', HERE):
    sys.path.insert(0, str(folder))

import bbhost  # noqa: E402
import bbport_auth  # noqa: E402
import bbport_coop  # noqa: E402
from bbhost import Problem  # noqa: E402

MODES = ('host', 'join', 'public')
FPS = ('60', '30', 'uncap')
KEPT_LINES = 14  # of the log, when a game ends with an error
LOOPBACK = '127.0.0.1'
# The game's picture settings the window offers. They are the ones of the menu in the game (F1), kept where it
# keeps them, runtime/bbport.ini; names, values and defaults are gpu/shim/bbport_settings.cpp's. The menu has
# more of them: what is not here stays in the file as it is.
OUTPUTS = {
    '16:9': ('1280x720', '1600x900', '1920x1080', '2560x1440', '3200x1800', '3840x2160'),
    '16:10': ('1280x800', '1440x900', '1680x1050', '1920x1200', '2560x1600', '3840x2400'),
    '21:9': ('1280x540', '1720x720', '2560x1080', '3440x1440', '3840x1600', '5120x2160'),
    '32:9': ('1920x540', '2560x720', '3840x1080', '5120x1440', '7680x2160'),
    '4:3': ('1024x768', '1280x960', '1440x1080', '1600x1200', '2048x1536', '2880x2160'),
}
SWITCH = ('0', '1')
PICTURE = {  # its values, the one at first before the others
    'aspect_ratio': ('16:9', '16:10', '21:9', '32:9', '4:3', 'auto'), 'output_res': ('1920x1080',),
    'upscaler': ('off', 'metalfx', 'taa'), 'preset': ('0', '1', '2', '3', '4'), 'sharpen': ('1', '0'),
    'object_motion': SWITCH, 'model_lod': ('0', '-2', '1', '2'),
    'show_fps': SWITCH, 'fps_size': ('small', 'big'), 'fps_load': ('1', '0'),
    'fps_temps': ('1', '0'), 'fps_more': ('1', '0'),
    'fps_position': ('top_left', 'top_center', 'top_right', 'bottom_left', 'bottom_center', 'bottom_right'),
    'effect_chromatic_aberration': ('1', '0'), 'effect_dof': ('1', '0'), 'effect_motion_blur': ('1', '0'),
    'effect_ssao': ('1', '0'), 'effect_game_aa': ('1', '0'), 'effect_dynamic_shadows': ('1', '0'),
    'effect_bloom': ('1', '0'), 'effect_ssr': SWITCH, 'skip_intro': SWITCH,
}
SHARPNESS = '0.30'  # 0 to 2
PRESET_SCALES = (1.0, 1.5, 1.7, 2.0, 3.0)
LOW_MEMORY_BELOW = 20 << 30  # bytes in the Mac: Metal pins 8-9 GB for the game, 3.4 GB in the low-memory mode


def may_read(folder):
    """Says it when macOS keeps this app out of the folder, or when it is gone."""
    try:
        os.listdir(folder)
    except PermissionError:
        raise Problem(f'macOS does not let this app read {folder}. Allow it in System Settings > Privacy & Security > '
                      'Files and Folders, under Yharnam Together, then open the app again.') from None
    except OSError:
        raise Problem(f'{folder} is not there now. If it is on another drive, connect it, or choose the folder '
                      'again.') from None


class App:
    def __init__(self, home, contents):
        self.home = Path(home).expanduser().absolute()
        self.contents = Path(contents).absolute()
        self.runtime = self.contents / 'Resources' / 'game'
        self.programs = self.contents / 'MacOS'
        self.user = self.home / 'user'
        self.config = self.home / 'app.json'
        self.game_note = self.home / 'game.json'
        self.picture_file = self.home / 'runtime' / 'bbport.ini'
        self.recovery = self.home / 'player' / 'recovery-code.txt'
        self.typed = []  # secrets of this request
        self.server = bbhost.Server(self.home / 'server')
        self.player = bbhost.Player(self.home / 'player')
        sys.path.append(str(self.runtime / 'scripts'))
        self.settings = {'mode': 'host', 'game': '', 'friend': '', 'fps': '60', 'hide_glow': False,
                         'fullscreen': False, 'public_name': '', **bbhost.read_json(self.config)}
        # Never shown in the window: another server, address and ports, for the tests.
        self.test = self.settings.get('test') or {}
        self.listen = self.test.get('listen', '0.0.0.0')
        self.ports = {**bbhost.PORTS, **self.test.get('ports', {})}

    def keep(self):
        bbhost.private_folder(self.home)
        bbhost.write_json(self.config, self.settings)

    # --- what is never printed ---------------------------------------------------------------------

    def clean(self, text):
        """`text` (a reason, a line of a log) without any secret or player id in it. Those shorter than
        any real one stay: taking "a" out of a sentence would tell more than it hides."""
        known, folder = set(self.typed), self.home / 'player'
        for path in [*folder.glob('password*'), *folder.glob('*/password*'), self.recovery]:
            with contextlib.suppress(OSError):
                known.add(path.read_text(encoding='utf-8').strip())
        for secret in sorted((each for each in known if len(each) >= 6), key=len, reverse=True):
            text = text.replace(secret, '***')
        for each in set(re.findall(r'"account": "([^"]+)"', self._text(folder / 'player.json'))):
            text = re.sub(rf'(?<![A-Za-z0-9_-]){re.escape(each)}(?![A-Za-z0-9_-])', '(your id)', text)
        return text

    def cleaned(self, answer):
        """An answer fit to print: its words may quote a log or an error, its other values never do."""
        words = {key: self.clean(answer[key]) for key in ('error', 'text') if key in answer}
        if 'lines' in answer:
            words['lines'] = [self.clean(line) for line in answer['lines']]
        return {**answer, **words}

    @staticmethod
    def _text(path):
        try:
            return Path(path).read_text(encoding='utf-8', errors='replace')
        except OSError:
            return ''

    # --- the game's folder ----------------------------------------------------------------------------

    def game_state(self):
        """{ok, folder, edition, problems, note} of the chosen game folder, in plain words."""
        folder = self.settings['game']
        if not folder:
            return {'ok': False, 'folder': '', 'edition': '', 'problems': [], 'note': ''}
        try:
            may_read(folder)
        except Problem as problem:
            return {'ok': False, 'folder': folder, 'edition': '', 'problems': [str(problem)], 'note': ''}
        import coop_env
        import game_check
        # The game's own questions only: the rest of the settings is each way to play's.
        problems = coop_env.problems({'game': folder, 'user': 'user', 'host': '192.0.2.1', 'account': 'player'})
        title, version = coop_env.game_version(folder) or ('', '')
        if (Path(folder) / 'eboot.bin').is_file():
            wrong = game_check.problem(folder)
            if wrong:
                problems = [game_check.explain(*wrong)]
        note = bbport_coop.untested_warning(title)
        # The runtime's words, but for the name of the port it comes from.
        problems = [each.replace('bbport needs', 'This app needs') for each in problems]
        return {'ok': not problems, 'folder': folder, 'problems': problems,
                'edition': f'{title}, version {version.lstrip("0")}' if title else '',
                'note': f'Co-op is tested with the European edition ({bbport_coop.TESTED_TITLE}) only. {title} should '
                        'work; everyone in a team needs the same edition.' if note and not problems else ''}

    def choose_game(self, folder):
        """The folder with eboot.bin at or inside the one the player picked."""
        may_read(folder)
        found = bbport_coop.find_game_folder(folder)
        if not found:
            raise Problem(f'There is no Bloodborne in "{Path(folder).name}": choose the dumped game\'s folder, the one '
                          'with eboot.bin in it.')
        return str(found.resolve())

    # --- what the window shows --------------------------------------------------------------------------

    def state(self, _request=None):
        return {'settings': {key: self.settings[key] for key in ('mode', 'game', 'friend', 'fps', 'hide_glow')},
                'picture': self.picture_state(),
                'game': self.game_state(), 'host': self.host_state(), 'public': self.public_state(),
                'saves': self.saves_state(), 'running': self.game_running(), 'build': self.build_state(),
                'folders': {'home': str(self.home), 'user': str(self.user), 'log': str(self.user / 'log')}}

    def build_state(self):
        """This app's parts; `problem` says why nothing can be played with it."""
        import coop_env
        release, server, problem = coop_env.release_version(), '', ''
        with contextlib.suppress(Problem):
            server = bbhost.server_release(bbhost.find_server(self.server_program()))
        if not (self.contents / 'Frameworks' / 'libbbcoop.dylib').is_file():
            problem = 'This copy of the app was built without the co-op module (libbbcoop.dylib): it cannot play.'
        elif server and server != release:
            problem = f'This copy of the app is mixed: its game is release {release}, its server {server}.'
        return {'release': release, 'problem': problem}

    def set(self, request):
        changes = {}
        for key, value in request.items():
            if key == 'game':
                changes[key] = self.choose_game(value)
            elif (key, value) in [('mode', each) for each in MODES] + [('fps', each) for each in FPS]:
                changes[key] = value
            elif key == 'hide_glow' and isinstance(value, bool):
                changes[key] = value
            elif key == 'friend' and isinstance(value, str) and len(value) <= 253:
                changes[key] = value.strip()
            else:
                raise Problem(f'There is no such setting: {key}.')
        self.settings.update(changes)
        self.keep()
        return self.state()

    # --- the game's picture ---------------------------------------------------------------------------------

    def picture_values(self):
        """The game's picture settings as its next start takes them."""
        kept = {}
        for line in self._text(self.picture_file).splitlines():
            key, equals, value = line.partition('=')
            if equals and not line.startswith('#'):
                kept[key.strip()] = value.strip()
        found = {key: kept[key] if kept.get(key) in values else values[0] for key, values in PICTURE.items()}
        if kept.get('upscaler') in ('fsr3', 'fsr4', 'fsr411', 'dlss'):
            found['upscaler'] = 'metalfx'  # what the game takes for those on a Mac
        size = re.fullmatch(r'(\d{3,5})x(\d{3,5})', kept.get('output_res', ''))
        if size:
            found['output_res'] = kept['output_res']
        if found['aspect_ratio'] != 'auto':  # auto is the screen's shape, which only the game knows
            found['output_res'] = self.nearest_output(found['aspect_ratio'], found['output_res'])
        sharpness = kept.get('sharpness', '')
        found['sharpness'] = f'{min(float(sharpness), 2):.2f}' if re.fullmatch(r'\d+(\.\d+)?', sharpness) else SHARPNESS
        return found

    @staticmethod
    def nearest_output(aspect, size):
        """The resolution of a shape nearest to `size` in height: another shape keeps the height."""
        sizes, height = OUTPUTS[aspect], int(size.partition('x')[2])
        return size if size in sizes else min(sizes, key=lambda each: abs(int(each.partition('x')[2]) - height))

    def picture_state(self):
        """{values, outputs of each shape, drawn: the size the game draws before the upscaler fills the output}"""
        values = self.picture_values()
        drawn = values['output_res']
        if values['upscaler'] == 'metalfx':
            scale = PRESET_SCALES[int(values['preset'])]
            drawn = 'x'.join(str(round(int(each) / scale / 2) * 2) for each in drawn.split('x'))
        return {'values': {**values, 'fullscreen': '1' if self.settings['fullscreen'] else '0'},
                'outputs': OUTPUTS, 'drawn': drawn}

    def picture(self, request):
        if self.game_running():
            raise Problem('The game is running and keeps these settings itself: press F1 in the game to change them, '
                          'or close it first.')
        values, first = self.picture_values(), {key: each[0] for key, each in PICTURE.items()}
        if request.get('reset') is True:
            values, request = {**first, 'sharpness': SHARPNESS}, {'fullscreen': '0'}
        for key, value in request.items():
            if key == 'fullscreen' and value in SWITCH:
                self.settings['fullscreen'] = value == '1'
                self.keep()
            elif key == 'sharpness' and re.fullmatch(r'[01]\.\d\d?|2\.00?', str(value)):
                values[key] = f'{float(value):.2f}'
            elif key == 'output_res' and value in [each for sizes in OUTPUTS.values() for each in sizes]:
                values[key] = value
            elif key != 'output_res' and value in PICTURE.get(key, ()):
                values[key] = value
            else:
                raise Problem(f'There is no such setting: {key}.')
        if request.get('upscaler') == 'metalfx' and 'preset' not in request and values['preset'] == '0':
            values['preset'] = '1'  # at the full size it only costs: Quality is where it starts to help
        if values['aspect_ratio'] != 'auto':
            values['output_res'] = self.nearest_output(values['aspect_ratio'], values['output_res'])
        # The other lines of the file (the menu's place, its finer settings) stay as they are.
        lines, left = [], dict(values)
        for line in self._text(self.picture_file).splitlines() or ['# The game\'s settings (F1 in the game)']:
            key = line.partition('=')[0].strip()
            if key in values and not line.startswith('#'):
                if key not in left:
                    continue
                line = f'{key}={left.pop(key)}'
            lines.append(line)
        bbhost.private_folder(self.home)
        bbhost.private_folder(self.picture_file.parent)
        lines += [f'{key}={value}' for key, value in left.items()]
        bbhost.write_private(self.picture_file, '\n'.join(lines) + '\n')
        return self.picture_state()

    # --- Host on this Mac -----------------------------------------------------------------------------------

    def server_program(self):
        return str(self.contents / 'Resources' / 'coop' / 'server' / 'shadnet')

    def host_state(self):
        state = self.server.state()
        found = {'running': state['running'], 'ok': state['running'] and all(state['answers'].values()),
                 'addresses': bbhost.own_addresses(), 'firewall': '', 'local_only': self.listen == LOOPBACK}
        if state['running']:
            firewall = bbhost.firewall_state(self.server_program())
            if firewall['on'] is not False and firewall['server'] != 'allowed' or firewall['blocks_all']:
                found['firewall'] = firewall['advice']
        return found

    def host_start(self, _request):
        self.server.start(bbhost.find_server(self.server_program()), self.listen, self.ports, keep_awake=True)
        return self.state()

    def host_stop(self, _request):
        self.server.stop()
        return self.state()

    # --- Join a friend -----------------------------------------------------------------------------------------

    def join_check(self, request):
        """{ok, text, other_key}: whether a friend's server answers a game from this Mac."""
        friend = (request.get('friend') or self.settings['friend']).strip()
        if not friend:
            raise Problem('Type the address your friend gave you first.')
        address = bbhost.resolve_host(friend)
        if any(each['address'] == address for each in bbhost.own_addresses()) or \
                address.startswith('127.') and not self.test:
            return {'ok': False, 'other_key': False,
                    'text': f'{friend} is this Mac\'s own address. To play on your own server, choose Host on this Mac.'}
        if request.get('trust_new_key'):
            self.player.forget_server_key(friend)
        key = bbhost.link_key(address, self.ports['link'])
        kept = self.player.server_key(friend)
        if not key:
            return {'ok': False, 'other_key': False, 'text':
                    f'No answer from {friend}. Has your friend started the server, and are you both on the same network '
                    'or VPN (Tailscale, ZeroTier)? A firewall on their computer can also block it.'}
        if kept and kept != key:
            return {'ok': False, 'other_key': True, 'text':
                    f'The server at {friend} is not the one you played on before: its key is another. If your friend '
                    'set the server up again, that is expected. If not, someone else may be answering.'}
        silent = [name for name, answers in bbhost.ask_ports(address, self.ports, own=False).items() if not answers]
        if silent:
            ports = ' and '.join(f'TCP {self.ports[name]}' for name in silent)
            return {'ok': False, 'other_key': False, 'text':
                    f'{friend} answers, but not on {ports}. Your friend\'s firewall or router must let that in too.'}
        self.player.keep_server_key(friend, key)
        return {'ok': True, 'other_key': False, 'text': f'{friend} answers. You can play.'}

    # --- the public server (BBSC's Global) -------------------------------------------------------------------------

    def global_settings(self):
        """bbport_coop.py's settings for the public server, from this app's files."""
        account = self.player.account()
        secret = Path(account['password_file']).read_text(encoding='utf-8').strip()
        keys = bbhost.read_json(self.player.file).get('server_keys', {})
        return {**bbport_coop.DEFAULTS, 'server_type': 'global', 'account': account['account'], 'password': secret,
                'global_name': self.settings['public_name'], 'global_server': self.test.get('public', ''),
                'server_ids': {host: list(pair) for host, pair in self.player.server_accounts().items()},
                'server_keys': {host: key for host, key in keys.items() if key}}

    def public_state(self):
        if not self.player.file.is_file():  # nothing to read yet, and nothing to make for it
            return {'signed_in': False, 'name': '', 'recovery_code': ''}
        signed_in = bbport_coop.is_signed_in_global(self.global_settings())
        return {'signed_in': signed_in, 'name': self.settings['public_name'] if signed_in else '',
                'recovery_code': str(self.recovery) if self.recovery.is_file() else ''}

    def _account(self, request, call):
        name, password = str(request.get('name', '')).strip(), str(request.get('password', ''))
        self.typed.append(password)
        settings = self.global_settings()
        url = bbport_coop.global_url(settings)
        try:
            account = call(url, name, password)
        except bbport_auth.AuthError as error:
            raise Problem(error.text().format(*error.args[1:])) from None
        self.typed += [account['secret'], account.get('recovery_code', '')]
        settings = bbport_coop.signed_in_global(settings, account)
        self.player.use_account(*settings['server_ids'][bbport_coop.server_key(url)], url)
        if account.get('recovery_code'):
            bbhost.write_private(self.recovery, account['recovery_code'] + '\n')
        self.settings.update(public_name=settings['global_name'], mode='public')
        self.keep()
        return self.state()

    def sign_in(self, request):
        return self._account(request, bbport_auth.sign_in)

    def sign_up(self, request):
        """A new account. Its recovery code, shown once, goes to the window in a file of its own."""
        return self._account(request, bbport_auth.sign_up)

    def recovery_code_saved(self, _request):
        with contextlib.suppress(FileNotFoundError):
            self.recovery.unlink()
        return self.state()

    def sign_out(self, _request):
        settings = self.global_settings()
        url = bbport_coop.global_url(settings)
        self.forget_sign_in(url)
        if bbport_coop.server_key(url) in settings['server_ids']:  # best effort: it is forgotten here anyway
            bbport_auth.sign_out(url, *bbport_coop.player_id_for(settings, url))
        return self.state()

    def forget_sign_in(self, url):
        self.player.forget_account(url)
        self.settings['public_name'] = ''
        self.keep()

    # --- saves --------------------------------------------------------------------------------------------------------

    @staticmethod
    def save_files(user):
        """{path: bytes} of the saves in a user folder: savedata and the party's files."""
        return {name: data for name, data in bbport_coop.save_files(user).items()
                if name.startswith(('savedata/', 'bloodborne_party_'))}

    def saves_state(self, user=None):
        user = Path(user or self.user)
        files = [path for path in [*(user / 'savedata').rglob('*'), *user.glob('bloodborne_party_*.txt')]
                 if path.is_file()]
        saves = [path for path in files if 'savedata' in path.relative_to(user).parts]
        newest = max((path.stat().st_mtime for path in files), default=0)
        # The runtime marks a save set that its save editor changed: co-op does not start with it.
        return {'any': bool(saves), 'files': len(files), 'party_files': len(files) - len(saves),
                'edited': any(path.name == '.bb-edited' for path in saves),
                'newest': time.strftime('%-d %B %Y, %H:%M', time.localtime(newest)) if saves else ''}

    def source_user(self, source):
        """The user folder of what the player picked: an install, its user folder, or the savedata in it."""
        source = Path(source).expanduser().absolute()
        may_read(source)
        for each in (source / 'user', source, source.parent if source.name.lower() == 'savedata' else source):
            if (each / 'savedata').is_dir() and self.saves_state(each)['any']:
                if each.resolve() == self.user.resolve():
                    raise Problem('Those are already this app\'s saves.')
                return each
        raise Problem(f'There are no Yharnam Together saves in "{source.name}". Choose the folder of the Windows '
                      'install, the one that has a "user" folder in it.')

    def saves_look(self, request):
        user = self.source_user(request.get('source', ''))
        saved = bbhost.read_json(user / 'coop.json')
        return {'folder': str(user), **self.saves_state(user), 'mine': self.saves_state(),
                'has_id': bbport_coop.valid_name(saved.get('account')) and
                bbport_coop.valid_secret(saved.get('password'))}

    def saves_copy(self, request):
        """The saves of a Windows install, whole or not at all. Its folder is only read. Saves that are here
        already are replaced only when asked to, and kept in a dated folder first."""
        source = self.source_user(request.get('source', ''))
        self.not_while_playing()
        mine = self.save_files(self.user)
        if mine and request.get('replace') is not True:
            return {'copied': 0, 'needs_replace': True, 'mine': self.saves_state(), 'kept': ''}
        bbhost.private_folder(self.home)
        new, kept = self.home / f'.saves-coming-{os.getpid()}', ''
        try:
            files = self.save_files(source)
            self.write_files(new, files, source)
            if self.save_files(new) != files or self.save_files(source) != files:
                raise Problem('The saves changed while they were copied. Close the game on the other computer, then '
                              'try again. Nothing here was changed.')
            if mine:
                kept = self.keep_aside(mine)
            bbhost.private_folder(self.user)
            try:
                self.clear_saves()
                for each in new.iterdir():
                    os.rename(each, self.user / each.name)
                if self.save_files(self.user) != files:
                    raise OSError('the copy is not whole')
            except OSError:
                self.clear_saves()
                self.write_files(self.user, mine, kept)
                raise
        except OSError as error:
            raise Problem(f'The saves could not be copied ({error.strerror or error}). The ones here are as they '
                          'were.') from None
        finally:
            shutil.rmtree(new, ignore_errors=True)
        return {'copied': len(files), 'needs_replace': False, 'mine': self.saves_state(), 'kept': kept}

    @staticmethod
    def write_files(folder, files, source=None):
        """With the dates they have in `source`: the newest one is when the player last played."""
        for name, data in files.items():
            path = Path(folder) / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            if source:
                with contextlib.suppress(OSError):
                    date = (Path(source) / name).stat()
                    os.utime(path, ns=(date.st_atime_ns, date.st_mtime_ns))

    def clear_saves(self):
        if (self.user / 'savedata').exists():
            shutil.rmtree(self.user / 'savedata')
        for path in self.user.glob('bloodborne_party_*.txt'):
            path.unlink()

    def keep_aside(self, files):
        """This app's saves in a dated folder nothing prunes (save-backups/ is the game's to prune)."""
        folder = self.home / 'replaced-saves' / time.strftime('%Y-%m-%d %H.%M.%S')
        number = 1
        while folder.exists():
            number += 1
            folder = folder.with_name(time.strftime('%Y-%m-%d %H.%M.%S') + f' ({number})')
        self.write_files(folder, files, self.user)
        if self.save_files(folder) != files:
            raise OSError('the backup is not whole')
        return str(folder)

    def account_copy(self, request):
        """Plays with the Windows install's player id from now on, so that hosts know the player with
        their teams and worlds. The id used until now is kept in a dated folder."""
        self.not_while_playing()
        saved = bbhost.read_json(self.source_user(request.get('source', '')) / 'coop.json')
        if not (bbport_coop.valid_name(saved.get('account')) and bbport_coop.valid_secret(saved.get('password'))):
            raise Problem('That install has no player id yet.')
        self.typed.append(saved['password'])
        self.player.account()
        before = self.player.folder / time.strftime('before %Y-%m-%d %H.%M.%S')
        bbhost.private_folder(before)
        for path in self.player.folder.iterdir():
            if path.is_file():
                bbhost.write_private(before / path.name, path.read_text(encoding='utf-8'))
        self.player.use_account(saved['account'], saved['password'])
        for host, (account, secret) in bbport_coop.server_ids_of(saved).items():
            if not host.startswith('https://'):  # the public server's is a sign-in: the player's to make here
                self.typed.append(secret)
                self.player.use_account(account, secret, host)
        return self.state()

    # --- the game ---------------------------------------------------------------------------------------------------------

    def game_running(self):
        """The process number of the game this app started, 0 when it has ended."""
        note = bbhost.read_json(self.game_note)
        row = bbhost.processes().get(note.get('pid'))
        return note['pid'] if row and row[2] == note.get('started') and not row[1].startswith('Z') else 0

    def not_while_playing(self):
        if self.game_running():
            raise Problem('Close the game first.')

    def stop(self, request):
        """Asks the game to quit (as closing its window does); `force` ends it at once."""
        pid = self.game_running()
        if pid:
            bbhost.write_json(self.game_note, {**bbhost.read_json(self.game_note), 'asked': True})
            with contextlib.suppress(ProcessLookupError):
                if request.get('force'):
                    os.killpg(pid, signal.SIGKILL)
                else:
                    os.kill(pid, signal.SIGTERM)
        return {'stopping': bool(pid)}

    def game_settings(self):
        """Writes the settings file of this way to play for coop_env.py; (the file, the server's name)."""
        path, mode = self.home / 'client.json', self.settings['mode']
        extra = {'fps': self.settings['fps'], 'hide_glow': '1' if self.settings['hide_glow'] else '',
                 'data': str(self.home / 'runtime')}
        extra = {key: value for key, value in extra.items() if value}
        if mode == 'public':
            settings = self.global_settings()
            if not bbport_coop.is_signed_in_global(settings):
                raise Problem('Sign in to the public server first.')
            url = bbport_coop.global_url(settings)
            try:
                played = bbport_coop.global_game_settings(bbport_coop.played_settings(settings))
            except RuntimeError as error:
                raise Problem(str(error)) from None
            values = {'game': self.settings['game'], 'user': str(self.user), 'host': played['host_ip'],
                      **self.player.account(url), 'link_key': played['link_key'], **extra}
            if played.get('link_port'):
                values['link_port'] = played['link_port']
            if played['host_ip'].startswith('127.'):
                values['local_test'] = '1'
            bbhost.write_json(path, values)
            return path, url
        if mode == 'host':
            state = self.server.state()
            if not state['running']:
                raise Problem('Start hosting first.')
            addresses = [] if self.listen == LOOPBACK else bbhost.own_addresses()
            host = addresses[0]['address'] if addresses else LOOPBACK  # no network: this Mac alone
            self.player.forget_server_key(host)  # whoever had this address before: now it is this Mac
        else:
            host = self.settings['friend']
            found = self.join_check({})
            if not found['ok']:
                raise Problem(found['text'])
        bbhost.client_config(self.player, self.settings['game'], self.user, host, path, self.ports['link'],
                             extra=extra)
        return path, host

    def play(self, _request, say):
        bbhost.private_folder(self.home)
        with open(os.open(self.home / '.playing', os.O_WRONLY | os.O_CREAT, 0o600), 'w', encoding='utf-8') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise Problem('The game is running already.') from None
            self.not_while_playing()
            build, game = self.build_state(), self.game_state()
            if build['problem']:
                raise Problem(build['problem'])
            if not game['ok']:
                raise Problem('\n'.join(game['problems']) or 'Choose your Bloodborne folder first.')
            if self.saves_state()['edited']:
                raise Problem('This save was changed with a save editor, so it cannot be played online. Copy another '
                              'save in Saves first.')
            bbhost.private_folder(self.user)
            with contextlib.suppress(OSError):  # a full disk costs this copy, not the game
                bbport_coop.back_up_saves(self.home, 'before PLAY')
            # Links to the game and the mods: what a game ended by force could not clean up.
            for view in (self.home / 'runtime' / 'out').glob('mod-game-*'):
                shutil.rmtree(view, ignore_errors=True)
            tries = 0
            while True:
                path, host = self.game_settings()
                what = self.run_game(path, host, tries, say)
                if what != 'retry':
                    return
                tries += 1
                self.player.new_account(host)

    def game_library(self):
        """The game's own code made into a library for this Mac (recomp/ here: librecomp.dylib and its record,
        library.json), or None. Without one the game's code is translated while it runs: the same game, with more
        work for the processor. It is made on this Mac from the player's own game and never part of the app
        (bloodborne-recomp's docs/RECOMPILATION.md). Only one of this very eboot.bin and of the interface this app's
        game has is taken; the game then compares every function with its own before it uses it."""
        folder = self.home / 'recomp'
        library, record = folder / 'librecomp.dylib', bbhost.read_json(folder / 'library.json')
        try:
            header = (self.runtime / 'recomp' / 'include' / 'recomp' / 'rc.h').read_text(encoding='utf-8')
            interface = re.search(r'#define\s+BB_RECOMP_API_VERSION\s+(\d+)', header)
            if not interface or record.get('api') != int(interface[1]) or record.get('size') != library.stat().st_size:
                return None
            made_from = hashlib.sha256()
            with open(Path(self.settings['game']) / 'eboot.bin', 'rb') as eboot:
                for part in iter(lambda: eboot.read(1 << 20), b''):
                    made_from.update(part)
        except OSError:
            return None
        return library if made_from.hexdigest() == record.get('eboot_sha256') else None

    def run_game(self, config, host, tries, say):
        """One run of the game to its end, its log watched as the Windows launcher does (coop_watch_line).
        'retry': the server wants another player id."""
        console = bbport_coop.rotate_logs(self.home)
        shad_log = console.with_name('shad_log.txt')
        for path in (console, shad_log):  # rotate_logs has copied them: what is there next is this run's
            with contextlib.suppress(FileNotFoundError):
                path.unlink()
        bash = self.programs / 'bash'
        env = {key: value for key, value in os.environ.items()
               if key in ('HOME', 'TMPDIR', 'USER', 'LOGNAME', 'LANG', 'LC_ALL')}
        env.update(PATH=f'{self.programs}:/usr/bin:/bin:/usr/sbin:/sbin', PYTHON=sys.executable,
                   PYTHONDONTWRITEBYTECODE='1', BB_PREBUILT='1', BB_BASH=str(bash),
                   BB_PROBE=str(self.programs / 'bb-probe'))
        if os.sysconf('SC_PHYS_PAGES') * os.sysconf('SC_PAGE_SIZE') < LOW_MEMORY_BELOW:
            env['BB_LOW_MEMORY'] = '1'
        if self.settings['fullscreen']:
            env['BB_FULLSCREEN'] = '1'
        library = self.game_library()
        if library:
            env['BB_RECOMP_LIB'] = str(library)
        with open(os.open(console, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'w', encoding='utf-8') as out:
            # Straight to the file: the game does not need this program, nor the window, to go on.
            game = subprocess.Popen([sys.executable, '-B', str(self.runtime / 'scripts' / 'coop_env.py'), 'launch',
                                     '--config', str(config)], cwd=self.home, env=env, stdin=subprocess.DEVNULL,
                                    stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            row = bbhost.processes().get(game.pid)
            bbhost.write_json(self.game_note, {'pid': game.pid, 'started': row[2] if row else ''})
        except BaseException:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(game.pid, signal.SIGKILL)
            game.wait()
            raise
        say(event='started')
        logs, what, over = [Tail(console), Tail(shad_log)], None, False
        while not over:
            over = game.poll() is not None
            for line in [line for log in logs for line in log.lines(over)]:
                what = what or self.watch(line, host, tries, say)
                if what and game.poll() is None:
                    with contextlib.suppress(ProcessLookupError):
                        os.kill(game.pid, signal.SIGTERM)
            if not over:
                time.sleep(0.25)
        asked = bbhost.read_json(self.game_note).get('asked')
        with contextlib.suppress(FileNotFoundError):
            self.game_note.unlink()
        if what == 'retry':
            return what
        if what:
            say(event='ended', ok=False, text=what, lines=[])
        elif game.returncode == 0 or asked:
            say(event='ended', ok=True, text='', lines=[])
        else:
            say(event='ended', ok=False, **self.why(game.returncode, console, shad_log))
        return None

    def watch(self, line, host, tries, say):
        """What a line of the game's log asks for: None, 'retry', or why the game is stopped."""
        key = bbport_coop.learned_key(line)
        if key:
            if not self.player.server_key(host):
                self.player.keep_server_key(host, key)
        elif bbport_coop.other_key(line):
            say(event='status', text='The server answered with another key than the one kept for it: someone else may '
                'be answering for it. The game does not connect to it.')
        elif bbport_coop.needs_sign_in(line):
            if self.settings['mode'] == 'public':
                self.forget_sign_in(host)
            return 'The public server asks you to sign in again.'
        elif bbport_coop.address_taken(line):
            if self.settings['mode'] == 'public':  # its ids are the server's own: there is no other to try
                return bbport_coop.REFUSED_TEXT.format(line.partition(bbport_coop.REFUSED_LINE)[2].strip())
            if bbport_coop.id_retry(line, tries) == 'retry':
                say(event='status', text=bbport_coop.NEW_ID_TEXT)
                return 'retry'
            return bbport_coop.NEW_ID_FAILED_TEXT.format(tries)
        else:
            reason = bbport_coop.refusal_reason(line)
            if reason:
                say(event='status', text=bbport_coop.REFUSED_TEXT.format(reason))
        return None

    def why(self, code, console, shad_log):
        """{text, lines} for a game that ended by itself with an error."""
        lines = []
        for path in (console, shad_log):
            text = re.sub(r'\x1b\[[0-9;]*[A-Za-z]', '', self._text(path)[-20000:])
            lines = lines or [line.strip()[:240] for line in text.splitlines() if line.strip()][-KEPT_LINES:]
        said = next((line for line in reversed(lines) if line.startswith('Co-op: ')), '')
        number = -code if code < 0 else code - 128 if code > 128 else 0
        try:
            crash = f'The game crashed ({signal.Signals(number).name}).'
        except ValueError:
            crash = f'The game stopped with an error (code {code}).'
        return {'text': said[len('Co-op: '):] or crash, 'lines': lines}


class Tail:
    """The whole lines a file got since the last look."""

    def __init__(self, path):
        self.path, self.at, self.rest = path, 0, b''

    def lines(self, all_of_it=False):
        try:
            with open(self.path, 'rb') as file:
                file.seek(self.at)
                new = file.read()
        except OSError:
            return []
        self.at += len(new)
        *whole, self.rest = (self.rest + new).split(b'\n')
        if all_of_it and self.rest:
            whole, self.rest = [*whole, self.rest], b''
        return [line.decode('utf-8', 'replace') for line in whole]


COMMANDS = {'state': App.state, 'set': App.set, 'picture': App.picture,
            'host-start': App.host_start, 'host-stop': App.host_stop,
            'join-check': App.join_check, 'sign-in': App.sign_in, 'sign-up': App.sign_up, 'sign-out': App.sign_out,
            'recovery-code-saved': App.recovery_code_saved, 'saves-look': App.saves_look,
            'saves-copy': App.saves_copy, 'account-copy': App.account_copy, 'play': App.play, 'stop': App.stop}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('command', choices=COMMANDS)
    parser.add_argument('--home', default=str(bbhost.SUPPORT))
    parser.add_argument('--contents', default=str(HERE.parent.parent.parent),
                        help="the app's Contents folder (default: the one this file is in)")
    args = parser.parse_args(argv)
    os.umask(0o077)  # everything made from here on, the game's saves too, is this user's alone
    app = App(args.home, args.contents)
    heard = [True]

    def say(**answer):
        if not heard[0]:
            return
        try:
            print(json.dumps(app.cleaned(answer), ensure_ascii=False), flush=True)
        except OSError:  # the window is gone; the game goes on
            heard[0] = False
            os.dup2(os.open(os.devnull, os.O_WRONLY), 1)
    try:
        try:
            request = json.loads(sys.stdin.readline() or '{}')
        except ValueError:
            request = None
        if not isinstance(request, dict):
            raise Problem('The request is not a line of JSON.')
        run = COMMANDS[args.command]
        if args.command == 'play':
            with contextlib.suppress(OSError):
                os.setsid()  # the window may go while the game is played
            run(app, request, say)
        else:
            say(**run(app, request))
        return 0
    except Problem as problem:
        say(error=str(problem))
    except Exception as error:  # noqa: BLE001 - the window must always get an answer
        print(app.clean(traceback.format_exc()), file=sys.stderr)
        say(error=f'Something unexpected went wrong ({type(error).__name__}: {error}).')
    return 1


if __name__ == '__main__':
    sys.exit(main())
