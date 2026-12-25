#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 shadNet Project
# SPDX-License-Identifier: GPL-2.0-or-later
"""coop_app.py as the window runs it: a program of its own per command, a line of JSON each way.
Everything is in temporary folders and on 127.0.0.1. python3 mac/app/tests/test_coop_app.py"""
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import stage  # noqa: E402
import bbhost  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import coop_app  # noqa: E402

APP = Path(__file__).resolve().parents[1] / 'coop_app.py'
PYTHON = os.environ.get('BB_TEST_PYTHON', '/usr/bin/python3')  # the player's
SECRET, OTHER_SECRET = 'windowssecret0123456789abcdef', 'hostsecret0123456789abcdef'


def tree(folder):
    """Every file of a folder with its bytes and time: what must not change."""
    return {str(path.relative_to(folder)): (path.read_bytes(), path.stat().st_mtime_ns)
            for path in Path(folder).rglob('*') if path.is_file()}


@unittest.skipUnless(stage.RUNTIME, "no runtime scripts (coop_env.py): set BB_RUNTIME_SOURCE")
class AppCase(unittest.TestCase):
    program = (str(APP),)

    @classmethod
    def setUpClass(cls):
        cls.shared = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.shared.cleanup)
        cls.contents = stage.make_contents(Path(cls.shared.name).resolve() / 'Contents')

    def setUp(self):
        held = tempfile.TemporaryDirectory()
        self.addCleanup(held.cleanup)
        self.folder = Path(held.name).resolve()
        self.home, self.said = self.folder / 'home', []
        self.test = stage.private_home(self.home)
        self.game = stage.make_game(self.folder / 'My Bloodborne')

    def command(self, verb, /, **request):
        return [PYTHON, '-B', *self.program, verb, '--home', str(self.home), '--contents', str(self.contents)], \
            json.dumps(request) + '\n'

    def ask(self, verb, /, fails=False, **request):
        """The command's answer (`play`: all its lines); everything it said is kept in `said`."""
        command, line = self.command(verb, **request)
        done = subprocess.run(command, input=line, capture_output=True, text=True, timeout=60)
        self.said += [done.stdout, done.stderr, ' '.join(command)]
        answers = [json.loads(each) for each in done.stdout.splitlines()]
        self.assertEqual(done.returncode, 1 if fails else 0, done.stdout + done.stderr)
        return answers if verb == 'play' else answers[0]

    def problem(self, verb, /, **request):
        answer = self.ask(verb, fails=True, **request)
        return (answer[-1] if verb == 'play' else answer)['error']

    def act(self, what):
        (self.game / 'act').write_text(what)

    def seen(self):
        return json.loads((self.home / 'user' / 'seen.json').read_text())

    def private_files(self):
        """Every file of the app's folder is this user's alone; the text of those outside player/."""
        texts = {}
        for path in self.home.rglob('*'):
            self.assertEqual(stat.S_IMODE(path.lstat().st_mode) & 0o077, 0, path)
            if path.is_file() and path.relative_to(self.home).parts[0] != 'player':
                texts[str(path.relative_to(self.home))] = path.read_bytes()
        return texts

    def assertNoSecrets(self, *more, but=()):
        """No secret in anything said, nor in any file but the ones made for them."""
        secrets = [path.read_text().strip() for path in (self.home / 'player').rglob('password*')] + list(more)
        self.assertTrue(all(len(each) > 8 for each in secrets) and secrets)
        texts = {name: data for name, data in self.private_files().items() if name not in but}
        texts['player.json'] = (self.home / 'player' / 'player.json').read_bytes()
        for secret in secrets:
            self.assertNotIn(secret, '\n'.join(self.said))
            for name, data in texts.items():
                self.assertNotIn(secret.encode(), data, name)


