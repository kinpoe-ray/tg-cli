"""Offline installer for the tg-cli skill shipped with this distribution."""
import hashlib
from importlib import resources
import json
from pathlib import Path, PureWindowsPath
import shutil
import stat
from tempfile import TemporaryDirectory


FILES = ('SKILL.md', 'references/desktop.md', 'scripts/track.py')
RECEIPT = '.tg-cli.json'
HOSTS = {'claude': '.claude/skills', 'codex': '.agents/skills'}


def add_command(commands):
    skill = commands.add_parser('skill', help='管理随 tg 分发的 /tg-cli 技能')
    actions = skill.add_subparsers(required=True)
    install = actions.add_parser('install', help='安装或更新 /tg-cli', allow_abbrev=False,
                                 description='离线安装或更新 /tg-cli。默认预览，加 --apply 执行。')
    targets = install.add_mutually_exclusive_group(required=True)
    targets.add_argument('--target', choices=(*HOSTS, 'both'), help='Claude Code、Codex 或两者的用户技能目录')
    targets.add_argument('--monorepo', metavar='ROOT', help='已存在的仓库根目录，仅写入指定仓库')
    install.add_argument('--subdir', metavar='DIR', help='仓库内的相对父目录（默认 skills），自动追加 tg-cli')
    install.add_argument('--apply', action='store_true', help='执行安装，保留其他工具管理的目录和本地修改')
    install.set_defaults(skill_parser=install)


def _destinations(args):
    if args.target:
        if args.subdir is not None:
            args.skill_parser.error('--subdir 只能配合 --monorepo 使用')
        root = Path.home()
        parents = list(HOSTS.values()) if args.target == 'both' else [HOSTS[args.target]]
    else:
        if not args.monorepo.strip():
            args.skill_parser.error('--monorepo 不能为空')
        root = Path(args.monorepo).expanduser().absolute()
        # Accept both separators but disallow drive-relative paths and Windows aliases for '..'.
        raw = 'skills' if args.subdir is None else args.subdir
        subdir = PureWindowsPath(raw)
        if not raw.strip() or subdir.anchor or any(
            part.endswith((' ', '.')) or ':' in part or part.lower() == '.git' for part in subdir.parts
        ):
            args.skill_parser.error('--subdir 请使用仓库内的相对目录，例如 skills/core')
        parents = [Path(*subdir.parts)]
    if not _exists(root):
        raise ValueError(f'根目录不存在：{root}')
    for parent in parents:
        directory = root
        for part in Path(parent).parts:
            directory /= part
            _exists(directory)
        yield directory / 'tg-cli'


def _exists(path, *, directory=True):
    """Check each component without following symlinks or Windows junctions."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError(f'保留已有链接，不通过链接安装：{path}')
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if not expected(info.st_mode):
        raise ValueError(f'路径类型冲突，未覆盖：{path}')
    return True


def _hashes(files):
    # A checkout may use CRLF even when the packaged text uses LF.
    return {name: hashlib.sha256(data.replace(b'\r\n', b'\n')).hexdigest() for name, data in files.items()}


def _bundle(version):
    data = json.loads(resources.files(__package__).joinpath('bundle.json').read_text(encoding='utf-8'))
    try:
        files = {name: ''.join(data['files'][name]).encode() for name in FILES}
        if _hashes(files) != data['sha256']:
            raise ValueError('内置技能校验失败，请重新安装 tg-history-cli')
    except (KeyError, TypeError):
        raise ValueError('内置技能不完整，请重新安装 tg-history-cli') from None
    receipt = {'source': 'tg-history-cli', 'version': version, 'sha256': data['sha256']}
    return files, receipt


def _installed(path):
    if not _exists(path):
        return None
    marker = path / RECEIPT
    if not _exists(marker, directory=False):
        raise ValueError(f'已有目录不由 tg 管理，未覆盖：{path}')
    try:
        receipt = json.loads(marker.read_bytes())
    except ValueError:
        raise ValueError(f'安装记录损坏，未覆盖：{marker}') from None
    if (not isinstance(receipt, dict) or set(receipt) != {'source', 'version', 'sha256'}
            or receipt['source'] != 'tg-history-cli' or not isinstance(receipt['version'], str)
            or not receipt['version'].isprintable() or not receipt['version']):
        raise ValueError(f'无法确认安装来源，未覆盖：{marker}')
    # Reject any added or missing files before replacing a complete managed directory.
    expected = {path / name for name in (*FILES, RECEIPT)}
    folders = {file.parent for file in expected}
    for folder in folders:
        if not _exists(folder) or set(folder.iterdir()) != {p for p in expected | folders if p.parent == folder}:
            raise ValueError(f'技能目录内容已改变，未覆盖：{folder}')
    contents = {name: (path / name).read_bytes() for name in FILES if _exists(path / name, directory=False)}
    if len(contents) != len(FILES) or _hashes(contents) != receipt['sha256']:
        raise ValueError(f'技能文件已被修改或删除，未覆盖：{path}')
    return receipt


def _publish(path, files, receipt, previous):
    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=path.parent, prefix='.tg-cli-') as tmp:
        new = Path(tmp) / 'new'
        for name, data in files.items():
            target = new / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        (new / RECEIPT).write_bytes((json.dumps(receipt, indent=2) + '\n').encode())
        if _installed(path) != previous:
            raise ValueError(f'安装期间目标发生变化，请重新预览：{path}')
        if previous is None:
            new.rename(path)
            return
        # Keep the original outside the auto-cleaned staging area even if rollback fails.
        backup = Path(tmp + '.old')
        path.rename(backup)
        try:
            new.rename(path)
        except BaseException:
            backup.rename(path)
            raise
        shutil.rmtree(backup)


def install(args, version):
    files, receipt = _bundle(version)
    # Check every destination before writing to either host.
    plans = [(path, _installed(path)) for path in _destinations(args)]
    for path, previous in plans:
        if previous == receipt:
            print(f'已是最新 {version}  {path}')
            continue
        action = '安装' if previous is None else f"更新 {previous['version']} →"
        if args.apply:
            _publish(path, files, receipt, previous)
        print(f"{'已' if args.apply else '预览：'}{action} {version}  {path}")
    if not args.apply and any(previous != receipt for _, previous in plans):
        print('未写入文件。加 --apply 执行。')
