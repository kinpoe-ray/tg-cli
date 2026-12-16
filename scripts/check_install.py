"""Exercise the installed entry point and skill outside the source checkout."""
from importlib.metadata import version
import json
import os
from pathlib import Path
import subprocess
import sys
import sysconfig
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / 'tests' / 'fixtures' / 'desktop-chat.json'


def main():
    scripts = Path(sysconfig.get_path('scripts'))
    tg = scripts / ('tg.exe' if os.name == 'nt' else 'tg')
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        state = work / 'telegram-state'
        env = os.environ.copy()
        for key in ('TG_API_ID', 'TG_API_HASH', 'PYTHONPATH'):
            env.pop(key, None)
        env.update(TG_HOME=str(state), HOME=tmp, USERPROFILE=tmp,
                   PATH=str(scripts) + os.pathsep + env['PATH'])

        def run(*command):
            return subprocess.run(command, cwd=work, env=env, check=True, timeout=30,
                                  stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                  encoding='utf-8').stdout.strip()

        installed = run(tg, '--version')
        assert installed == 'tg ' + version('tg-history-cli'), installed
        run(tg, 'skill', 'install', '--monorepo', '.', '--subdir', 'skills/core', '--apply')
        skill = work / 'skills/core/tg-cli'
        run(sys.executable, '-I', ROOT / 'scripts/sync_skill.py', skill, '--check')

        def track(out, *extra):
            return json.loads(run(sys.executable, '-I', skill / 'scripts/track.py', SAMPLE,
                                  '--since', '2024-12-30', '--until', '2025-01-03',
                                  '--out', out, *extra))

        first = track('baseline')
        assert first['baseline'] == 4 and first['unique_links'] == 1, first
        replay = track('replay', '--previous', 'baseline')
        assert replay['unchanged'] == 4 and replay['matched'] == 0, replay
        assert not state.exists(), 'Offline commands created Telegram state'
        print(f'{installed}: bundled skill verified, 4 messages, 1 link, no duplicates on replay')


if __name__ == '__main__':
    main()