class Choices(AppCase):
    def test_a_first_start(self):
        state = self.ask('state')
        self.assertEqual(state['settings'], {'mode': 'host', 'game': '', 'friend': '', 'fps': '60', 'hide_glow': False})
        self.assertFalse(state['game']['ok'] or state['host']['running'] or state['public']['signed_in'] or
                         state['saves']['any'] or state['running'])
        self.assertEqual(state['build'], {'release': '1.5.0', 'problem': ''})

    def test_the_game_folder(self):
        state = self.ask('set', game=str(self.game))
        self.assertEqual((state['game']['ok'], state['game']['edition'], state['game']['note']),
                         (True, 'CUSA03173, version 1.09', ''))
        # The folder around it is as good.
        self.assertEqual(self.ask('set', game=str(self.folder))['settings']['game'], str(self.game))

    def test_what_is_wrong_with_a_game_is_said(self):
        cases = {'needs 01.09|needs the 1.09 update': stage.make_game(self.folder / 'old', version='01.00', code=b'old'),
                 'eboot.bin is not': stage.make_game(self.folder / 'mixed', code=b'other code'),
                 'not a retail release': stage.make_game(self.folder / 'other', title='CUSA99999', code=b'another')}
        for words, folder in cases.items():
            state = self.ask('set', game=str(folder))
            self.assertFalse(state['game']['ok'])
            self.assertRegex(' '.join(state['game']['problems']), words)
            self.assertRegex(self.problem('play'), words)
        self.assertIn('eboot.bin', self.problem('set', game=str(self.folder / 'home')))
        us = self.ask('set', game=str(stage.make_game(self.folder / 'us', title='CUSA00900')))
        self.assertTrue(us['game']['ok'])
        self.assertIn('CUSA00900 should work', us['game']['note'])

    def test_a_folder_that_cannot_be_read_or_is_gone(self):
        self.ask('set', game=str(self.game))
        self.game.chmod(0)  # as macOS' privacy settings do it
        self.addCleanup(self.game.chmod, 0o700)
        state = self.ask('state')  # the window still gets everything else
        self.assertFalse(state['game']['ok'])
        self.assertIn('does not let this app read', state['game']['problems'][0])
        for asked in (('set', {'game': str(self.game)}), ('play', {}), ('saves-look', {'source': str(self.game)})):
            self.assertIn('does not let this app read', self.problem(asked[0], **asked[1]))
        self.game.chmod(0o700)
        self.game.rename(self.folder / 'elsewhere')
        self.addCleanup((self.folder / 'elsewhere').rename, self.game)
        self.assertIn('is not there now', self.ask('state')['game']['problems'][0])

    def test_settings_are_kept_and_checked(self):
        self.ask('set', fps='uncap', hide_glow=True, mode='join', friend=' 100.64.0.9 ')
        settings = self.ask('state')['settings']
        self.assertEqual((settings['fps'], settings['hide_glow'], settings['mode'], settings['friend']),
                         ('uncap', True, 'join', '100.64.0.9'))
        for wrong in ({'fps': '240'}, {'mode': 'spy'}, {'hide_glow': 'yes'}, {'public_name': 'me'}, {'test': {}}):
            self.assertIn('no such setting', self.problem('set', **wrong))
        self.assertEqual(self.ask('state')['settings'], settings)

    def test_the_picture_is_the_games_own_file(self):
        file = self.home / 'runtime' / 'bbport.ini'
        first = self.ask('state')['picture']
        self.assertEqual((first['values']['aspect_ratio'], first['values']['output_res'], first['drawn']),
                         ('16:9', '1920x1080', '1920x1080'))
        self.assertFalse(file.exists())  # looking makes nothing
        # Another shape keeps the height as near as it can; the other lines of the game's stay.
        bbhost.private_folder(file.parent)
        bbhost.write_private(file, '# mine\nmenu_pos=0.5,0.5\noutput_res=1920x1080\njitter=0\noutput_res=1x1\n')
        for shape, output in (('16:10', '1680x1050'), ('21:9', '2560x1080'), ('4:3', '1440x1080'), ('16:9', '1920x1080')):
            self.assertEqual(self.ask('picture', aspect_ratio=shape)['values']['output_res'], output, shape)
        text = file.read_text()
        self.assertTrue(text.startswith('# mine\nmenu_pos=0.5,0.5\noutput_res=1920x1080\njitter=0\n'), text)
        self.assertEqual((text.count('output_res='), text.count('aspect_ratio=16:9\n')), (1, 1))
        # MetalFX starts where it helps, unless the player says otherwise.
        self.assertEqual(self.ask('picture', upscaler='metalfx')['drawn'], '1280x720')
        self.assertEqual(self.ask('picture', upscaler='metalfx', preset='0')['drawn'], '1920x1080')
        self.assertEqual(self.ask('picture', sharpness='1.5', effect_dof='0')['values']['sharpness'], '1.50')
        # What the game wrote is what is shown: its menu has upscalers and shapes this window has not.
        file.write_text('upscaler=fsr3\naspect_ratio=auto\noutput_res=1662x1080\nsharpness=nan\npreset=9\n')
        values = self.ask('state')['picture']['values']
        self.assertEqual([values[key] for key in ('upscaler', 'aspect_ratio', 'output_res', 'preset')],
                         ['metalfx', 'auto', '1662x1080', '0'])
        self.assertRegex(values['sharpness'], r'^[012]\.\d\d$')
        self.assertEqual(self.ask('picture', show_fps='1')['values']['output_res'], '1662x1080')
        for wrong in ({'aspect_ratio': '5:4'}, {'output_res': '99999x9'}, {'sharpness': '3'}, {'sharpness': 1},
                      {'jitter': '1'}, {'fullscreen': True}, {'show_fps': '1\nx=1'}, {'preset': ['1']}):
            before = file.read_text()
            self.assertIn('no such setting', self.problem('picture', **wrong))
            self.assertEqual(file.read_text(), before)
        self.ask('picture', fullscreen='1')
        self.assertEqual(self.ask('state')['picture']['values']['fullscreen'], '1')
        self.assertEqual(self.ask('picture', reset=True)['values'], first['values'])
        self.private_files()

    def test_the_picture_settings_are_the_games(self):
        """Names, values, sizes and what a first start has, against the source of the game's own menu."""
        shim = stage.RUNTIME / 'gpu' / 'shim'
        if not shim.is_dir():
            self.skipTest('no runtime source')
        code, header = (shim / 'bbport_settings.cpp').read_text(), (shim / 'bbport_settings.h').read_text()
        for shape, outputs in coop_app.OUTPUTS.items():
            sizes = re.search(rf'\{{"{shape}", [^{{]*(\{{\{{.*?\}}\}}\}}), \d+\}}', code, re.S)[1]
            theirs = [f'{w}x{h}' for w, h in re.findall(r'\{(\d+), (\d+)\}', sizes)]
            self.assertEqual([each for each in theirs if each in outputs], list(outputs), shape)
        scales = re.search(r'scales\[PresetCount\] = \{([^}]*)\}', code)[1]
        self.assertEqual([float(each.strip(' f')) for each in scales.split(',')], list(coop_app.PRESET_SCALES))
        effects = dict(re.findall(r'\{"(effect_\w+|skip_intro)", .*?(true|false)\}', header))
        for key, values in coop_app.PICTURE.items():
            if key in effects:
                self.assertEqual(values[0], '1' if effects[key] == 'true' else '0', key)
            else:
                self.assertIn(f'key == "{key}"', code)
        self.assertEqual({key for key in effects}, {key for key in coop_app.PICTURE if key in effects})
        self.assertIn('sharpness{0.3f}', header)

    def test_a_request_that_is_not_json(self):
        command, _line = self.command('state')
        done = subprocess.run(command, input='[1]\n', capture_output=True, text=True, timeout=30)
        self.assertEqual((done.returncode, list(json.loads(done.stdout))), (1, ['error']))


