"""Freeze only the runtime files of the maintained tg-cli skill for distribution."""
import argparse
import hashlib
import json
from pathlib import Path
import sys


OUTPUT = Path(__file__).resolve().parents[1] / 'tg_skill' / 'bundle.json'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path, help='directory containing the original SKILL.md')
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true', help='fail when the bundled snapshot differs')
    mode.add_argument('--apply', action='store_true', help='regenerate the bundled snapshot')
    args = parser.parse_args()
    root = args.source.resolve(strict=True)
    files, hashes = {}, {}
    for name in ('SKILL.md', 'references/desktop.md', 'scripts/track.py'):
        path = root / name
        if path.resolve(strict=True) != path or not path.is_file():
            sys.exit(f'Expected a regular file in the source directory: {name}')
        text = path.read_text(encoding='utf-8')
        if not text.strip() or (name == 'SKILL.md' and not text.startswith('---\nname: tg-cli\n')):
            sys.exit(f'Invalid tg-cli source: {name}')
        files[name] = text.splitlines(keepends=True)
        hashes[name] = hashlib.sha256(text.encode()).hexdigest()
    bundle = json.dumps({'sha256': hashes, 'files': files}, indent=2, ensure_ascii=False) + '\n'
    if args.check:
        if not OUTPUT.exists() or OUTPUT.read_text(encoding='utf-8') != bundle:
            sys.exit('tg-cli bundle is out of date. Review the source and run with --apply.')
        print('tg-cli bundle matches source')
    else:
        OUTPUT.write_text(bundle, encoding='utf-8', newline='\n')
        print('Updated tg_skill/bundle.json')


if __name__ == '__main__':
    main()
