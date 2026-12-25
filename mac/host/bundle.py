#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 shadNet Project
# SPDX-License-Identifier: GPL-2.0-or-later
"""Makes a folder with the co-op server that runs on a Mac without Homebrew, wherever it is moved.

    bundle.py OUT [--build BUILD]       BUILD: what build.sh built

OUT gets VERSION.txt, server/ (shadnet, its libraries in lib/, Qt's SQLite plugin, its first
config), host/ (bbhost.py and e2e.py, which find that server by themselves) and licenses/. Every
library that is not macOS's own is copied and named relative to the file that loads it, then all
are signed ad hoc: a copy downloaded from the internet would still need notarizing.
"""
import argparse
import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
BUILD = Path.home() / 'Library' / 'Caches' / 'bbsc-mac' / 'server-build'
PROGRAMS = ('shadnet', 'shadnet-sample', 'coop-check')
HOST_FILES = ('bbhost.py', 'e2e.py', 'README.md')
SYSTEM = ('/usr/lib/', '/System/')


def run(*command):
    done = subprocess.run([str(part) for part in command], capture_output=True, text=True)
    if done.returncode:
        sys.exit(f'{" ".join(str(part) for part in command)}\n{done.stdout}{done.stderr}')
    return done.stdout


def loads(path):
    """The libraries a Mach-O file names, its own name left out, and its rpaths."""
    commands = run('/usr/bin/otool', '-l', path)
    own = set(re.findall(r'cmd LC_ID_DYLIB\n.*\n\s+name (\S.*) \(offset', commands))
    names = re.findall(r'cmd LC_(?:LOAD|LOAD_WEAK|REEXPORT)_DYLIB\n.*\n\s+name (\S.*) \(offset', commands)
    return ([name for name in dict.fromkeys(names) if name not in own],
            re.findall(r'cmd LC_RPATH\n.*\n\s+path (\S.*) \(offset', commands))


def found(name, loader, rpaths):
    """The real file `name` stands for in `loader` (its place before it was copied)."""
    def at(text):
        return Path(text.replace('@loader_path', str(loader.parent)).replace('@executable_path', str(loader.parent)))
    choices = [at(rpath) / name[len('@rpath/'):] for rpath in rpaths] if name.startswith('@rpath/') else [at(name)]
    for choice in choices:
        if choice.exists():
            return choice.resolve()
    sys.exit(f'{loader} needs {name}, which is not here')


def bundle(out, build):
    server, library = out / 'server', out / 'server' / 'lib'
    library.mkdir(parents=True)
    plugins = Path(run('/bin/bash', '-c', 'echo "${QT_ROOT:-$(brew --prefix)}/share/qt/plugins"').strip())
    files = {build / name: server / name for name in PROGRAMS}
    files[plugins / 'sqldrivers' / 'libqsqlite.dylib'] = server / 'plugins' / 'sqldrivers' / 'libqsqlite.dylib'
    kegs, waiting, search = set(), [], []
    for source, target in files.items():
        if not source.is_file():
            sys.exit(f'No {source}: run mac/host/build.sh first')
        target.parent.mkdir(parents=True, exist_ok=True)
        waiting.append((source.resolve(), target))
    copied = {}  # library's real file: its copy
    while waiting:
        source, target = waiting.pop()
        shutil.copyfile(source, target)
        target.chmod(0o755)
        keg = re.match(r'.*/Cellar/[^/]+/[^/]+', str(source))
        if keg:
            kegs.add(Path(keg.group()))
        names, rpaths = loads(source)
        search += [rpath for rpath in rpaths if rpath not in search and rpath.startswith('/')]
        up = '/'.join(['..'] * len(target.parent.relative_to(server).parts))
        prefix = '@loader_path' if target.parent == library else '/'.join(filter(None, ['@loader_path', up, 'lib']))
        changes = []
        for name in names:
            if name.startswith(SYSTEM):
                continue
            real = found(name, source, rpaths + search)
            if real not in copied:
                copied[real] = library / real.name
                if any(real.name == other.name and real != other for other in copied if other != real):
                    sys.exit(f'Two libraries are named {real.name}')
                waiting.append((real, copied[real]))
            changes += ['-change', name, f'{prefix}/{real.name}']
        for rpath in rpaths:  # none is needed: every name is whole now
            changes += ['-delete_rpath', rpath]
        if target.suffix == '.dylib' or target.parent == library:
            changes += ['-id', f'@rpath/{target.name}']
        if changes:
            run('/usr/bin/install_name_tool', *changes, target)
        files[source] = target
    # Qt's plugins, beside the program instead of in Homebrew.
    (server / 'qt.conf').write_text('[Paths]\nPrefix = .\nPlugins = plugins\n', encoding='utf-8')
    targets = sorted(set(files.values()), key=lambda path: path.name in PROGRAMS)  # the programs last
    for target in targets:
        run('/usr/bin/codesign', '--force', '--sign', '-', target)
    return targets, sorted(kegs)