@unittest.skipUnless((stage.SERVER / 'server' / 'shadnet').is_file(), 'no server bundle: mac/host/bundle.py')
class Playing(AppCase):
    def setUp(self):
        super().setUp()
        self.ask('set', game=str(self.game))
        self.addCleanup(self.ask, 'host-stop')

    def client(self):
        return json.loads((self.home / 'client.json').read_text())

    def test_hosting_and_playing(self):
        self.assertIn('Start hosting first', self.problem('play'))
        host = self.ask('host-start')['host']
        self.assertTrue(host['running'] and host['ok'] and host['local_only'])
        self.assertTrue(self.ask('host-start')['host']['running'])  # twice is once
        self.ask('set', hide_glow=True, fps='30')
        lines = self.ask('play')
        self.assertEqual([each['event'] for each in lines], ['started', 'ended'])
        self.assertTrue(lines[-1]['ok'])
        client, seen = self.client(), self.seen()[0]
        self.assertEqual({key: client[key] for key in ('game', 'host', 'fps', 'hide_glow', 'local_test', 'data')},
                         {'game': str(self.game), 'host': '127.0.0.1', 'fps': '30', 'hide_glow': '1', 'local_test': '1',
                          'data': str(self.home / 'runtime')})
        self.assertRegex(client['link_key'], '^[0-9a-f]{64}$')
        self.assertEqual({key: seen.get(key) for key in (
            'BB_COOP', 'BB_PREBUILT', 'BB_FPS', 'BB_USER_DIR', 'BB_DATA_DIR', 'BB_GAME_DIR', 'BB_SHADNET_SERVER',
            'BB_SHADNET_SERVER_KEY', 'SHADPS4_BLOODBORNE_NO_PHANTOM_GLOW')},
            {'BB_COOP': '1', 'BB_PREBUILT': '1', 'BB_FPS': '30', 'BB_USER_DIR': str(self.home / 'user'),
             'BB_DATA_DIR': str(self.home / 'runtime'), 'BB_GAME_DIR': str(self.game),
             'BB_SHADNET_SERVER': f'127.0.0.1:{self.test["ports"]["link"]}',
             'BB_SHADNET_SERVER_KEY': client['link_key'], 'SHADPS4_BLOODBORNE_NO_PHANTOM_GLOW': '1'})
        # The game itself gets the secret: from its file, through the environment (the stub's own note).
        self.assertEqual(seen['BB_SHADNET_PASSWORD'], (self.home / 'player' / 'password').read_text().strip())
        self.assertNoSecrets(but=('user/seen.json',))
        self.assertFalse(self.ask('host-stop')['host']['running'])

    def test_full_screen(self):
        self.ask('host-start')
        self.ask('play')
        self.ask('picture', fullscreen='1', aspect_ratio='16:10')
        self.ask('play')
        self.assertEqual([each.get('BB_FULLSCREEN') for each in self.seen()], [None, '1'])
        self.assertEqual(Path(self.seen()[1]['BB_DATA_DIR']) / 'bbport.ini', self.home / 'runtime' / 'bbport.ini')

    def test_the_game_made_into_a_library(self):
        self.ask('host-start')

        def used():
            self.ask('play')
            return self.seen()[-1].get('BB_RECOMP_LIB')
        self.assertIsNone(used())  # none was made
        folder = self.home / 'recomp'
        folder.mkdir(mode=0o700)
        library = folder / 'librecomp.dylib'
        library.write_bytes(b'a library')
        library.chmod(0o600)
        right = {'eboot_sha256': hashlib.sha256((self.game / 'eboot.bin').read_bytes()).hexdigest(),
                 'api': stage.LIBRARY_INTERFACE, 'size': len(b'a library')}

        def record(**changes):
            (folder / 'library.json').write_text(json.dumps({**right, **changes}))
        record()
        self.assertEqual(used(), str(library))
        for change in ({'eboot_sha256': '0' * 64}, {'api': stage.LIBRARY_INTERFACE + 1}, {'size': 1}):
            record(**change)  # another game, another app, a copy that was cut short
            self.assertIsNone(used(), change)
        (folder / 'library.json').write_text('{')
        self.assertIsNone(used())
        record()
        library.unlink()
        self.assertIsNone(used())

    def test_joining_a_friend(self):
        self.ask('set', mode='join')
        self.assertIn('Type the address', self.problem('join-check'))
        self.ask('set', friend='127.0.0.1')
        self.assertRegex(self.ask('join-check')['text'], 'No answer from 127.0.0.1')
        self.assertRegex(self.problem('play'), 'No answer from 127.0.0.1')
        self.ask('host-start')
        found = self.ask('join-check')
        self.assertTrue(found['ok'], found)
        self.assertTrue(self.ask('play')[-1]['ok'])
        self.assertEqual(self.client()['host'], '127.0.0.1')
        # Another server answers there now: said, and played on only when the player takes its key.
        self.ask('host-stop')
        (self.home / 'server' / 'link_key.bin').unlink()
        self.ask('host-start')
        other = self.ask('join-check')
        self.assertEqual((other['ok'], other['other_key']), (False, True))
        self.assertIn('not the one you played on before', self.problem('play'))
        self.assertTrue(self.ask('join-check', trust_new_key=True)['ok'])
        self.assertTrue(self.ask('play')[-1]['ok'])
        self.assertIn("can't find the host", self.problem('join-check', friend='not an address').lower())
        self.assertNoSecrets(but=('user/seen.json',))

    def test_an_address_of_this_mac_is_not_a_friends(self):
        mine = bbhost.own_addresses()
        if not mine:
            self.skipTest('this Mac has no network address')
        found = self.ask('join-check', friend=mine[0]['address'])
        self.assertIn('Host on this Mac', found['text'])

    def test_a_game_that_ends_with_an_error(self):
        self.ask('host-start')
        self.act('crash')
        ended = self.ask('play')[-1]
        self.assertEqual((ended['ok'], ended['text']), (False, 'The game crashed (SIGSEGV).'))
        self.assertIn('Runtime: fault in the guest', ended['lines'])
        # The stub's log says the id and the secret, which a real one never does: the window does not.
        self.assertIn('Stub: signed in as (your id) with ***', ended['lines'])
        self.act('error')
        self.assertRegex(self.ask('play')[-1]['text'], '^No dvdroot_ps4/event')
        self.assertNoSecrets(but=('user/seen.json', 'user/log/console.prev.txt', *(
            str(path.relative_to(self.home)) for path in (self.home / 'user' / 'log' / 'older').iterdir())))

    def test_what_the_server_said(self):
        self.ask('host-start')
        self.act('refuse')
        lines = self.ask('play')
        self.assertEqual(lines[1], {'event': 'status', 'text': 'The co-op server refused this game: another build: '
                                                               'update in the launcher'})
        # "address taken": another id for this server, and the game again.
        (self.home / 'user' / 'seen.json').unlink()
        self.act('taken')
        lines = self.ask('play')
        self.assertEqual([each['event'] for each in lines], ['started', 'status', 'started', 'ended'])
        first, second = (each['BB_SHADNET_NPID'] for each in self.seen())
        self.assertNotEqual(first, second)
        self.assertEqual(json.loads((self.home / 'player' / 'player.json').read_text())['account'], first)

    def test_stop_and_one_game_at_a_time(self):
        self.ask('host-start')
        self.act('wait')
        left = self.home / 'runtime' / 'out' / 'mod-game-old'  # by a game that was ended by force
        left.mkdir(parents=True)
        (left / 'dvdroot_ps4').symlink_to(self.game)
        command, line = self.command('play')
        playing = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.addCleanup(playing.stdout.close)
        playing.stdin.write(line)
        playing.stdin.close()
        self.assertEqual(json.loads(playing.stdout.readline())['event'], 'started')
        self.assertTrue(self.ask('state')['running'])
        self.assertFalse(left.exists())
        self.assertTrue((self.game / 'eboot.bin').is_file())
        self.assertIn('running already', self.problem('play'))
        self.assertIn('Close the game first', self.problem('account-copy', source=str(self.windows())))
        # The game writes its picture settings itself while it runs.
        self.assertIn('press F1', self.problem('picture', aspect_ratio='16:10'))
        self.assertFalse((self.home / 'runtime' / 'bbport.ini').exists())
        self.assertTrue(self.ask('stop')['stopping'])
        self.assertEqual(json.loads(playing.stdout.readline()), {'event': 'ended', 'ok': True, 'text': '', 'lines': []})
        self.assertEqual(playing.wait(timeout=10), 0)
        self.assertFalse(self.ask('state')['running'])
        self.assertFalse(self.ask('stop')['stopping'])

    def test_the_game_goes_on_without_the_window(self):
        self.ask('host-start')
        self.act('wait')
        command, line = self.command('play')
        playing = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        playing.stdin.write(line)
        playing.stdin.close()
        playing.stdout.readline()
        playing.stdout.close()  # the window quits
        time.sleep(0.6)
        self.assertTrue(self.ask('state')['running'])
        self.ask('stop')
        self.assertEqual(playing.wait(timeout=10), 0)

    def windows(self):
        return stage.make_windows(self.folder / 'Yharnam Together')


