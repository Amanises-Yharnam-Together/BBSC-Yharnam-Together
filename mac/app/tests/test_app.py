#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 shadNet Project
# SPDX-License-Identifier: GPL-2.0-or-later
"""The app itself: built around a real staged runtime whose run.sh plays no game, then used through its own
buttons (--check: the window's Launcher, without a window) on 127.0.0.1 in a temporary folder.

    python3 mac/app/tests/test_app.py --stage DIR [--server DIR]
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import stage  # noqa: E402

BUILD = Path(__file__).resolve().parents[1] / 'build.sh'
OPTIONS = argparse.Namespace(stage=os.environ.get('BB_TEST_STAGE', ''), server=str(stage.SERVER))


def run(*command):
    return subprocess.run([str(each) for each in command], capture_output=True, text=True, timeout=300)


def files(folder):
    return {str(path.relative_to(folder)): path.stat().st_mtime_ns for path in folder.rglob('*') if path.is_file()}


class App(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not OPTIONS.stage:
            raise unittest.SkipTest('needs --stage DIR (a staged co-op runtime)')
        held = tempfile.TemporaryDirectory()
        cls.addClassCleanup(held.cleanup)
        cls.folder = Path(held.name).resolve()
        cls.stage = cls.folder / 'stage'
        # A clone: APFS copies nothing.
        subprocess.run(['/bin/cp', '-cR', OPTIONS.stage, str(cls.stage)], check=True)
        (cls.stage / 'Contents' / 'Resources' / 'game' / 'run.sh').write_text(stage.RUN_SH, encoding='utf-8')
        stage.know_the_sample(cls.stage / 'Contents')
        done = run(BUILD, '--runtime', cls.stage, '--server', OPTIONS.server, '--out', cls.folder / 'out')
        if done.returncode:
            raise AssertionError(done.stdout + done.stderr)
        cls.app = cls.folder / 'out' / 'Yharnam Together.app'

    def refused(self, server=OPTIONS.server):
        done = run(BUILD, '--runtime', self.stage, '--server', server, '--out', self.folder / 'no')
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertFalse((self.folder / 'no').exists())
        return done.stderr

    def test_a_whole_session(self):
        home = self.folder / 'home'
        stage.private_home(home)
        game = stage.make_game(self.folder / 'game')
        windows = stage.make_windows(self.folder / 'windows')
        waiting = stage.make_game(self.folder / 'waiting')
        (waiting / 'act').write_text('wait')
        before, inside = files(windows), files(self.app)
        done = run(self.app / 'Contents' / 'MacOS' / 'YharnamTogether', '--check', game, '--windows', windows, '--waiting',
                   waiting, '--home', home)
        print(done.stdout)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(len(json.loads((home / 'user' / 'seen.json').read_text())), 3)
        self.assertEqual(files(windows), before)
        # Nothing was written into the app: its signature holds.
        self.assertEqual(files(self.app), inside)
        self.assertEqual(run('/usr/bin/codesign', '--verify', '--strict', '--deep', self.app).returncode, 0)
        for secret in ('windowssecret0123456789abcdef', 'hostsecret0123456789abcdef'):
            self.assertNotIn(secret, done.stdout + done.stderr)

    def test_what_the_app_carries(self):
        resources = self.app / 'Contents' / 'Resources'
        info = json.loads(run('/usr/bin/plutil', '-convert', 'json', '-o', '-', self.app / 'Contents' / 'Info.plist').stdout)
        self.assertEqual(info['CFBundleShortVersionString'], '1.5.0')
        self.assertIn('network', info['NSLocalNetworkUsageDescription'])
        self.assertIn('UNOFFICIAL', (resources / 'licenses' / 'CREDITS.txt').read_text())
        self.assertEqual([str(each) for each in resources.rglob('*') if each.name in ('__pycache__', 'coop.json')], [])
        # No text names the builder's folders; for what the compilers wrote into the programs build.sh warns.
        here = str(Path.home()).encode()
        named = [each for each in self.app.rglob('*') if each.is_file() and here in each.read_bytes()]
        self.assertEqual([str(each) for each in named if each.read_bytes()[:4] != b'\xcf\xfa\xed\xfe'], [])

    def test_a_stage_without_the_module_is_refused(self):
        module = self.stage / 'Contents' / 'Frameworks' / 'libbbcoop.dylib'
        module.rename(self.folder / 'aside')
        self.addCleanup((self.folder / 'aside').rename, module)
        self.assertRegex(self.refused(), 'missing:\n.*libbbcoop.dylib')

    def test_a_server_of_another_release_is_refused(self):
        other = self.folder / 'server'
        shutil.copytree(OPTIONS.server, other, symlinks=True)
        text = (other / 'VERSION.txt').read_text().replace('v1.5.0', 'v1.4.0')
        (other / 'VERSION.txt').write_text(text)
        self.assertIn('the server is v1.4.0', self.refused(other))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument('--stage', default=OPTIONS.stage)
    parser.add_argument('--server', default=OPTIONS.server)
    OPTIONS, rest = parser.parse_known_args()
    unittest.main(argv=[sys.argv[0], *rest])