def texts(out, build, kegs):
    shutil.copyfile(build / 'VERSION.txt', out / 'VERSION.txt')
    kit = ROOT / 'tools' / 'release' / 'kit'
    shutil.copyfile(kit / 'server' / 'shadnet.cfg', out / 'server' / 'shadnet.cfg')
    for name in ('worlds.cfg', 'scoreboards.cfg'):
        shutil.copyfile(ROOT / 'server' / name, out / 'server' / name)
    (out / 'host').mkdir()
    for name in HOST_FILES:
        shutil.copy2(HERE / name, out / 'host' / name)
    licenses = out / 'licenses'
    shutil.copytree(ROOT / 'server' / 'LICENSES', licenses / 'shadnet')
    shutil.copytree(kit / 'licenses', licenses / 'qt')
    shutil.copyfile(ROOT / 'server' / 'externals' / 'protobuf' / 'LICENSE', licenses / 'protobuf.txt')
    absl = build / '_deps' / 'absl-src' / 'LICENSE'
    if absl.is_file():
        shutil.copyfile(absl, licenses / 'abseil.txt')
    without = []
    for keg in kegs:
        name, given = keg.parent.name, [path for path in keg.iterdir() if path.is_file()
                                        and re.match(r'(LICEN[CS]E|COPYING|NOTICE|L?GPL)', path.name, re.I)]
        for path in given:
            shutil.copyfile(path, licenses / f'{name}-{path.name}')
        if not given and not name.startswith('qt'):
            without.append(name)
    return without


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('out', type=Path)
    parser.add_argument('--build', type=Path, default=BUILD)
    args = parser.parse_args()
    out, build = args.out.absolute(), args.build.absolute()
    if out.exists():
        sys.exit(f'{out} exists: name a new folder, or remove that one yourself')
    targets, kegs = bundle(out, build)
    without = texts(out, build, kegs)
    oldest = (0, 0)
    for target in targets:
        for name in loads(target)[0]:
            if not name.startswith((*SYSTEM, '@loader_path/')):
                sys.exit(f'{target} still names {name}')
        for minos in re.findall(r'minos (\d+)\.(\d+)', run('/usr/bin/otool', '-l', target)):
            oldest = max(oldest, (int(minos[0]), int(minos[1])))
        run('/usr/bin/codesign', '--verify', '--strict', target)
    size = sum(path.stat().st_size for path in out.rglob('*') if path.is_file())
    print(f'{out}: {len(targets)} programs and libraries, {size / 1e6:.0f} MB, needs macOS {oldest[0]}.{oldest[1]} '
          f'on {run("/usr/bin/uname", "-m").strip()}')
    print((out / 'VERSION.txt').read_text(encoding='utf-8').splitlines()[0])
    if without:
        print('No license file in Homebrew for: ' + ', '.join(without))


if __name__ == '__main__':
    main()