class Saves(AppCase):
    def setUp(self):
        super().setUp()
        self.windows = stage.make_windows(self.folder / 'Yharnam Together')
        self.before = tree(self.windows)

    def tearDown(self):
        self.assertEqual(tree(self.windows), self.before)  # whatever was done, the source is as it was

    def mine(self, name='savedata/1/CUSA03173/SPRJ0005/userdata0000'):
        return (self.home / 'user' / name).read_bytes()

    def test_looking_changes_nothing(self):
        home = tree(self.home)
        for picked in (self.windows, self.windows / 'user', self.windows / 'user' / 'savedata'):
            found = self.ask('saves-look', source=str(picked))
            self.assertEqual((found['folder'], found['files'], found['party_files'], found['has_id'], found['edited']),
                             (str(self.windows / 'user'), 2, 1, True, False))
        self.assertIn('no Yharnam Together saves', self.problem('saves-look', source=str(self.game)))
        self.assertEqual(tree(self.home), home)

    def test_a_copy(self):
        for path in (self.windows / 'user').rglob('*'):
            os.utime(path, (1700000000, 1700000000))
        self.before = tree(self.windows)
        done = self.ask('saves-copy', source=str(self.windows))
        self.assertEqual(done['mine']['newest'], time.strftime('%-d %B %Y, %H:%M', time.localtime(1700000000)))
        self.assertEqual((done['copied'], done['needs_replace'], done['kept']), (2, False, ''))
        self.assertEqual(self.mine(), b'\0windows hunter\xff')
        self.assertEqual(self.mine('bloodborne_party_character_slot0.txt'), b'party')
        self.assertEqual({path.name for path in (self.home / 'user').iterdir()},
                         {'savedata', 'bloodborne_party_character_slot0.txt'})  # no log, no coop.json
        self.assertFalse((self.home / 'player').exists())  # nor its id
        self.private_files()

    def test_saves_here_are_asked_about_and_kept(self):
        self.ask('saves-copy', source=str(self.windows))
        mine = self.home / 'user' / 'savedata' / '1' / 'CUSA03173' / 'SPRJ0005' / 'userdata0000'
        mine.write_bytes(b'my mac hunter')
        (self.home / 'user' / 'bloodborne_party_only_here.txt').write_text('mine')
        before = tree(self.home / 'user')
        asked = self.ask('saves-copy', source=str(self.windows))
        self.assertEqual((asked['copied'], asked['needs_replace']), (0, True))
        self.assertEqual(self.ask('saves-copy', source=str(self.windows), replace='yes')['copied'], 0)
        self.assertEqual(tree(self.home / 'user'), before)
        done = self.ask('saves-copy', source=str(self.windows), replace=True)
        self.assertEqual(self.mine(), b'\0windows hunter\xff')
        self.assertFalse((self.home / 'user' / 'bloodborne_party_only_here.txt').exists())
        kept = Path(done['kept'])
        self.assertRegex(kept.name, r'^\d{4}-\d\d-\d\d \d\d\.\d\d\.\d\d')
        self.assertEqual(tree(kept), before)  # their dates too
        again = self.ask('saves-copy', source=str(self.windows), replace=True)
        self.assertNotEqual(again['kept'], done['kept'])  # two copies in one second: two backups

    def test_a_copy_that_fails_changes_nothing(self):
        self.ask('saves-copy', source=str(self.windows))
        mine = self.home / 'user' / 'savedata' / '1' / 'CUSA03173' / 'SPRJ0005' / 'userdata0000'
        mine.write_bytes(b'my mac hunter')
        before = tree(self.home / 'user')
        locked = self.home / 'replaced-saves'
        locked.mkdir()
        locked.chmod(0o500)  # no backup can be made
        self.addCleanup(locked.chmod, 0o700)
        self.assertIn('as they were', self.problem('saves-copy', source=str(self.windows), replace=True))
        self.assertEqual(tree(self.home / 'user'), before)
        self.assertEqual([path.name for path in self.home.glob('.saves-coming*')], [])

    def test_the_mark_of_an_edited_save_comes_along(self):
        edited = stage.make_windows(self.folder / 'edited')
        (edited / 'user' / 'savedata' / '.bb-edited').write_text('')
        self.assertTrue(self.ask('saves-look', source=str(edited))['edited'])
        self.ask('saves-copy', source=str(edited))
        self.assertTrue((self.home / 'user' / 'savedata' / '.bb-edited').is_file())
        self.ask('set', game=str(self.game))
        self.assertIn('save editor', self.problem('play'))

    def test_the_app_own_folder_is_no_source(self):
        self.ask('saves-copy', source=str(self.windows))
        self.assertIn('already', self.problem('saves-copy', source=str(self.home), replace=True))

    def test_the_player_id_comes_only_when_asked(self):
        self.ask('account-copy', source=str(self.windows))
        player = self.home / 'player'
        saved = json.loads((player / 'player.json').read_text())
        self.assertEqual(saved['account'], 'p0123456789abcd')
        self.assertEqual((player / 'password').read_text().strip(), SECRET)
        self.assertEqual(list(saved['servers']), ['26.1.2.3'])  # not the public server's sign-in
        kept = [path for path in player.iterdir() if path.is_dir()]
        self.assertEqual(len(kept), 1)
        self.assertRegex(json.loads((kept[0] / 'player.json').read_text())['account'], '^p[0-9a-f]{14}$')
        self.assertNoSecrets(SECRET, OTHER_SECRET)
        self.assertNotIn('p0123456789abcd', ''.join(self.said))


