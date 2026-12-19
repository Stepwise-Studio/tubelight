"""Install pinned skill trees without running their installers. Verify every tracked dependency."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
LOCK = ROOT / 'dependencies.json'


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check(root, files):
    actual = {p.relative_to(root).as_posix() for p in root.rglob('SKILL.md')}
    expected = {name for name in files if name.endswith('/SKILL.md')}
    if actual != expected:
        raise SystemExit(f'{root}: missing or unexpected skills {sorted(expected ^ actual)}')
    for name, expected_hash in files.items():
        if digest(root / name) != expected_hash:
            raise SystemExit(f'Changed dependency: {name}')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--install', action='store_true')
    args = parser.parse_args()
    for repo, record in json.loads(LOCK.read_text()).items():
        revision, files = record['commit'], record['files']
        target = ROOT / 'upstream' / repo.split('/')[0] / revision
        if not target.exists() and args.install:
            target.parent.mkdir(exist_ok=True, parents=True)
            with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
                source = Path(tmp) / 'source'
                staged = Path(tmp) / 'staged'
                subprocess.run(['git', 'init', '-q', str(source)], check=True)
                def git(*cmd):
                    return subprocess.check_output(['git', '-C', str(source), *cmd])
                git('fetch', '-q', '--depth=1', 'https://github.com/' + repo + '.git', revision)
                names = git('ls-tree', '-r', '--name-only', revision).decode().splitlines()
                if {n for n in names if n.endswith('/SKILL.md')} != {n for n in files if n.endswith('/SKILL.md')}:
                    raise SystemExit('Skill inventory differs from pinned tree')
                for name in files:
                    path = staged / name
                    if not path.resolve().is_relative_to(staged.resolve()):
                        raise SystemExit('Invalid dependency path')
                    path.parent.mkdir(exist_ok=True, parents=True)
                    path.write_bytes(git('show', revision + ':' + name))
                check(staged, files)
                staged.rename(target)
        check(target, files)
        print(repo, sum(n.endswith('/SKILL.md') for n in files), 'skills,', len(files), 'files verified')


if __name__ == '__main__':
    main()