# coop_app.py on a Mac that trusts the stand-in's certificate. Not a setting of the app: nothing in it
# makes it trust one more (and macOS' Python has no SSL_CERT_FILE).
TRUSTING = '''import ssl, sys, urllib.request
sys.path.insert(0, sys.argv.pop(1))
context = ssl.create_default_context(cafile=sys.argv.pop(1))
import coop_app
coop_app.bbport_auth.system_context = lambda: context
urllib.request.install_opener(urllib.request.build_opener(urllib.request.HTTPSHandler(context=context)))
sys.exit(coop_app.main())'''


class PublicServer(AppCase):
    def setUp(self):
        super().setUp()
        self.server = stage.PublicServer(self.folder, link_port=31399)
        self.addCleanup(self.server.stop)
        self.test = stage.private_home(self.home, game=str(self.game), mode='public', test={'public': self.server.url})
        self.program = ('-c', TRUSTING, str(APP.parent), str(self.server.cert))

    def test_signing_in_and_playing(self):
        self.assertIn('Sign in to the public server first', self.problem('play'))
        self.assertEqual(self.problem('sign-in', name='hunter', password='a wrong password'), 'Wrong name or password.')
        state = self.ask('sign-in', name='hunter', password=stage.PASSWORD)
        self.assertEqual(state['public'], {'signed_in': True, 'name': 'hunter', 'recovery_code': ''})
        self.assertTrue(self.ask('play')[-1]['ok'])
        seen, client = self.seen()[0], json.loads((self.home / 'client.json').read_text())
        self.assertEqual((seen['BB_SHADNET_SERVER'], seen['BB_SHADNET_NPID'], seen['BB_SHADNET_PASSWORD'],
                          seen['BB_SHADNET_SERVER_KEY']),
                         ('127.0.0.1:31399', 'u0123456789abcd', self.server.secret, self.server.key))
        self.assertEqual((client['host'], client['link_port']), ('127.0.0.1', '31399'))
        self.assertNoSecrets(stage.PASSWORD, self.server.secret, but=('user/seen.json',))
        state = self.ask('sign-out')
        self.assertFalse(state['public']['signed_in'])
        self.assertEqual(self.server.seen[-1], ('/bb/auth/sign-out', {'id': 'u0123456789abcd',
                                                                      'secret': self.server.secret}))
        self.assertEqual(len(list((self.home / 'player').glob('password*'))), 1)  # the public one's file is gone

    def test_a_new_account_and_its_recovery_code(self):
        self.assertIn('at least 10', self.problem('sign-up', name='hunter', password='short'))
        state = self.ask('sign-up', name='hunter', password=stage.PASSWORD)
        code = Path(state['public']['recovery_code'])
        self.assertEqual((code.read_text().strip(), stat.S_IMODE(code.stat().st_mode)),
                         ('ABCD-EFGH-JKMN-PQRS-TVWX', 0o600))
        self.assertNoSecrets(stage.PASSWORD, 'ABCD-EFGH-JKMN-PQRS-TVWX')
        self.assertEqual(self.ask('recovery-code-saved')['public']['recovery_code'], '')
        self.assertFalse(code.exists())

    def test_a_server_that_wants_a_new_sign_in(self):
        self.ask('sign-in', name='hunter', password=stage.PASSWORD)
        self.act('signin')
        ended = self.ask('play')[-1]
        self.assertEqual((ended['ok'], ended['text']), (False, 'The public server asks you to sign in again.'))
        self.assertFalse(self.ask('state')['public']['signed_in'])

    def test_an_old_sign_in_is_no_sign_in(self):
        self.server.secret = stage.issued_secret(age_days=29.5)
        self.assertFalse(self.ask('sign-in', name='hunter', password=stage.PASSWORD)['public']['signed_in'])

    def test_a_certificate_nobody_vouches_for(self):
        self.program = AppCase.program
        self.assertIn('does not trust', self.problem('sign-in', name='hunter', password=stage.PASSWORD))
        self.assertEqual(self.server.seen, [])

    def test_the_state_asks_nobody(self):
        self.ask('sign-in', name='hunter', password=stage.PASSWORD)
        asked = len(self.server.seen)
        self.ask('state')
        self.assertEqual(len(self.server.seen), asked)


if __name__ == '__main__':
    unittest.main()
